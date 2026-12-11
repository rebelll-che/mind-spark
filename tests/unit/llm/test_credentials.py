import pytest

from mind_spark.llm.credentials import ApiKeyStore, CredentialStoreError
from mind_spark.llm.settings import ModelSettings


class FakeBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.fail = False

    def get_password(self, service: str, username: str) -> str | None:
        if self.fail:
            raise RuntimeError("backend failed")
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.fail:
            raise RuntimeError("backend failed")
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.fail:
            raise RuntimeError("backend failed")
        self.values.pop((service, username), None)


OLD = ("PersonaAtlas:deepseek:https://api.deepseek.com", "api-key")
PREVIOUS = ("PersonaAtlas:https://api.deepseek.com", "api-key")
NEW = ("MindSpark:https://api.deepseek.com", "api-key")


def test_api_key_is_scoped_only_to_complete_normalized_base_url() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    root = ModelSettings(base_url="https://api.deepseek.com")
    path = ModelSettings(base_url="https://api.deepseek.com/v1")

    store.save(root, "secret-root")

    assert store.peek(root) == "secret-root"
    assert store.peek(path) is None
    assert backend.values == {("MindSpark:https://api.deepseek.com", "api-key"): "secret-root"}
    assert store.peek(ModelSettings(base_url="HTTPS://API.DeepSeek.com/")) == "secret-root"
    assert store.peek(ModelSettings(base_url="https://api.deepseek.com:443")) is None
    assert store.peek(ModelSettings(base_url="https://other.example")) is None
    assert "secret-root" not in repr(store)


def test_api_key_can_be_replaced_deleted_and_backend_errors_do_not_fallback() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    settings = ModelSettings()
    store.save(settings, "first")
    store.save(settings, "second")

    assert store.peek(settings) == "second"
    store.delete(settings)
    assert store.peek(settings) is None

    backend.fail = True
    with pytest.raises(CredentialStoreError, match="credential backend"):
        store.save(settings, "must-not-leak")
    assert "must-not-leak" not in repr(backend.values)


def test_peek_reads_legacy_names_in_precedence_order_without_mutating_backend() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    backend.values.update({OLD: "older", PREVIOUS: "previous"})
    assert store.peek(ModelSettings()) == "previous"
    assert backend.values == {OLD: "older", PREVIOUS: "previous"}
    backend.values[NEW] = "current"
    assert store.peek(ModelSettings()) == "current"


def test_save_verifies_new_value_before_removing_legacy_keys(monkeypatch) -> None:
    backend = FakeBackend()
    backend.values.update({OLD: "older", PREVIOUS: "latest"})
    monkeypatch.setattr(backend, "set_password", lambda *args: None)
    with pytest.raises(CredentialStoreError):
        ApiKeyStore(backend).save(ModelSettings(), "replacement")
    assert backend.values == {OLD: "older", PREVIOUS: "latest"}


def test_save_and_delete_clean_legacy_without_reviving_it(monkeypatch) -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    backend.values.update({OLD: "older", PREVIOUS: "previous", NEW: "current"})
    original_delete = backend.delete_password

    def fail_older(service, username):
        if (service, username) == OLD:
            raise RuntimeError("cleanup failed")
        original_delete(service, username)

    with monkeypatch.context() as patch:
        patch.setattr(backend, "delete_password", fail_older)
        with pytest.raises(CredentialStoreError):
            store.delete(ModelSettings())
        assert backend.values[NEW] == "current"
    store.delete(ModelSettings())
    assert store.peek(ModelSettings()) is None
    assert backend.values == {}

    backend.values[OLD] = "old"
    store.save(ModelSettings(), "replacement")
    assert backend.values == {NEW: "replacement"}
