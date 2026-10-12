from pathlib import Path

from persona_atlas.llm.configuration import ModelConnectionManager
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


def test_replacing_or_deleting_key_invalidates_previous_connection_test(
    tmp_path: Path,
) -> None:
    connection, store = manager(tmp_path)
    settings = ModelSettings(enabled=True)

    connection.save_key(settings, "first")
    connection.mark_tested(settings)
    assert connection.is_ready()

    connection.save_key(settings, "second")
    assert not connection.is_ready()
    connection.mark_tested(settings)
    assert connection.is_ready()

    connection.delete_key(settings)
    assert not connection.is_ready()
    assert connection.load_api_key() is None
    store.close()


def test_changing_connection_settings_invalidates_previous_test(tmp_path: Path) -> None:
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

    assert not connection.is_ready()
    store.close()
