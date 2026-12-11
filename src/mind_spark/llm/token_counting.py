"""Count DeepSeek V4.1 input tokens with the bundled official prompt format."""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from tokenizers import Tokenizer

from mind_spark.llm.deepseek_v41.encoding import encode_messages


_FALLBACK_EFFORT_BUDGETS = {"minimal": 25, "medium": 65}


class DeepSeekV41TokenCounter:
    """Render one OpenAI-compatible request exactly before local tokenization."""

    def __init__(self, tokenizer: Tokenizer) -> None:
        self._tokenizer = tokenizer

    @classmethod
    @lru_cache(maxsize=1)
    def from_bundled_resources(cls) -> "DeepSeekV41TokenCounter":
        tokenizer_path = Path(__file__).with_name("deepseek_v41") / "tokenizer.json"
        return cls(Tokenizer.from_file(str(tokenizer_path)))

    @staticmethod
    def _thinking_mode(request: Mapping[str, Any]) -> str:
        extra_body = request.get("extra_body")
        if not isinstance(extra_body, Mapping):
            return "chat"
        thinking = extra_body.get("thinking")
        if not isinstance(thinking, Mapping):
            return "chat"
        return "thinking" if thinking.get("type") == "enabled" else "chat"

    @staticmethod
    def _normalize_effort(effort: Any) -> str | int | None:
        if effort is None or effort in {"low", "high", "max"}:
            return effort
        if type(effort) is int and 1 <= effort <= 100:
            return effort
        if isinstance(effort, str):
            return _FALLBACK_EFFORT_BUDGETS.get(effort, "high")
        return "high"

    def count_request(self, request: Mapping[str, Any]) -> int:
        messages_value = request.get("messages")
        if not isinstance(messages_value, (list, tuple)) or not messages_value:
            raise ValueError("request messages must be a non-empty sequence")
        if not isinstance(messages_value[0], Mapping):
            raise ValueError("request messages must contain objects")
        first = dict(messages_value[0])
        tools = request.get("tools")
        if tools:
            first["tools"] = tools
        response_format = request.get("response_format")
        if response_format:
            first["response_format"] = response_format
        messages = [first, *messages_value[1:]]
        thinking_mode = self._thinking_mode(request)
        reasoning_effort = (
            self._normalize_effort(request.get("reasoning_effort"))
            if thinking_mode == "thinking"
            else None
        )
        rendered = encode_messages(
            messages,
            thinking_mode=thinking_mode,
            reasoning_effort=reasoning_effort,
        )
        return len(
            self._tokenizer.encode(rendered, add_special_tokens=False).ids
        )
