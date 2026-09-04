"""Ordered, browser-based LLM selection and response-timeout failover."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional, Sequence

from .attachments import Attachment, AttachmentCapabilities
from .chatgpt import ChatGPTClient
from .core import BrowserChatClient
from .deepseek import DeepSeekClient
from .exceptions import ResponseTimeoutError
from .gemini import GeminiClient
from .huggingchat import HuggingChatClient
from .kimi import KimiClient
from .perplexity import PerplexityClient
from .qwen import QwenClient


PROVIDERS: dict[str, type[BrowserChatClient]] = {
    "deepseek": DeepSeekClient,
    "gemini": GeminiClient,
    "chatgpt": ChatGPTClient,
    "qwen": QwenClient,
    "kimi": KimiClient,
    "perplexity": PerplexityClient,
    "huggingchat": HuggingChatClient,
}


class FailoverChatClient:
    """Route a request through an ordered set of browser-chat providers.

    Only :class:`ResponseTimeoutError` triggers fallback by default.  This
    avoids silently treating missing authentication or a rejected attachment as
    a different provider's request.  The provider that returns a response
    becomes the active provider for the next request.
    """

    def __init__(
        self,
        providers: Sequence[str | BrowserChatClient],
        *,
        headless: bool = False,
        profile_dir: Optional[str | Path] = None,
        timeout: float = 90.0,
        navigation_timeout: float = 60.0,
        debug_dir: Optional[str | Path] = None,
        debug_hook=None,
        logger: Optional[logging.Logger] = None,
        credentials_file: Optional[str | Path] = None,
        keep_browser_open: bool = True,
        reuse_chat: bool = True,
        failover_exceptions: tuple[type[Exception], ...] = (ResponseTimeoutError,),
    ) -> None:
        if not providers:
            raise ValueError("providers must contain at least one provider")
        if not failover_exceptions:
            raise ValueError("failover_exceptions must contain at least one exception type")

        self.logger = logger or logging.getLogger(f"{__name__}.router")
        self.failover_exceptions = failover_exceptions
        root_profile = Path(profile_dir) if profile_dir else None
        self._clients: list[BrowserChatClient] = []
        self._keys: list[str] = []

        for provider in providers:
            if isinstance(provider, str):
                key = provider.casefold()
                client_type = PROVIDERS.get(key)
                if not client_type:
                    supported = ", ".join(self.supported_providers())
                    raise ValueError(f"Unknown provider {provider!r}. Supported providers: {supported}")
                provider_profile = root_profile / key if root_profile else None
                client = client_type(
                    headless=headless,
                    profile_dir=provider_profile,
                    timeout=timeout,
                    navigation_timeout=navigation_timeout,
                    debug_dir=debug_dir,
                    debug_hook=debug_hook,
                    logger=self.logger.getChild(key),
                    credentials_file=credentials_file,
                    keep_browser_open=keep_browser_open,
                    reuse_chat=reuse_chat,
                )
            elif isinstance(provider, BrowserChatClient):
                client = provider
                key = provider.name.casefold()
            else:
                raise TypeError("providers must contain provider names or BrowserChatClient instances")
            if key in self._keys:
                raise ValueError(f"Provider {key!r} was specified more than once")
            self._clients.append(client)
            self._keys.append(key)
        self._active_index = 0

    @classmethod
    def supported_providers(cls) -> tuple[str, ...]:
        """Return names accepted in the ``providers`` constructor argument."""
        return tuple(PROVIDERS)

    @property
    def available_providers(self) -> tuple[str, ...]:
        """Return the ordered, configured fallback list."""
        return tuple(self._keys)

    @property
    def current_provider(self) -> str:
        """Return the provider currently selected for the next request."""
        return self._keys[self._active_index]

    @property
    def client(self) -> BrowserChatClient:
        """Return the active underlying provider client."""
        return self._clients[self._active_index]

    def select_provider(self, provider: str) -> None:
        """Select a configured provider explicitly without sending a request."""
        key = provider.casefold()
        try:
            self._active_index = self._keys.index(key)
        except ValueError as exc:
            raise ValueError(f"Provider {provider!r} is not in the configured fallback list") from exc

    async def start(self) -> None:
        """Start only the currently selected provider browser."""
        await self.client.start()

    async def stop(self) -> None:
        """Stop every provider browser that may have been opened."""
        for client in self._clients:
            await client.stop()

    async def ensure_ready(self) -> bool:
        return await self.client.ensure_ready()

    async def login_with_google(self) -> str:
        """Start manual Google OAuth for the currently selected provider."""
        return await self.client.login_with_google()

    async def login(self, username: Optional[str] = None, password: Optional[str] = None,
                    timeout: float = 30.0) -> bool:
        """Try credentials for the selected provider, retaining manual fallback."""
        return await self.client.login(username, password, timeout)

    async def wait_for_manual_login(self, timeout: float = 300.0) -> bool:
        """Wait for user completion of the selected provider's native login."""
        return await self.client.wait_for_manual_login(timeout)

    async def wait_for_google_login(self, timeout: float = 300.0) -> bool:
        """Wait for manual Google OAuth to return to the selected provider."""
        return await self.client.wait_for_google_login(timeout)

    async def ask(self, prompt: str, *, files: Optional[list[str]] = None,
                  timeout: Optional[float] = None) -> str:
        """Ask the current provider and try each fallback after a timeout.

        A fallback repeats the prompt (and uploads its files) to the next web
        service.  Use this only when that duplication is acceptable.
        """
        last_error: Exception | None = None
        total = len(self._clients)
        for offset in range(total):
            index = (self._active_index + offset) % total
            client = self._clients[index]
            key = self._keys[index]
            try:
                answer = await client.ask(prompt, files=files, timeout=timeout)
            except self.failover_exceptions as exc:
                last_error = exc
                self.logger.warning("%s timed out; trying next configured provider", key)
                await client.stop()
                continue
            self._active_index = index
            return answer
        assert last_error is not None
        raise last_error

    async def upload_files(self, paths: list[str]) -> bool:
        return await self.client.upload_files(paths)

    async def upload_attachments(self, attachments: Sequence[Attachment | str | Path]) -> bool:
        return await self.client.upload_attachments(attachments)

    async def upload_audio(self, paths: Sequence[str | Path]) -> bool:
        return await self.client.upload_audio(paths)

    async def upload_images(self, paths: Sequence[str | Path]) -> bool:
        return await self.client.upload_images(paths)

    async def upload_documents(self, paths: Sequence[str | Path]) -> bool:
        return await self.client.upload_documents(paths)

    async def attachment_capabilities(self) -> AttachmentCapabilities:
        return await self.client.attachment_capabilities()

    @property
    def current_chat_url(self) -> str | None:
        return self.client.current_chat_url

    async def reset_chat(self) -> None:
        await self.client.reset_chat()

    async def send_message(self, prompt: str) -> bool:
        return await self.client.send_message(prompt)

    async def wait_for_response(self, timeout: Optional[float] = None,
                                baseline_count: int = 0, baseline_text: str = "") -> str:
        return await self.client.wait_for_response(timeout, baseline_count, baseline_text)


# A concise package-level name for applications that have one browser AI entry
# point but want an ordered provider list.
BrowserAIClient = FailoverChatClient
