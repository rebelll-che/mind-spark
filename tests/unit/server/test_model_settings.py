from __future__ import annotations

import asyncio
import sqlite3

import httpx
import pytest
from openai import OpenAI

from mind_spark.llm.credentials import ApiKeyStore
from mind_spark.llm.settings import ModelSettings, write_settings
from mind_spark.server.model_settings import ModelSettingsError, ModelSettingsService


class MemoryCredentials:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[service, username] = password

    def delete_password(self, service, username):
        del self.values[service, username]


@pytest.fixture
def setup(tmp_path):
    connection = sqlite3.connect(tmp_path / "user.db")
    connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    credentials = MemoryCredentials()
    yield connection, credentials
    connection.close()


def test_discovery_preserves_prefix_and_returns_all_models_with_effort_and_redacts_key_echoes(setup, tmp_path):
    connection, credentials = setup
    settings = ModelSettings(
        base_url="https://gateway.example/api/v9",
        reasoning_effort="none",
        enabled=True,
    )
    write_settings(tmp_path / "settings.json", settings)
    credentials.values["PersonaAtlas:" + settings.base_url, "api-key"] = "dummy-secret"

    def respond(request):
        assert request.method == "GET"
        assert request.url.path == "/api/v9/models"
        assert request.headers["authorization"] == "Bearer dummy-secret"
        return httpx.Response(200, json={"data": [
            {
                "id": "deepseek-flash",
                "name": "DeepSeek-V4.1-Flash",
                "context_window": 1_048_576,
                "effort": {"supported_levels": ["low", "high", "max"], "default_level": "high"},
            },
            {"id": "deepseek-flash"},
            {
                "id": "deepseek-v4-pro",
                "name": "DeepSeek-V4-Pro",
                "context_window": 524_288,
                "effort": {"supported_levels": ["medium", "max"], "default_level": "max"},
            },
            {
                "id": "deepseek-chat",
                "name": "DeepSeek-Chat",
                "effort": {"supported_levels": []},
            },
            {"id": "revealed-dummy-secret"},
        ]})

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond)))

    service = ModelSettingsService(connection, key_store=ApiKeyStore(credentials), client_factory=client)
    saved = service.get()
    assert saved["has_key"] and "dummy-secret" not in str(saved)
    assert list(credentials.values) == [("PersonaAtlas:" + settings.base_url, "api-key")]
    draft = asyncio.run(service.discover(dict(saved, key_action="keep")))
    assert draft["models"] == [
        {
            "id": "deepseek-flash",
            "name": "DeepSeek-V4.1-Flash",
            "supported": True,
            "context_window": 1_048_576,
            "effort_levels": ("low", "high", "max"),
            "default_effort": "high",
        },
        {
            "id": "deepseek-v4-pro",
            "name": "DeepSeek-V4-Pro",
            "supported": True,
            "context_window": 524_288,
            "effort_levels": ("medium", "max"),
            "default_effort": "max",
        },
        {
            "id": "deepseek-chat",
            "name": "DeepSeek-Chat",
            "supported": True,
            "context_window": None,
            "effort_levels": ("none",),
            "default_effort": "none",
        },
    ]
    assert draft["message"] == "已发现 3 个模型"
    assert len(service.get()["models"]) == 1
    committed = service.save(dict(saved, catalog_token=draft["catalog_token"], key_action="keep"))
    assert committed["reasoning_effort"] == "high"
    flash_settings, flash_key = service.resolve_run("deepseek-flash")
    assert flash_key == "dummy-secret"
    assert flash_settings.model == "deepseek-flash"
    assert flash_settings.reasoning_effort == "high"
    assert flash_settings.context_window == 1_048_576

    pro_settings, pro_key = service.resolve_run("deepseek-v4-pro")
    assert pro_key == "dummy-secret"
    assert pro_settings.model == "deepseek-v4-pro"
    assert pro_settings.reasoning_effort == "max"
    assert pro_settings.context_window == 524_288

    override_settings, _ = service.resolve_run("deepseek-v4-pro", "medium")
    assert override_settings.reasoning_effort == "medium"

    chat_settings, _ = service.resolve_run("deepseek-chat")
    assert chat_settings.reasoning_effort == "none"
    with pytest.raises(ModelSettingsError) as chat_bad_effort:
        service.resolve_run("deepseek-chat", "high")
    assert chat_bad_effort.value.code == "invalid_settings"

    with pytest.raises(ModelSettingsError) as bad_effort:
        service.resolve_run("deepseek-v4-pro", "low")
    assert bad_effort.value.code == "invalid_settings"

    with pytest.raises(ModelSettingsError, match="模型"):
        service.resolve_run("not-in-catalog")
    with pytest.raises(ModelSettingsError, match="发现"):
        service.save(dict(saved, base_url="https://other.example", catalog_token=draft["catalog_token"]))


def test_configuration_failure_restores_saved_key_and_catalog(setup, tmp_path):
    connection, credentials = setup
    settings = ModelSettings(enabled=True)
    write_settings(tmp_path / "settings.json", settings)
    key_store = ApiKeyStore(credentials)
    key_store.save(settings, "old-secret")
    service = ModelSettingsService(connection, key_store=key_store)
    saved = service.get()
    connection.execute("""CREATE TRIGGER reject_config BEFORE UPDATE ON settings
        WHEN old.key = 'model_configuration_v4'
        BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END""")

    with pytest.raises(ModelSettingsError, match="保存"):
        service.save(dict(saved, default_model=None, key_action="replace", api_key="new-secret"))
    assert service.resolve_run("deepseek-flash") == (settings, "old-secret")
    assert service.get() == saved


def test_connection_tests_authentication_and_redacts_rejected_keys(setup):
    connection, credentials = setup
    headers = []

    def respond(request):
        auth = request.headers.get("authorization")
        headers.append(auth)
        if auth == "Bearer allowed-secret":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(401, json={"error": f"Rejected authentication {auth}"})

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond)))

    service = ModelSettingsService(connection, key_store=ApiKeyStore(credentials), client_factory=client)
    fresh = service.get()
    assert fresh["base_url"] == ""
    assert fresh["models"] == []
    assert fresh["reasoning_effort"] == ""
    assert not fresh["has_key"]
    with pytest.raises(ModelSettingsError):
        asyncio.run(service.test_connection({"base_url": "", "key_action": "keep"}))
    assert asyncio.run(
        service.test_connection({"base_url": "https://gateway.example", "key_action": "replace", "api_key": "allowed-secret"})
    )["verified"]
    assert headers == [None, "Bearer allowed-secret"]
    with pytest.raises(ModelSettingsError) as rejected:
        asyncio.run(
            service.test_connection({"base_url": "https://gateway.example", "key_action": "replace", "api_key": "denied-secret"})
        )
    assert rejected.value.code == "authentication"
    assert "denied-secret" not in str(rejected.value)
    assert not service.get()["has_key"]


def test_incomplete_key_save_blocks_run_across_restart_and_can_be_repaired(setup, tmp_path, monkeypatch):
    connection, credentials = setup
    settings = ModelSettings(enabled=True)
    write_settings(tmp_path / "settings.json", settings)
    key_store = ApiKeyStore(credentials)
    key_store.save(settings, "old-secret")
    service = ModelSettingsService(connection, key_store=key_store)
    saved = service.get()
    original_save = key_store.save

    def interrupt(config, key):
        original_save(config, key)
        raise KeyboardInterrupt()

    monkeypatch.setattr(key_store, "save", interrupt)
    with pytest.raises(KeyboardInterrupt):
        service.save(dict(saved, default_model=None, key_action="replace", api_key="replacement-secret"))

    restarted = ModelSettingsService(connection, key_store=key_store)
    repaired = restarted.get()
    assert repaired["issue"] and repaired["default_model"] is None
    assert restarted.reveal({"base_url": settings.base_url})["api_key"] == "replacement-secret"
    with pytest.raises(ModelSettingsError) as blocked:
        restarted.resolve_run("deepseek-flash")
    assert blocked.value.code == "credential_recovery"
    assert not restarted.save(repaired)["issue"]


def test_startup_discovery_keeps_the_saved_catalog_on_failure_but_accepts_empty_results(setup, tmp_path):
    connection, credentials = setup
    settings = ModelSettings(enabled=True)
    write_settings(tmp_path / "settings.json", settings)
    key_store = ApiKeyStore(credentials)
    key_store.save(settings, "startup-secret")
    responses = iter((httpx.Response(503), httpx.Response(200, json={"data": []})))

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(lambda _: next(responses))))

    service = ModelSettingsService(connection, key_store=key_store, client_factory=client)
    saved = service.save(dict(service.get(), auto_discover=True))
    assert not asyncio.run(service.refresh_on_startup())
    assert service.get() == saved
    assert asyncio.run(service.refresh_on_startup())
    assert service.get()["models"] == []
    assert service.get()["default_model"] is None
    assert ModelSettingsService(connection, key_store=key_store).get() == saved
