import json
from pathlib import Path
from threading import Event, Thread

import pytest

from persona_atlas.agent.runner import AgentRunError, AgentRunner, TraceEvent, TraceKind
from persona_atlas.llm.client import ModelDelta, ToolCallDelta
from persona_atlas.retrieval.search import CorpusFragment, SearchResponse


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
    def __init__(self, responses: list[list[ModelDelta]]) -> None:
        self.responses = responses
        self.calls: list[tuple[list[dict[str, object]], list[dict[str, object]]]] = []

    def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
    ) -> list[ModelDelta]:
        self.calls.append((messages, tools))
        return self.responses.pop(0)

    def build_stream_request(self, messages, tools):
        return {
            "model": "deepseek-flash",
            "messages": list(messages),
            "tools": list(tools),
            "stream": True,
            "stream_options": {"include_usage": True},
            "response_format": {"type": "json_object"},
            "max_tokens": 8192,
            "extra_body": {"thinking": {"type": "disabled"}},
        }


class FakeSearch:
    def __init__(self, responses: list[SearchResponse]) -> None:
        self.responses = responses
        self.queries: list[str] = []

    def search(self, query: str) -> SearchResponse:
        self.queries.append(query)
        return self.responses.pop(0)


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


def tool_response(
    call_id: str = "call-1", query: str = "异化劳动"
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
            finish_reason="tool_calls",
        ),
    ]


def test_ordinary_conversation_finishes_without_search() -> None:
    client = FakeClient([[final_delta("你好，很高兴和你聊聊。", [])]])
    search = FakeSearch([])
    visible: list[str] = []
    runner = AgentRunner(client, search, on_answer_delta=visible.append)

    result = runner.run([{"role": "user", "content": "你好"}])

    assert result.response.answer == "你好，很高兴和你聊聊。"
    assert result.response.evidence == ()
    assert search.queries == []
    assert len(client.calls) == 1
    assert "".join(visible) == result.response.answer
    assert result.messages[-1]["role"] == "assistant"
    assert [event.kind for event in result.trace] == [
        TraceKind.MODEL_REQUEST,
        TraceKind.MODEL_RESPONSE,
    ]
    assert result.trace[0].payload == {
        "purpose": "agent",
        "request_number": 1,
        "request": {
            "model": "deepseek-flash",
            "messages": [{"role": "user", "content": "你好"}],
            "tools": result.trace[0].payload["request"]["tools"],
            "stream": True,
            "stream_options": {"include_usage": True},
            "response_format": {"type": "json_object"},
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


def test_trace_event_rejects_unknown_new_kind() -> None:
    with pytest.raises(ValueError, match="unsupported Trace kind"):
        TraceEvent(0, "invented_kind", 0, {})


def test_search_result_is_returned_to_model_and_can_support_final_answer() -> None:
    material = fragment()
    search_result = SearchResponse(
        query="异化劳动",
        fragments=(material,),
        searches_remaining=2,
        search_closed=False,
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
                    searches_remaining=2,
                    search_closed=False,
                )
            ]
        ),
        on_status=statuses.append,
    )

    runner.run([{"role": "user", "content": "解释异化劳动"}])

    assert statuses == ["正在查找材料", "正在生成"]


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


def test_multiple_or_invalid_tool_calls_fail_without_searching() -> None:
    calls = tuple(
        ToolCallDelta(
            index=index,
            id=f"call-{index}",
            type="function",
            name="search_corpus",
            arguments='{"query":"异化"}',
        )
        for index in range(2)
    )
    client = FakeClient(
        [[
            ModelDelta(
                response_id="bad",
                model="deepseek-flash",
                tool_calls=calls,
                finish_reason="tool_calls",
            )
        ]]
    )
    search = FakeSearch([])

    with pytest.raises(AgentRunError, match="one tool call"):
        AgentRunner(client, search).run([{"role": "user", "content": "问题"}])

    assert search.queries == []


def test_fourth_search_request_is_rejected_without_a_fifth_model_call() -> None:
    material = fragment()
    responses = [tool_response(f"call-{index}", f"查询{index}") for index in range(4)]
    search_responses = [
        SearchResponse(
            query=f"查询{index}",
            fragments=(material,),
            searches_remaining=3 - index,
            search_closed=index == 3,
        )
        for index in range(1, 4)
    ]
    client = FakeClient(responses)
    search = FakeSearch(search_responses)

    with pytest.raises(AgentRunError, match="search limit"):
        AgentRunner(client, search).run([{"role": "user", "content": "问题"}])

    assert len(client.calls) == 4
    assert search.queries == ["查询0", "查询1", "查询2"]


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
    resets: list[bool] = []
    with pytest.raises(AgentRunError, match="finish reason"):
        AgentRunner(
            FakeClient([[delta]]),
            FakeSearch([]),
            on_answer_reset=lambda: resets.append(True),
        ).run(
            [{"role": "user", "content": "问题"}]
        )

    assert resets == [True]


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


def test_cancel_just_before_worker_starts_is_not_lost() -> None:
    client = FakeClient([[final_delta("不应调用", [])]])
    runner = AgentRunner(client, FakeSearch([]))

    runner.cancel()
    with pytest.raises(AgentRunError, match="cancelled"):
        runner.run([{"role": "user", "content": "问题"}])

    assert client.calls == []


def test_model_exception_is_wrapped_without_copying_secret_text() -> None:
    class FailingClient:
        def stream(self, messages, tools):
            raise RuntimeError("Authorization: Bearer secret-value")

    with pytest.raises(AgentRunError, match="RuntimeError") as caught:
        AgentRunner(FailingClient(), FakeSearch([])).run(
            [{"role": "user", "content": "问题"}]
        )

    assert "secret-value" not in str(caught.value)
    assert "secret-value" not in str(caught.value.trace)
    assert [event.kind for event in caught.value.trace] == [
        "model_request",
        "model_response",
        "error",
    ]
    assert caught.value.trace[1].payload["completed"] is False
    assert caught.value.trace[-1].payload == {
        "stage": "model_request",
        "error_type": "RuntimeError",
        "message": "model request failed (RuntimeError)",
    }


def test_invalid_final_json_clears_temporary_streamed_answer() -> None:
    visible: list[str] = []
    resets: list[bool] = []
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
            on_answer_delta=visible.append,
            on_answer_reset=lambda: resets.append(True),
        ).run([{"role": "user", "content": "问题"}])

    assert visible
    assert resets == [True]
    assert caught.value.trace[-1].payload["stage"] == "final_response_validation"
    assert caught.value.trace[-1].payload["error_type"] == "FinalResponseError"


def test_search_failure_records_tool_stage_without_raw_exception_text() -> None:
    class FailingSearch:
        def search(self, query: str):
            raise RuntimeError("Authorization: Bearer hidden-search-secret")

    with pytest.raises(AgentRunError, match="corpus search failed") as caught:
        AgentRunner(FakeClient([tool_response()]), FailingSearch()).run(
            [{"role": "user", "content": "问题"}]
        )

    assert "hidden-search-secret" not in str(caught.value.trace)
    assert caught.value.trace[-1].payload == {
        "stage": "tool_execution",
        "error_type": "RuntimeError",
        "message": "corpus search failed",
    }


def test_cancel_actively_closes_a_blocked_stream_and_clears_output() -> None:
    entered = Event()
    released = Event()
    resets: list[bool] = []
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
        on_answer_reset=lambda: resets.append(True),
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
    assert resets == [True]


def test_tool_result_hides_corpus_digest_from_model() -> None:
    material = fragment()
    search_result = SearchResponse(
        query="异化劳动",
        fragments=(material,),
        searches_remaining=2,
        search_closed=False,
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
