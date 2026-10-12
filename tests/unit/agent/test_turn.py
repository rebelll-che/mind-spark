from persona_atlas.agent.context import ContextPlan, ConversationSummary
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentRunError,
    AgentRunResult,
    TraceEvent,
)
from persona_atlas.agent.turn import AgentTurn, AgentTurnError


class FakeContextBuilder:
    def __init__(self, plan: ContextPlan) -> None:
        self.plan = plan

    def build(self, history, current_user_message, summary=None):
        return self.plan


class FakeRunner:
    def __init__(self, result: AgentRunResult | None = None) -> None:
        self.result = result
        self.calls = []

    def run(self, messages, *, visible_fragments=None):
        self.calls.append((messages, visible_fragments))
        if self.result is None:
            raise AgentRunError(
                "generation failed",
                (TraceEvent(0, "error", 4, {"message": "generation failed"}),),
            )
        return self.result


def plan_with_summary() -> ContextPlan:
    messages = (
        {"role": "system", "content": "规则"},
        {"role": "system", "content": "此前摘要"},
        {"role": "user", "content": "当前问题"},
    )
    return ContextPlan(
        messages=messages,
        visible_fragments={},
        summary_update=ConversationSummary("此前摘要", 3),
        estimated_bytes=123,
        summary_request=(
            {"role": "system", "content": "摘要规则"},
            {"role": "user", "content": "旧问题"},
        ),
    )


def test_turn_returns_only_new_api_messages_and_one_complete_trace() -> None:
    plan = plan_with_summary()
    final_api = {
        "role": "assistant",
        "content": '{"answer":"回答","evidence":[]}',
    }
    runner_result = AgentRunResult(
        response=FinalResponse("回答", ()),
        messages=(*plan.messages, final_api),
        visible_fragments={},
        trace=(TraceEvent(0, "model_request", 1, {"messages": []}),),
    )
    runner = FakeRunner(runner_result)
    turn = AgentTurn(FakeContextBuilder(plan), runner)

    result = turn.execute([], {"role": "user", "content": "当前问题"})

    assert result.api_messages == (final_api,)
    assert result.summary_update == plan.summary_update
    assert [event.kind for event in result.trace] == [
        "summary_request",
        "summary_response",
        "context_ready",
        "model_request",
    ]
    assert [event.sequence for event in result.trace] == [0, 1, 2, 3]
    assert runner.calls[0][0] == plan.messages


def test_turn_error_keeps_summary_update_and_combined_trace() -> None:
    plan = plan_with_summary()
    turn = AgentTurn(FakeContextBuilder(plan), FakeRunner())

    try:
        turn.execute([], {"role": "user", "content": "当前问题"})
    except AgentTurnError as error:
        assert error.summary_update == plan.summary_update
        assert [event.kind for event in error.trace] == [
            "summary_request",
            "summary_response",
            "context_ready",
            "error",
        ]
    else:
        raise AssertionError("AgentTurnError was not raised")
