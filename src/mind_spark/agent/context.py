"""Build one model context and compress only when the window requires it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from copy import deepcopy
import json
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Protocol

from mind_spark.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    SEARCH_TOOL,
    provider_retry_delay,
    provider_error_details,
)
from mind_spark.agent.prompts import SYSTEM_PROMPT
from mind_spark.llm.client import ModelRequestCancelled, SummaryResult
from mind_spark.retrieval.search import (
    CorpusFragment,
    RetrievalError,
    load_fragments,
    read_corpus_digest,
)
from mind_spark.storage.conversations import StoredMessage


class ContextTooLongError(RuntimeError):
    """Raised when necessary context cannot fit without silent data loss."""

    def __init__(
        self,
        message: str,
        *,
        summary_attempts: Sequence[SummaryAttempt] = (),
    ) -> None:
        super().__init__(message)
        self.summary_attempts = tuple(summary_attempts)


@dataclass(frozen=True, slots=True)
class SummaryAttempt:
    request: dict[str, Any]
    attempt: int
    elapsed_ms: int
    response: SummaryResult | None = None
    error_type: str | None = None
    details: dict[str, Any] | None = None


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
        attempts: Sequence[SummaryAttempt] = (),
        cancelled: bool = False,
        control_code: AgentErrorCode | None = None,
    ) -> None:
        super().__init__(f"conversation summary failed ({error_type})")
        self.request = deepcopy(request)
        self.error_type = error_type
        self.elapsed_ms = elapsed_ms
        self.details = dict(details or {"error_type": error_type})
        self.response = response
        self.attempts = tuple(attempts)
        self.cancelled = cancelled
        self.control_code = control_code


class Summarizer(Protocol):
    def summarize(
        self,
        messages: list[dict[str, Any]],
    ) -> SummaryResult: ...

    def count_stream_input(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
    ) -> int: ...

    def count_summary_input(
        self,
        messages: Sequence[dict[str, Any]],
    ) -> int: ...


SUMMARY_SYSTEM_PROMPT = (
    "请把以下较早对话压缩成简明摘要，只保留用户要求、已有结论和尚未解决的"
    "问题。只有用户消息、没有最终回答的请求必须标明尚未解决。"
    "不要写材料编号，也不要把摘要说成原始材料。"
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
    input_tokens: int
    summary_attempts: tuple[SummaryAttempt, ...] = ()


class ContextBuilder:
    def __init__(
        self,
        index_path: Path,
        summarizer: Summarizer,
        *,
        context_window: int = 1_048_576,
        max_output_tokens: int = 8192,
        summary_max_output_tokens: int = 4096,
        max_auto_retries: int = 5,
        system_prompt: str = SYSTEM_PROMPT,
        tools: Sequence[dict[str, Any]] = (SEARCH_TOOL,),
        clock: Callable[[], float] = monotonic,
        corpus_digest_reader: Callable[[Path], str] = read_corpus_digest,
        fragment_loader: Callable[
            [Path, Sequence[str]], dict[str, CorpusFragment]
        ] = load_fragments,
        redact_values: Sequence[str] = (),
        retry_waiter: Callable[[float], bool] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        check_run_limits: Callable[[], None] | None = None,
    ) -> None:
        if context_window <= max_output_tokens:
            raise ValueError("context window must leave room for input")
        self._index_path = index_path
        self._summarizer = summarizer
        self._context_window = context_window
        self._max_output_tokens = max_output_tokens
        self._summary_max_output_tokens = summary_max_output_tokens
        self._max_auto_retries = max_auto_retries
        self._system_prompt = system_prompt
        self._tools = tuple(tools)
        self._clock = clock
        self._read_digest = corpus_digest_reader
        self._load_fragments = fragment_loader
        self._redact_values = tuple(value for value in redact_values if value)
        self._retry_waiter = retry_waiter or self._default_retry_wait
        self._is_cancelled = is_cancelled or (lambda: False)
        self._check_run_limits = check_run_limits or (lambda: None)

    @staticmethod
    def _default_retry_wait(seconds: float) -> bool:
        sleep(seconds)
        return False

    def _count_stream_input(
        self,
        messages: Sequence[dict[str, Any]],
    ) -> int:
        try:
            return self._summarizer.count_stream_input(messages, self._tools)
        except Exception as error:
            raise ContextTooLongError(
                "model input token counting failed"
            ) from error

    def _count_summary_input(
        self,
        messages: Sequence[dict[str, Any]],
    ) -> int:
        try:
            return self._summarizer.count_summary_input(messages)
        except Exception as error:
            raise ContextTooLongError(
                "summary request token counting failed"
            ) from error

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
        pending_messages: Sequence[dict[str, Any]],
        summary: ConversationSummary | None,
    ) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": self._system_prompt},
            *self._summary_message(summary),
            *(message.api_message for message in history),
            *pending_messages,
        ]

    def build(
        self,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None = None,
    ) -> ContextPlan:
        return self.build_for_request(
            history,
            (current_user_message,),
            summary,
        )

    def build_for_request(
        self,
        history: Sequence[StoredMessage],
        pending_messages: Sequence[dict[str, Any]],
        summary: ConversationSummary | None = None,
    ) -> ContextPlan:
        active_history = [
            message
            for message in history
            if summary is None or message.sequence > summary.through_sequence
        ]
        active_history, visible = self._valid_history(active_history)
        messages = self._messages(active_history, pending_messages, summary)
        available_input = self._context_window - self._max_output_tokens
        trigger = int(self._context_window * 0.75)
        target = int(self._context_window * 0.60)
        input_tokens = self._count_stream_input(messages)
        if input_tokens < trigger:
            if input_tokens > available_input:
                raise ContextTooLongError(
                    "necessary context exceeds the model input limit"
                )
            return ContextPlan(tuple(messages), visible, None, input_tokens)

        turns = self._turns(active_history)
        last_completed = -1
        for index, turn in enumerate(turns):
            if any(message.kind == "assistant_final" for message in turn):
                last_completed = index
        protected_start = (
            last_completed if last_completed >= 0 else max(len(turns) - 1, 0)
        )
        candidates = turns[:protected_start]
        if not candidates:
            raise ContextTooLongError(
                "necessary context is too long; ask the user to shorten the question"
            )

        removed: list[StoredMessage] = []
        remaining = list(active_history)
        summary_max_tokens = self._summary_max_output_tokens
        for turn in candidates:
            removed.extend(turn)
            removed_ids = {message.id for message in removed}
            remaining = [
                message for message in active_history if message.id not in removed_ids
            ]
            without_new_summary = self._messages(
                remaining, pending_messages, summary
            )
            if (
                self._count_stream_input(without_new_summary)
                <= max(target - summary_max_tokens, 0)
            ):
                break
        else:
            without_new_summary = self._messages(
                remaining, pending_messages, summary
            )
        if (
            self._count_stream_input(without_new_summary)
            > max(target - summary_max_tokens, 0)
        ):
            raise ContextTooLongError(
                "necessary recent context is too long; ask the user to shorten the question"
            )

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
        requested_summary_output = summary_request_payload.get(
            "max_tokens", summary_max_tokens
        )
        if (
            not isinstance(requested_summary_output, int)
            or requested_summary_output < 0
        ):
            requested_summary_output = summary_max_tokens
        if (
            self._count_summary_input(summary_request)
            + requested_summary_output
            > self._context_window
        ):
            raise ContextTooLongError(
                "summary request exceeds the model context window"
            )
        summary_attempts: list[SummaryAttempt] = []
        summary_result: SummaryResult | None = None
        for attempt in range(1, self._max_auto_retries + 2):
            try:
                self._check_run_limits()
            except AgentRunError as error:
                raise SummaryCallError(
                    summary_request_payload, error.details.get("error_type", "RunStopped"),
                    0, error.details, attempts=summary_attempts,
                    cancelled=error.cancelled, control_code=error.code,
                ) from error
            summary_started = self._clock()
            try:
                summary_result = self._summarizer.summarize(summary_request)
            except Exception as error:
                elapsed_ms = int((self._clock() - summary_started) * 1000)
                if (
                    self._is_cancelled()
                    or isinstance(error, ModelRequestCancelled)
                ):
                    # Keep the request; the terminal cancellation records its outcome.
                    summary_attempts.append(
                        SummaryAttempt(
                            deepcopy(summary_request_payload), attempt, elapsed_ms,
                        )
                    )
                    cancelled_details = {"error_type": "CancelledError"}
                    raise SummaryCallError(
                        summary_request_payload,
                        "CancelledError",
                        elapsed_ms,
                        cancelled_details,
                        attempts=summary_attempts,
                        cancelled=True,
                    ) from error
                details = provider_error_details(error, self._redact_values)
                summary_attempts.append(
                    SummaryAttempt(
                        deepcopy(summary_request_payload),
                        attempt,
                        elapsed_ms,
                        error_type=type(error).__name__,
                        details=details,
                    )
                )
                delay = provider_retry_delay(details, attempt, self._max_auto_retries)
                if delay is None:
                    raise SummaryCallError(
                        summary_request_payload,
                        type(error).__name__,
                        elapsed_ms,
                        details,
                        attempts=summary_attempts,
                    ) from error
                if self._retry_waiter(delay) or self._is_cancelled():
                    cancelled_details = {"error_type": "CancelledError"}
                    raise SummaryCallError(
                        summary_request_payload,
                        "CancelledError",
                        elapsed_ms,
                        cancelled_details,
                        attempts=summary_attempts,
                        cancelled=True,
                    ) from error
                continue
            summary_attempts.append(
                SummaryAttempt(
                    deepcopy(summary_request_payload),
                    attempt,
                    summary_result.elapsed_ms,
                    response=summary_result,
                )
            )
            break
        assert summary_result is not None
        if summary_result.finish_reason != "stop" or summary_result.tool_calls:
            invalid_details = {
                "source": "model_response",
                "finish_reason": summary_result.finish_reason,
                "tool_calls": list(summary_result.tool_calls),
            }
            summary_attempts[-1] = SummaryAttempt(
                summary_attempts[-1].request,
                summary_attempts[-1].attempt,
                summary_attempts[-1].elapsed_ms,
                response=summary_result,
                error_type="InvalidSummaryResponse",
                details=invalid_details,
            )
            raise SummaryCallError(
                summary_request_payload,
                "InvalidSummaryResponse",
                summary_result.elapsed_ms,
                invalid_details,
                response=summary_result,
                attempts=summary_attempts,
            )
        new_summary_text = summary_result.content.strip()
        if not new_summary_text:
            raise ContextTooLongError(
                "conversation summary was empty",
                summary_attempts=summary_attempts,
            )
        new_summary = ConversationSummary(
            new_summary_text,
            max(message.sequence for message in removed),
        )
        final_messages = self._messages(
            remaining, pending_messages, new_summary
        )
        final_tokens = self._count_stream_input(final_messages)
        if final_tokens > target or final_tokens > available_input:
            raise ContextTooLongError(
                "necessary context is still too long; ask the user to shorten the question",
                summary_attempts=summary_attempts,
            )
        remaining_ids = {message.id for message in remaining}
        final_visible: dict[str, CorpusFragment] = {}
        if remaining_ids:
            _valid_remaining, final_visible = self._valid_history(remaining)
        return ContextPlan(
            messages=tuple(final_messages),
            visible_fragments=final_visible,
            summary_update=new_summary,
            input_tokens=final_tokens,
            summary_attempts=tuple(summary_attempts),
        )
