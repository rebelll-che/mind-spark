import json
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from mind_spark.agent.runner import (
    AgentErrorCode,
    AgentRunError,
    AgentRunner,
    PreparedAgentRequest,
    TraceEvent,
    TraceKind,
)
from mind_spark.llm.client import ModelDelta, ToolCallDelta
from mind_spark.retrieval.search import (
    CorpusFragment,
    RetrievalError,
    SearchQueryError,
    SearchResponse,
)


def fragment(identifier: str = "frag_1234567890abcdef") -> CorpusFragment:
    return CorpusFragment(
        fragment_id=identifier,
        text="劳动的对象是人的类生活的对象化。",
        title="1844年经济学哲学手稿",
        authors=("卡尔·马克思",),
        contributors=(),
        edition="测试版",
        dates={"written": "1844"},
        text_status="complete",
        heading_path=("异化劳动",),
        paragraph_start=1,
        paragraph_end=1,
        character_start=0,
        character_end=17,
        page_start=1,
        page_end=1,
        work_path="works/manuscripts.md",
        source_file="originals/manuscripts.pdf",
    )


class FakeClient:
    def __init__(
        self,
        responses: list[list[ModelDelta]],
        checker_responses: list[object] | None = None,
    ) -> None:
        self.responses = responses
        self.checker_responses = list(checker_responses or [checker_response("pass")])
        self.calls: list[tuple[list[dict[str, object]], list[dict[str, object]]]] = []
        self.checker_calls: list[tuple[str, str]] = []
        self.counted_requests: list[
            tuple[list[dict[str, object]], list[dict[str, object]]]
        ] = []

    def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
    ) -> list[ModelDelta]:
        self.calls.append((messages, tools))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    def count_stream_input(self, messages, tools) -> int:
        self.counted_requests.append((list(messages), list(tools)))
        return len(json.dumps({"messages": messages, "tools": tools}))

    def build_stream_request(self, messages, tools):
        return {
            "model": "deepseek-flash",
            "messages": list(messages),
            "tools": list(tools),
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": 8192,
            "extra_body": {"thinking": {"type": "disabled"}},
        }

    def build_checker_request(self, original_user_content, candidate_answer):
        return {
            "model": "deepseek-flash",
            "messages": [
                {"role": "system", "content": "检查空依据回答"},
                {
                    "role": "user",
                    "content": (
                        f"原始用户消息：\n{original_user_content}\n\n"
                        f"候选回答：\n{candidate_answer}"
                    ),
                },
            ],
            "stream": False,
            "max_tokens": 512,
            "extra_body": {"thinking": {"type": "disabled"}},
        }

    def check_empty_evidence(self, original_user_content, candidate_answer):
        self.checker_calls.append((original_user_content, candidate_answer))
        response = self.checker_responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeSearch:
    def __init__(self, responses: list[SearchResponse]) -> None:
        self.responses = responses
        self.queries: list[str] = []

    def search(self, query: str) -> SearchResponse:
        self.queries.append(query)
        return self.responses.pop(0)


def test_last_iteration_executes_tools_then_wraps_up_without_tools():
    client = FakeClient([
        tool_response("last-tool"),
        [final_delta("现有材料不足，无法据此判断。", [])],
    ])
    search = FakeSearch([SearchResponse("异化劳动", (), "digest")])
    result = AgentRunner(client, search, max_iterations=1).run([
        {"role": "user", "content": "请判断"},
    ])
    assert search.queries == ["异化劳动"]
    assert client.calls[1][1] == []
    assert any(m.get("tool_call_id") == "last-tool" for m in client.calls[1][0])
    assert any(e.payload.get("code") == "react_iteration_limit" for e in result.trace)
    assert [m["role"] for m in result.messages] == ["user", "assistant", "tool", "assistant"]
    request = [e for e in result.trace if e.kind == TraceKind.MODEL_REQUEST][-2]
    assert request.payload["phase"] == "wrapup"


def test_markdown_final_keeps_references_after_search_and_wrapup():
    item = fragment()
    raw = f"劳动产品。[^{item.fragment_id}]\n\n工人的处境。[^{item.fragment_id}]"
    client = FakeClient([
        tool_response(),
        [ModelDelta(None, None, content=raw, finish_reason="stop")],
    ])
    result = AgentRunner(
        client, FakeSearch([SearchResponse("异化劳动", (item,), "digest")]),
        max_iterations=1,
    ).run([{"role": "user", "content": "请解释"}])

    assert result.response.answer == raw
    assert len(result.response.evidence) == 1
    assert result.messages[-1]["content"] == raw
    assert client.checker_calls == []
    assert "Markdown" in client.calls[-1][0][-1]["content"]


def test_plain_markdown_checker_correction_returns_to_the_agent():
    client = FakeClient([
        [ModelDelta(None, None, content="我小时候也这样。", finish_reason="stop")],
        [ModelDelta(None, None, content="你好，很高兴见到你。", finish_reason="stop")],
    ], [checker_response("retry", "不要虚构经历"), checker_response("pass")])

    result = AgentRunner(client, FakeSearch([])).run([{"role": "user", "content": "你好"}])

    assert result.response.answer == "你好，很高兴见到你。"
    assert len(client.checker_calls) == 2
    assert any(m.get("content") == "我小时候也这样。" for m in client.calls[-1][0])
    assert all(m.get("content") != "我小时候也这样。" for m in result.messages)


def test_shortened_citation_retries_format_without_triggering_checker():
    item = fragment()
    client = FakeClient([
        tool_response(),
        [ModelDelta(None, None, content="观点。[^f1234567890abcdef]", finish_reason="stop")],
        [ModelDelta(None, None, content=f"观点。[^{item.fragment_id}]", finish_reason="stop")],
    ])
    result = AgentRunner(
        client, FakeSearch([SearchResponse("异化劳动", (item,), "digest")]),
        max_auto_retries=1, retry_waiter=lambda _: False,
    ).run([{"role": "user", "content": "请解释"}])

    assert client.checker_calls == []
    assert len(result.response.evidence) == 1
    requests = [event.payload for event in result.trace if event.kind == TraceKind.MODEL_REQUEST]
    assert [(request["request_number"], request["attempt"]) for request in requests] == [
        (1, 1), (2, 1), (2, 2),
    ]


def test_main_format_and_network_errors_share_five_retry_budget():
    client = FakeClient([
        RetryableStatusError(503),
        [ModelDelta(None, None, content="错误引用。[^frag_bad]", finish_reason="stop")],
        [ModelDelta(None, None, content='{"answer": "ok"}', finish_reason="stop")],
        [ModelDelta(None, None, content='{"answer": "", "evidence": []}', finish_reason="stop")],
        RetryableStatusError(503),
        [final_delta("你好。", [])],
    ])
    statuses = []
    result = AgentRunner(client, FakeSearch([]), max_auto_retries=5,
                         retry_waiter=lambda _: False, on_status=statuses.append).run([
        {"role": "user", "content": "你好"},
    ])
    requests = [e.payload for e in result.trace
                if e.kind == TraceKind.MODEL_REQUEST and e.payload["purpose"] == "agent"]
    assert [r["attempt"] for r in requests] == [1, 2, 3, 4, 5, 6]
    assert {r["request_number"] for r in requests} == {1}
    assert any("5/5" in s for s in statuses)


def test_wrapup_network_format_checker_and_rewrite_share_budget():
    client = FakeClient([
        tool_response(), RetryableStatusError(503),
        [ModelDelta(None, None, content="错误引用。[^frag_bad]", finish_reason="stop")],
        [final_delta("未经支持的候选", [])],
        [final_delta("这里只能提供一般分析。", [])],
    ], [RetryableStatusError(503), checker_response("retry", "不能虚构人物观点"),
        checker_response("pass")])
    result = AgentRunner(client, FakeSearch([SearchResponse("异化劳动", (), "digest")]),
                         max_iterations=1, max_auto_retries=4,
                         retry_waiter=lambda _: False).run([
        {"role": "user", "content": "请解释"},
    ])
    assert result.response.answer == "这里只能提供一般分析。"
    assert len(client.calls) == 5  # one normal iteration plus four closing requests
    assert len(client.checker_calls) == 3
    assert all(not tools for _, tools in client.calls[1:])
    assert any(m.get("content") == "未经支持的候选" for m in client.calls[-1][0])
    assert not any(m.get("content") == "未经支持的候选" for m in result.messages)


def test_wrapup_rejection_does_not_restart_budget():
    client = FakeClient([tool_response(), [final_delta("候选一", [])],
                         [final_delta("候选二", [])]],
                        [checker_response("retry", "需调整"), checker_response("retry", "仍需调整")])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(client, FakeSearch([SearchResponse("异化劳动", (), "digest")]),
                    max_iterations=1, max_auto_retries=1).run([
            {"role": "user", "content": "问题"},
        ])
    assert len(client.calls) == 3
    assert len(client.checker_calls) == 2
    assert caught.value.details["reason"] == "checker_rejected"
    assert any(e.payload.get("code") == "react_iteration_limit" for e in caught.value.trace)


@pytest.mark.parametrize("content", [" ", '{"decision": []}', '{"decision": "retry"}',
                                    '{"decision":"retry","decision":"pass"}'])
def test_checker_format_retry_reuses_candidate_not_generation(content):
    client = FakeClient([[final_delta("你好。", [])]],
                        [raw_checker_response(content), checker_response("pass")])
    AgentRunner(client, FakeSearch([]), max_auto_retries=1).run([
        {"role": "user", "content": "你好"},
    ])
    assert len(client.calls) == 1
    assert client.checker_calls == [("你好", "你好。"), ("你好", "你好。")]


def test_zero_retry_budget_stops_on_first_format_error():
    client = FakeClient([[ModelDelta(None, None, content=" ", finish_reason="stop")]])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(client, FakeSearch([]), max_auto_retries=0).run([
            {"role": "user", "content": "你好"},
        ])
    assert caught.value.details["reason"] == "response_format"
    assert len(client.calls) == 1


def test_default_retry_budget_exhausts_after_six_attempts():
    client = FakeClient([[ModelDelta(None, None, content=" ", finish_reason="stop")] for _ in range(6)])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(client, FakeSearch([])).run([{"role": "user", "content": "你好"}])
    assert len(client.calls) == 6
    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE


def test_complete_bad_format_reasoning_is_preserved_during_retry():
    visible, resets = [], []
    client = FakeClient([
        [ModelDelta(None, None, content="错误引用。[^frag_bad]", reasoning_content="第一次思考", finish_reason="stop")],
        [ModelDelta(None, None, reasoning_content="第二次思考"), final_delta("你好。", [])],
    ])
    result = AgentRunner(client, FakeSearch([]), on_reasoning_delta=visible.append,
                         on_reasoning_reset=resets.append).run([{"role": "user", "content": "你好"}])
    assert "".join(visible) == "第一次思考\n\n第二次思考"
    assert resets == []
    events = [e for e in result.trace if e.kind == TraceKind.MODEL_RESPONSE and e.payload["purpose"] == "agent"]
    assert all(e.payload["completed"] for e in events)


def test_multiple_tools_on_last_iteration_all_return_to_wrapup():
    calls = tuple(ToolCallDelta(i, f"call-{i}", "function", "search_corpus", json.dumps({"query": f"查询{i}"}))
                  for i in range(2))
    client = FakeClient([[ModelDelta(None, None, tool_calls=calls, finish_reason="tool_calls")],
                         [final_delta("材料不足。", [])]])
    search = FakeSearch([SearchResponse(f"查询{i}", ()) for i in range(2)])
    AgentRunner(client, search, max_iterations=1).run([{"role": "user", "content": "问题"}])
    assert search.queries == ["查询0", "查询1"]
    assert [m["tool_call_id"] for m in client.calls[-1][0] if m["role"] == "tool"] == ["call-0", "call-1"]


def test_recount_failure_preserves_preparation_trace():
    class FailingCounter(FakeClient):
        counts = 0
        def count_stream_input(self, messages, tools):
            self.counts += 1
            if self.counts == 3:
                raise ValueError("counter failed")
            return 1 if self.counts == 1 else 400
    client = FailingCounter([tool_response()])
    def prepare(messages):
        return PreparedAgentRequest(tuple(messages), {}, 50,
                                    (TraceEvent(0, TraceKind.CONTEXT_COMPRESSED, 0, {"through_sequence": 2}),))
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(client, FakeSearch([SearchResponse("异化劳动", ())]), max_iterations=1,
                    context_window=500, max_output_tokens=10).run(
                        [{"role": "user", "content": "问题"}], prepare_request=prepare)
    assert caught.value.code == AgentErrorCode.CONTEXT_ERROR
    assert any(e.kind == TraceKind.CONTEXT_COMPRESSED for e in caught.value.trace)
    assert len(client.calls) == 1


class ManualClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


def final_delta(answer: str, evidence: list[dict[str, object]]) -> ModelDelta:
    content = json.dumps(
        {"answer": answer, "evidence": evidence}, ensure_ascii=False
    )
    return ModelDelta(
        response_id="response-final",
        model="deepseek-flash",
        content=content,
        finish_reason="stop",
    )


def checker_response(
    decision: str,
    feedback: str = "",
    *,
    content: str | None = None,
    finish_reason: str = "stop",
    tool_calls: tuple[dict[str, object], ...] = (),
) -> object:
    return SimpleNamespace(
        content=(
            content
            if content is not None
            else json.dumps(
                {"decision": decision, "feedback": feedback},
                ensure_ascii=False,
            )
        ),
        response_id="checker-response",
        model="deepseek-flash",
        usage=None,
        elapsed_ms=25,
        finish_reason=finish_reason,
        reasoning_content=None,
        tool_calls=tool_calls,
    )


def raw_checker_response(content: object) -> object:
    response = checker_response("pass")
    response.content = content
    return response


def tool_response(
    call_id: str = "call-1",
    query: str = "异化劳动",
    *,
    finish_reason: str = "tool_calls",
) -> list[ModelDelta]:
    return [
        ModelDelta(
            response_id="response-tool",
            model="deepseek-flash",
            reasoning_content="需要先查材料",
            tool_calls=(
                ToolCallDelta(
                    index=0,
                    id=call_id,
                    type="function",
                    name="search_corpus",
                    arguments='{"query":"',
                ),
            ),
        ),
        ModelDelta(
            response_id="response-tool",
            model="deepseek-flash",
            tool_calls=(
                ToolCallDelta(
                    index=0,
                    id=None,
                    type=None,
                    name=None,
                    arguments=f'{query}"}}',
                ),
            ),
            finish_reason=finish_reason,
        ),
    ]


def test_ordinary_conversation_finishes_without_search() -> None:
    client = FakeClient([[final_delta("你好，很高兴和你聊聊。", [])]])
    search = FakeSearch([])
    visible: list[str] = []
    runner = AgentRunner(client, search, on_reasoning_delta=visible.append)

    result = runner.run([{"role": "user", "content": "你好"}])

    assert result.response.answer == "你好，很高兴和你聊聊。"
    assert result.response.evidence == ()
    assert search.queries == []
    assert len(client.calls) == 1
    assert client.checker_calls == [("你好", "你好，很高兴和你聊聊。")]
    assert visible == []
    assert result.messages[-1]["role"] == "assistant"
    assert [event.kind for event in result.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
    ]
    assert result.trace[0].payload == {
        "purpose": "agent",
        "phase": "normal",
        "request_number": 1,
        "attempt": 1,
        "input_tokens": result.trace[0].payload["input_tokens"],
        "request": {
            "model": "deepseek-flash",
            "messages": [{"role": "user", "content": "你好"}],
            "tools": result.trace[0].payload["request"]["tools"],
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": 8192,
            "extra_body": {"thinking": {"type": "disabled"}},
        },
    }
    assert result.trace[1].payload["content"]
    assert result.trace[1].payload["purpose"] == "agent"
    assert result.trace[1].payload["reasoning_content"] is None
    assert result.trace[1].payload["tool_calls"] == []
    assert result.trace[1].payload["finish_reason"] == "stop"
    assert result.trace[1].payload["usage"] is None
    assert result.trace[2].payload["purpose"] == "empty_evidence_checker"
    assert result.trace[3].payload["purpose"] == "empty_evidence_checker"


def test_initial_empty_content_does_not_hide_generation_status() -> None:
    statuses = []
    client = FakeClient([[
        ModelDelta(None, None, content="", reasoning_content="先思考"),
        final_delta("回答", []),
    ]])
    result = AgentRunner(client, FakeSearch([]), on_status=statuses.append).run(
        [{"role": "user", "content": "问题"}]
    )
    assert statuses == ["正在思考", "正在生成", "正在检查回答"]
    assert json.loads(result.trace[1].payload["content"])["answer"] == "回答"


def test_reasoning_streams_across_tools_and_checker_retry_without_candidate_text() -> None:
    visible: list[str] = []

    class ObservedClient(FakeClient):
        def stream(self, messages, tools):
            for delta in super().stream(messages, tools):
                yield delta
                if delta.reasoning_content:
                    assert delta.reasoning_content in "".join(visible)
                assert "不应展示的候选回答" not in "".join(visible)

    client = ObservedClient(
        [
            [ModelDelta(None, None, reasoning_content="先考虑问题。"),
             final_delta("不应展示的候选回答", [])],
            tool_response(),
            [ModelDelta(None, None, reasoning_content="根据材料回答。"),
             final_delta("正式回答", [])],
        ],
        [checker_response("retry", "请核对人物经历。"), checker_response("pass")],
    )
    result = AgentRunner(
        client, FakeSearch([SearchResponse("异化劳动", (), "digest")]),
        on_reasoning_delta=visible.append,
    ).run([{"role": "user", "content": "问题"}])

    assert "".join(visible) == "先考虑问题。\n\n需要先查材料\n\n根据材料回答。"
    assert result.response.answer == "正式回答"


def test_stream_retry_rolls_back_only_failed_attempt_reasoning() -> None:
    visible = ""
    rollbacks = []

    class TransientFailure(RuntimeError):
        status_code = 503

    class RetryingClient(FakeClient):
        def stream(self, messages, tools):
            if len(self.calls) == 1:
                self.calls.append((messages, tools))
                yield ModelDelta(None, None, reasoning_content="断流后不应重复。")
                raise TransientFailure("temporarily unavailable")
            yield from super().stream(messages, tools)

    def append(text):
        nonlocal visible
        visible += text

    def reset(length):
        nonlocal visible
        visible = visible[:length]
        rollbacks.append(visible)

    client = RetryingClient([
        tool_response(),
        [ModelDelta(None, None, reasoning_content="重试完成。"), final_delta("完成", [])],
    ])
    result = AgentRunner(
        client, FakeSearch([SearchResponse("异化劳动", (), "digest")]),
        on_reasoning_delta=append, on_reasoning_reset=reset,
        retry_waiter=lambda _seconds: False,
    ).run([{"role": "user", "content": "问题"}])

    assert rollbacks == ["需要先查材料"]
    assert visible == "需要先查材料\n\n重试完成。"
    responses = [e.payload for e in result.trace if e.kind == TraceKind.MODEL_RESPONSE]
    assert responses[1]["reasoning_content"] == "断流后不应重复。"
    assert responses[1]["completed"] is False


@pytest.mark.parametrize("field", ["answer", "claim_text"])
def test_final_display_fields_reject_historical_tool_identifier(field) -> None:
    material = fragment()
    answer = "参照 old_call" if field == "answer" else "回答"
    claim = "参照 old_call" if field == "claim_text" else "回答"
    client = FakeClient([[final_delta(answer, [{
        "claim_text": claim, "type": "direct", "fragment_ids": [material.fragment_id],
    }])]])
    history = [
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "old_call", "type": "function",
            "function": {"name": "search_corpus", "arguments": '{"query":"材料"}'},
        }]},
        {"role": "tool", "tool_call_id": "old_call", "content": "材料"},
        {"role": "user", "content": "继续"},
    ]
    with pytest.raises(AgentRunError, match="internal identifier") as caught:
        AgentRunner(client, FakeSearch([])).run(
            history, visible_fragments={material.fragment_id: material},
        )
    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE


def test_non_empty_evidence_skips_empty_evidence_checker() -> None:
    material = fragment()
    client = FakeClient(
        [[final_delta(
            "劳动的对象是人的类生活的对象化。",
            [{
                "claim_text": "劳动的对象是人的类生活的对象化",
                "type": "direct",
                "fragment_ids": [material.fragment_id],
            }],
        )]]
    )

    result = AgentRunner(client, FakeSearch([])).run(
        [{"role": "user", "content": "解释异化劳动"}],
        visible_fragments={material.fragment_id: material},
    )

    assert result.response.evidence
    assert client.checker_calls == []
    assert all(
        event.payload.get("purpose") != "empty_evidence_checker"
        for event in result.trace
    )


def test_checker_retries_stay_in_current_run_but_not_returned_history() -> None:
    first = "我年轻时也经常熬夜写作。"
    second = "写《资本论》时，我也经历过这样的疲惫。"
    final = "听起来你现在很疲惫，先休息一下也可以。"
    client = FakeClient(
        [
            [final_delta(first, [])],
            [final_delta(second, [])],
            [final_delta(final, [])],
        ],
        [
            checker_response("retry", "第一句虚构了人物过去的行为。"),
            checker_response("retry", "这句话虚构了人物写作经历。"),
            checker_response("pass"),
        ],
    )
    resets: list[int] = []

    result = AgentRunner(
        client,
        FakeSearch([]),
        on_reasoning_reset=resets.append,
    ).run([{"role": "user", "content": "我最近总是熬夜，很累"}])

    assert result.response.answer == final
    assert client.checker_calls == [
        ("我最近总是熬夜，很累", first),
        ("我最近总是熬夜，很累", second),
        ("我最近总是熬夜，很累", final),
    ]
    third_request = client.calls[2][0]
    assert [message["role"] for message in third_request[-4:]] == [
        "assistant",
        "user",
        "assistant",
        "user",
    ]
    assert third_request[-4]["content"] == first
    assert "第一句虚构" in third_request[-3]["content"]
    assert third_request[-2]["content"] == second
    assert "写作经历" in third_request[-1]["content"]
    assert result.messages == (
        {"role": "user", "content": "我最近总是熬夜，很累"},
        {
            "role": "assistant",
            "content": json.dumps(
                {"answer": final, "evidence": []}, ensure_ascii=False
            ),
        },
    )
    assert resets == []


def test_checker_retry_can_return_to_agent_and_search_material() -> None:
    material = fragment()
    rejected = "我年轻时也经常熬夜写作。"
    evidence = [{
        "claim_text": "劳动的对象是人的类生活的对象化",
        "type": "direct",
        "fragment_ids": [material.fragment_id],
    }]
    client = FakeClient(
        [
            [final_delta(rejected, [])],
            tool_response(),
            [final_delta("劳动的对象是人的类生活的对象化。", evidence)],
        ],
        [checker_response("retry", "人物经历需要材料。")],
    )

    result = AgentRunner(
        client,
        FakeSearch([SearchResponse("异化劳动", (material,))]),
    ).run([{"role": "user", "content": "你年轻时也经常熬夜吗？"}])

    assert result.response.evidence
    assert len(client.checker_calls) == 1
    assert any(message.get("role") == "tool" for message in result.messages)
    assert all(message.get("content") != rejected for message in result.messages)


@pytest.mark.parametrize(
    "response",
    [
        checker_response("pass", content="not json"),
        checker_response("pass", tool_calls=({"id": "unexpected"},)),
        checker_response("unknown"),
        checker_response("retry", ""),
        raw_checker_response('{"decision":[],"feedback":""}'),
        raw_checker_response('{"decision":{},"feedback":""}'),
        raw_checker_response('{"decision":"retry","feedback":42}'),
        raw_checker_response(None),
        raw_checker_response("   "),
    ],
)
def test_invalid_checker_response_fails_without_saving_candidate(response) -> None:
    resets: list[int] = []
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient(
                [[final_delta("候选回答", [])]],
                [response],
            ),
            FakeSearch([]),
            on_reasoning_reset=resets.append,
            max_auto_retries=0,
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE
    assert caught.value.trace[-1].payload["stage"] == "empty_evidence_checker"
    assert [
        event.payload.get("purpose")
        for event in caught.value.trace
        if event.kind == TraceKind.MODEL_RESPONSE
    ] == ["agent", "empty_evidence_checker"]
    assert resets == [0]


@pytest.mark.parametrize(
    "content",
    [
        '{"decision":"pass"}',
        '{"decision":"pass","feedback":"可以通过"}',
        '{"decision":"pass","feedback":null,"extra":true}',
    ],
)
def test_checker_pass_does_not_require_or_read_feedback(content) -> None:
    result = AgentRunner(
        FakeClient(
            [[final_delta("你好。", [])]],
            [raw_checker_response(content)],
        ),
        FakeSearch([]),
    ).run([{"role": "user", "content": "你好"}])

    assert result.response.answer == "你好。"
    assert result.messages[-1]["role"] == "assistant"


def test_checker_retry_ignores_extra_fields_and_returns_feedback_to_agent() -> None:
    client = FakeClient(
        [[final_delta("我曾经历过。", [])], [final_delta("我们可以聊聊。", [])]],
        [
            raw_checker_response(
                '{"decision":"retry","feedback":"经历需要材料","extra":true}'
            ),
            raw_checker_response('{"decision":"pass"}'),
        ],
    )
    result = AgentRunner(client, FakeSearch([])).run(
        [{"role": "user", "content": "你好"}]
    )
    assert result.response.answer == "我们可以聊聊。"
    assert "经历需要材料" in client.calls[1][0][-1]["content"]


def test_checker_abnormal_finish_reason_is_a_provider_error() -> None:
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient(
                [[final_delta("候选回答", [])]],
                [checker_response("pass", finish_reason="length")],
            ),
            FakeSearch([]),
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.PROVIDER_ERROR
    assert caught.value.details == {
        "source": "model_response",
        "finish_reason": "length",
    }
    assert caught.value.trace[-1].payload["stage"] == "empty_evidence_checker"


def test_checker_provider_failure_keeps_provider_error_category() -> None:
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient(
                [[final_delta("候选回答", [])]],
                [RuntimeError("checker unavailable")],
            ),
            FakeSearch([]),
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.PROVIDER_ERROR
    assert caught.value.trace[-1].payload["stage"] == "empty_evidence_checker"
    assert caught.value.trace[-1].payload["details"]["message"] == (
        "checker unavailable"
    )


def test_checker_cancellation_is_not_misreported_as_provider_failure() -> None:
    cancelled = Event()

    class CancellingCheckerClient(FakeClient):
        def check_empty_evidence(self, original_user_content, candidate_answer):
            self.checker_calls.append((original_user_content, candidate_answer))
            cancelled.set()
            raise RuntimeError("request closed")

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            CancellingCheckerClient([[final_delta("候选回答", [])]]),
            FakeSearch([]),
            is_cancelled=cancelled.is_set,
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.cancelled is True
    assert caught.value.code == "cancelled"
    assert caught.value.trace[-1].payload["code"] == "cancelled"
    assert caught.value.trace[-1].payload["stage"] == "empty_evidence_checker"


def test_checker_response_is_traced_before_total_time_limit_error() -> None:
    clock = ManualClock()

    class SlowCheckerClient(FakeClient):
        def check_empty_evidence(self, original_user_content, candidate_answer):
            response = super().check_empty_evidence(
                original_user_content,
                candidate_answer,
            )
            clock.value = 10.0
            return response

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            SlowCheckerClient([[final_delta("候选回答", [])]]),
            FakeSearch([]),
            clock=clock,
            max_run_seconds=10.0,
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.UNEXPECTED_ERROR
    assert [event.kind for event in caught.value.trace[-3:]] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.ERROR,
    ]
    response_event = caught.value.trace[-2]
    assert response_event.payload["purpose"] == "empty_evidence_checker"
    assert response_event.payload["content"] == (
        '{"decision": "pass", "feedback": ""}'
    )
    assert response_event.duration_seconds == pytest.approx(0.025)
    assert caught.value.trace[-1].duration_seconds is None


def test_checker_retry_on_last_iteration_enters_wrapup() -> None:
    client = FakeClient(
        [[final_delta("我年轻时也这样。", [])], [final_delta("愿意听你说。", [])]],
        [checker_response("retry", "人物经历需要材料。"), checker_response("pass")],
    )

    result = AgentRunner(client, FakeSearch([]), max_iterations=1).run(
        [{"role": "user", "content": "我很累"}]
    )
    assert result.response.answer == "愿意听你说。"
    assert len(client.calls) == 2
    assert client.calls[-1][1] == []
    assert len(client.checker_calls) == 2


def test_trace_event_rejects_unknown_new_kind() -> None:
    with pytest.raises(ValueError, match="unsupported Trace kind"):
        TraceEvent(0, "invented_kind", 0, {})


def test_search_result_is_returned_to_model_and_can_support_final_answer() -> None:
    material = fragment()
    search_result = SearchResponse(
        query="异化劳动",
        fragments=(material,),
    )
    evidence = [
        {
            "claim_text": "劳动的对象是人的类生活的对象化",
            "type": "direct",
            "fragment_ids": [material.fragment_id],
        }
    ]
    client = FakeClient(
        [
            tool_response(),
            [
                final_delta(
                    "劳动的对象是人的类生活的对象化。",
                    evidence,
                )
            ],
        ]
    )
    search = FakeSearch([search_result])
    runner = AgentRunner(client, search)

    result = runner.run([{"role": "user", "content": "解释异化劳动"}])

    assert search.queries == ["异化劳动"]
    assert len(client.calls) == 2
    second_messages = client.calls[1][0]
    assistant = second_messages[-2]
    tool = second_messages[-1]
    assert assistant["reasoning_content"] == "需要先查材料"
    assert assistant["content"] == ""
    assert assistant["tool_calls"][0]["id"] == "call-1"
    assert tool["role"] == "tool"
    assert tool["tool_call_id"] == "call-1"
    assert material.fragment_id in tool["content"]
    assert client.calls[0][1] == client.calls[1][1]
    assert result.response.evidence[0].fragments == (material,)
    first_response = next(
        event
        for event in result.trace
        if event.kind == "model_response"
    )
    assert first_response.payload["content"] is None
    assert first_response.payload["purpose"] == "agent"


def test_runner_reports_search_and_generation_states() -> None:
    material = fragment()
    client = FakeClient(
        [
            tool_response(),
            [
                final_delta(
                    "劳动的对象是人的类生活的对象化。",
                    [
                        {
                            "claim_text": "劳动的对象是人的类生活的对象化",
                            "type": "direct",
                            "fragment_ids": [material.fragment_id],
                        }
                    ],
                )
            ],
        ]
    )
    statuses: list[str] = []
    runner = AgentRunner(
        client,
        FakeSearch(
            [
                SearchResponse(
                    query="异化劳动",
                    fragments=(material,),
                )
            ]
        ),
        on_status=statuses.append,
    )

    runner.run([{"role": "user", "content": "解释异化劳动"}])

    assert statuses == ["正在思考", "正在查找材料", "正在生成"]


def test_visible_history_material_can_be_used_without_new_search() -> None:
    material = fragment()
    evidence = [
        {
            "claim_text": "类生活的对象化",
            "type": "direct",
            "fragment_ids": [material.fragment_id],
        }
    ]
    client = FakeClient(
        [[final_delta("简要说，就是类生活的对象化。", evidence)]]
    )
    search = FakeSearch([])
    runner = AgentRunner(client, search)

    result = runner.run(
        [{"role": "user", "content": "只说结论"}],
        visible_fragments={material.fragment_id: material},
    )

    assert search.queries == []
    assert result.response.evidence[0].fragments == (material,)


def test_multiple_tool_calls_execute_in_order_and_return_one_tool_message_each() -> None:
    first = fragment("frag_1111111111111111")
    second = fragment("frag_2222222222222222")
    calls = tuple(
        ToolCallDelta(
            index=index,
            id=f"call-{index}",
            type="function",
            name="search_corpus",
            arguments=json.dumps({"query": query}, ensure_ascii=False),
        )
        for index, query in enumerate(("异化", "劳动"))
    )
    client = FakeClient(
        [
            [
                ModelDelta(
                    response_id="tools",
                    model="deepseek-flash",
                    tool_calls=calls,
                    finish_reason="tool_calls",
                )
            ],
            [final_delta("回答", [])],
        ]
    )
    search = FakeSearch(
        [
            SearchResponse("异化", (first,)),
            SearchResponse("劳动", (second,)),
        ]
    )

    result = AgentRunner(client, search).run(
        [{"role": "user", "content": "问题"}]
    )

    assert search.queries == ["异化", "劳动"]
    assert [message["role"] for message in client.calls[1][0][-3:]] == [
        "assistant",
        "tool",
        "tool",
    ]
    assert [message["tool_call_id"] for message in client.calls[1][0][-2:]] == [
        "call-0",
        "call-1",
    ]
    assert len([event for event in result.trace if event.kind == "tool_result"]) == 2


def test_trace_records_each_model_and_tool_duration_instead_of_cumulative_time() -> None:
    clock = ManualClock()
    material = fragment()

    class TimedClient(FakeClient):
        def __init__(self) -> None:
            super().__init__(
                [
                    tool_response(),
                    [final_delta("回答", [])],
                ]
            )
            self.durations = iter((1.24, 2.56))

        def stream(self, messages, tools):
            clock.value += next(self.durations)
            return super().stream(messages, tools)

    class TimedSearch(FakeSearch):
        def search(self, query: str) -> SearchResponse:
            clock.value += 0.36
            return super().search(query)

    result = AgentRunner(
        TimedClient(),
        TimedSearch([SearchResponse("异化劳动", (material,))]),
        clock=clock,
    ).run([{"role": "user", "content": "问题"}])

    responses = [
        event
        for event in result.trace
        if event.kind == TraceKind.MODEL_RESPONSE
        and event.payload["purpose"] == "agent"
    ]
    tool = next(
        event for event in result.trace if event.kind == TraceKind.TOOL_RESULT
    )
    requests = [
        event for event in result.trace if event.kind == TraceKind.MODEL_REQUEST
    ]
    assert [event.duration_seconds for event in responses] == pytest.approx(
        [1.24, 2.56]
    )
    assert tool.duration_seconds == pytest.approx(0.36)
    assert all(event.duration_seconds is None for event in requests)


def test_reusing_runner_starts_a_new_total_run_clock() -> None:
    clock = ManualClock()

    class ReusableClient(FakeClient):
        def stream(self, messages, tools):
            clock.value += 1.0
            return super().stream(messages, tools)

    runner = AgentRunner(
        ReusableClient(
            [
                [final_delta("第一个回答", [])],
                [final_delta("第二个回答", [])],
            ],
            checker_responses=[checker_response("pass"), checker_response("pass")],
        ),
        FakeSearch([]),
        clock=clock,
        max_run_seconds=10.0,
    )

    first = runner.run([{"role": "user", "content": "第一个问题"}])
    clock.value += 20.0
    second = runner.run([{"role": "user", "content": "第二个问题"}])

    assert first.response.answer == "第一个回答"
    assert second.response.answer == "第二个回答"
    assert second.trace[0].elapsed_ms == 0


def test_invalid_second_tool_call_prevents_every_tool_from_running() -> None:
    calls = (
        ToolCallDelta(
            index=0,
            id="call-valid",
            type="function",
            name="search_corpus",
            arguments='{"query":"异化"}',
        ),
        ToolCallDelta(
            index=1,
            id="call-invalid",
            type="function",
            name="unknown_tool",
            arguments='{"query":"劳动"}',
        ),
    )
    search = FakeSearch([])

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient(
                [[ModelDelta("response", "deepseek-flash", tool_calls=calls, finish_reason="tool_calls")]]
            ),
            search,
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE
    assert search.queries == []


def test_iteration_limit_rejects_unexpected_wrapup_tools_without_executing_them() -> None:
    material = fragment()
    responses = [tool_response(f"call-{index}", f"查询{index}") for index in range(3)]
    search_responses = [
        SearchResponse(
            query=f"查询{index}",
            fragments=(material,),
        )
        for index in range(2)
    ]
    responses.append(tool_response("forbidden", "不能搜索"))
    client = FakeClient(responses)
    search = FakeSearch(search_responses)

    search.responses.append(SearchResponse("查询2", (material,)))
    with pytest.raises(AgentRunError, match="closing") as caught:
        AgentRunner(client, search, max_iterations=3).run(
            [{"role": "user", "content": "问题"}]
        )

    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE
    assert len(client.calls) == 4
    assert search.queries == ["查询0", "查询1", "查询2"]


def test_final_answer_on_last_iteration_succeeds() -> None:
    client = FakeClient(
        [tool_response(), [final_delta("最终回答", [])]]
    )
    search = FakeSearch([SearchResponse("异化劳动", ())])

    result = AgentRunner(client, search, max_iterations=2).run(
        [{"role": "user", "content": "问题"}]
    )

    assert result.response.answer == "最终回答"
    assert len(client.calls) == 2


def test_reused_tool_call_identifier_is_rejected_before_next_search() -> None:
    client = FakeClient(
        [tool_response("call-repeat", "异化"), tool_response("call-repeat", "劳动")]
    )
    search = FakeSearch([SearchResponse("异化", ())])

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(client, search).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE
    assert search.queries == ["异化"]


def test_tool_calls_accept_stop_but_reject_abnormal_finish_reason() -> None:
    ok_client = FakeClient(
        [tool_response(finish_reason="stop"), [final_delta("回答", [])]]
    )
    AgentRunner(ok_client, FakeSearch([SearchResponse("异化劳动", ())])).run(
        [{"role": "user", "content": "问题"}]
    )

    bad_search = FakeSearch([])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient([tool_response(finish_reason="length")]),
            bad_search,
        ).run([{"role": "user", "content": "问题"}])

    assert caught.value.code == AgentErrorCode.PROVIDER_ERROR
    assert caught.value.details["finish_reason"] == "length"
    assert bad_search.queries == []


@pytest.mark.parametrize(
    "delta",
    [
        ModelDelta(
            response_id="bad",
            model="deepseek-flash",
            content='{"answer":"回答","evidence":[]}',
            finish_reason="length",
        ),
        ModelDelta(
            response_id="bad",
            model="deepseek-flash",
            content='{"answer":"回答","evidence":[]}',
            finish_reason="tool_calls",
        ),
    ],
)
def test_invalid_finish_reason_never_becomes_a_final_answer(delta: ModelDelta) -> None:
    resets: list[int] = []
    with pytest.raises(AgentRunError, match="finish reason"):
        AgentRunner(
            FakeClient([[delta]]),
            FakeSearch([]),
            max_auto_retries=0,
            on_reasoning_reset=resets.append,
        ).run(
            [{"role": "user", "content": "问题"}]
        )

    assert resets == [0]


def test_cancelled_run_does_not_start_a_paid_request() -> None:
    client = FakeClient([[final_delta("不应调用", [])]])

    with pytest.raises(AgentRunError, match="cancelled") as caught:
        AgentRunner(
            client,
            FakeSearch([]),
            is_cancelled=lambda: True,
        ).run([{"role": "user", "content": "问题"}])

    assert client.calls == []
    assert caught.value.trace[-1].kind == "error"
    assert caught.value.code == "cancelled"
    assert caught.value.trace[-1].payload["code"] == "cancelled"


def test_cancel_just_before_worker_starts_is_not_lost() -> None:
    client = FakeClient([[final_delta("不应调用", [])]])
    runner = AgentRunner(client, FakeSearch([]))

    runner.cancel()
    with pytest.raises(AgentRunError, match="cancelled"):
        runner.run([{"role": "user", "content": "问题"}])

    assert client.calls == []


def test_provider_exception_preserves_structured_details_and_redacts_secret() -> None:
    clock = ManualClock()
    class ProviderFailure(RuntimeError):
        status_code = 401
        request_id = "request-123"
        body = {
            "error": {
                "message": "invalid secret-value",
                "code": "auth_failed",
                "provider_extra": {"retryable": False},
            }
        }

    class FailingClient:
        def stream(self, messages, tools):
            clock.value += 0.6
            raise ProviderFailure("Authorization: Bearer secret-value")

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FailingClient(),
            FakeSearch([]),
            redact_values=("secret-value",),
            clock=clock,
        ).run(
            [{"role": "user", "content": "问题"}]
        )

    assert caught.value.code == AgentErrorCode.PROVIDER_ERROR
    assert caught.value.details["status_code"] == 401
    assert caught.value.details["request_id"] == "request-123"
    assert caught.value.details["body"]["error"]["code"] == "auth_failed"
    assert caught.value.details["body"]["error"]["provider_extra"] == {
        "retryable": False
    }
    assert "secret-value" not in str(caught.value)
    assert "secret-value" not in str(caught.value.trace)
    assert [event.kind for event in caught.value.trace] == [
        "model_request",
        "error",
    ]
    assert caught.value.trace[-1].duration_seconds == pytest.approx(0.6)


def test_interrupted_partial_model_response_owns_duration_once() -> None:
    clock = ManualClock()

    class PartialFailureClient:
        def stream(self, messages, tools):
            yield ModelDelta(
                response_id="partial",
                model="deepseek-flash",
                content='{"answer":"未完成',
            )
            clock.value += 0.8
            raise RuntimeError("stream interrupted")

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            PartialFailureClient(),
            FakeSearch([]),
            clock=clock,
        ).run([{"role": "user", "content": "问题"}])

    assert [event.kind for event in caught.value.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
        TraceKind.ERROR,
    ]
    assert caught.value.trace[1].payload["completed"] is False
    assert caught.value.trace[1].duration_seconds == pytest.approx(0.8)
    assert caught.value.trace[-1].duration_seconds is None
    assert caught.value.trace[-1].payload["code"] == "provider_error"
    assert caught.value.trace[-1].payload["details"] == caught.value.details


def test_invalid_final_json_never_displays_candidate_answer() -> None:
    visible: list[str] = []
    resets: list[int] = []
    delta = ModelDelta(
        response_id="bad",
        model="deepseek-flash",
        content='{"answer":"临时回答","evidence":',
        finish_reason="stop",
    )

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            FakeClient([[delta]]),
            FakeSearch([]),
            on_reasoning_delta=visible.append,
            on_reasoning_reset=resets.append,
            max_auto_retries=0,
        ).run([{"role": "user", "content": "问题"}])

    assert visible == []
    assert resets == [0]
    assert caught.value.code == AgentErrorCode.INVALID_MODEL_RESPONSE
    assert caught.value.trace[-1].payload["stage"] == "final_response_validation"
    assert caught.value.trace[-1].payload["code"] == "invalid_model_response"


def test_search_failure_records_tool_stage_without_raw_exception_text() -> None:
    clock = ManualClock()

    class FailingSearch:
        def search(self, query: str):
            clock.value += 0.75
            raise RetrievalError("index could not be read")

    with pytest.raises(AgentRunError, match="corpus search failed") as caught:
        AgentRunner(
            FakeClient([tool_response()]),
            FailingSearch(),
            clock=clock,
        ).run(
            [{"role": "user", "content": "问题"}]
        )

    assert caught.value.code == AgentErrorCode.MATERIAL_ERROR
    assert caught.value.trace[-1].payload["code"] == "material_error"
    assert caught.value.trace[-1].payload["stage"] == "tool_execution"
    assert caught.value.trace[-1].duration_seconds == pytest.approx(0.75)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (SearchQueryError("no searchable terms"), AgentErrorCode.INVALID_MODEL_RESPONSE),
        (RuntimeError("unexpected bug"), AgentErrorCode.UNEXPECTED_ERROR),
    ],
)
def test_search_failures_keep_distinct_error_categories(failure, expected) -> None:
    class FailingSearch:
        def search(self, query: str):
            raise failure

    with pytest.raises(AgentRunError) as caught:
        AgentRunner(FakeClient([tool_response()]), FailingSearch()).run(
            [{"role": "user", "content": "问题"}]
        )

    assert caught.value.code == expected
    assert caught.value.details["message"] == str(failure)


def test_cancel_actively_closes_a_blocked_stream_and_clears_output() -> None:
    entered = Event()
    released = Event()
    resets: list[int] = []
    caught: list[BaseException] = []

    class BlockingClient:
        def stream(self, messages, tools):
            yield ModelDelta(
                response_id="partial",
                model="deepseek-flash",
                content='{"answer":"临时内容',
            )
            entered.set()
            released.wait(5)
            raise RuntimeError("stream closed")

        def cancel(self) -> None:
            released.set()

    runner = AgentRunner(
        BlockingClient(),
        FakeSearch([]),
        on_reasoning_reset=resets.append,
    )

    def execute() -> None:
        try:
            runner.run([{"role": "user", "content": "问题"}])
        except BaseException as error:
            caught.append(error)

    thread = Thread(target=execute)
    thread.start()
    assert entered.wait(1)
    runner.cancel()
    thread.join(1)

    assert not thread.is_alive()
    assert len(caught) == 1
    assert isinstance(caught[0], AgentRunError)
    assert "cancelled" in str(caught[0])
    assert caught[0].code == "cancelled"
    assert caught[0].trace[-1].payload["code"] == "cancelled"
    response = caught[0].trace[-2]
    assert response.kind == "model_response"
    assert response.payload["completed"] is False
    assert response.payload["content"] == '{"answer":"临时内容'
    assert resets == [0]


def test_tool_result_hides_corpus_digest_from_model() -> None:
    material = fragment()
    search_result = SearchResponse(
        query="异化劳动",
        fragments=(material,),
        corpus_digest="private-corpus-digest",
    )
    client = FakeClient(
        [tool_response(), [final_delta("你好", [])]]
    )

    result = AgentRunner(client, FakeSearch([search_result])).run(
        [{"role": "user", "content": "问题"}]
    )

    assert "private-corpus-digest" not in client.calls[1][0][-1]["content"]
    tool_index = next(
        index for index, message in enumerate(result.messages)
        if message.get("role") == "tool"
    )
    assert result.message_metadata[tool_index] == {
        "corpus_digest": "private-corpus-digest"
    }


def test_historical_tool_call_identifier_cannot_be_echoed() -> None:
    old_call_id = "call_old_sensitive"
    history = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": old_call_id,
                    "type": "function",
                    "function": {
                        "name": "search_corpus",
                        "arguments": '{"query":"异化"}',
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": old_call_id, "content": "{}"},
        {"role": "user", "content": "继续"},
    ]
    client = FakeClient([[final_delta(f"内部编号 {old_call_id}", [])]])

    with pytest.raises(AgentRunError, match="internal"):
        AgentRunner(client, FakeSearch([])).run(history)


class RetryableStatusError(RuntimeError):
    def __init__(self, status_code: int, retry_after: str | None = None) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.response = SimpleNamespace(
            headers=(
                {"retry-after": retry_after}
                if retry_after is not None
                else {}
            )
        )


def test_retryable_main_request_retries_same_react_iteration() -> None:
    waits: list[float] = []
    client = FakeClient(
        [
            RetryableStatusError(503),
            [final_delta("你好。", [])],
        ]
    )

    result = AgentRunner(
        client,
        FakeSearch([]),
        retry_waiter=lambda seconds: waits.append(seconds) or False,
    ).run([{"role": "user", "content": "你好"}])

    requests = [
        event
        for event in result.trace
        if event.kind == TraceKind.MODEL_REQUEST
        and event.payload["purpose"] == "agent"
    ]
    assert [
        (event.payload["request_number"], event.payload["attempt"])
        for event in requests
    ] == [(1, 1), (1, 2)]
    assert waits == [0.5]
    assert len(client.calls) == 2


def test_main_request_honors_short_retry_after_and_stops_on_long_value() -> None:
    waits: list[float] = []
    short = FakeClient(
        [
            RetryableStatusError(429, "2"),
            [final_delta("完成。", [])],
        ]
    )
    AgentRunner(
        short,
        FakeSearch([]),
        retry_waiter=lambda seconds: waits.append(seconds) or False,
    ).run([{"role": "user", "content": "继续"}])
    assert waits == [2.0]

    long = FakeClient([RetryableStatusError(429, "31")])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            long,
            FakeSearch([]),
            retry_waiter=lambda seconds: waits.append(seconds) or False,
        ).run([{"role": "user", "content": "继续"}])
    assert caught.value.code == AgentErrorCode.PROVIDER_ERROR
    assert len(long.calls) == 1


def test_checker_retries_without_consuming_an_agent_iteration() -> None:
    client = FakeClient(
        [[final_delta("你好。", [])]],
        [RetryableStatusError(503), checker_response("pass")],
    )

    result = AgentRunner(
        client,
        FakeSearch([]),
        retry_waiter=lambda _seconds: False,
    ).run([{"role": "user", "content": "你好"}])

    checker_requests = [
        event
        for event in result.trace
        if event.kind == TraceKind.MODEL_REQUEST
        and event.payload["purpose"] == "empty_evidence_checker"
    ]
    assert [event.payload["attempt"] for event in checker_requests] == [1, 2]
    assert len(client.calls) == 1


def test_each_react_request_is_counted_and_hard_limit_stops_before_send() -> None:
    material = fragment()
    search_result = SearchResponse("异化劳动", (material,), "digest")
    client = FakeClient(
        [
            tool_response(),
            [
                final_delta(
                    "劳动的对象是人的类生活的对象化。",
                    [
                        {
                            "claim_text": "劳动的对象是人的类生活的对象化。",
                            "type": "direct",
                            "fragment_ids": [material.fragment_id],
                        }
                    ],
                )
            ],
        ]
    )

    AgentRunner(client, FakeSearch([search_result])).run(
        [{"role": "user", "content": "解释异化劳动"}]
    )

    assert len(client.counted_requests) == 2
    assert any(
        message.get("role") == "tool"
        for message in client.counted_requests[1][0]
    )

    class OversizeClient(FakeClient):
        def count_stream_input(self, messages, tools) -> int:
            return 100

    oversize = OversizeClient([[final_delta("不应发送", [])]])
    with pytest.raises(AgentRunError) as caught:
        AgentRunner(
            oversize,
            FakeSearch([]),
            context_window=100,
            max_output_tokens=10,
        ).run([{"role": "user", "content": "问题"}])
    assert caught.value.code == AgentErrorCode.CONTEXT_ERROR
    assert oversize.calls == []
