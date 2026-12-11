"""Persist model configuration and resolve capabilities on the local backend."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
from typing import TYPE_CHECKING, Any

from mind_spark.llm.configuration import CredentialRecoveryError, ModelConnectionManager
from mind_spark.llm.credentials import ApiKeyStore, CredentialStoreError
from mind_spark.llm.settings import ModelSettings, SettingsError, read_settings

if TYPE_CHECKING:
    from openai import OpenAI


_CONFIGURATION_KEY = "model_configuration_v4"
_RECOVERY_NOTICE = "上次保存 API Key 未完成，请重新核对并保存。"
_MIGRATION_NOTICE = "无法读取原有模型设置，请重新填写并保存。"
_UNVERIFIED_NOTICE = "已连接服务，但无法验证 API Key。"


class ModelSettingsError(ValueError):
    """A safe message for the desktop, independent of provider error bodies."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Model:
    id: str
    name: str
    supported: bool = True
    context_window: int | None = None
    effort_levels: tuple[str, ...] = ()
    default_effort: str | None = None


@dataclass(frozen=True)
class _Configuration:
    settings: ModelSettings = ModelSettings()
    models: tuple[_Model, ...] = ()
    default_model: str | None = None
    auto_discover: bool = False
    developer_mode: bool = False
    key_revision: int = 0
    legacy_base_url: str | None = None
    issue: str = ""
    configured: bool = True


@dataclass(frozen=True)
class _Probe:
    settings: ModelSettings
    key: str | None = field(repr=False)
    selected: str | None
    legacy_base_url: str | None
    binding: tuple[str, int, str, bytes]


def _default_model(models: tuple[_Model, ...], selected: str | None) -> str | None:
    available = [model.id for model in models if model.supported]
    return selected if selected in available else next(iter(available), None)


def _parse_model(raw: Mapping[str, Any]) -> _Model:
    model_id = str(raw["id"]).strip()
    if not model_id:
        raise ValueError("empty model id")
    name_raw = raw.get("name")
    name = name_raw.strip() if isinstance(name_raw, str) and name_raw.strip() else model_id
    cw = raw.get("context_window")
    context_window = cw if type(cw) is int and cw > 0 else None
    levels_raw = raw.get("effort_levels") or ()
    levels = tuple(
        dict.fromkeys(
            item.strip()
            for item in levels_raw
            if isinstance(item, str) and item.strip()
        )
    )
    default_raw = raw.get("default_effort")
    default_effort = (
        default_raw.strip()
        if isinstance(default_raw, str) and default_raw.strip() in levels
        else (levels[0] if levels else None)
    )
    return _Model(
        id=model_id,
        name=name,
        supported=True,
        context_window=context_window,
        effort_levels=levels,
        default_effort=default_effort,
    )


def _extract_effort(entry: Any, secret: str) -> tuple[tuple[str, ...], str | None]:
    effort = getattr(entry, "effort", None)
    if effort is None and isinstance(entry, Mapping):
        effort = entry.get("effort")
    if effort is None:
        return (), None
    if isinstance(effort, Mapping):
        raw_levels = effort.get("supported_levels")
        raw_default = effort.get("default_level")
    else:
        raw_levels = getattr(effort, "supported_levels", None)
        raw_default = getattr(effort, "default_level", None)
    if not isinstance(raw_levels, (list, tuple)):
        return (), None
    if len(raw_levels) == 0:
        return ("none",), "none"
    levels = tuple(
        dict.fromkeys(
            item.strip()
            for item in raw_levels
            if isinstance(item, str) and item.strip() and secret not in item
        )
    )
    if not levels:
        return (), None
    default = (
        raw_default.strip()
        if isinstance(raw_default, str) and raw_default.strip() in levels
        else levels[0]
    )
    return levels, default


def _sdk_client(**kwargs: Any) -> OpenAI:
    from openai import DefaultHttpxClient, OpenAI

    return OpenAI(http_client=DefaultHttpxClient(follow_redirects=False), **kwargs)


class ModelSettingsService:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        settings_path: Path | None = None,
        key_store: ApiKeyStore | None = None,
        client_factory: Callable[..., Any] = _sdk_client,
    ) -> None:
        self._connection = connection
        if settings_path is None:
            database = next(row[2] for row in connection.execute("PRAGMA database_list") if row[1] == "main")
            if database:
                settings_path = Path(database).parent / "settings.json"
        self._settings_path = settings_path
        self._keys = key_store if key_store is not None else ApiKeyStore()
        self._client_factory = client_factory
        self._draft_salt = secrets.token_bytes(32)
        self._drafts: dict[str, tuple[tuple[str, int, str, bytes], tuple[_Model, ...]]] = {}
        self._runtime_models: tuple[_Model, ...] | None = None
        self._refreshing = False
        self._save_generation = 0

    def _value(self, key: str) -> Any:
        row = self._connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row is not None else None

    def _set_value(self, key: str, value: Any) -> None:
        self._connection.execute(
            """INSERT INTO settings (key, value) VALUES (?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def _load(self) -> _Configuration:
        try:
            value = self._value(_CONFIGURATION_KEY)
            if value is not None:
                value = dict(value)
                value.pop("tested_signature", None)
                value.setdefault("configured", True)
                raw_settings = dict(value["settings"])
                raw_settings.setdefault("context_window", 1_048_576)
                value["settings"] = ModelSettings(**raw_settings)
                value["models"] = tuple(_parse_model(model) for model in value["models"])
                return _Configuration(**value)
            legacy = self._value("model_connection") or {}
            if not isinstance(legacy, dict):
                raise ValueError("invalid legacy model state")
            settings = self._migrate_settings(legacy)
            if settings is None:
                return _Configuration(configured=False)
            revision = legacy.get("key_revision", 0)
            signature = legacy.get("tested_signature")
            if type(revision) is not int or revision < 0 or not isinstance(signature, (str, type(None))):
                raise ValueError("invalid legacy credential revision")
        except (OSError, ValueError, TypeError, KeyError):
            return _Configuration(configured=False, issue=_MIGRATION_NOTICE)
        migrated = _Configuration(
            settings=settings,
            models=(_Model(settings.model, settings.model, True),),
            default_model=settings.model,
            key_revision=revision,
            legacy_base_url=settings.base_url,
        )
        with self._connection:
            self._set_value(_CONFIGURATION_KEY, asdict(migrated))
        return migrated

    def _migrate_settings(self, old: dict) -> ModelSettings | None:
        if self._settings_path is not None and self._settings_path.exists():
            return read_settings(self._settings_path, migrate=False)
        if "provider" in old:
            if old["provider"] != "deepseek":
                raise ValueError("unknown legacy provider")
            return ModelSettings(**{key: old[key] for key in asdict(ModelSettings()) if key in old})
        if old:
            raise ValueError("legacy settings file missing")
        return None

    @staticmethod
    def _pending_key(settings: ModelSettings) -> str:
        url_hash = hashlib.sha256(settings.base_url.encode("utf-8")).hexdigest()
        return f"model_key_pending:{url_hash}"

    def _catalog(self, config: _Configuration) -> tuple[_Model, ...]:
        return config.models if self._runtime_models is None else self._runtime_models

    def _payload(self, config: _Configuration) -> dict:
        if not config.configured:
            return {
                "base_url": "",
                "enabled": False,
                "reasoning_effort": "",
                "max_agent_iterations": config.settings.max_agent_iterations,
                "default_model": None,
                "models": [],
                "auto_discover": config.auto_discover,
                "developer_mode": config.developer_mode,
                "has_key": False,
                "issue": config.issue,
                "refreshing": False,
            }
        models = self._catalog(config)
        issue = config.issue
        try:
            has_key = bool(self._peek(config.settings))
        except ModelSettingsError as error:
            has_key = False
            issue = issue or str(error)
        if self._value(self._pending_key(config.settings)):
            issue = _RECOVERY_NOTICE
            models = tuple(replace(model, supported=False) for model in models)
        default_model = _default_model(models, config.default_model)
        return {
            "base_url": config.settings.base_url,
            "enabled": config.settings.enabled,
            "reasoning_effort": config.settings.reasoning_effort if default_model is not None else "",
            "max_agent_iterations": config.settings.max_agent_iterations,
            "default_model": default_model,
            "models": [asdict(model) for model in models],
            "auto_discover": config.auto_discover,
            "developer_mode": config.developer_mode,
            "has_key": has_key,
            "issue": issue,
            "refreshing": self._refreshing,
        }

    def get(self) -> dict:
        return self._payload(self._load())

    def _settings_from_body(self, current: ModelSettings, body: dict) -> ModelSettings:
        updates = {}
        for key in ("base_url", "enabled", "reasoning_effort", "max_agent_iterations"):
            if key not in body:
                continue
            if key == "reasoning_effort" and body[key] in (None, ""):
                continue
            updates[key] = body[key]
        try:
            return replace(current, **updates)
        except (TypeError, SettingsError) as error:
            raise ModelSettingsError(
                "invalid_settings", "请检查 API 地址（须为 HTTPS）、推理强度和单轮上限设置。",
            ) from error

    def _peek(self, settings: ModelSettings) -> str | None:
        try:
            return self._keys.peek(settings)
        except CredentialStoreError as error:
            raise ModelSettingsError("credentials", "无法读取系统保存的 API Key。") from error

    def credential_status(self, body: dict) -> dict:
        settings = self._settings_from_body(ModelSettings(), {"base_url": body.get("base_url")})
        return {
            "base_url": settings.base_url,
            "has_key": bool(self._peek(settings)),
            "issue": _RECOVERY_NOTICE if self._value(self._pending_key(settings)) else "",
        }

    def reveal(self, body: dict) -> dict:
        settings = self._settings_from_body(ModelSettings(), {"base_url": body.get("base_url")})
        return {"base_url": settings.base_url, "api_key": self._peek(settings)}

    @staticmethod
    def _key_action(body: dict, current_key: str | None) -> tuple[str, str | None]:
        operation = body.get("key_action", "keep")
        if operation == "keep":
            return operation, current_key
        if operation == "clear":
            return operation, None
        if operation == "replace":
            value = body.get("api_key")
            if isinstance(value, str) and value.strip() and value.strip("•* ") and not any(c.isspace() for c in value.strip()):
                return operation, value.strip()
            raise ModelSettingsError("invalid_key", "请输入有效的 API Key。")
        raise ModelSettingsError("invalid_key_action", "无法识别 API Key 的保存操作。")

    def _probe(self, body: dict, config: _Configuration) -> _Probe:
        raw_url = body.get("base_url")
        if "base_url" in body and isinstance(raw_url, str) and not raw_url.strip():
            raise ModelSettingsError("invalid_settings", "请先填写 API 地址（须为 HTTPS）。")
        if "base_url" not in body and not config.configured:
            raise ModelSettingsError("invalid_settings", "请先填写 API 地址（须为 HTTPS）。")
        settings = self._settings_from_body(config.settings, body)
        stored_key = self._peek(settings) if body.get("key_action", "keep") == "keep" else None
        action, key = self._key_action(body, stored_key)
        return _Probe(
            settings, key, body.get("default_model"), config.legacy_base_url,
            self._binding(settings, config, action, key),
        )

    def _binding(
        self, settings: ModelSettings, config: _Configuration, action: str, key: str | None,
    ) -> tuple[str, int, str, bytes]:
        revision = config.key_revision if settings.base_url == config.settings.base_url else 0
        digest = hashlib.blake2b((key or "").encode("utf-8"), key=self._draft_salt, digest_size=32).digest()
        return settings.base_url, revision, action, digest

    def save(self, body: dict) -> dict:
        config = self._load()
        raw_url = body.get("base_url")
        empty_url = isinstance(raw_url, str) and not raw_url.strip()
        if empty_url:
            if (
                bool(body.get("enabled", False))
                or body.get("key_action", "keep") != "keep"
                or body.get("catalog_token") is not None
                or body.get("default_model") is not None
            ):
                raise ModelSettingsError("invalid_settings", "请先填写 API 地址（须为 HTTPS）。")
            settings = self._settings_from_body(
                config.settings,
                {k: body[k] for k in ("max_agent_iterations",) if k in body} | {"enabled": False},
            )
            auto_discover = body.get("auto_discover", config.auto_discover)
            developer_mode = body.get("developer_mode", config.developer_mode)
            if type(auto_discover) is not bool or type(developer_mode) is not bool:
                raise ModelSettingsError("invalid_settings", "请检查模型和高级设置。")
            updated = _Configuration(
                settings, (), None, auto_discover, developer_mode,
                config.key_revision, config.legacy_base_url, configured=False,
            )
            try:
                with self._connection:
                    self._set_value(_CONFIGURATION_KEY, asdict(updated))
            except (sqlite3.Error, RuntimeError) as error:
                raise ModelSettingsError("save_failed", "无法保存模型设置，请重试。") from error
            self._save_generation += 1
            self._runtime_models = None
            return self._payload(updated)
        settings = self._settings_from_body(config.settings, body)
        previous_key = self._peek(settings)
        action, key = self._key_action(body, previous_key)
        pending_key = self._pending_key(settings)
        was_pending = bool(self._value(pending_key))
        same_connection = (
            config.configured
            and settings.base_url == config.settings.base_url
            and action == "keep"
            and not was_pending
        )
        token = body.get("catalog_token")
        if token is not None:
            draft = self._drafts.get(token) if isinstance(token, str) else None
            if draft is None or draft[0] != self._binding(settings, config, action, key):
                raise ModelSettingsError("stale_catalog", "连接信息已变更，请重新发现模型。")
            models = draft[1]
        else:
            models = self._catalog(config) if same_connection else ()
        selected = body.get("default_model")
        default_model = _default_model(models, selected)
        if selected is not None and default_model != selected:
            raise ModelSettingsError("unsupported_model", "请选择发现列表中的可用模型。")
        chosen = next((model for model in models if model.id == default_model), None)
        if chosen is not None:
            effort = (
                settings.reasoning_effort
                if not chosen.effort_levels or settings.reasoning_effort in chosen.effort_levels
                else (chosen.default_effort or chosen.effort_levels[0])
            )
            cw = (
                chosen.context_window
                if chosen.context_window and chosen.context_window > settings.max_output_tokens
                else settings.context_window
            )
            settings = replace(settings, model=chosen.id, reasoning_effort=effort, context_window=cw)
        auto_discover = body.get("auto_discover", config.auto_discover)
        developer_mode = body.get("developer_mode", config.developer_mode)
        if type(auto_discover) is not bool or type(developer_mode) is not bool:
            raise ModelSettingsError("invalid_settings", "请检查模型和高级设置。")
        revision = config.key_revision + int(not same_connection)
        updated = _Configuration(
            settings, models, default_model, auto_discover, developer_mode,
            revision, config.legacy_base_url,
        )

        def commit() -> None:
            with self._connection:
                self._set_value(_CONFIGURATION_KEY, asdict(updated))
                self._connection.execute("DELETE FROM settings WHERE key = ?", (pending_key,))

        try:
            if action == "keep":
                commit()
            else:
                with self._connection:
                    self._set_value(pending_key, True)
                try:
                    ModelConnectionManager.change_key(self._keys, settings, previous_key, key, commit)
                except CredentialRecoveryError:
                    raise
                except Exception:
                    if not was_pending:
                        with self._connection:
                            self._connection.execute("DELETE FROM settings WHERE key = ?", (pending_key,))
                    raise
        except CredentialRecoveryError as error:
            raise ModelSettingsError("credential_recovery", _RECOVERY_NOTICE) from error
        except CredentialStoreError as error:
            raise ModelSettingsError("credentials", "无法保存 API Key，请检查系统凭据后重试。") from error
        except (sqlite3.Error, RuntimeError) as error:
            raise ModelSettingsError("save_failed", "无法保存模型设置，请重试。") from error

        self._save_generation += 1
        self._runtime_models = None
        if token is not None:
            self._drafts.pop(token, None)
        return self._payload(updated)

    def resolve_run(
        self,
        model_id: str,
        reasoning_effort: str | None = None,
    ) -> tuple[ModelSettings, str]:
        config = self._load()
        if config.issue:
            raise ModelSettingsError("invalid_settings", config.issue)
        if not config.configured:
            raise ModelSettingsError("invalid_settings", "请先在模型设置中填写 API 地址并发现模型。")
        if self._value(self._pending_key(config.settings)):
            raise ModelSettingsError("credential_recovery", _RECOVERY_NOTICE)
        if not config.settings.enabled:
            raise ModelSettingsError("model_disabled", "在线模型未启用。")
        matched = (
            next(
                (model for model in self._catalog(config) if model.supported and model.id == model_id),
                None,
            )
            if isinstance(model_id, str)
            else None
        )
        if matched is None:
            raise ModelSettingsError("unsupported_model", "所选模型不可用，请打开模型设置检查。")
        key = self._peek(config.settings)
        if not key:
            raise ModelSettingsError("missing_key", "请在模型设置中填写并保存 API Key。")
        requested_effort = (
            reasoning_effort.strip()
            if isinstance(reasoning_effort, str) and reasoning_effort.strip()
            else None
        )
        if matched.effort_levels:
            if requested_effort is not None:
                if requested_effort not in matched.effort_levels:
                    raise ModelSettingsError("invalid_settings", "所选推理强度不受当前模型支持。")
                effort = requested_effort
            elif config.settings.reasoning_effort in matched.effort_levels:
                effort = config.settings.reasoning_effort
            else:
                effort = matched.default_effort or matched.effort_levels[0]
        else:
            effort = requested_effort or config.settings.reasoning_effort
        cw = (
            matched.context_window
            if matched.context_window and matched.context_window > config.settings.max_output_tokens
            else config.settings.context_window
        )
        try:
            resolved = replace(config.settings, model=model_id, reasoning_effort=effort, context_window=cw)
        except SettingsError as error:
            raise ModelSettingsError("invalid_settings", "请检查推理强度设置。") from error
        return resolved, key

    async def discover(self, body: dict) -> dict:
        probe = self._probe(body, self._load())
        models = await asyncio.to_thread(self._fetch_models, probe)
        token = secrets.token_urlsafe(24)
        self._drafts[token] = (probe.binding, models)
        if len(self._drafts) > 16:
            self._drafts.pop(next(iter(self._drafts)))
        message = (
            f"已发现 {len(models)} 个模型"
            if models
            else "未发现可用模型。"
        )
        return {
            "catalog_token": token,
            "models": [asdict(model) for model in models],
            "default_model": _default_model(models, probe.selected),
            "message": message,
        }

    async def test_connection(self, body: dict) -> dict:
        return await asyncio.to_thread(self._verify_connection, self._probe(body, self._load()))

    async def refresh_on_startup(self) -> bool:
        config = self._load()
        if not config.configured or config.issue or not config.auto_discover or self._value(self._pending_key(config.settings)):
            return False
        generation = self._save_generation
        self._refreshing = True
        try:
            probe = self._probe({}, config)
            if not probe.key:
                return False
            models = await asyncio.to_thread(self._fetch_models, probe)
            current = self._load()
            if (
                self._save_generation != generation
                or self._value(self._pending_key(current.settings))
                or self._probe({}, current).binding != probe.binding
            ):
                return False
        except ModelSettingsError:
            return False
        else:
            self._runtime_models = models
            return True
        finally:
            self._refreshing = False

    def _client(self, probe: _Probe) -> Any:
        return self._client_factory(
            base_url=probe.settings.base_url,
            api_key=probe.key or "unused",
            timeout=min(probe.settings.connect_timeout_seconds, 15.0),
            max_retries=0,
        )

    @staticmethod
    def _network_error(error: Exception) -> ModelSettingsError:
        from openai import APIConnectionError, APIStatusError, APITimeoutError

        if isinstance(error, APITimeoutError):
            return ModelSettingsError("timeout", "连接模型服务超时，请检查网络后重试。")
        if isinstance(error, APIConnectionError):
            return ModelSettingsError("network", "无法连接模型服务，请检查网络和 API URL。")
        if isinstance(error, APIStatusError) and error.status_code in {401, 403}:
            return ModelSettingsError("authentication", "模型服务拒绝认证，请检查 API Key 或权限。")
        return ModelSettingsError("directory", "未能获取模型列表，请检查 API 地址。")

    def _fetch_models(self, probe: _Probe) -> tuple[_Model, ...]:
        if not probe.key:
            raise ModelSettingsError("missing_key", "请先填写 API Key 再发现模型。")
        try:
            with self._client(probe) as client:
                entries = self._directory_entries(client.models.list())
        except Exception as error:
            raise self._network_error(error) from None
        found: dict[str, _Model] = {}
        for entry in entries:
            raw_id = getattr(entry, "id", None)
            if not isinstance(raw_id, str) or not raw_id.strip() or probe.key in raw_id:
                continue
            model_id = raw_id.strip()
            if model_id in found:
                continue
            name = getattr(entry, "name", None)
            label = name.strip() if isinstance(name, str) and name.strip() and probe.key not in name else model_id
            cw_raw = getattr(entry, "context_window", None)
            context_window = cw_raw if type(cw_raw) is int and cw_raw > 0 else None
            levels, default_effort = _extract_effort(entry, probe.key)
            found[model_id] = _Model(
                id=model_id,
                name=label,
                supported=True,
                context_window=context_window,
                effort_levels=levels,
                default_effort=default_effort,
            )
        return tuple(found.values())

    @staticmethod
    def _directory_entries(page: Any) -> list:
        data = getattr(page, "data", None)
        if not isinstance(data, list):
            raise ValueError("invalid directory")
        return data

    def _verify_connection(self, probe: _Probe) -> dict:
        try:
            with self._client(probe) as client:
                return self._test_authentication(client, probe)
        except ModelSettingsError:
            raise
        except Exception as error:
            raise self._network_error(error) from None

    def _test_authentication(self, client: Any, probe: _Probe) -> dict:
        from openai import APIStatusError, Omit

        try:
            self._directory_entries(client.models.list(extra_headers={"Authorization": Omit()}))
        except APIStatusError as error:
            if error.status_code in {401, 403} and probe.key:
                self._directory_entries(client.models.list())
                return {"verified": True, "message": "连接成功，API Key 已通过认证。"}
            if error.status_code not in {401, 403, 404, 405, 501}:
                raise
        except ValueError:
            pass
        return {"verified": False, "message": _UNVERIFIED_NOTICE}
