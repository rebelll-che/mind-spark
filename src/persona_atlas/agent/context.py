"""Build one model context and compress only when the window requires it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Protocol

from persona_atlas.agent.runner import SYSTEM_PROMPT
from persona_atlas.retrieval.search import (
    CorpusFragment,
    RetrievalError,
    load_fragments,
    read_corpus_digest,
)
from persona_atlas.storage.conversations import StoredMessage


_FRAGMENT_ID = re.compile(r"frag_[0-9a-f]{16}")


class ContextTooLongError(RuntimeError):
    """Raised when necessary context cannot fit without silent data loss."""


class Summarizer(Protocol):
    def summarize(
        self,
        messages: list[dict[str, Any]],
    ) -> str: ...


SUMMARY_SYSTEM_PROMPT = (
    "请把以下较早对话压缩成简明摘要，只保留用户要求、已有结论和尚未解决的"
    "问题。不要写材料编号，也不要把摘要说成原始材料。"
)


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    content: str
    through_sequence: int


@dataclass(frozen=True, slots=True)
class ContextPlan:
    messages: tuple[dict[str, Any], ...]
    visible_fragments: dict[str, CorpusFragment]
    summary_update: ConversationSummary | None
    estimated_bytes: int
    summary_request: tuple[dict[str, Any], ...] | None = None


def estimate_context_bytes(messages: Sequence[dict[str, Any]]) -> int:
    """Conservatively use UTF-8 bytes as the input token estimate."""

    return len(
        json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    )


class ContextBuilder:
    def __init__(
        self,
        index_path: Path,
        summarizer: Summarizer,
        *,
        context_window: int = 1_000_000,
        max_output_tokens: int = 8192,
        system_prompt: str = SYSTEM_PROMPT,
        corpus_digest_reader: Callable[[Path], str] = read_corpus_digest,
        fragment_loader: Callable[
            [Path, Sequence[str]], dict[str, CorpusFragment]
        ] = load_fragments,
    ) -> None:
        if context_window <= max_output_tokens:
            raise ValueError("context window must leave room for input")
        self._index_path = index_path
        self._summarizer = summarizer
        self._context_window = context_window
        self._max_output_tokens = max_output_tokens
        self._system_prompt = system_prompt
        self._read_digest = corpus_digest_reader
        self._load_fragments = fragment_loader

    @staticmethod
    def _summary_message(summary: ConversationSummary | None) -> list[dict[str, str]]:
        if summary is None:
            return []
        return [
            {
                "role": "system",
                "content": f"此前会话摘要：\n{summary.content}",
            }
        ]

    def _tool_pair_fragments(
        self,
        assistant: StoredMessage,
        tool: StoredMessage,
        current_digest: str,
    ) -> dict[str, CorpusFragment] | None:
        calls = assistant.api_message.get("tool_calls")
        if not isinstance(calls, list) or len(calls) != 1:
            return None
        call = calls[0]
        if not isinstance(call, dict):
            return None
        function = call.get("function")
        call_id = call.get("id")
        if (
            not isinstance(function, dict)
            or function.get("name") != "search_corpus"
            or not isinstance(call_id, str)
            or tool.api_message.get("tool_call_id") != call_id
        ):
            return None
        content = tool.api_message.get("content")
        if not isinstance(content, str):
            return None
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or payload.get("corpus_digest") != current_digest:
            return None
        fragment_values = payload.get("fragments")
        if not isinstance(fragment_values, list):
            return None
        identifiers: list[str] = []
        for value in fragment_values:
            if not isinstance(value, dict) or not isinstance(
                value.get("fragment_id"), str
            ):
                return None
            identifiers.append(value["fragment_id"])
        loaded = self._load_fragments(self._index_path, identifiers)
        if set(loaded) != set(identifiers):
            return None
        return loaded

    def _valid_history(
        self,
        history: Sequence[StoredMessage],
    ) -> tuple[list[StoredMessage], dict[str, CorpusFragment]]:
        current_digest: str | None = None
        valid: list[StoredMessage] = []
        visible: dict[str, CorpusFragment] = {}
        index = 0
        while index < len(history):
            message = history[index]
            if message.kind == "assistant_tool":
                if index + 1 >= len(history) or history[index + 1].kind != "tool":
                    index += 1
                    continue
                tool = history[index + 1]
                if current_digest is None:
                    try:
                        current_digest = self._read_digest(self._index_path)
                    except RetrievalError:
                        current_digest = ""
                fragments = (
                    self._tool_pair_fragments(message, tool, current_digest)
                    if current_digest
                    else None
                )
                if fragments is not None:
                    valid.extend((message, tool))
                    visible.update(fragments)
                index += 2
                continue
            if message.kind == "tool":
                index += 1
                continue
            valid.append(message)
            index += 1
        return valid, visible

    @staticmethod
    def _turns(history: Sequence[StoredMessage]) -> list[list[StoredMessage]]:
        turns: list[list[StoredMessage]] = []
        for message in history:
            if message.kind == "user":
                turns.append([message])
            elif turns:
                turns[-1].append(message)
        return turns

    def _messages(
        self,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None,
    ) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": self._system_prompt},
            *self._summary_message(summary),
            *(message.api_message for message in history),
            current_user_message,
        ]

    def build(
        self,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None = None,
    ) -> ContextPlan:
        active_history = [
            message
            for message in history
            if summary is None or message.sequence > summary.through_sequence
        ]
        active_history, visible = self._valid_history(active_history)
        messages = self._messages(active_history, current_user_message, summary)
        available_input = self._context_window - self._max_output_tokens
        trigger = int(available_input * 0.8)
        target = int(available_input * 0.6)
        estimated = estimate_context_bytes(messages)
        if estimated < trigger:
            return ContextPlan(tuple(messages), visible, None, estimated)

        turns = self._turns(active_history)
        candidates: list[list[StoredMessage]] = []
        for turn in turns[:-1]:
            if not turn or turn[-1].kind != "assistant_final":
                break
            candidates.append(turn)
        if not candidates:
            raise ContextTooLongError(
                "necessary context is too long; ask the user to shorten the question"
            )

        removed: list[StoredMessage] = []
        remaining = list(active_history)
        for turn in candidates:
            removed.extend(turn)
            removed_ids = {message.id for message in removed}
            remaining = [
                message for message in active_history if message.id not in removed_ids
            ]
            without_new_summary = self._messages(
                remaining, current_user_message, summary
            )
            if estimate_context_bytes(without_new_summary) <= target:
                break

        summary_request: list[dict[str, Any]] = [
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT}
        ]
        if summary is not None:
            summary_request.append(
                {
                    "role": "system",
                    "content": f"此前已有摘要：\n{summary.content}",
                }
            )
        summary_request.extend(message.api_message for message in removed)
        new_summary_text = self._summarizer.summarize(summary_request).strip()
        if not new_summary_text:
            raise ContextTooLongError("conversation summary was empty")
        if _FRAGMENT_ID.search(new_summary_text):
            raise ContextTooLongError(
                "conversation summary contains an internal identifier"
            )
        new_summary = ConversationSummary(
            new_summary_text,
            max(message.sequence for message in removed),
        )
        final_messages = self._messages(
            remaining, current_user_message, new_summary
        )
        final_estimate = estimate_context_bytes(final_messages)
        if final_estimate >= trigger:
            raise ContextTooLongError(
                "necessary context is still too long; ask the user to shorten the question"
            )
        remaining_ids = {message.id for message in remaining}
        final_visible: dict[str, CorpusFragment] = {}
        if remaining_ids:
            _valid_remaining, final_visible = self._valid_history(remaining)
        return ContextPlan(
            tuple(final_messages),
            final_visible,
            new_summary,
            final_estimate,
            tuple(summary_request),
        )
