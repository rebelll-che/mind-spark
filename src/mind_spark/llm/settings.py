"""Validated settings for the first supported model connection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import math
import os
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit


class SettingsError(ValueError):
    """Raised when a model setting is not supported or is unsafe."""


def _normalize_base_url(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("API 地址必须是字符串")
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError as error:
        raise SettingsError("base URL is invalid") from error
    if parts.scheme.lower() != "https":
        raise SettingsError("base URL must use HTTPS")
    if parts.username is not None or parts.password is not None:
        raise SettingsError("base URL must not contain credentials")
    if not parts.hostname or parts.query or parts.fragment:
        raise SettingsError("base URL is invalid")

    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    path = parts.path.rstrip("/")
    return urlunsplit(("https", netloc, path, "", ""))


@dataclass(frozen=True, slots=True)
class ModelSettings:
    """User-editable connection settings plus runtime limits."""

    api_format: str = "openai"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    reasoning_effort: str = "high"
    context_window: int = 1_048_576
    max_agent_iterations: int = 10
    enabled: bool = False
    max_auto_retries: int = 5
    connect_timeout_seconds: float = 15.0
    read_timeout_seconds: float = 180.0
    run_timeout_seconds: float = 600.0
    max_output_tokens: int = 8192
    checker_max_output_tokens: int = 512
    summary_max_output_tokens: int = 4096

    def __post_init__(self) -> None:
        if self.api_format != "openai":
            raise SettingsError("暂不支持此 API 格式，目前仅支持 OpenAI 兼容格式")
        if not isinstance(self.model, str) or not self.model.strip():
            raise SettingsError("model must be a non-empty string")
        if not isinstance(self.reasoning_effort, str) or not self.reasoning_effort.strip():
            raise SettingsError("reasoning effort must be a non-empty string")
        if (
            isinstance(self.context_window, bool)
            or not isinstance(self.context_window, int)
            or self.context_window < 1
        ):
            raise SettingsError("context_window must be a positive integer")
        if (
            isinstance(self.max_agent_iterations, bool)
            or not isinstance(self.max_agent_iterations, int)
            or self.max_agent_iterations < 1
        ):
            raise SettingsError("max agent iterations must be a positive integer")
        for name in ("max_auto_retries", "max_output_tokens", "checker_max_output_tokens", "summary_max_output_tokens"):
            value = getattr(self, name)
            minimum = 0 if name == "max_auto_retries" else 1
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                raise SettingsError(f"{name} must be an integer >= {minimum}")
        for name in ("connect_timeout_seconds", "read_timeout_seconds", "run_timeout_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise SettingsError(f"{name} must be a finite positive number")
        if not isinstance(self.enabled, bool):
            raise SettingsError("enabled must be true or false")
        object.__setattr__(self, "model", self.model.strip())
        object.__setattr__(self, "reasoning_effort", self.reasoning_effort.strip())
        object.__setattr__(self, "base_url", _normalize_base_url(self.base_url))


def read_settings(path: Path, *, migrate: bool = True) -> ModelSettings:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise SettingsError("配置必须是 JSON 对象")
        legacy = "provider" in value
        if legacy:
            if value.pop("provider") != "deepseek":
                raise SettingsError("旧配置中的供应商不受支持")
            value.setdefault("api_format", "openai")
        value.setdefault("context_window", 1_048_576)
        if not set(asdict(ModelSettings())).issubset(value):
            raise SettingsError("缺少必要配置字段")
        settings = ModelSettings(**value)
    except (ValueError, TypeError) as error:
        raise SettingsError(f"配置文件 {path} 无效：{error}") from error
    if legacy and migrate:
        backup_dir = path.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        shutil.copy2(path, backup_dir / f"settings-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.json")
        write_settings(path, settings)
    return settings


def write_settings(path: Path, settings: ModelSettings) -> None:
    """Replace one file atomically; never write the credential or DB state here."""
    temporary = path.with_suffix(".json.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(asdict(settings), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        read_settings(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def failure_needs_settings(
    code: str | None,
    details: Mapping[str, Any] | None,
) -> bool:
    """Use the saved error code and HTTP status, never display text, for this choice."""

    if code != "provider_error" or not isinstance(details, Mapping):
        return False
    if details.get("source") != "provider_exception":
        return False
    status = details.get("status_code")
    return status is None or status in {400, 401, 403, 404, 422}
