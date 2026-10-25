"""Validated settings for the first supported model connection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import hashlib
import json
import math
import os
import shutil
from pathlib import Path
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
    """User-editable connection settings plus fixed DeepSeek limits."""

    api_format: str = "openai"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    reasoning_effort: str = "high"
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
        if self.model != "deepseek-flash":
            raise SettingsError("model is not supported")
        if self.reasoning_effort not in {"none", "low", "high", "max"}:
            raise SettingsError("reasoning effort is not supported")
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
        object.__setattr__(self, "base_url", _normalize_base_url(self.base_url))

    @property
    def context_window(self) -> int:
        return 1_048_576

    def connection_signature(self, key_revision: int) -> str:
        """Identify a tested connection without exposing its API key."""

        fields = (
            self.api_format,
            self.base_url,
            self.model,
            self.reasoning_effort,
            str(key_revision),
        )
        return hashlib.sha256("\0".join(fields).encode("utf-8")).hexdigest()


def read_settings(path: Path) -> ModelSettings:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise SettingsError("配置必须是 JSON 对象")
        legacy = "provider" in value
        if legacy:
            if value.pop("provider") != "deepseek":
                raise SettingsError("旧配置中的供应商不受支持")
            value.setdefault("api_format", "openai")
        if not set(asdict(ModelSettings())).issubset(value):
            raise SettingsError("缺少必要配置字段")
        settings = ModelSettings(**value)
    except (ValueError, TypeError) as error:
        raise SettingsError(f"配置文件 {path} 无效：{error}") from error
    if legacy:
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

