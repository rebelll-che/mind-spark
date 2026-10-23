"""Join context preparation and the Agent loop into one saveable turn."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from persona_atlas.agent.context import (
    ContextTooLongError,
    ConversationSummary,
    SummaryAttempt,
    SummaryCallError,
)
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    AgentRunner,
    PreparedAgentRequest,
    TraceEvent,
    TraceKind,
)
from persona_atlas.storage.conversations import StoredMessage
from persona_atlas.retrieval.search import RetrievalError


class ContextPreparer(Protocol):
    def build(
        self,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None = None,
    ): ...

    def build_for_request(
        self,
        history: Sequence[StoredMessage],
        pending_messages: Sequence[dict[str, Any]],
        summary: ConversationSummary | None = None,
    ): ...


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    response: FinalResponse
    api_messages: tuple[dict[str, Any], ...]
    message_metadata: tuple[dict[str, Any], ...]
    summary_update: ConversationSummary | None
    trace: tuple[TraceEvent, ...]


class AgentTurnError(RuntimeError):
    def __init__(
        self,
        message: str,
        trace: Sequence[TraceEvent],
        summary_update: ConversationSummary | None,
        *,
        code: AgentErrorCode = AgentErrorCode.UNEXPECTED_ERROR,
        details: dict[str, Any] | None = None,
        cancelled: bool = False,
    ) -> None:
        super().__init__(message)
        self.trace = tuple(trace)
        self.summary_update = summary_update
        self.code = AgentErrorCode(code)
        self.details = dict(details or {})
        self.cancelled = cancelled


def _append_event(
    events: list[TraceEvent],
    kind: TraceKind,
    payload: dict[str, Any],
    elapsed_ms: int = 0,
    duration_seconds: float | None = None,
) -> None:
    events.append(
        TraceEvent(
            len(events),
            kind,
            elapsed_ms,
            payload,
            duration_seconds=duration_seconds,
        )
    )


def _append_summary_attempt(
    events: list[TraceEvent],
    attempt: SummaryAttempt,
) -> None:
    _append_event(
        events,
        TraceKind.MODEL_REQUEST,
        {
            "purpose": "context_compression",
            "attempt": attempt.attempt,
            "request": attempt.request,
        },
    )
    if attempt.response is not None:
        _append_event(
            events,
            TraceKind.MODEL_RESPONSE,
            {
                "purpose": "context_compression",
                "content": attempt.response.content,
                "response_id": attempt.response.response_id,
                "model": attempt.response.model,
                "reasoning_content": attempt.response.reasoning_content,
                "tool_calls": list(attempt.response.tool_calls),
                "finish_reason": attempt.response.finish_reason,
                "usage": (
                    asdict(attempt.response.usage)
                    if attempt.response.usage
                    else None
                ),
                "completed": attempt.error_type is None,
                "error_type": attempt.error_type,
            },
            attempt.response.elapsed_ms,
            attempt.response.elapsed_ms / 1000,
        )
    if attempt.error_type is not None:
        _append_event(
            events,
            TraceKind.ERROR,
            {
                "stage": "context_compression",
                "code": AgentErrorCode.PROVIDER_ERROR.value,
                "message": f"conversation summary failed ({attempt.error_type})",
                "details": dict(attempt.details or {}),
            },
            attempt.elapsed_ms,
            (
                attempt.elapsed_ms / 1000
                if attempt.response is None
                else None
            ),
        )


def _context_run_error(error: Exception) -> AgentRunError:
    trace: list[TraceEvent] = []
    if isinstance(error, SummaryCallError):
        code = error.control_code or (AgentErrorCode.CANCELLED if error.cancelled else AgentErrorCode.PROVIDER_ERROR)
        if error.attempts:
            for attempt in error.attempts:
                _append_summary_attempt(trace, attempt)
            if error.cancelled or error.control_code is not None:
                last_attempt = error.attempts[-1]
                cancelled_request = (
                    last_attempt.response is None and last_attempt.error_type is None
                )
                _append_event(
                    trace,
                    TraceKind.ERROR,
                    {
                        "stage": "context_compression",
                        "code": code.value,
                        "message": ("conversation summary cancelled" if error.cancelled
                                    else "conversation summary stopped by run control"),
                        "details": error.details,
                    },
                    elapsed_ms=error.elapsed_ms if cancelled_request else 0,
                    duration_seconds=error.elapsed_ms / 1000 if cancelled_request else None,
                )
        elif error.response is not None:
            _append_summary_attempt(
                trace,
                SummaryAttempt(
                    error.request,
                    1,
                    error.elapsed_ms,
                    response=error.response,
                    error_type=error.error_type,
                    details=error.details,
                ),
            )
        else:
            _append_event(
                trace,
                TraceKind.MODEL_REQUEST,
                {
                    "purpose": "context_compression",
                    "attempt": 1,
                    "request": error.request,
                },
            )
            _append_event(
                trace,
                TraceKind.ERROR,
                {
                    "stage": "context_compression",
                    "code": code.value,
                    "message": str(error),
                    "details": error.details,
                },
                error.elapsed_ms,
                error.elapsed_ms / 1000,
            )
        return AgentRunError(
            str(error),
            trace,
            code=code,
            details=error.details,
            cancelled=error.cancelled,
        )
    if isinstance(error, ContextTooLongError):
        for attempt in error.summary_attempts:
            _append_summary_attempt(trace, attempt)
        details = {
            "error_type": type(error).__name__,
            "message": str(error),
        }
        message = "context preparation failed"
        code = AgentErrorCode.CONTEXT_ERROR
    elif isinstance(error, RetrievalError):
        details = {
            "error_type": type(error).__name__,
            "message": str(error),
        }
        message = "material context could not be prepared"
        code = AgentErrorCode.MATERIAL_ERROR
    else:
        details = {
            "error_type": type(error).__name__,
            "message": str(error),
        }
        message = "unexpected context preparation failure"
        code = AgentErrorCode.UNEXPECTED_ERROR
    _append_event(
        trace,
        TraceKind.ERROR,
        {
            "stage": "context_preparation",
            "code": code.value,
            "message": message,
            "details": details,
        },
    )
    return AgentRunError(message, trace, code=code, details=details)


class AgentTurn:
    """Produce data that the UI thread can save in one short transaction."""

    def __init__(
        self,
        context_builder: ContextPreparer,
        runner: AgentRunner,
    ) -> None:
        self._context_builder = context_builder
        self._runner = runner

    def execute(
        self,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None = None,
    ) -> AgentTurnResult:
        trace: list[TraceEvent] = []
        begin_run = getattr(self._runner, "begin_run", None)
        if callable(begin_run):
            begin_run()
        try:
            plan = self._context_builder.build(
                history,
                current_user_message,
                summary,
            )
        except Exception as error:
            run_error = _context_run_error(error)
            raise AgentTurnError(
                str(run_error),
                run_error.trace,
                None,
                code=run_error.code,
                details=run_error.details,
                cancelled=run_error.cancelled,
            ) from error

        if plan.summary_attempts and plan.summary_update is not None:
            for attempt in plan.summary_attempts:
                _append_summary_attempt(trace, attempt)
            _append_event(
                trace,
                TraceKind.CONTEXT_COMPRESSED,
                {"through_sequence": plan.summary_update.through_sequence},
            )

        latest_summary_update = plan.summary_update
        current_summary = plan.summary_update or summary
        build_for_request = getattr(
            self._context_builder,
            "build_for_request",
            None,
        )
        prepare_request = None
        if callable(build_for_request):

            def prepare_request(
                pending_messages: Sequence[dict[str, Any]],
            ) -> PreparedAgentRequest:
                nonlocal current_summary, latest_summary_update
                preparation_trace: list[TraceEvent] = []
                try:
                    next_plan = build_for_request(
                        history,
                        pending_messages,
                        current_summary,
                    )
                except Exception as error:
                    raise _context_run_error(error) from error

                if (
                    next_plan.summary_attempts
                    and next_plan.summary_update is not None
                ):
                    for attempt in next_plan.summary_attempts:
                        _append_summary_attempt(preparation_trace, attempt)
                    _append_event(
                        preparation_trace,
                        TraceKind.CONTEXT_COMPRESSED,
                        {
                            "through_sequence": (
                                next_plan.summary_update.through_sequence
                            )
                        },
                    )
                    current_summary = next_plan.summary_update
                    latest_summary_update = next_plan.summary_update
                return PreparedAgentRequest(
                    messages=next_plan.messages,
                    visible_fragments=next_plan.visible_fragments,
                    input_tokens=next_plan.input_tokens,
                    trace=tuple(preparation_trace),
                )

        try:
            runner_arguments = {
                "visible_fragments": plan.visible_fragments,
            }
            if prepare_request is not None:
                runner_arguments["prepare_request"] = prepare_request
            result = self._runner.run(plan.messages, **runner_arguments)
        except AgentRunError as error:
            for event in error.trace:
                _append_event(
                    trace,
                    event.kind,
                    event.payload,
                    event.elapsed_ms,
                    event.duration_seconds,
                )
            raise AgentTurnError(
                str(error),
                trace,
                latest_summary_update,
                code=error.code,
                details=error.details,
                cancelled=error.cancelled,
            ) from error

        for event in result.trace:
            _append_event(
                trace,
                event.kind,
                event.payload,
                event.elapsed_ms,
                event.duration_seconds,
            )
        new_messages = result.messages[len(plan.messages) :]
        new_metadata = result.message_metadata[len(plan.messages) :]
        return AgentTurnResult(
            response=result.response,
            api_messages=new_messages,
            message_metadata=new_metadata,
            summary_update=latest_summary_update,
            trace=tuple(trace),
        )
