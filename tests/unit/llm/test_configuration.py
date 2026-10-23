from pathlib import Path
from dataclasses import replace

import pytest

from persona_atlas.llm.configuration import (
    ModelConnectionManager,
    StaleConnectionTestError,
)
from persona_atlas.llm.credentials import ApiKeyStore
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.paths import resolve_app_paths
from persona_atlas.storage.conversations import ConversationStore
from persona_atlas.storage.database import initialize_user_database


class FakeBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def manager(tmp_path: Path) -> tuple[ModelConnectionManager, ConversationStore]:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    return ModelConnectionManager(store, ApiKeyStore(FakeBackend())), store


def test_saved_key_allows_runtime_without_connection_test(
    tmp_path: Path,
) -> None:
    connection, store = manager(tmp_path)
    settings = ModelSettings(enabled=True)

    connection.save_key(settings, "first")
    assert connection.is_ready()
    assert not store.load_model_settings().connection_tested

    connection.mark_tested(settings)
    connection.save_key(settings, "second")
    assert connection.is_ready()
    assert not store.load_model_settings().connection_tested

    connection.delete_key(settings)
    assert not connection.is_ready()
    assert connection.load_api_key() is None
    store.close()


def test_changed_non_key_setting_does_not_make_saved_connection_unusable(
    tmp_path: Path,
) -> None:
    connection, store = manager(tmp_path)
    original = ModelSettings(enabled=True, reasoning_effort="low")
    connection.save_key(original, "secret")
    connection.mark_tested(original)
    assert connection.is_ready()

    changed = ModelSettings(
        enabled=True,
        reasoning_effort="high",
    )
    connection.save_settings(changed)

    assert connection.is_ready()
    assert not store.load_model_settings().connection_tested
    store.close()


def test_finished_test_cannot_restore_settings_changed_while_it_was_running(
    tmp_path: Path,
) -> None:
    connection, store = manager(tmp_path)
    original = ModelSettings(enabled=True, reasoning_effort="low")
    connection.save_key(original, "secret")
    tested_revision = store.load_model_settings().key_revision
    changed = ModelSettings(enabled=True, reasoning_effort="high")
    connection.save_settings(changed)

    with pytest.raises(StaleConnectionTestError):
        connection.mark_tested(
            original,
            expected_key_revision=tested_revision,
        )

    assert store.load_model_settings().settings == changed
    assert connection.is_ready()
    store.close()


def test_config_save_failure_restores_key_and_previous_file(tmp_path, monkeypatch):
    connection, store = manager(tmp_path)
    original = ModelSettings(enabled=True)
    connection.save_key(original, "old-key")
    def fail(*args):
        raise RuntimeError("database unavailable")
    monkeypatch.setattr(store, "_write_connection_state", fail)
    with pytest.raises(RuntimeError):
        connection.save_key(replace(original, max_auto_retries=2), "new-key")
    assert connection.load_api_key() == "old-key"
    assert store.load_model_settings().settings == original
    store.close()
