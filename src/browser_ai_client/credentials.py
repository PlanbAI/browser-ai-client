"""Local, opt-in credential configuration for manual browser logins."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any

from .exceptions import CredentialsConfigError


@dataclass(frozen=True)
class ProviderCredentials:
    """Credentials intentionally excluded from the dataclass representation."""

    username: str = field(repr=False)
    password: str = field(repr=False)


class CredentialsStore:
    """Read an opt-in JSON credentials file without logging its contents.

    The store does not write credential files.  It supports either plaintext
    ``username``/``password`` values or references to environment variables.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        try:
            content = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CredentialsConfigError(f"Could not read credentials file {self.path}: {exc}") from exc
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise CredentialsConfigError(f"Credentials file {self.path} is not valid JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
            raise CredentialsConfigError("Credentials config must contain an object named 'providers'")
        self._providers: dict[str, dict[str, Any]] = {}
        for provider, entry in data["providers"].items():
            if not isinstance(provider, str) or not isinstance(entry, dict):
                raise CredentialsConfigError("Each provider credential entry must be an object")
            self._providers[self._normalise(provider)] = entry

    def get(self, provider: str) -> ProviderCredentials | None:
        """Return credentials for a provider or ``None`` when no entry exists."""
        entry = self._providers.get(self._normalise(provider))
        if entry is None:
            return None
        username = self._resolve(entry, "username")
        password = self._resolve(entry, "password")
        if username is None and password is None:
            return None
        if not username or not password:
            raise CredentialsConfigError(
                f"Credentials entry for {provider!r} must provide both username and password"
            )
        return ProviderCredentials(username=username, password=password)

    @staticmethod
    def _normalise(provider: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", provider.casefold())

    @staticmethod
    def _resolve(entry: dict[str, Any], field_name: str) -> str | None:
        value = entry.get(field_name)
        environment_name = entry.get(f"{field_name}_env")
        if value is not None and environment_name is not None:
            raise CredentialsConfigError(
                f"Use either {field_name!r} or {field_name}_env, not both"
            )
        if value is not None:
            if not isinstance(value, str):
                raise CredentialsConfigError(f"{field_name!r} must be a string")
            return value
        if environment_name is not None:
            if not isinstance(environment_name, str) or not environment_name:
                raise CredentialsConfigError(f"{field_name}_env must be a non-empty string")
            return os.environ.get(environment_name)
        return None
