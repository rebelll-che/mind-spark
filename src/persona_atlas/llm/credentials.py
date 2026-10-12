"""Store API keys in the operating system credential store."""

from __future__ import annotations

from typing import Protocol

import keyring

from persona_atlas.llm.settings import ModelSettings


class CredentialBackend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...

    def set_password(self, service: str, username: str, password: str) -> None: ...

    def delete_password(self, service: str, username: str) -> None: ...


class CredentialStoreError(RuntimeError):
    """Raised when the operating system credential store is unavailable."""


class ApiKeyStore:
    """Keep one API key per provider and complete base URL."""

    _USERNAME = "api-key"

    def __init__(self, backend: CredentialBackend = keyring) -> None:
        self._backend = backend

    @staticmethod
    def _service(settings: ModelSettings) -> str:
        return f"PersonaAtlas:{settings.provider}:{settings.base_url}"

    def load(self, settings: ModelSettings) -> str | None:
        try:
            return self._backend.get_password(
                self._service(settings), self._USERNAME
            )
        except Exception as error:
            raise CredentialStoreError("credential backend could not read API key") from error

    def save(self, settings: ModelSettings, api_key: str) -> None:
        if not api_key.strip():
            raise ValueError("API key must not be empty")
        try:
            self._backend.set_password(
                self._service(settings), self._USERNAME, api_key
            )
        except Exception as error:
            raise CredentialStoreError("credential backend could not save API key") from error

    def delete(self, settings: ModelSettings) -> None:
        try:
            if self.load(settings) is not None:
                self._backend.delete_password(
                    self._service(settings), self._USERNAME
                )
        except CredentialStoreError:
            raise
        except Exception as error:
            raise CredentialStoreError(
                "credential backend could not delete API key"
            ) from error

