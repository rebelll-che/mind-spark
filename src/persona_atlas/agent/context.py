"""Build one model context and compress only when the window requires it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from copy import deepcopy
import json
from pathlib import Path
import re
from time import monotonic
from typing import Any, Protocol

from persona_atlas.agent.runner import (
    SEARCH_TOOL,
    SYSTEM_PROMPT,
    provider_error_details,
)
from persona_atlas.llm.client import SummaryResult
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


class SummaryCallError(RuntimeError):
    """Carry a safe summary failure and the request needed for Trace."""

    def __init__(
        self,
        request: dict[str, Any],
        error_type: str,
        elapsed_ms: int,
        details: dict[str, Any] | None = None,
        *,
        response: SummaryResult | None = None,
    ) -> None:
        super().__init__(f"conversation summary failed ({error_type})")
        self.request = deepcopy(request)
        self.error_type = error_type
        self.elapsed_ms = elapsed_ms
        self.details = dict(details or {"error_type": error_type})
        self.response = response


class Summarizer(Protocol):
    def summarize(
        self,
        messages: list[dict[str, Any]],
    ) -> SummaryResult: ...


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
    summary_request: dict[str, Any] | None = None
    summary_response: SummaryResult | None = None


def estimate_context_bytes(
    messages: Sequence[dict[str, Any]],
    tools: Sequence[dict[str, Any]] = (),
) -> int:
    """Conservatively use UTF-8 bytes as the input token estimate."""

    return len(
        json.dumps(
            {"messages": messages, "tools": tools},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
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
        tools: Sequence[dict[str, Any]] = (SEARCH_TOOL,),
        clock: Callable[[], float] = monotonic,
        corpus_digest_reader: Callable[[Path], str] = read_corpus_digest,
        fragment_loader: Callable[
            [Path, Sequence[str]], dict[str, CorpusFragment]
        ] = load_fragments,
        redact_values: Sequence[str] = (),
    ) -> None:
        if context_window <= max_output_tokens:
            raise ValueError("context window must leave room for input")
        self._index_path = index_path
        self._summarizer = summarizer
        self._context_window = context_window
        self._max_output_tokens = max_output_tokens
        self._system_prompt = system_prompt
        self._tools = tuple(tools)
        self._clock = clock
        self._read_digest = corpus_digest_reader
        self._load_fragments = fragment_loader
        self._redact_values = tuple(value for value in redact_values if value)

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

    def _tool_group_fragments(
        self,
        assistant: StoredMessage,
        tools: Sequence[StoredMessage],
        current_digest: str,
    ) -> dict[str, CorpusFragment] | None:
        calls = assistant.api_message.get("tool_calls")
        if (
            not isinstance(calls, list)
            or not calls
            or len(calls) != len(tools)
        ):
            return None
        call_ids: set[str] = set()
        identifiers: list[str] = []
        for call, tool in zip(calls, tools, strict=True):
            if not isinstance(call, dict):
                return None
            function = call.get("function")
            call_id = call.get("id")
            if (
                not isinstance(function, dict)
                or function.get("name") != "search_corpus"
                or not isinstance(call_id, str)
                or not call_id
                or call_id in call_ids
                or tool.api_message.get("tool_call_id") != call_id
            ):
                return None
            call_ids.add(call_id)
            content = tool.api_message.get("content")
            if not isinstance(content, str):
                return None
            try:
                payload = json.loads(content)
            except json.JSONDecodeError:
                return None
            if not isinstance(payload, dict):
                return None
            if tool.metadata.get("corpus_digest") != current_digest:
                return None
            fragment_values = payload.get("fragments")
            if not isinstance(fragment_values, list):
                return None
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
                calls = message.api_message.get("tool_calls")
                call_count = len(calls) if isinstance(calls, list) else 0
                tools = list(history[index + 1 : index + 1 + call_count])
                if (
                    call_count < 1
                    or len(tools) != call_count
                    or any(tool.kind != "tool" for tool in tools)
                ):
                    index += 1
                    continue
                if current_digest is None:
                    try:
                        current_digest = self._read_digest(self._index_path)
                    except RetrievalError:
                        current_digest = ""
                fragments = (
                    self._tool_group_fragments(message, tools, current_digest)
                    if current_digest
                    else None
                )
                if fragments is not None:
                    valid.append(message)
                    valid.extend(tools)
                    visible.update(fragments)
                index += 1 + call_count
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
        summary_reserve = min(16_384, int(available_input * 0.05))
        estimated = estimate_context_bytes(messages, self._tools)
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
            if (
                estimate_context_bytes(without_new_summary, self._tools)
                <= target - summary_reserve
            ):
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
        request_builder = getattr(self._summarizer, "build_summary_request", None)
        if callable(request_builder):
            summary_request_payload = request_builder(summary_request)
        else:
            summary_request_payload = {"messages": deepcopy(summary_request)}
        summary_started = self._clock()
        try:
            summary_result = self._summarizer.summarize(summary_request)
        except Exception as error:
            elapsed_ms = int((self._clock() - summary_started) * 1000)
            raise SummaryCallError(
                summary_request_payload,
                type(error).__name__,
                elapsed_ms,
                provider_error_details(error, self._redact_values),
            ) from error
        if summary_result.finish_reason != "stop" or summary_result.tool_calls:
            raise SummaryCallError(
                summary_request_payload,
                "InvalidSummaryResponse",
                summary_result.elapsed_ms,
                {
                    "source": "model_response",
                    "finish_reason": summary_result.finish_reason,
                    "tool_calls": list(summary_result.tool_calls),
                },
                response=summary_result,
            )
        new_summary_text = summary_result.content.strip()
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
        final_estimate = estimate_context_bytes(final_messages, self._tools)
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
            summary_request_payload,
            summary_result,
        )
