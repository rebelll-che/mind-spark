"""Validated settings for the first supported model connection."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from urllib.parse import urlsplit, urlunsplit


class SettingsError(ValueError):
    """Raised when a model setting is not supported or is unsafe."""


def _normalize_base_url(value: str) -> str:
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

    provider: str = "deepseek"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    reasoning_effort: str = "high"
    max_agent_iterations: int = 10
    enabled: bool = False

    def __post_init__(self) -> None:
        if self.provider != "deepseek":
            raise SettingsError("provider is not supported")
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
        object.__setattr__(self, "base_url", _normalize_base_url(self.base_url))

    @property
    def context_window(self) -> int:
        return 1_000_000

    @property
    def max_output_tokens(self) -> int:
        return 8192

    def connection_signature(self, key_revision: int) -> str:
        """Identify a tested connection without exposing its API key."""

        fields = (
            self.provider,
            self.base_url,
            self.model,
            self.reasoning_effort,
            str(key_revision),
        )
        return hashlib.sha256("\0".join(fields).encode("utf-8")).hexdigest()

