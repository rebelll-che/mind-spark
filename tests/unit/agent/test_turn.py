import pytest

from persona_atlas.agent.context import (
    ContextPlan,
    ContextTooLongError,
    ConversationSummary,
    SummaryCallError,
)
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    AgentRunResult,
    TraceEvent,
    TraceKind,
)
from persona_atlas.agent.turn import AgentTurn, AgentTurnError
from persona_atlas.llm.client import SummaryResult
from persona_atlas.retrieval.search import RetrievalError


class FakeContextBuilder:
    def __init__(self, plan: ContextPlan) -> None:
        self.plan = plan

    def build(self, history, current_user_message, summary=None):
        return self.plan


class RaisingContextBuilder:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def build(self, history, current_user_message, summary=None):
        raise self.error


class FailingSummaryBuilder:
    def build(self, history, current_user_message, summary=None):
        raise SummaryCallError(
            {
                "model": "deepseek-flash",
                "messages": [
                    {"role": "system", "content": "摘要规则"},
                    {"role": "user", "content": "旧问题"},
                ],
                "max_tokens": 4096,
                "stream": False,
                "extra_body": {"thinking": {"type": "disabled"}},
            },
            "RuntimeError",
            27,
        )


class InvalidSummaryResponseBuilder:
    def build(self, history, current_user_message, summary=None):
        response = SummaryResult(
            content="被截断的摘要",
            response_id="summary-invalid",
            model="deepseek-flash",
            usage=None,
            elapsed_ms=31,
            finish_reason="length",
            reasoning_content="未完成",
        )
        raise SummaryCallError(
            {
                "model": "deepseek-flash",
                "messages": [{"role": "user", "content": "旧对话"}],
            },
            "InvalidSummaryResponse",
            response.elapsed_ms,
            {
                "source": "model_response",
                "finish_reason": "length",
                "tool_calls": [],
            },
            response=response,
        )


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
                code=AgentErrorCode.MATERIAL_ERROR,
                details={"error_type": "RetrievalError"},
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
            {
                "model": "deepseek-flash",
                "messages": [
                    {"role": "system", "content": "摘要规则"},
                    {"role": "user", "content": "旧问题"},
                ],
                "max_tokens": 4096,
                "stream": False,
                "extra_body": {"thinking": {"type": "disabled"}},
            }
        ),
        summary_response=SummaryResult(
            content=" 此前摘要\n",
            response_id="summary-1",
            model="deepseek-flash",
            usage=None,
            elapsed_ms=18,
            reasoning_content="压缩思考",
            tool_calls=(
                {
                    "id": "summary-tool",
                    "type": "function",
                    "function": {"name": "unexpected", "arguments": "{}"},
                },
            ),
            finish_reason="stop",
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
        message_metadata=({}, {}, {}, {}),
        visible_fragments={},
        trace=(TraceEvent(0, "model_request", 1, {"messages": []}),),
    )
    runner = FakeRunner(runner_result)
    turn = AgentTurn(FakeContextBuilder(plan), runner)

    result = turn.execute([], {"role": "user", "content": "当前问题"})

    assert result.api_messages == (final_api,)
    assert result.message_metadata == ({},)
    assert result.summary_update == plan.summary_update
    assert [event.kind for event in result.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.CONTEXT_COMPRESSED,
        TraceKind.MODEL_REQUEST,
    ]
    assert [event.sequence for event in result.trace] == [0, 1, 2, 3]
    assert runner.calls[0][0] == plan.messages
    assert result.trace[1].payload["response_id"] == "summary-1"
    assert result.trace[1].payload["content"] == " 此前摘要\n"
    assert result.trace[1].payload["reasoning_content"] == "压缩思考"
    assert result.trace[1].payload["tool_calls"][0]["id"] == "summary-tool"
    assert result.trace[0].payload["purpose"] == "context_compression"
    assert result.trace[2].payload == {"through_sequence": 3}
    assert result.trace[1].elapsed_ms == 18
    assert result.trace[1].duration_seconds == pytest.approx(0.018)
    assert result.trace[0].duration_seconds is None
    assert result.trace[2].duration_seconds is None


def test_turn_error_keeps_summary_update_and_combined_trace() -> None:
    plan = plan_with_summary()
    turn = AgentTurn(FakeContextBuilder(plan), FakeRunner())

    try:
        turn.execute([], {"role": "user", "content": "当前问题"})
    except AgentTurnError as error:
        assert error.code == AgentErrorCode.MATERIAL_ERROR
        assert error.details == {"error_type": "RetrievalError"}
        assert error.summary_update == plan.summary_update
        assert [event.kind for event in error.trace] == [
            TraceKind.MODEL_REQUEST,
            TraceKind.MODEL_RESPONSE,
            TraceKind.CONTEXT_COMPRESSED,
            TraceKind.ERROR,
        ]
    else:
        raise AssertionError("AgentTurnError was not raised")


def test_summary_failure_keeps_request_and_safe_error_in_trace() -> None:
    turn = AgentTurn(FailingSummaryBuilder(), FakeRunner())

    try:
        turn.execute([], {"role": "user", "content": "当前问题"})
    except AgentTurnError as error:
        assert error.code == AgentErrorCode.PROVIDER_ERROR
        assert [event.kind for event in error.trace] == [
            TraceKind.MODEL_REQUEST,
            TraceKind.ERROR,
        ]
        assert error.trace[0].payload["request"]["messages"][-1]["content"] == "旧问题"
        assert error.trace[1].payload == {
            "stage": "context_compression",
            "code": "provider_error",
            "message": "conversation summary failed (RuntimeError)",
            "details": {"error_type": "RuntimeError"},
        }
        assert error.trace[1].elapsed_ms == 27
        assert error.trace[1].duration_seconds == pytest.approx(0.027)
    else:
        raise AssertionError("AgentTurnError was not raised")


def test_invalid_summary_response_keeps_complete_response_before_error() -> None:
    turn = AgentTurn(InvalidSummaryResponseBuilder(), FakeRunner())

    with pytest.raises(AgentTurnError) as caught:
        turn.execute([], {"role": "user", "content": "当前问题"})

    error = caught.value
    assert [event.kind for event in error.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.ERROR,
    ]
    assert error.trace[1].payload == {
        "purpose": "context_compression",
        "content": "被截断的摘要",
        "response_id": "summary-invalid",
        "model": "deepseek-flash",
        "reasoning_content": "未完成",
        "tool_calls": [],
        "finish_reason": "length",
        "usage": None,
        "completed": False,
        "error_type": "InvalidSummaryResponse",
    }
    assert error.trace[1].elapsed_ms == 31
    assert error.trace[1].duration_seconds == pytest.approx(0.031)
    assert error.trace[2].duration_seconds is None


def test_context_failures_keep_distinct_error_categories() -> None:
    cases = [
        (ContextTooLongError("context too long"), AgentErrorCode.CONTEXT_ERROR),
        (RetrievalError("index unavailable"), AgentErrorCode.MATERIAL_ERROR),
        (RuntimeError("unexpected bug"), AgentErrorCode.UNEXPECTED_ERROR),
    ]

    for failure, expected in cases:
        turn = AgentTurn(RaisingContextBuilder(failure), FakeRunner())
        try:
            turn.execute([], {"role": "user", "content": "问题"})
        except AgentTurnError as error:
            assert error.code == expected
            assert error.details["message"] == str(failure)
            assert error.trace[-1].payload["code"] == expected.value
        else:
            raise AssertionError("AgentTurnError was not raised")
