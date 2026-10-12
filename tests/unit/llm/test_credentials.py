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


def test_api_key_is_scoped_to_provider_and_complete_base_url() -> None:
    backend = FakeBackend()
    store = ApiKeyStore(backend)
    root = ModelSettings(base_url="https://api.deepseek.com")
    path = ModelSettings(base_url="https://api.deepseek.com/v1")

    store.save(root, "secret-root")

    assert store.load(root) == "secret-root"
    assert store.load(path) is None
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
