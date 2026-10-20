"""Count DeepSeek V4.1 input tokens with the bundled official prompt format."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

from tokenizers import Tokenizer

from persona_atlas.llm.deepseek_v41.encoding import encode_messages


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

    def count_request(self, request: Mapping[str, Any]) -> int:
        messages_value = request.get("messages")
        if not isinstance(messages_value, (list, tuple)) or not messages_value:
            raise ValueError("request messages must be a non-empty sequence")
        messages = deepcopy(list(messages_value))
        if not isinstance(messages[0], dict):
            raise ValueError("request messages must contain objects")
        tools = request.get("tools")
        if tools:
            messages[0]["tools"] = deepcopy(tools)
        response_format = request.get("response_format")
        if response_format:
            messages[0]["response_format"] = deepcopy(response_format)
        thinking_mode = self._thinking_mode(request)
        reasoning_effort = (
            request.get("reasoning_effort") if thinking_mode == "thinking" else None
        )
        rendered = encode_messages(
            messages,
            thinking_mode=thinking_mode,
            reasoning_effort=reasoning_effort,
        )
        return len(
            self._tokenizer.encode(rendered, add_special_tokens=False).ids
        )
