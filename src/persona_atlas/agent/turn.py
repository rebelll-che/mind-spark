"""Join context preparation and the Agent loop into one saveable turn."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from persona_atlas.agent.context import (
    ContextTooLongError,
    ConversationSummary,
    SummaryCallError,
)
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    AgentRunner,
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
        try:
            plan = self._context_builder.build(
                history,
                current_user_message,
                summary,
            )
        except SummaryCallError as error:
            _append_event(
                trace,
                TraceKind.MODEL_REQUEST,
                {
                    "purpose": "context_compression",
                    "request": error.request,
                },
            )
            if error.response is not None:
                _append_event(
                    trace,
                    TraceKind.MODEL_RESPONSE,
                    {
                        "purpose": "context_compression",
                        "content": error.response.content,
                        "response_id": error.response.response_id,
                        "model": error.response.model,
                        "reasoning_content": error.response.reasoning_content,
                        "tool_calls": list(error.response.tool_calls),
                        "finish_reason": error.response.finish_reason,
                        "usage": (
                            asdict(error.response.usage)
                            if error.response.usage
                            else None
                        ),
                        "completed": False,
                        "error_type": error.error_type,
                    },
                    error.response.elapsed_ms,
                    error.response.elapsed_ms / 1000,
                )
            _append_event(
                trace,
                TraceKind.ERROR,
                {
                    "stage": "context_compression",
                    "code": AgentErrorCode.PROVIDER_ERROR.value,
                    "message": str(error),
                    "details": error.details,
                },
                error.elapsed_ms,
                error.elapsed_ms / 1000 if error.response is None else None,
            )
            raise AgentTurnError(
                str(error),
                trace,
                None,
                code=AgentErrorCode.PROVIDER_ERROR,
                details=error.details,
            ) from error
        except ContextTooLongError as error:
            _append_event(
                trace,
                TraceKind.ERROR,
                {
                    "stage": "context_preparation",
                    "code": AgentErrorCode.CONTEXT_ERROR.value,
                    "message": "context preparation failed",
                    "details": {
                        "error_type": type(error).__name__,
                        "message": str(error),
                    },
                },
            )
            raise AgentTurnError(
                "context preparation failed",
                trace,
                None,
                code=AgentErrorCode.CONTEXT_ERROR,
                details={
                    "error_type": type(error).__name__,
                    "message": str(error),
                },
            ) from error
        except RetrievalError as error:
            details = {
                "error_type": type(error).__name__,
                "message": str(error),
            }
            _append_event(
                trace,
                TraceKind.ERROR,
                {
                    "stage": "context_preparation",
                    "code": AgentErrorCode.MATERIAL_ERROR.value,
                    "message": "material context could not be prepared",
                    "details": details,
                },
            )
            raise AgentTurnError(
                "material context could not be prepared",
                trace,
                None,
                code=AgentErrorCode.MATERIAL_ERROR,
                details=details,
            ) from error
        except Exception as error:
            details = {
                "error_type": type(error).__name__,
                "message": str(error),
            }
            _append_event(
                trace,
                TraceKind.ERROR,
                {
                    "stage": "context_preparation",
                    "code": AgentErrorCode.UNEXPECTED_ERROR.value,
                    "message": "unexpected context preparation failure",
                    "details": details,
                },
            )
            raise AgentTurnError(
                "unexpected context preparation failure",
                trace,
                None,
                code=AgentErrorCode.UNEXPECTED_ERROR,
                details=details,
            ) from error

        if (
            plan.summary_request is not None
            and plan.summary_update is not None
            and plan.summary_response is not None
        ):
            _append_event(
                trace,
                TraceKind.MODEL_REQUEST,
                {
                    "purpose": "context_compression",
                    "request": plan.summary_request,
                },
            )
            _append_event(
                trace,
                TraceKind.MODEL_RESPONSE,
                {
                    "purpose": "context_compression",
                    "content": plan.summary_response.content,
                    "response_id": plan.summary_response.response_id,
                    "model": plan.summary_response.model,
                    "reasoning_content": plan.summary_response.reasoning_content,
                    "tool_calls": list(plan.summary_response.tool_calls),
                    "finish_reason": plan.summary_response.finish_reason,
                    "usage": (
                        asdict(plan.summary_response.usage)
                        if plan.summary_response.usage
                        else None
                    ),
                    "completed": True,
                    "error_type": None,
                },
                plan.summary_response.elapsed_ms,
                plan.summary_response.elapsed_ms / 1000,
            )
            _append_event(
                trace,
                TraceKind.CONTEXT_COMPRESSED,
                {"through_sequence": plan.summary_update.through_sequence},
            )

        try:
            result = self._runner.run(
                plan.messages,
                visible_fragments=plan.visible_fragments,
            )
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
                plan.summary_update,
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
            summary_update=plan.summary_update,
            trace=tuple(trace),
        )
