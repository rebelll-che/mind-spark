"""Join context preparation and the Agent loop into one saveable turn."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from persona_atlas.agent.context import ConversationSummary
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentRunError,
    AgentRunner,
    TraceEvent,
)
from persona_atlas.storage.conversations import StoredMessage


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
    summary_update: ConversationSummary | None
    trace: tuple[TraceEvent, ...]


class AgentTurnError(RuntimeError):
    def __init__(
        self,
        message: str,
        trace: Sequence[TraceEvent],
        summary_update: ConversationSummary | None,
    ) -> None:
        super().__init__(message)
        self.trace = tuple(trace)
        self.summary_update = summary_update


def _append_event(
    events: list[TraceEvent],
    kind: str,
    payload: dict[str, Any],
    elapsed_ms: int = 0,
) -> None:
    events.append(TraceEvent(len(events), kind, elapsed_ms, payload))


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
        except Exception as error:
            _append_event(trace, "context_error", {"message": str(error)})
            raise AgentTurnError(str(error), trace, None) from error

        if plan.summary_request is not None and plan.summary_update is not None:
            _append_event(
                trace,
                "summary_request",
                {
                    "messages": list(plan.summary_request),
                    "tools": [],
                    "reasoning": "disabled",
                    "max_output_tokens": 4096,
                },
            )
            _append_event(
                trace,
                "summary_response",
                {"content": plan.summary_update.content},
            )
        _append_event(
            trace,
            "context_ready",
            {
                "estimated_bytes": plan.estimated_bytes,
                "compressed": plan.summary_update is not None,
                "visible_fragment_ids": list(plan.visible_fragments),
            },
        )

        try:
            result = self._runner.run(
                plan.messages,
                visible_fragments=plan.visible_fragments,
            )
        except AgentRunError as error:
            for event in error.trace:
                _append_event(trace, event.kind, event.payload, event.elapsed_ms)
            raise AgentTurnError(
                str(error), trace, plan.summary_update
            ) from error

        for event in result.trace:
            _append_event(trace, event.kind, event.payload, event.elapsed_ms)
        new_messages = result.messages[len(plan.messages) :]
        return AgentTurnResult(
            response=result.response,
            api_messages=new_messages,
            summary_update=plan.summary_update,
            trace=tuple(trace),
        )
