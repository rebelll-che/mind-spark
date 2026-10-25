"""Store API keys in the operating system credential store."""

from __future__ import annotations

from typing import Protocol

import keyring

from mind_spark.llm.settings import ModelSettings


class CredentialBackend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...

    def set_password(self, service: str, username: str, password: str) -> None: ...

    def delete_password(self, service: str, username: str) -> None: ...


class CredentialStoreError(RuntimeError):
    """Raised when the operating system credential store is unavailable."""


class ApiKeyStore:
    """Keep one API key per complete base URL, upgrading the old name on use."""

    _USERNAME = "api-key"

    def __init__(self, backend: CredentialBackend = keyring) -> None:
        self._backend = backend

    @staticmethod
    def _service(settings: ModelSettings) -> str:
        return f"MindSpark:{settings.base_url}"

    @staticmethod
    def _legacy_services(settings: ModelSettings) -> tuple[str, str]:
        return (
            f"PersonaAtlas:{settings.base_url}",
            f"PersonaAtlas:deepseek:{settings.base_url}",
        )

    def _delete_legacy(self, settings: ModelSettings) -> None:
        for service in self._legacy_services(settings):
            if self._backend.get_password(service, self._USERNAME) is not None:
                self._backend.delete_password(service, self._USERNAME)

    def _write_verified(self, service: str, api_key: str) -> None:
        self._backend.set_password(service, self._USERNAME, api_key)
        if self._backend.get_password(service, self._USERNAME) != api_key:
            raise RuntimeError("credential write verification failed")

    def load(self, settings: ModelSettings) -> str | None:
        try:
            service = self._service(settings)
            current = self._backend.get_password(service, self._USERNAME)
            if current is None:
                for legacy in self._legacy_services(settings):
                    current = self._backend.get_password(legacy, self._USERNAME)
                    if current is not None:
                        break
                if current is None:
                    return None
                self._write_verified(service, current)
            self._delete_legacy(settings)
            return current
        except Exception as error:
            raise CredentialStoreError("credential backend could not read API key") from error

    def save(self, settings: ModelSettings, api_key: str) -> None:
        if not api_key.strip():
            raise ValueError("API key must not be empty")
        try:
            self._write_verified(self._service(settings), api_key)
            self._delete_legacy(settings)
        except Exception as error:
            raise CredentialStoreError("credential backend could not save API key") from error

    def delete(self, settings: ModelSettings) -> None:
        try:
            # Clear the fallback first so a partial delete cannot revive an old key.
            self._delete_legacy(settings)
            if self._backend.get_password(self._service(settings), self._USERNAME) is not None:
                self._backend.delete_password(
                    self._service(settings), self._USERNAME
                )
        except CredentialStoreError:
            raise
        except Exception as error:
            raise CredentialStoreError(
                "credential backend could not delete API key"
            ) from error

