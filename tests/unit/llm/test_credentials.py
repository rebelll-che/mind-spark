import pytest

from persona_atlas.llm.credentials import ApiKeyStore, CredentialStoreError
from persona_atlas.llm.settings import ModelSettings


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


def test_api_key_is_scoped_only_to_complete_normalized_base_url() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    root = ModelSettings(base_url="https://api.deepseek.com")
    path = ModelSettings(base_url="https://api.deepseek.com/v1")

    store.save(root, "secret-root")

    assert store.load(root) == "secret-root"
    assert store.load(path) is None
    assert backend.values == {("PersonaAtlas:https://api.deepseek.com", "api-key"): "secret-root"}
    assert store.load(ModelSettings(base_url="HTTPS://API.DeepSeek.com/")) == "secret-root"
    assert store.load(ModelSettings(base_url="https://api.deepseek.com:443")) is None
    assert store.load(ModelSettings(base_url="https://other.example")) is None
    assert "secret-root" not in repr(store)


def test_api_key_can_be_replaced_deleted_and_backend_errors_do_not_fallback() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    settings = ModelSettings()
    store.save(settings, "first")
    store.save(settings, "second")

    assert store.load(settings) == "second"
    store.delete(settings)
    assert store.load(settings) is None

    backend.fail = True
    with pytest.raises(CredentialStoreError, match="credential backend"):
        store.save(settings, "must-not-leak")
    assert "must-not-leak" not in repr(backend.values)


OLD = ("PersonaAtlas:deepseek:https://api.deepseek.com", "api-key")
NEW = ("PersonaAtlas:https://api.deepseek.com", "api-key")


@pytest.mark.parametrize("existing_new", [None, "newer"])
def test_legacy_key_migrates_without_overwriting_newer_key(existing_new):
    backend = FakeBackend()
    backend.values[OLD] = "legacy"
    if existing_new:
        backend.values[NEW] = existing_new
    store = ApiKeyStore(backend)
    assert store.load(ModelSettings()) == (existing_new or "legacy")
    assert backend.values == {NEW: existing_new or "legacy"}
    store.delete(ModelSettings())
    assert store.load(ModelSettings()) is None
    assert backend.values == {}


@pytest.mark.parametrize("failure", ["write", "verify", "cleanup"])
def test_interrupted_key_migration_can_resume_without_losing_key(monkeypatch, failure):
    backend = FakeBackend()
    backend.values[OLD] = "legacy"
    store = ApiKeyStore(backend)
    with monkeypatch.context() as patch:
        def deny(*args):
            raise RuntimeError("test credential failure")
        if failure == "write":
            patch.setattr(backend, "set_password", deny)
        elif failure == "verify":
            patch.setattr(backend, "set_password", lambda *args: None)
        else:
            patch.setattr(backend, "delete_password", deny)
        with pytest.raises(CredentialStoreError):
            store.load(ModelSettings())
        assert backend.values[OLD] == "legacy"
    assert store.load(ModelSettings()) == "legacy"
    assert backend.values == {NEW: "legacy"}


def test_save_and_delete_clean_legacy_without_reviving_it():
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    backend.values[OLD] = "old"
    store.save(ModelSettings(), "replacement")
    assert backend.values == {NEW: "replacement"}
    backend.values[OLD] = "stale"
    store.delete(ModelSettings())
    assert store.load(ModelSettings()) is None
    assert not backend.values
