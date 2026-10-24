from dataclasses import asdict
import json

import pytest

from persona_atlas.llm.settings import ModelSettings, SettingsError, read_settings


def test_default_settings_match_the_approved_deepseek_connection() -> None:
    settings = ModelSettings()

    assert settings.api_format == "openai"
    assert settings.base_url == "https://api.deepseek.com"
    assert settings.model == "deepseek-flash"
    assert settings.reasoning_effort == "high"
    assert settings.max_agent_iterations == 10
    assert not settings.enabled
    assert settings.context_window == 1_048_576
    assert settings.max_output_tokens == 8192


def test_settings_normalize_https_url_and_reject_unsupported_values() -> None:
    settings = ModelSettings(
        base_url="HTTPS://API.DeepSeek.com/custom/path/",
        reasoning_effort="none",
    )

    assert settings.base_url == "https://api.deepseek.com/custom/path"

    with pytest.raises(SettingsError, match="HTTPS"):
        ModelSettings(base_url="http://api.deepseek.com")
    with pytest.raises(SettingsError, match="model"):
        ModelSettings(model="unknown-model")
    with pytest.raises(SettingsError, match="reasoning effort"):
        ModelSettings(reasoning_effort="medium")
    with pytest.raises(SettingsError, match="credentials"):
        ModelSettings(base_url="https://user:secret@api.deepseek.com")
    with pytest.raises(SettingsError, match="iterations"):
        ModelSettings(max_agent_iterations=0)
    with pytest.raises(SettingsError, match="iterations"):
        ModelSettings(max_agent_iterations=True)


def test_connection_signature_changes_with_connection_or_key_revision() -> None:
    original = ModelSettings()
    changed_path = ModelSettings(base_url="https://api.deepseek.com/v1")
    changed_iterations = ModelSettings(max_agent_iterations=20)

    assert original.connection_signature(1) == original.connection_signature(1)
    assert original.connection_signature(1) != original.connection_signature(2)
    assert original.connection_signature(1) != changed_path.connection_signature(1)
    assert original.connection_signature(1) == changed_iterations.connection_signature(1)


@pytest.mark.parametrize("field,value", [
    ("max_auto_retries", -1), ("max_auto_retries", True),
    ("max_output_tokens", 0), ("checker_max_output_tokens", 1.5),
    ("summary_max_output_tokens", False), ("read_timeout_seconds", 0),
    ("connect_timeout_seconds", float("inf")), ("run_timeout_seconds", float("nan")),
])
def test_runtime_settings_require_valid_numbers(field, value):
    with pytest.raises(SettingsError):
        ModelSettings(**{field: value})


@pytest.mark.parametrize("api_format", ["anthropic", "unknown"])
def test_unsupported_api_format_is_rejected(api_format):
    with pytest.raises(SettingsError, match="API"):
        ModelSettings(api_format=api_format)


def legacy_file(tmp_path):
    value = asdict(ModelSettings(base_url="https://api.deepseek.com/v1", enabled=True,
                                 reasoning_effort="low", max_auto_retries=2))
    value.pop("api_format", None)
    value["provider"] = "deepseek"
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_legacy_json_migrates_once_and_keeps_all_settings(tmp_path):
    path = legacy_file(tmp_path)
    before = path.read_bytes()
    settings = read_settings(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["api_format"] == "openai"
    assert "provider" not in saved
    assert settings.base_url == "https://api.deepseek.com/v1"
    assert settings.enabled and settings.reasoning_effort == "low"
    assert settings.max_auto_retries == 2
    backups = list((tmp_path / "backups").glob("settings-*.json"))
    assert len(backups) == 1 and backups[0].read_bytes() == before
    assert read_settings(path) == settings
    assert list((tmp_path / "backups").glob("settings-*.json")) == backups


@pytest.mark.parametrize("failure", ["backup", "replace"])
def test_legacy_json_migration_failure_keeps_original(tmp_path, monkeypatch, failure):
    from persona_atlas.llm import settings as module
    path = legacy_file(tmp_path)
    before = path.read_bytes()
    def deny(*args, **kwargs):
        raise PermissionError("test write denied")
    if failure == "backup":
        import shutil
        monkeypatch.setattr(shutil, "copy2", deny)
    else:
        monkeypatch.setattr(module.os, "replace", deny)
    with pytest.raises(OSError):
        read_settings(path)
    assert path.read_bytes() == before


def test_unknown_legacy_provider_is_not_silently_replaced(tmp_path):
    path = legacy_file(tmp_path)
    value = json.loads(path.read_text())
    value["provider"] = "unknown"
    path.write_text(json.dumps(value))
    before = path.read_bytes()
    with pytest.raises(SettingsError):
        read_settings(path)
    assert path.read_bytes() == before
