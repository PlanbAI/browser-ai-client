"""Provider-neutral Playwright chat client.

Provider classes keep their selectors and upload workflows in their own
modules.  This module owns browser lifecycle, error handling and response
stability detection.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
from pathlib import Path
import re
from typing import Awaitable, Callable, Optional, Sequence
from urllib.parse import urlparse

from .attachments import Attachment, AttachmentCapabilities, AttachmentKind, infer_attachment_kind
from .exceptions import (
    AuthenticationRequiredError,
    BrowserAIError,
    ResponseTimeoutError,
    UploadError,
)
from .credentials import CredentialsStore

logger = logging.getLogger(__name__)


class BrowserChatClient:
    """Base class for a browser AI chat provider."""

    # Providers should override these.  The fallbacks support a minimal custom
    # provider while avoiding broad, unreliable text selectors in shared code.
    input_selectors: Sequence[str] = ('textarea', 'div[contenteditable="true"]')
    response_selectors: Sequence[str] = ('[data-message-author-role="assistant"]',)
    file_input_selectors: Sequence[str] = ('input[type="file"]',)
    upload_button_selectors: Sequence[str] = ()
    attachment_selectors: Sequence[str] = ()
    upload_error_selectors: Sequence[str] = (
        '[role="alert"]', '[data-testid*="error"]', '.error', '.upload-error',
    )
    login_button_selectors: Sequence[str] = (
        'button:has-text("Sign in")', 'a:has-text("Sign in")',
        'button:has-text("Log in")', 'a:has-text("Log in")',
        'button:has-text("Войти")', 'a:has-text("Войти")',
        'button:has-text("Войдите")', 'a:has-text("Войдите")',
    )
    google_login_selectors: Sequence[str] = (
        'button:has-text("Continue with Google")', 'a:has-text("Continue with Google")',
        'button:has-text("Sign in with Google")', 'a:has-text("Sign in with Google")',
        'button:has-text("Войти через Google")', 'a:has-text("Войти через Google")',
        'button:has-text("Google")', 'a:has-text("Google")',
        '[data-provider="google"]', '[aria-label*="Google" i]',
    )
    username_selectors: Sequence[str] = (
        'input[type="email"]', 'input[type="tel"]', 'input[autocomplete="username"]',
        'input[name*="email" i]', 'input[name*="username" i]', 'input[name*="phone" i]',
        'input[placeholder*="email" i]', 'input[placeholder*="phone" i]',
    )
    password_selectors: Sequence[str] = ('input[type="password"]',)
    login_submit_selectors: Sequence[str] = (
        'button[type="submit"]', 'input[type="submit"]',
        'button:has-text("Continue")', 'button:has-text("Sign in")',
        'button:has-text("Log in")', 'button:has-text("Войти")',
    )

    def __init__(
        self,
        name: str,
        url: str,
        *,
        headless: bool = False,
        profile_dir: Optional[str | Path] = None,
        timeout: float = 90.0,
        navigation_timeout: float = 60.0,
        debug_dir: Optional[str | Path] = None,
        debug_hook: Optional[Callable[[str, Path | None], Awaitable[None] | None]] = None,
        logger: Optional[logging.Logger] = None,
        credentials_file: Optional[str | Path] = None,
        keep_browser_open: bool = True,
        reuse_chat: bool = True,
    ) -> None:
        if timeout <= 0 or navigation_timeout <= 0:
            raise ValueError("timeout and navigation_timeout must be positive")
        self.name, self.url, self.headless = name, url, headless
        self.profile_dir = Path(profile_dir) if profile_dir else Path.cwd() / ".browser_profiles" / name.lower()
        self.timeout = timeout
        self.navigation_timeout = navigation_timeout
        self.debug_dir = Path(debug_dir) if debug_dir else None
        self.debug_hook = debug_hook
        self.logger = logger or logging.getLogger(f"{__name__}.{name.lower()}")
        self.credentials = CredentialsStore(credentials_file) if credentials_file else None
        self.keep_browser_open = keep_browser_open
        self.reuse_chat = reuse_chat
        self._chat_state_file = self.profile_dir / ".browser_ai_chat.json"
        self.playwright = self.context = self.page = None
        self.ready = False
        self._google_login_started = False
        self.last_login_error: BrowserAIError | None = None

    async def start(self) -> None:
        """Open the persistent browser context.

        A non-authenticated page is intentionally left open for the user to
        sign in manually.  Calling :meth:`ensure_ready` or an action then
        raises :class:`AuthenticationRequiredError` until the login is done.
        """
        from playwright.async_api import async_playwright

        await self.stop()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.playwright = await async_playwright().start()
            self.context = await self.playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir), headless=self.headless,
                viewport={"width": 1920, "height": 1080},
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            target_url = self._load_reusable_chat_url() or self.url
            await self.page.goto(target_url, wait_until="domcontentloaded", timeout=int(self.navigation_timeout * 1000))
            await self.page.wait_for_timeout(750)
            self.ready = not self.is_login_page()
            self.logger.info("Started %s browser context (authenticated=%s)", self.name, self.ready)
        except Exception as exc:
            await self.stop()
            await self._raise_with_debug(BrowserAIError(f"Could not start {self.name}: {exc}"))

    async def stop(self) -> None:
        try:
            if self.context: await self.context.close()
            if self.playwright: await self.playwright.stop()
        finally:
            self.playwright = self.context = self.page = None
            self.ready = False
            self._google_login_started = False
            self.logger.debug("Stopped %s browser context", self.name)

    def is_login_page(self) -> bool:
        url = (self.page.url if self.page else "").lower()
        return any(part in url for part in ("login", "signin", "sign_in", "auth", "accounts.google.com"))

    async def ensure_ready(self) -> bool:
        """Verify that an authenticated, usable provider page is available."""
        if self.page:
            try:
                await self.page.evaluate("1 + 1")
                if not self.is_login_page():
                    self.ready = True
                    return True
                await self._raise_with_debug(AuthenticationRequiredError(
                    f"Authentication is required for {self.name}. Open the persistent profile "
                    f"at {self.profile_dir} with headless=False and sign in manually."
                ))
            except AuthenticationRequiredError:
                raise
            except Exception as exc:
                self.logger.warning("%s page health check failed: %s", self.name, exc)
        await self.start()
        if self.ready:
            return True
        await self._raise_with_debug(AuthenticationRequiredError(
            f"Authentication is required for {self.name}. Open the persistent profile "
            f"at {self.profile_dir} with headless=False and sign in manually."
        ))

    async def login_with_google(self) -> str:
        """Open the provider's Google OAuth flow for a **manual** login.

        The library never receives a Google password, session cookie, MFA code
        or API key.  Run with ``headless=False``, complete the login in the
        visible browser, then call :meth:`wait_for_google_login`.
        """
        if self.headless:
            raise BrowserAIError("Google login requires headless=False so it can be completed manually")
        if not self.page:
            await self.start()
        if self._is_google_auth_url(self.page.url):
            self._google_login_started = True
            return self.page.url

        # Some providers first expose a generic sign-in control; others send
        # users directly to accounts.google.com after clicking it.
        if await self._click_first_visible(self.login_button_selectors):
            await self.page.wait_for_timeout(600)
        if self._is_google_auth_url(self.page.url):
            self._google_login_started = True
            return self.page.url

        google_button = await self._find_first_visible(self.google_login_selectors)
        if not google_button:
            await self._raise_with_debug(AuthenticationRequiredError(
                f"{self.name} does not currently expose a 'Continue with Google' control. "
                "Use its supported manual login method or update provider selectors."
            ))
        try:
            await google_button.click()
            await self.page.wait_for_timeout(800)
        except Exception as exc:
            await self._raise_with_debug(BrowserAIError(
                f"Could not open Google login for {self.name}: {exc}"
            ))
        self.page = self._find_google_auth_page() or self.page
        self.ready = False
        self._google_login_started = True
        self.logger.info("Google OAuth opened for %s; complete login in the visible browser", self.name)
        return self.page.url

    async def login(self, username: Optional[str] = None, password: Optional[str] = None,
                    timeout: float = 30.0) -> bool:
        """Attempt provider username/password login, retaining a manual fallback.

        Credentials are used only to fill the currently visible browser form;
        they are never logged or written to disk by this library.  If either
        value is absent, a form is opened for the user and ``False`` is
        returned.  A rejected/changed form also returns ``False`` and remains
        available for manual input.  Inspect ``last_login_error`` for details.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if self.headless:
            raise BrowserAIError("Password login with manual fallback requires headless=False")
        if not self.page:
            await self.start()
        self.last_login_error = None
        try:
            await self._open_login_form()
        except Exception as exc:
            return await self._record_login_failure(f"Could not open {self.name} login form: {exc}")

        if username is None and password is None and self.credentials:
            try:
                stored = self.credentials.get(self.name)
            except BrowserAIError as exc:
                return await self._record_login_failure(
                    f"Could not load configured credentials for {self.name}: {exc}"
                )
            if stored:
                username, password = stored.username, stored.password
                self.logger.debug("Loaded configured credentials for %s", self.name)

        if not username or not password:
            self.logger.info("%s login form is open for manual credentials entry", self.name)
            return False

        try:
            username_field = await self._wait_for_first_visible(self.username_selectors, timeout / 2)
            if not username_field:
                return await self._record_login_failure(
                    f"{self.name} username field was not found; enter credentials manually"
                )
            await username_field.fill(username)

            password_field = await self._find_first_visible(self.password_selectors)
            if not password_field:
                await self._click_first_visible(self.login_submit_selectors)
                password_field = await self._wait_for_first_visible(self.password_selectors, timeout / 2)
            if not password_field:
                return await self._record_login_failure(
                    f"{self.name} password field was not found; continue login manually"
                )
            await password_field.fill(password)
            if not await self._click_first_visible(self.login_submit_selectors):
                await password_field.press("Enter")
            if await self._wait_for_authenticated_login(timeout):
                self.last_login_error = None
                self.logger.info("Password login completed for %s", self.name)
                return True
            return await self._record_login_failure(
                f"{self.name} did not confirm login; complete it manually in the open browser"
            )
        except Exception as exc:
            return await self._record_login_failure(
                f"Password login could not be completed for {self.name}; use the open browser manually ({exc})"
            )

    async def wait_for_manual_login(self, timeout: float = 300.0) -> bool:
        """Wait for a user to finish any provider-native login in the browser."""
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if not self.page or not self.context:
            raise BrowserAIError("Call start() or login() before waiting for manual login")
        if await self._wait_for_authenticated_login(timeout):
            self.last_login_error = None
            self.logger.info("Manual login completed for %s", self.name)
            return True
        return await self._record_login_failure(
            f"Manual login was not confirmed for {self.name} within {timeout:g} seconds"
        )

    async def wait_for_google_login(self, timeout: float = 300.0) -> bool:
        """Wait for manual Google OAuth completion and provider redirect."""
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if not self.page or not self.context:
            raise BrowserAIError("Call start() and login_with_google() before waiting for login")
        if not self._google_login_started:
            raise BrowserAIError("Call login_with_google() before wait_for_google_login()")

        provider_host = urlparse(self.url).netloc.casefold().removeprefix("www.")
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            pages = list(self.context.pages)
            google_open = any(self._is_google_auth_url(page.url) for page in pages)
            if not google_open:
                for page in reversed(pages):
                    host = urlparse(page.url).netloc.casefold().removeprefix("www.")
                    if host == provider_host or host.endswith(f".{provider_host}"):
                        self.page = page
                        if not self.is_login_page():
                            self.ready = True
                            self._google_login_started = False
                            self.logger.info("Google login completed for %s", self.name)
                            return True
            await asyncio.sleep(0.5)
        await self._raise_with_debug(AuthenticationRequiredError(
            f"Google login was not completed for {self.name} within {timeout:g} seconds"
        ))

    async def ask(self, prompt: str, *, files: Optional[list[str]] = None,
                  timeout: Optional[float] = None) -> str:
        """Upload optional files, send ``prompt`` and return a new assistant reply."""
        if not prompt or not prompt.strip():
            raise ValueError("prompt must not be empty")
        try:
            await self.ensure_ready()
            baseline_count, baseline_text = await self._response_count(), await self._last_response()
            if files:
                await self.upload_files(files)
            await self.send_message(prompt)
            answer = await self.wait_for_response(timeout, baseline_count, baseline_text)
            self._remember_chat_url()
            return answer
        finally:
            # `stop()` is always an explicit hard shutdown.  This setting only
            # controls automatic cleanup after a high-level ask() call.
            if not self.keep_browser_open:
                await self.stop()

    @property
    def current_chat_url(self) -> str | None:
        """Return the current provider conversation URL, if it is reusable."""
        if self.page and self._is_provider_url(self.page.url):
            return self.page.url
        return self._load_reusable_chat_url()

    async def reset_chat(self) -> None:
        """Forget the saved conversation and open a fresh provider chat."""
        try:
            self._chat_state_file.unlink(missing_ok=True)
        except OSError as exc:
            self.logger.warning("Could not remove %s chat state: %s", self.name, exc)
        if self.page:
            await self.page.goto(self.url, wait_until="domcontentloaded", timeout=int(self.navigation_timeout * 1000))
            self.ready = not self.is_login_page()
        self.logger.info("Reset %s chat", self.name)

    async def upload_files(self, paths: list[str]) -> bool:
        """Upload arbitrary local files, preserving the original public API."""
        return await self.upload_attachments(paths)

    async def upload_attachments(self, attachments: Sequence[Attachment | str | Path]) -> bool:
        """Upload files, images, audio, video or documents accepted by the UI.

        The provider's current ``accept`` attributes decide the final set of
        supported formats.  A typed :class:`Attachment` helps select the right
        input when a page has distinct image and generic-file controls.
        """
        await self.ensure_ready()
        normalized = self._validate_attachments(attachments)
        paths = [attachment.path for attachment in normalized]
        file_input = await self._find_visible_file_input(normalized)
        if not file_input:
            file_input = await self._open_upload_control(normalized)
        if not file_input:
            await self._raise_with_debug(UploadError(f"{self.name} upload input was not found"))
        before = await self._attachment_count()
        try:
            await file_input.set_input_files(paths)
        except Exception as exc:
            await self._raise_with_debug(UploadError(f"{self.name} rejected file selection: {exc}"))
        await self._verify_upload(file_input, paths, before)
        self.logger.info("Uploaded %d attachment(s) to %s", len(normalized), self.name)
        return True

    async def upload_audio(self, paths: Sequence[str | Path]) -> bool:
        """Attach local audio files through the provider's supported file UI."""
        return await self.upload_attachments([Attachment(path, AttachmentKind.AUDIO) for path in paths])

    async def upload_images(self, paths: Sequence[str | Path]) -> bool:
        """Attach local images through the provider's supported file UI."""
        return await self.upload_attachments([Attachment(path, AttachmentKind.IMAGE) for path in paths])

    async def upload_documents(self, paths: Sequence[str | Path]) -> bool:
        """Attach local documents through the provider's supported file UI."""
        return await self.upload_attachments([Attachment(path, AttachmentKind.DOCUMENT) for path in paths])

    async def attachment_capabilities(self) -> AttachmentCapabilities:
        """Return file-input ``accept`` values currently exposed by the page."""
        await self.ensure_ready()
        inputs = []
        for selector in self.file_input_selectors:
            inputs.extend(await self.page.query_selector_all(selector))
        accepts = []
        for file_input in inputs:
            accept = await file_input.get_attribute("accept")
            if accept and accept not in accepts:
                accepts.append(accept)
        return AttachmentCapabilities(self.name, len(inputs), tuple(accepts))

    async def send_message(self, prompt: str) -> bool:
        """Send one non-empty prompt through the provider composer."""
        await self.ensure_ready()
        for selector in self.input_selectors:
            field = await self.page.query_selector(selector)
            if field and await field.is_visible():
                try:
                    await field.click()
                    await field.fill(prompt)
                    await self.page.keyboard.press("Enter")
                except Exception as exc:
                    await self._raise_with_debug(BrowserAIError(f"Could not send message to {self.name}: {exc}"))
                self.logger.debug("Sent message to %s", self.name)
                return True
        await self._raise_with_debug(BrowserAIError(f"{self.name} message composer was not found"))

    async def wait_for_response(self, timeout: Optional[float] = None,
                                baseline_count: int = 0, baseline_text: str = "") -> str:
        """Wait until a new, non-empty response remains unchanged for 4 polls."""
        await self.ensure_ready()
        timeout = self.timeout if timeout is None else timeout
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        started, previous, stable = asyncio.get_running_loop().time(), "", 0
        while asyncio.get_running_loop().time() - started < timeout:
            try:
                if self.is_login_page():
                    await self._raise_with_debug(AuthenticationRequiredError(
                        f"{self.name} session expired while waiting for a response"
                    ))
                text = await self._last_response()
                if await self._response_count() > baseline_count or (text and text != baseline_text):
                    if text:
                        stable = stable + 1 if text == previous else 0
                        previous = text
                        if stable >= 3: return text
            except AuthenticationRequiredError:
                raise
            except Exception as exc:
                # Providers occasionally replace the whole document while a
                # message is submitted.  Playwright then raises "Execution
                # context was destroyed"; this is transient, not a response.
                self.logger.debug("%s response DOM is temporarily unavailable: %s", self.name, exc)
            await self.page.wait_for_timeout(1500)
        await self._raise_with_debug(ResponseTimeoutError(
            f"{self.name} did not produce a new stable response within {timeout:g} seconds"
        ))

    async def _response_count(self) -> int:
        for selector in self.response_selectors:
            elements = await self.page.query_selector_all(selector)
            if elements: return len(elements)
        return 0

    async def _last_response(self) -> str:
        for selector in self.response_selectors:
            elements = await self.page.query_selector_all(selector)
            if elements: return (await elements[-1].inner_text() or "").strip()
        return ""

    async def _find_visible_file_input(self, attachments: Sequence[Attachment] | None = None):
        candidates = []
        for selector in self.file_input_selectors:
            for element in await self.page.query_selector_all(selector):
                # File controls are commonly visually hidden; Playwright can
                # still set them, so visibility is deliberately not required.
                accept = await element.get_attribute("accept")
                candidates.append((self._accept_score(accept, attachments), element))
        if not candidates:
            return None
        candidates.sort(key=lambda candidate: candidate[0], reverse=True)
        return candidates[0][1]

    async def _find_first_visible(self, selectors: Sequence[str]):
        for selector in selectors:
            for element in await self.page.query_selector_all(selector):
                if await element.is_visible():
                    return element
        return None

    async def _wait_for_first_visible(self, selectors: Sequence[str], timeout: float):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            element = await self._find_first_visible(selectors)
            if element:
                return element
            await asyncio.sleep(0.25)
        return None

    async def _open_login_form(self) -> None:
        if self.is_login_page() or await self._find_first_visible(self.username_selectors):
            return
        if await self._click_first_visible(self.login_button_selectors):
            await self.page.wait_for_timeout(600)

    async def _wait_for_authenticated_login(self, timeout: float) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            candidate_pages = list(self.context.pages) if self.context else [self.page]
            for page in reversed(candidate_pages):
                self.page = page
                if self.is_login_page():
                    continue
                if await self._find_first_visible(self.password_selectors):
                    continue
                if await self._find_first_visible(self.username_selectors):
                    continue
                if await self._find_first_visible(self.login_button_selectors):
                    continue
                self.ready = True
                return True
            await asyncio.sleep(0.5)
        return False

    async def _record_login_failure(self, message: str) -> bool:
        error = BrowserAIError(message)
        screenshot = await self.capture_debug("login-failed")
        if screenshot:
            error.debug_screenshot = screenshot
        self.last_login_error = error
        self.ready = False
        self.logger.warning("%s", error)
        return False

    async def _click_first_visible(self, selectors: Sequence[str]) -> bool:
        element = await self._find_first_visible(selectors)
        if not element:
            return False
        await element.click()
        return True

    def _find_google_auth_page(self):
        if not self.context:
            return None
        for page in reversed(self.context.pages):
            if self._is_google_auth_url(page.url):
                return page
        return None

    @staticmethod
    def _is_google_auth_url(url: str) -> bool:
        host = urlparse(url).netloc.casefold()
        return host == "accounts.google.com" or host.endswith(".accounts.google.com")

    def _load_reusable_chat_url(self) -> str | None:
        if not self.reuse_chat:
            return None
        try:
            data = json.loads(self._chat_state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning("Could not read %s chat state: %s", self.name, exc)
            return None
        url = data.get("chat_url") if isinstance(data, dict) else None
        return url if isinstance(url, str) and self._is_provider_url(url) else None

    def _remember_chat_url(self) -> None:
        if not self.reuse_chat or not self.page or not self._is_provider_url(self.page.url):
            return
        try:
            self._chat_state_file.write_text(
                json.dumps({"chat_url": self.page.url}, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            self.logger.warning("Could not save %s chat state: %s", self.name, exc)

    def _is_provider_url(self, url: str) -> bool:
        provider_host = urlparse(self.url).netloc.casefold().removeprefix("www.")
        host = urlparse(url).netloc.casefold().removeprefix("www.")
        return host == provider_host or host.endswith(f".{provider_host}")

    async def _open_upload_control(self, attachments: Sequence[Attachment] | None = None):
        """Open a provider's attachment menu and return its file input, if any."""
        for selector in self.upload_button_selectors:
            button = await self.page.query_selector(selector)
            if button and await button.is_visible():
                await button.click()
                await self.page.wait_for_timeout(500)
                file_input = await self._find_visible_file_input(attachments)
                if file_input:
                    return file_input
        return None

    async def _attachment_count(self) -> int:
        for selector in self.attachment_selectors:
            elements = await self.page.query_selector_all(selector)
            if elements:
                return len(elements)
        return 0

    async def _input_contains_files(self, file_input, expected_names: Sequence[str]) -> bool:
        try:
            selected = await file_input.evaluate("input => Array.from(input.files || []).map(f => f.name)")
            return all(name in selected for name in expected_names)
        except Exception:
            return False

    async def _verify_upload(self, file_input, paths: Sequence[str], previous_attachments: int) -> None:
        """Require file-input acceptance plus UI evidence or a clean settle period."""
        expected_names = [Path(path).name for path in paths]
        accepted = False
        deadline = asyncio.get_running_loop().time() + min(self.timeout, 15.0)
        while asyncio.get_running_loop().time() < deadline:
            if await self._has_upload_error():
                await self._raise_with_debug(UploadError(f"{self.name} reported a file upload error"))
            accepted = accepted or await self._input_contains_files(file_input, expected_names)
            attachments = await self._attachment_count()
            if attachments >= previous_attachments + len(expected_names):
                return
            if accepted:
                # Give the page time to report an async upload failure even if
                # it clears/replaces the input after accepting the selection.
                await self.page.wait_for_timeout(1200)
                if not await self._has_upload_error():
                    return
            await self.page.wait_for_timeout(250)
        await self._raise_with_debug(UploadError(
            f"{self.name} did not confirm upload of all files: {', '.join(expected_names)}"
        ))

    async def _has_upload_error(self) -> bool:
        for selector in self.upload_error_selectors:
            for element in await self.page.query_selector_all(selector):
                if await element.is_visible():
                    text = (await element.inner_text()).strip().lower()
                    if any(word in text for word in ("upload", "file", "failed", "error", "ошиб")):
                        return True
        return False

    @staticmethod
    def _validate_paths(paths: Sequence[str]) -> list[str]:
        if not paths:
            raise ValueError("paths must contain at least one file")
        normalized = [str(Path(path).expanduser().resolve()) for path in paths]
        missing = [path for path in normalized if not Path(path).is_file()]
        if missing:
            raise UploadError(f"Files do not exist or are not regular files: {', '.join(missing)}")
        return normalized

    @classmethod
    def _validate_attachments(cls, attachments: Sequence[Attachment | str | Path]) -> list[Attachment]:
        if not attachments:
            raise ValueError("attachments must contain at least one file")
        typed = []
        for attachment in attachments:
            if isinstance(attachment, Attachment):
                typed.append(attachment)
            elif isinstance(attachment, (str, Path)):
                typed.append(Attachment(attachment))
            else:
                raise TypeError("attachments must contain Attachment, str or pathlib.Path values")
        normalized_paths = cls._validate_paths([str(attachment.path) for attachment in typed])
        return [
            Attachment(
                path,
                attachment.kind if attachment.kind is not AttachmentKind.AUTO else infer_attachment_kind(path),
            )
            for path, attachment in zip(normalized_paths, typed)
        ]

    @staticmethod
    def _accept_score(accept: str | None, attachments: Sequence[Attachment] | None) -> int:
        """Score a file input against requested attachments; larger is better."""
        if not attachments:
            return 1
        if not accept or accept.strip() in {"*", "*/*"}:
            return 10
        allowed = {part.strip().casefold() for part in accept.split(",") if part.strip()}
        score = 0
        for attachment in attachments:
            suffix = Path(attachment.path).suffix.casefold()
            kind_prefix = f"{attachment.kind.value}/"
            suffix_name = suffix.removeprefix(".")
            matches = (
                suffix in allowed
                or suffix_name in allowed
                or f".{suffix_name}" in allowed
                or f"application/{suffix_name}" in allowed
                or f"{attachment.kind.value}/*" in allowed
                or any(value.startswith(kind_prefix) for value in allowed)
                or any(suffix_name in value for value in allowed)
                or (
                    attachment.kind in {AttachmentKind.DOCUMENT, AttachmentKind.ARCHIVE}
                    and "application/*" in allowed
                )
                or (attachment.kind is AttachmentKind.DOCUMENT and "text/*" in allowed)
            )
            if not matches:
                return -1
            score += 10
        return score

    async def capture_debug(self, label: str = "debug") -> Path | None:
        """Capture a page screenshot and notify the optional debug hook."""
        safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip("-_") or "debug"
        screenshot: Path | None = None
        if self.debug_dir and self.page:
            try:
                self.debug_dir.mkdir(parents=True, exist_ok=True)
                screenshot = self.debug_dir / f"{self.name.lower()}-{safe_label}.png"
                await self.page.screenshot(path=str(screenshot), full_page=True)
                self.logger.info("Saved debug screenshot: %s", screenshot)
            except Exception as exc:
                self.logger.warning("Could not capture %s debug screenshot: %s", self.name, exc)
                screenshot = None
        if self.debug_hook:
            try:
                result = self.debug_hook(label, screenshot)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                self.logger.exception("%s debug hook failed", self.name)
        return screenshot

    async def _raise_with_debug(self, error: BrowserAIError) -> None:
        screenshot = await self.capture_debug(error.__class__.__name__)
        if screenshot:
            error.debug_screenshot = screenshot
        self.logger.error("%s", error)
        raise error
