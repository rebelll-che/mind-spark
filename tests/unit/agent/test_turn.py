import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from persona_atlas.agent.context import (
    ContextBuilder,
    ContextPlan,
    ContextTooLongError,
    ConversationSummary,
    SummaryAttempt,
    SummaryCallError,
)
from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    AgentRunResult,
    AgentRunner,
    TraceEvent,
    TraceKind,
)
from persona_atlas.agent.turn import AgentTurn, AgentTurnError
from persona_atlas.llm.client import ModelDelta, SummaryResult, ToolCallDelta
from persona_atlas.paths import resolve_app_paths
from persona_atlas.retrieval.search import RetrievalError, SearchResponse
from persona_atlas.storage.conversations import ConversationStore, StoredMessage
from persona_atlas.storage.database import initialize_user_database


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
    request = {
        "model": "deepseek-flash",
        "messages": [
            {"role": "system", "content": "摘要规则"},
            {"role": "user", "content": "旧问题"},
        ],
        "max_tokens": 4096,
        "stream": False,
        "extra_body": {"thinking": {"type": "disabled"}},
    }
    response = SummaryResult(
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
    )
    return ContextPlan(
        messages=messages,
        visible_fragments={},
        summary_update=ConversationSummary("此前摘要", 3),
        input_tokens=123,
        summary_attempts=(SummaryAttempt(request, 1, 18, response=response),),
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


def test_turn_time_limit_includes_initial_context_preparation() -> None:
    class FakeClock:
        value = 0.0

        def __call__(self) -> float:
            return self.value

    class SlowContextBuilder:
        def __init__(self, clock: FakeClock) -> None:
            self.clock = clock

        def build(self, history, current_user_message, summary=None):
            self.clock.value = 601.0
            return ContextPlan(
                messages=(
                    {"role": "system", "content": "规则"},
                    current_user_message,
                ),
                visible_fragments={},
                summary_update=None,
                input_tokens=10,
            )

    class ClientThatMustNotRun:
        calls = 0

        def stream_chat(self, messages, tools):
            self.calls += 1
            raise AssertionError("model request started after the total deadline")

    class EmptySearch:
        def search(self, query):
            return SearchResponse(query, ())

    clock = FakeClock()
    client = ClientThatMustNotRun()
    turn = AgentTurn(
        SlowContextBuilder(clock),
        AgentRunner(
            client,
            EmptySearch(),
            clock=clock,
            max_run_seconds=600.0,
        ),
    )

    with pytest.raises(AgentTurnError) as caught:
        turn.execute([], {"role": "user", "content": "当前问题"})

    assert caught.value.code == AgentErrorCode.UNEXPECTED_ERROR
    assert caught.value.details["error_type"] == "TimeoutError"
    assert client.calls == 0


def test_summary_retry_attempts_are_all_kept_in_trace() -> None:
    base = plan_with_summary()
    request = dict(base.summary_attempts[0].request)
    response = base.summary_attempts[0].response
    assert response is not None
    plan = ContextPlan(
        messages=base.messages,
        visible_fragments={},
        summary_update=base.summary_update,
        input_tokens=base.input_tokens,
        summary_attempts=(
            SummaryAttempt(
                request,
                1,
                12,
                error_type="APIStatusError",
                details={
                    "source": "provider_exception",
                    "error_type": "APIStatusError",
                    "status_code": 503,
                },
            ),
            SummaryAttempt(
                request,
                2,
                18,
                response=response,
            ),
        ),
    )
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

    result = AgentTurn(
        FakeContextBuilder(plan),
        FakeRunner(runner_result),
    ).execute([], {"role": "user", "content": "当前问题"})

    assert [event.kind for event in result.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.ERROR,
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.CONTEXT_COMPRESSED,
        TraceKind.MODEL_REQUEST,
    ]
    assert result.trace[0].payload["attempt"] == 1
    assert result.trace[2].payload["attempt"] == 2


def test_checker_retry_is_traced_but_not_restored_as_conversation_history(
    tmp_path: Path,
) -> None:
    rejected = "我年轻时也经常这样。"
    accepted = "听起来你现在很累，可以先休息一下。"

    class CheckerClient:
        def __init__(self) -> None:
            self.responses = [
                ModelDelta(
                    response_id="candidate-1",
                    model="deepseek-flash",
                    content=json.dumps(
                        {"answer": rejected, "evidence": []},
                        ensure_ascii=False,
                    ),
                    finish_reason="stop",
                ),
                ModelDelta(
                    response_id="candidate-2",
                    model="deepseek-flash",
                    content=json.dumps(
                        {"answer": accepted, "evidence": []},
                        ensure_ascii=False,
                    ),
                    finish_reason="stop",
                ),
            ]
            self.checks = [
                SimpleNamespace(
                    content=json.dumps(
                        {
                            "decision": "retry",
                            "feedback": "人物经历需要材料。",
                        },
                        ensure_ascii=False,
                    ),
                    response_id="checker-1",
                    model="deepseek-flash",
                    usage=None,
                    elapsed_ms=10,
                    finish_reason="stop",
                    reasoning_content=None,
                    tool_calls=(),
                ),
                SimpleNamespace(
                    content='{"decision":"pass","feedback":""}',
                    response_id="checker-2",
                    model="deepseek-flash",
                    usage=None,
                    elapsed_ms=10,
                    finish_reason="stop",
                    reasoning_content=None,
                    tool_calls=(),
                ),
            ]

        def stream(self, messages, tools):
            return [self.responses.pop(0)]

        def build_checker_request(self, original_user_content, candidate_answer):
            return {
                "messages": [
                    {"role": "user", "content": original_user_content},
                    {"role": "assistant", "content": candidate_answer},
                ]
            }

        def check_empty_evidence(self, original_user_content, candidate_answer):
            return self.checks.pop(0)

    class EmptySearch:
        def search(self, query):
            return SearchResponse(query, ())

    current_user = {"role": "user", "content": "我最近总是熬夜，很累"}
    plan = ContextPlan(
        messages=(
            {"role": "system", "content": "规则"},
            current_user,
        ),
        visible_fragments={},
        summary_update=None,
        input_tokens=100,
    )
    turn = AgentTurn(
        FakeContextBuilder(plan),
        AgentRunner(CheckerClient(), EmptySearch()),
    )
    result = turn.execute([], current_user)

    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, current_user["content"])
    store.complete_run(
        started.run_id,
        result.api_messages,
        result.response,
        result.trace,
        message_metadata=result.message_metadata,
    )
    trace_text = json.dumps(
        [event.payload for event in store.load_trace(started.run_id)],
        ensure_ascii=False,
    )
    store.close()

    reopened = ConversationStore(paths.user_db)
    restored = reopened.load_messages(conversation.id)
    reopened.close()

    assert [message.api_message["role"] for message in restored] == [
        "user",
        "assistant",
    ]
    assert restored[0].api_message["content"] == current_user["content"]
    assert restored[1].display_text == accepted
    assert rejected not in json.dumps(
        [message.api_message for message in restored],
        ensure_ascii=False,
    )
    assert "程序边界检查反馈" not in json.dumps(
        [message.api_message for message in restored],
        ensure_ascii=False,
    )
    assert rejected in trace_text
    assert "程序边界检查反馈" in trace_text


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


def test_cancelled_summary_retry_ends_trace_with_the_cancellation() -> None:
    request = {
        "model": "deepseek-flash",
        "messages": [{"role": "user", "content": "旧对话"}],
    }
    first_attempt = SummaryAttempt(
        request,
        1,
        12,
        error_type="APIStatusError",
        details={
            "source": "provider_exception",
            "error_type": "APIStatusError",
            "status_code": 503,
        },
    )
    builder = RaisingContextBuilder(
        SummaryCallError(
            request,
            "CancelledError",
            12,
            {"error_type": "CancelledError"},
            attempts=(first_attempt,),
            cancelled=True,
        )
    )

    with pytest.raises(AgentTurnError) as caught:
        AgentTurn(builder, FakeRunner()).execute(
            [],
            {"role": "user", "content": "当前问题"},
        )

    error = caught.value
    assert error.cancelled is True
    assert error.code == "cancelled"
    assert [event.kind for event in error.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.ERROR,
        TraceKind.ERROR,
    ]
    assert error.trace[-1].payload == {
        "stage": "context_compression",
        "code": "cancelled",
        "message": "conversation summary cancelled",
        "details": {"error_type": "CancelledError"},
    }
    assert error.trace[1].payload["code"] == "provider_error"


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


def test_context_failure_keeps_completed_summary_call_in_trace() -> None:
    response = SummaryResult(
        content="摘要仍然太长",
        response_id="summary-too-large",
        model="deepseek-flash",
        usage=None,
        elapsed_ms=22,
        finish_reason="stop",
    )
    request = {
        "model": "deepseek-flash",
        "messages": [{"role": "user", "content": "旧对话"}],
    }
    failure = ContextTooLongError(
        "necessary context is still too long",
        summary_attempts=(SummaryAttempt(request, 1, 22, response=response),),
    )
    turn = AgentTurn(RaisingContextBuilder(failure), FakeRunner())

    with pytest.raises(AgentTurnError) as caught:
        turn.execute([], {"role": "user", "content": "当前问题"})

    error = caught.value
    assert error.code == AgentErrorCode.CONTEXT_ERROR
    assert [event.kind for event in error.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.ERROR,
    ]
    assert error.trace[1].payload["response_id"] == "summary-too-large"


def test_turn_compresses_again_when_tool_results_cross_the_threshold() -> None:
    class LoopClient:
        def __init__(self) -> None:
            self.responses = [
                [
                    ModelDelta(
                        response_id="tool-response",
                        model="deepseek-flash",
                        tool_calls=(
                            ToolCallDelta(
                                index=0,
                                id="call-1",
                                type="function",
                                name="search_corpus",
                                arguments='{"query":"异化劳动"}',
                            ),
                        ),
                        finish_reason="tool_calls",
                    )
                ],
                [
                    ModelDelta(
                        response_id="final-response",
                        model="deepseek-flash",
                        content='{"answer":"目前没有找到足够材料。","evidence":[]}',
                        finish_reason="stop",
                    )
                ],
            ]
            self.calls: list[list[dict[str, object]]] = []

        def count_stream_input(self, messages, tools) -> int:
            has_tool_result = any(message.get("role") == "tool" for message in messages)
            has_oldest_turn = any(
                message.get("content") == "最早问题" for message in messages
            )
            has_summary = any(
                str(message.get("content", "")).startswith("此前会话摘要：")
                for message in messages
            )
            if has_tool_result and has_oldest_turn:
                return 800
            if has_tool_result and has_summary:
                return 500
            if has_tool_result:
                return 450
            return 500

        def count_summary_input(self, messages) -> int:
            return 100

        def build_summary_request(self, messages):
            return {"messages": list(messages), "max_tokens": 100}

        def summarize(self, messages) -> SummaryResult:
            return SummaryResult(
                content="最早一轮已完成。",
                response_id="summary-response",
                model="deepseek-flash",
                usage=None,
                elapsed_ms=9,
                finish_reason="stop",
            )

        def build_stream_request(self, messages, tools):
            return {"messages": list(messages), "tools": list(tools)}

        def stream(self, messages, tools):
            self.calls.append(list(messages))
            return self.responses.pop(0)

        def build_checker_request(self, original_user_content, candidate_answer):
            return {"messages": []}

        def check_empty_evidence(self, original_user_content, candidate_answer):
            return SimpleNamespace(
                content='{"decision":"pass","feedback":""}',
                response_id="checker-response",
                model="deepseek-flash",
                usage=None,
                elapsed_ms=3,
                finish_reason="stop",
                reasoning_content=None,
                tool_calls=(),
            )

    class EmptySearch:
        def search(self, query):
            return SearchResponse(query, ())

    def history_message(sequence: int, kind: str, role: str, content: str):
        return StoredMessage(
            id=f"message-{sequence}",
            run_id=f"run-{sequence}",
            sequence=sequence,
            kind=kind,
            api_message={"role": role, "content": content},
            display_text=content,
            created_at="2026-10-20T00:00:00+00:00",
            metadata={},
        )

    history = [
        history_message(0, "user", "user", "最早问题"),
        history_message(1, "assistant_final", "assistant", "最早回答"),
        history_message(2, "user", "user", "最近问题"),
        history_message(3, "assistant_final", "assistant", "最近回答"),
    ]
    current_user = {"role": "user", "content": "当前问题"}
    client = LoopClient()
    turn = AgentTurn(
        ContextBuilder(
            Path("unused-index.db"),
            client,
            context_window=1000,
            max_output_tokens=100,
            summary_max_output_tokens=100,
            system_prompt="规则",
        ),
        AgentRunner(
            client,
            EmptySearch(),
            context_window=1000,
            max_output_tokens=100,
        ),
    )

    result = turn.execute(history, current_user)

    assert result.summary_update == ConversationSummary("最早一轮已完成。", 1)
    assert len(client.calls) == 2
    assert any(
        str(message.get("content", "")).startswith("此前会话摘要：")
        for message in client.calls[1]
    )
    assert all(message.get("content") != "最早问题" for message in client.calls[1])
    assert any(message.get("role") == "tool" for message in client.calls[1])
    assert [event.kind for event in result.trace].count(
        TraceKind.CONTEXT_COMPRESSED
    ) == 1
