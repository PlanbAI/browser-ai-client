import asyncio
import logging
import time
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
        await locator.set_input_files(payload)
        actual = await locator.evaluate('(e) => Array.from(e.files, f => ({name:f.name,size:f.size}))')
        expected = [{'name': item['filename'], 'size': len(item['buffer'])} for item in files]
        if actual != expected:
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
            await composer.fill(prompt)
            if attachments:
                await upload_attachments(page, self.provider, attachments)
                await check_page(page, self.provider)
            await check_page(page, self.provider)
            send = await visible(page, self.provider.send)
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
                    self.browser = await self.playwright.chromium.connect_over_cdp(
                        f'extension://chrome/{self.profile_directory}', timeout=120000)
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
                log.warning('Chrome persistent-profile startup failed (%s): %s',
                            type(exc).__name__, str(exc)[:3000])
                await self.close()
                raise

    async def close(self):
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
