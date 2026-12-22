import asyncio
import logging
import os
import re
import time
from collections import Counter
from urllib.parse import urlparse
from playwright.async_api import async_playwright, Error as PlaywrightError
from .errors import GatewayError
from .providers import Provider

log = logging.getLogger(__name__)


async def visible(page, selectors):
    for selector in selectors:
        loc = page.locator(selector)
        for i in range(await loc.count()):
            item = loc.nth(i)
            if await item.is_visible():
                return item
    return None


async def response_snapshot(page, selectors):
    for selector in selectors:
        loc = page.locator(selector)
        values = []
        for i in range(await loc.count()):
            item = loc.nth(i)
            if await item.is_visible():
                values.append((await item.inner_text()).strip())
        if values:
            return selector, values
    return '', []


def accepts_file(accept, mime_type, filename):
    """Match the HTML accept hint when a provider exposes multiple upload inputs."""
    tokens = [x.strip().lower() for x in (accept or '').split(',') if x.strip()]
    if not tokens:
        return False
    mime_type = mime_type.lower()
    suffix = '.' + filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return any(
        (token.startswith('.') and token == suffix)
        or (token.endswith('/*') and mime_type.startswith(token[:-1]))
        or token == mime_type
        for token in tokens
    )


async def accessible_filename_count(scope, filename):
    labels = await scope.locator('[aria-label]').evaluate_all(
        '(xs) => xs.map(e => e.getAttribute("aria-label") || "")')
    return sum(filename.casefold() in label.casefold() for label in labels)


def preview_name(name):
    # Perplexity can re-encode PNG as JPEG while uploading.
    return re.sub(r'\.(png|jpe?g)$', '.jpg', name.casefold())


async def perplexity_previews(scope):
    await check_perplexity_limit(scope)
    labels = await scope.locator('button[aria-label]:visible').evaluate_all(
        '(xs) => xs.map(e => e.getAttribute("aria-label") || "")')
    return Counter(preview_name(match[1]) for label in labels
                   if (match := re.fullmatch(r'(?:remove|delete|удалить) (.+)', label, re.I)))


async def check_perplexity_limit(page):
    # The upgrade prompt is a dialog, not a role=alert. Ignore ordinary
    # subscription links and matching text in past answers.
    heading = re.compile(
        r'обновите для получения дополнительного анализа документов|'
        r'upgrade (?:to \w+ )?for more (?:document analysis|file uploads)', re.I)
    dialogs = page.locator('dialog:visible, [role="dialog"]:visible, [role="alertdialog"]:visible')
    limit = dialogs.filter(has_text=heading).or_(page.get_by_role('dialog', name=heading))
    count = await limit.count()
    if count:
        # A modal left over from an upload also covers the text composer.
        if count == 1:
            close = limit.get_by_role('button', name=re.compile(r'^(?:Close|Закрыть)$', re.I))
            if await close.count() == 1:
                try:
                    await close.click(timeout=1500)
                except PlaywrightError:
                    pass
        raise GatewayError('attachment_rate_limited', 'Perplexity document analysis limit reached', 429,
                           submission='not_submitted')


async def upload_attachments(page, provider, attachments):
    """Assign files to matching provider inputs in batches and verify browser state."""
    normalized = []
    for attachment in attachments:
        # API/worker routing carries (capability, payload) pairs; direct adapter
        # callers and tests may provide the payload alone.
        if isinstance(attachment, tuple) and len(attachment) == 2:
            attachment = attachment[1]
        if not isinstance(attachment, dict):
            raise GatewayError(
                'invalid_attachment', 'Attachment payload is invalid', 400,
                submission='not_submitted',
            )
        normalized.append(attachment)
    attachments = normalized
    if urlparse(provider.url).hostname == 'www.perplexity.ai':
        await check_perplexity_limit(page)
    inputs = []
    for selector in provider.file_input:
        locator = page.locator(selector)
        for i in range(await locator.count()):
            item = locator.nth(i)
            inputs.append((item, await item.get_attribute('accept')))
    if not inputs:
        raise GatewayError('ui_changed', 'Provider file upload control was not found', submission='not_submitted')

    groups = {}
    for attachment in attachments:
        matching = next((i for i, (_, accept) in enumerate(inputs)
                         if accepts_file(accept, attachment['mime_type'], attachment['filename'])), None)
        if matching is None:
            matching = next((i for i, (_, accept) in enumerate(inputs) if not (accept or '').strip()), None)
        if matching is None:
            raise GatewayError('unsupported_attachment_type', 'No provider upload input accepts this attachment type',
                               400, submission='not_submitted')
        groups.setdefault(matching, []).append(attachment)

    for index, files in groups.items():
        locator = inputs[index][0]
        payload = [{'name': item['filename'], 'mimeType': item['mime_type'], 'buffer': item['buffer']}
                   for item in files]
        provider_host = urlparse(provider.url).hostname
        is_gemini = provider_host == 'gemini.google.com'
        is_chatgpt = provider_host == 'chatgpt.com'
        is_perplexity = provider_host == 'www.perplexity.ai'
        remove_attachment = page.locator('button[aria-label="Remove attachment"]')
        baseline_previews = await remove_attachment.count() if is_gemini else 0
        chatgpt_preview_baselines = {}
        if is_chatgpt:
            chatgpt_preview_baselines = {
                item['filename']: await accessible_filename_count(page, item['filename'])
                for item in files
            }
        if is_perplexity:
            before = await perplexity_previews(page)
            required = Counter(preview_name(item['filename']) for item in files)
        await locator.set_input_files(payload)
        if is_perplexity:
            # A populated input can also be transient before the change handler runs.
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if await perplexity_previews(page) >= before + required:
                    break
                await asyncio.sleep(.2)
            else:
                raise GatewayError('upload_not_confirmed', 'Perplexity attachment preview missing',
                                   submission='not_submitted')
            continue
        actual = await locator.evaluate('(e) => Array.from(e.files, f => ({name:f.name,size:f.size}))')
        expected = [{'name': item['filename'], 'size': len(item['buffer'])} for item in files]
        if actual != expected:
            if is_gemini:
                # Gemini consumes the change event into its draft attachment
                # preview and then clears the hidden input. Confirm the
                # attachment in the composer instead of requiring e.files to
                # remain populated after the framework has handled it.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if await remove_attachment.count() >= baseline_previews + len(files):
                        break
                    await asyncio.sleep(.1)
                else:
                    raise GatewayError(
                        'upload_not_confirmed',
                        'Gemini did not show the selected files in the composer',
                        submission='not_submitted',
                    )
                continue
            if is_chatgpt:
                # ChatGPT consumes the file into a composer preview and clears
                # the input. Its preview exposes the uploaded filename through
                # an accessible control, plus a separate remove-file control.
                required_previews = {}
                for item in files:
                    name = item['filename']
                    required_previews[name] = required_previews.get(name, 0) + 1
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    confirmed = True
                    for name, count in required_previews.items():
                        if await accessible_filename_count(page, name) < chatgpt_preview_baselines[name] + count:
                            confirmed = False
                            break
                    if confirmed:
                        break
                    await asyncio.sleep(.1)
                else:
                    raise GatewayError(
                        'upload_not_confirmed',
                        'ChatGPT did not show the selected files in the composer',
                        submission='not_submitted',
                    )
                continue
            raise GatewayError('upload_not_confirmed', 'Browser did not retain the selected attachments',
                               submission='not_submitted')


async def check_page(page, provider):
    parsed = urlparse(page.url)
    if parsed.hostname == 'accounts.google.com' or any(x in parsed.path.lower() for x in ('/login', '/signin', '/sign-in', '/auth')):
        raise GatewayError('auth_required', 'Manual sign-in required')
    if parsed.hostname != urlparse(provider.url).hostname or parsed.scheme != 'https':
        raise GatewayError('unexpected_navigation', 'Unexpected provider navigation; inspect manually')
    if await visible(page, ('iframe[src*="captcha" i]', 'iframe[src*="challenge" i]', 'input[name="cf-turnstile-response"]')):
        raise GatewayError('challenge_required', 'Manual verification required')
    for selector in ('[role="alert"]', '[role="alertdialog"]'):
        loc = page.locator(selector)
        for i in range(min(await loc.count(), 20)):
            node = loc.nth(i)
            if not await node.is_visible():
                continue
            msg = (await node.inner_text()).lower()
            if any(x in msg for x in ('rate limit', 'too many requests', 'usage limit', 'quota exceeded', 'try again later')):
                raise GatewayError('rate_limited', 'Provider limit reached; inspect manually', 429)


async def wait_response(page, provider, timeout, *, done_at_start=False,
                        baseline_replies=None, baseline_done_count=None):
    deadline = time.monotonic() + timeout
    previous = None
    unchanged = 0
    saw_stop = False
    baseline_replies = tuple(baseline_replies) if baseline_replies is not None else None
    while time.monotonic() < deadline:
        await check_page(page, provider)
        _, replies = await response_snapshot(page, provider.response)
        stop = await visible(page, provider.stop) is not None
        saw_stop = saw_stop or stop
        _, done_controls = await response_snapshot(page, provider.done)
        if baseline_done_count is not None:
            done = len(done_controls) > baseline_done_count
        else:
            done = not done_at_start and bool(done_controls)
        text = replies[-1] if replies else ''
        response_changed = baseline_replies is None or tuple(replies) != baseline_replies
        if text and response_changed and not stop and (saw_stop or done):
            unchanged = unchanged + 1 if text == previous else 0
            if unchanged >= 3:
                return text
        else:
            unchanged = 0
        previous = text
        await asyncio.sleep(1)
    raise GatewayError('response_timeout', 'Completion not confirmed; request may have been submitted', 504)


class BrowserAdapter:
    def __init__(self, name, provider: Provider, settings, shared_session=None):
        self.name, self.provider, self.settings = name, provider, settings
        self.capabilities = provider.capabilities
        self.context = self.playwright = None
        self.shared_session = shared_session

    async def start(self):
        if isinstance(self.shared_session, SharedChromeSession):
            # A recovered extension connection has a different context.
            self.context = self.shared_session.context
        if self.context is not None:
            return
        if self.shared_session is not None:
            await self.shared_session.start()
            self.context = self.shared_session.context
            return
        self.settings.profile_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        profile = self.settings.profile_root / self.name
        profile.mkdir(exist_ok=True, mode=0o700)
        self.playwright = await async_playwright().start()
        try:
            self.context = await self.playwright.chromium.launch_persistent_context(
                str(profile), headless=False, chromium_sandbox=self.settings.sandbox,
                viewport={'width': 1280, 'height': 800}, locale='en-US',
                accept_downloads=False, timeout=30000,
                **({'channel': self.settings.browser_channel}
                   if self.name in {'deepseek', 'gemini', 'chatgpt'} and self.settings.browser_channel else {}),
            )
            self.context.set_default_timeout(10000)
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.shared_session is not None:
            self.context = self.playwright = None
            await self.shared_session.close()
            return
        ctx, pw = self.context, self.playwright
        self.context = self.playwright = None
        try:
            if ctx:
                await ctx.close()
        finally:
            if pw:
                await pw.stop()

    async def ask(self, prompt, attachments=()):
        page = None
        attempted = False
        try:
            await self.start()
            provider_host = (urlparse(self.provider.url).hostname or '').lower()
            pages = [
                candidate for candidate in getattr(self.context, 'pages', ())
                if not candidate.is_closed()
            ]
            page = next(
                (candidate for candidate in pages
                 if (urlparse(candidate.url).hostname or '').lower() == provider_host),
                None,
            )
            if page is None:
                if getattr(self.shared_session, 'connection_mode', None) == 'extension':
                    raise GatewayError('ui_changed', 'Provider tab not shared with Browser AI Worker')
                page = await self.context.new_page()
                await page.goto(self.provider.url, wait_until='domcontentloaded', timeout=30000)
            else:
                # Reuse the provider's existing tab instead of opening another.
                # If it is actively generating, leave it untouched for the user.
                if await visible(page, self.provider.stop):
                    raise GatewayError(
                        'ui_changed',
                        'Existing provider tab is busy; inspect it before sending another request',
                    )
            deadline = time.monotonic() + 20
            composer = None
            while time.monotonic() < deadline:
                await check_page(page, self.provider)
                composer = await visible(page, self.provider.composer)
                if composer:
                    break
                if await visible(page, ('a:has-text("Sign in")', 'button:has-text("Log in")', 'input[type="password"]')):
                    raise GatewayError('auth_required', 'Manual sign-in required')
                await asyncio.sleep(.5)
            if not composer:
                raise GatewayError('ui_changed', 'Composer not found; inspect login and selectors')
            await asyncio.sleep(1)
            await check_page(page, self.provider)
            existing = await composer.evaluate('(e) => e.value ?? e.innerText ?? ""')
            if existing.strip():
                raise GatewayError('ui_changed', 'Composer already contains text')
            _, baseline_replies = await response_snapshot(page, self.provider.response)
            _, baseline_done = await response_snapshot(page, self.provider.done)
            if attachments:
                await upload_attachments(page, self.provider, attachments)
                await check_page(page, self.provider)
                if self.name == 'perplexity':
                    await check_perplexity_limit(page)
                if (await composer.evaluate('(e) => e.value ?? e.innerText ?? ""')).strip():
                    raise GatewayError('ui_changed', 'Composer changed during upload')
            # Attach before filling the composer so a failed upload cannot
            # leave an unsent copy of the user's prompt behind.
            await composer.fill(prompt)
            await check_page(page, self.provider)
            send = await visible(page, self.provider.send)
            if attachments and self.name == 'perplexity':
                deadline = time.monotonic() + 15
                while (not send or not await send.is_enabled()) and time.monotonic() < deadline:
                    await check_perplexity_limit(page)
                    await asyncio.sleep(.2)
                    send = await visible(page, self.provider.send)
                if send and not await send.is_enabled():
                    send = None
                await check_page(page, self.provider)
                await check_perplexity_limit(page)
            if attachments and not send:
                raise GatewayError('ui_changed', 'Send control not found after attachment upload',
                                   submission='not_submitted')
            attempted = True
            if send:
                await send.click()
            else:
                await composer.press('Enter')
            answer = await wait_response(
                page, self.provider, self.settings.response_timeout,
                baseline_replies=baseline_replies,
                baseline_done_count=len(baseline_done),
            )
            if self.name == 'perplexity' and answer.strip().lower().startswith('sign up and repeat your request'):
                raise GatewayError('auth_required', 'Provider requires sign-in')
            return answer
        except GatewayError as exc:
            exc.submission = 'unknown' if attempted else 'not_submitted'
            raise
        except PlaywrightError:
            if self.shared_session is None:
                try:
                    await self.close()
                except Exception:
                    pass
            if attempted:
                raise GatewayError('submission_unknown', 'Browser failed after submission attempt; do not retry automatically', 502) from None
            raise GatewayError('browser_unavailable', 'Browser unavailable before submission', submission='not_submitted') from None
        finally:
            # Keep the workstation's dedicated AI tab visible for the operator
            # after success, auth/challenge errors, and uncertain submissions.
            # Server-side adapters keep their previous close-after-request behavior.
            if self.shared_session is None and page and not page.is_closed():
                try:
                    await page.close()
                except PlaywrightError:
                    pass


class SharedChromeSession:
    """Chrome session shared by the serialized workstation worker."""

    def __init__(self, user_data_dir, profile_directory='Default', sandbox=False,
                 connection_mode='persistent'):
        self.user_data_dir = user_data_dir
        self.profile_directory = profile_directory
        self.sandbox = sandbox
        self.connection_mode = connection_mode
        self.context = self.playwright = None
        self.browser = None
        self._start_lock = asyncio.Lock()
        self._opened = {}

    async def restore_tabs(self, providers):
        """Recover only configured sites in the extension's owned group."""
        if self.connection_mode != 'extension':
            return
        if self.browser is not None and not self.browser.is_connected():
            await self.close()
        await self.start()
        pages = [p for p in self.context.pages if not p.is_closed()]
        blank = pages[0] if len(pages) == 1 and pages[0].url == 'about:blank' else None
        for name, provider in providers.items():
            host = urlparse(provider.url).hostname
            existing = next((p for p in pages if urlparse(p.url).hostname == host), None)
            if existing is not None:
                self._opened[name] = existing
                continue
            # Preserve a sign-in redirect or challenge instead of opening
            # another tab every time the recovery loop runs.
            previous = self._opened.get(name)
            if previous in pages and previous.url not in ('about:blank', 'chrome-error://chromewebdata/'):
                continue
            page = previous if previous in pages else blank or await self.context.new_page()
            blank = None
            self._opened[name] = page
            try:
                await page.goto(provider.url, wait_until='commit', timeout=15000)
                log.info('Restored worker tab: %s', name)
            except PlaywrightError:
                log.warning('Navigation failed for %s; retaining worker tab', name)

    async def start(self):
        if self.context is not None:
            return
        async with self._start_lock:
            if self.context is not None:
                return
            if not self.user_data_dir.is_dir():
                raise PlaywrightError('Configured Chrome user data directory does not exist')
            self.playwright = await async_playwright().start()
            try:
                if self.connection_mode == 'extension':
                    connect_options = {'timeout': 120000}
                    extension_token = os.getenv('PLAYWRIGHT_MCP_EXTENSION_TOKEN', '').strip()
                    if extension_token:
                        connect_options['headers'] = {
                            'x-playwright-extension-token': extension_token,
                            'x-playwright-extension-client-name': 'Browser AI Worker',
                            'x-playwright-extension-tab-group-title': 'Browser AI Worker',
                            'x-playwright-extension-resume-session': 'true',
                        }
                    self.browser = await self.playwright.chromium.connect_over_cdp(
                        f'extension://chrome/{self.profile_directory}', **connect_options)
                    if not self.browser.contexts:
                        raise PlaywrightError('Playwright Extension exposed no browser context')
                    self.context = self.browser.contexts[0]
                elif self.connection_mode == 'persistent':
                    self.context = await self.playwright.chromium.launch_persistent_context(
                        str(self.user_data_dir), channel='chrome', headless=False,
                        chromium_sandbox=self.sandbox,
                        viewport={'width': 1280, 'height': 800}, locale='en-US',
                        accept_downloads=False, timeout=30000,
                        args=[f'--profile-directory={self.profile_directory}'],
                    )
                else:
                    raise PlaywrightError('Unsupported Chrome connection mode')
                self.context.set_default_timeout(10000)
            except BaseException as exc:
                # This is a startup-only failure, before any provider prompt is
                # entered. Log enough to diagnose the workstation environment.
                log.warning('Chrome startup failed (%s)', type(exc).__name__)
                await self.close()
                raise

    async def close(self):
        self._opened.clear()
        ctx, pw = self.context, self.playwright
        self.context = self.playwright = None
        browser, self.browser = self.browser, None
        try:
            if self.connection_mode == 'extension' and browser:
                # Disconnect from the user-owned Chrome; never close its tabs or
                # profile when the worker process exits.
                await browser.close()
            elif ctx:
                await ctx.close()
        finally:
            if pw:
                await pw.stop()
