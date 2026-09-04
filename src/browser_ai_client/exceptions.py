"""Typed errors raised by :mod:`browser_ai_client`."""

from __future__ import annotations

from pathlib import Path


class BrowserAIError(RuntimeError):
    """Base error for browser automation failures.

    ``debug_screenshot`` is populated when debug screenshots are enabled and a
    screenshot could be captured before the error was raised.
    """

    def __init__(self, message: str, *, debug_screenshot: Path | None = None) -> None:
        super().__init__(message)
        self.debug_screenshot = debug_screenshot


class AuthenticationRequiredError(BrowserAIError):
    """The provider is showing a sign-in page or the session has expired."""


class UploadError(BrowserAIError):
    """One or more requested files were not accepted by the provider UI."""


class ResponseTimeoutError(BrowserAIError):
    """The provider did not produce a new stable assistant reply in time."""


class CredentialsConfigError(BrowserAIError):
    """The local credential configuration is missing or malformed."""
