"""Coordinate safe API-key updates and rollback with SQLite persistence."""

from __future__ import annotations

from collections.abc import Callable

from mind_spark.llm.credentials import ApiKeyStore
from mind_spark.llm.settings import ModelSettings


class CredentialRecoveryError(RuntimeError):
    """A failed change could not be confirmed as rolled back."""


class ModelConnectionManager:
    """Apply a credential change and restore the previous value on failure."""

    @staticmethod
    def change_key(
        key_store: ApiKeyStore,
        settings: ModelSettings,
        previous: str | None,
        replacement: str | None,
        commit: Callable[[], None],
    ) -> None:
        try:
            if replacement is None:
                key_store.delete(settings)
            else:
                key_store.save(settings, replacement)
            if key_store.peek(settings) != replacement:
                raise RuntimeError("could not verify credential change")
            commit()
        except Exception:
            try:
                if key_store.peek(settings) != previous:
                    if previous is None:
                        key_store.delete(settings)
                    else:
                        key_store.save(settings, previous)
                if key_store.peek(settings) != previous:
                    raise RuntimeError("could not verify credential recovery")
            except Exception as error:
                raise CredentialRecoveryError("could not recover API key") from error
            raise
