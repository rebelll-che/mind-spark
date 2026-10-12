"""Keep model settings, API-key state, and connection tests consistent."""

from __future__ import annotations

from typing import Protocol

from persona_atlas.llm.credentials import ApiKeyStore
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.storage.conversations import StoredModelConfiguration


class ModelSettingsStore(Protocol):
    def load_model_settings(self) -> StoredModelConfiguration: ...

    def save_model_settings(
        self,
        settings: ModelSettings,
        *,
        key_revision: int,
    ) -> None: ...

    def mark_model_connection_tested(
        self,
        settings: ModelSettings,
        *,
        key_revision: int,
    ) -> None: ...


class StaleConnectionTestError(RuntimeError):
    """Raised when settings or credentials changed during a connection test."""


class ModelConnectionManager:
    """Provide one safe application entry point for connection changes."""

    def __init__(
        self,
        settings_store: ModelSettingsStore,
        key_store: ApiKeyStore,
    ) -> None:
        self._settings_store = settings_store
        self._key_store = key_store

    def save_settings(self, settings: ModelSettings) -> None:
        current = self._settings_store.load_model_settings()
        self._settings_store.save_model_settings(
            settings,
            key_revision=current.key_revision,
        )

    def save_key(self, settings: ModelSettings, api_key: str) -> None:
        current = self._settings_store.load_model_settings()
        previous_key = self._key_store.load(settings)
        self._key_store.save(settings, api_key)
        try:
            self._settings_store.save_model_settings(
                settings,
                key_revision=current.key_revision + 1,
            )
        except Exception:
            if previous_key is None:
                self._key_store.delete(settings)
            else:
                self._key_store.save(settings, previous_key)
            raise

    def delete_key(self, settings: ModelSettings) -> None:
        current = self._settings_store.load_model_settings()
        previous_key = self._key_store.load(settings)
        if previous_key is None:
            self._settings_store.save_model_settings(
                settings,
                key_revision=current.key_revision,
            )
            return
        self._key_store.delete(settings)
        try:
            self._settings_store.save_model_settings(
                settings,
                key_revision=current.key_revision + 1,
            )
        except Exception:
            self._key_store.save(settings, previous_key)
            raise

    def mark_tested(
        self,
        settings: ModelSettings,
        *,
        expected_key_revision: int | None = None,
    ) -> None:
        current = self._settings_store.load_model_settings()
        if current.settings != settings or (
            expected_key_revision is not None
            and current.key_revision != expected_key_revision
        ):
            raise StaleConnectionTestError(
                "model settings changed while the connection test was running"
            )
        if self._key_store.load(settings) is None:
            raise ValueError("API key must be saved before testing the connection")
        self._settings_store.mark_model_connection_tested(
            settings,
            key_revision=current.key_revision,
        )

    def load_api_key(self) -> str | None:
        current = self._settings_store.load_model_settings()
        return self._key_store.load(current.settings)

    def is_ready(self) -> bool:
        current = self._settings_store.load_model_settings()
        return bool(
            current.settings.enabled
            and current.connection_tested
            and self._key_store.load(current.settings)
        )
