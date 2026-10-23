from types import SimpleNamespace
from threading import Event, Thread

import pytest

from persona_atlas.llm.client import DeepSeekClient, ModelRequestCancelled
from persona_atlas.llm.settings import ModelSettings


class FakeCompletions:
    def __init__(self, responses: list[object]) -> None:
        self.responses = responses
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        return self.responses.pop(0)


class FakeOpenAI:
    def __init__(self, completions: FakeCompletions) -> None:
        self.chat = SimpleNamespace(completions=completions)


def chunk(
    *,
    content: str | None = None,
    reasoning: str | None = None,
    tool_calls: list[object] | None = None,
    finish_reason: str | None = None,
    usage: object | None = None,
) -> object:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    delta.reasoning_content = reasoning
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)],
        usage=usage,
        id="response-1",
        model="deepseek-flash",
    )


def test_stream_sends_minimal_approved_parameters_and_exposes_deltas() -> None:
    tool_delta = SimpleNamespace(
        index=0,
        id="call-1",
        type="function",
        function=SimpleNamespace(name="search_corpus", arguments='{"query":"异化"}'),
    )
    usage = SimpleNamespace(
        prompt_tokens=12,
        completion_tokens=4,
        total_tokens=16,
        prompt_cache_hit_tokens=8,
        prompt_cache_miss_tokens=4,
    )
    completions = FakeCompletions(
        [[
            chunk(reasoning="思考", tool_calls=[tool_delta]),
            chunk(content="", finish_reason="tool_calls", usage=usage),
        ]]
    )
    client = DeepSeekClient(
        ModelSettings(reasoning_effort="high"),
        "secret",
        client=FakeOpenAI(completions),
    )
    messages = [{"role": "user", "content": "解释异化"}]
    tools = [{"type": "function", "function": {"name": "search_corpus"}}]

    deltas = list(client.stream(messages, tools))

    request = completions.calls[0]
    assert request == client.build_stream_request(messages, tools)
    assert request["model"] == "deepseek-flash"
    assert request["messages"] == messages
    assert request["tools"] == tools
    assert request["stream"] is True
    assert "response_format" not in request
    assert request["max_tokens"] == 8192
    assert request["reasoning_effort"] == "high"
    assert request["extra_body"] == {"thinking": {"type": "enabled"}}
    assert "tool_choice" not in request
    assert deltas[0].reasoning_content == "思考"
    assert deltas[0].tool_calls[0].id == "call-1"
    assert deltas[-1].finish_reason == "tool_calls"
    assert deltas[-1].usage.prompt_cache_hit_tokens == 8


def test_none_effort_disables_thinking_and_connection_test_is_small() -> None:
    connection_response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
    )
    completions = FakeCompletions(
        [
            [chunk(content='{"answer":"你好","evidence":[]}', finish_reason="stop")],
            connection_response,
        ]
    )
    client = DeepSeekClient(
        ModelSettings(reasoning_effort="none"),
        "secret",
        client=FakeOpenAI(completions),
    )

    list(client.stream([{"role": "user", "content": "你好"}], []))
    assert client.test_connection()

    stream_request, test_request = completions.calls
    assert stream_request["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in stream_request
    assert test_request["max_tokens"] == 16
    assert test_request["stream"] is False
    assert "tools" not in test_request


def test_custom_output_limits_and_closing_request_are_used():
    completions = FakeCompletions([])
    client = DeepSeekClient(ModelSettings(max_output_tokens=2345,
                           checker_max_output_tokens=123, summary_max_output_tokens=456),
                           "fake-key", client=FakeOpenAI(completions))
    request = client.build_stream_request([{"role": "user", "content": "收尾"}], [])
    assert "tools" not in request and "tool_choice" not in request
    assert request["max_tokens"] == 2345
    assert client.build_checker_request("问", "答")["max_tokens"] == 123
    assert client.build_summary_request([])["max_tokens"] == 456


def test_summary_call_has_no_tools_or_thinking() -> None:
    tool_call = SimpleNamespace(
        id="unexpected-tool",
        type="function",
        function=SimpleNamespace(name="unexpected", arguments='{"value":1}'),
    )
    message = SimpleNamespace(
        content="  保留的摘要\n",
        reasoning_content="供应商仍返回的思考",
        tool_calls=[tool_call],
    )
    summary_response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")]
    )
    completions = FakeCompletions([summary_response])
    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=FakeOpenAI(completions),
    )

    result = client.summarize(
        [
            {"role": "system", "content": "摘要规则"},
            {"role": "system", "content": "此前已有摘要：\n更早的摘要"},
            {"role": "user", "content": "旧问题"},
            {"role": "assistant", "content": "旧回答"},
        ],
    )

    assert result.content == "  保留的摘要\n"
    assert result.response_id is None
    assert result.model is None
    assert result.usage is None
    assert result.reasoning_content == "供应商仍返回的思考"
    assert result.tool_calls == (
        {
            "id": "unexpected-tool",
            "type": "function",
            "function": {"name": "unexpected", "arguments": '{"value":1}'},
        },
    )
    assert result.finish_reason == "stop"
    request = completions.calls[0]
    assert request == client.build_summary_request(
        [
            {"role": "system", "content": "摘要规则"},
            {"role": "system", "content": "此前已有摘要：\n更早的摘要"},
            {"role": "user", "content": "旧问题"},
            {"role": "assistant", "content": "旧回答"},
        ]
    )
    assert request["stream"] is False
    assert request["max_tokens"] == 4096
    assert request["extra_body"] == {"thinking": {"type": "disabled"}}
    assert request["messages"][0] == {"role": "system", "content": "摘要规则"}
    assert request["messages"][1] == {
        "role": "system",
        "content": "此前已有摘要：\n更早的摘要",
    }
    assert "tools" not in request
    assert "response_format" not in request


def test_empty_evidence_checker_uses_small_json_request_without_tools_or_thinking() -> None:
    message = SimpleNamespace(
        content='{"decision":"retry","feedback":"人物经历需要材料。"}',
        reasoning_content=None,
        tool_calls=[],
    )
    response = SimpleNamespace(
        id="checker-1",
        model="deepseek-flash",
        usage=None,
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
    )
    completions = FakeCompletions([response])
    client = DeepSeekClient(
        ModelSettings(reasoning_effort="high"),
        "secret",
        client=FakeOpenAI(completions),
    )

    result = client.check_empty_evidence(
        "我最近总是熬夜，很累",
        "我年轻时也经常熬夜写作。",
    )

    request = completions.calls[0]
    assert request == client.build_checker_request(
        "我最近总是熬夜，很累",
        "我年轻时也经常熬夜写作。",
    )
    assert request["stream"] is False
    assert "response_format" not in request
    assert request["max_tokens"] == 512
    assert request["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "tools" not in request
    assert "reasoning_effort" not in request
    assert "我最近总是熬夜，很累" in request["messages"][-1]["content"]
    assert "我年轻时也经常熬夜写作。" in request["messages"][-1]["content"]
    assert result.content == message.content
    assert result.finish_reason == "stop"


def test_empty_checker_content_is_returned_for_runner_validation() -> None:
    response = SimpleNamespace(
        id="checker-empty",
        model="deepseek-flash",
        usage=None,
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=None,
                    reasoning_content=None,
                    tool_calls=[],
                ),
                finish_reason="stop",
            )
        ],
    )
    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=FakeOpenAI(FakeCompletions([response])),
    )

    result = client.check_empty_evidence("问题", "候选回答")

    assert result.content is None


def test_sdk_client_disables_automatic_paid_retries(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_openai(**kwargs: object) -> FakeOpenAI:
        captured.update(kwargs)
        return FakeOpenAI(FakeCompletions([]))

    monkeypatch.setattr("persona_atlas.llm.client.OpenAI", fake_openai)

    DeepSeekClient(ModelSettings(), "secret")

    assert captured["max_retries"] == 0


def test_missing_cache_usage_is_kept_unknown() -> None:
    usage = SimpleNamespace(
        prompt_tokens=12,
        completion_tokens=4,
        total_tokens=16,
    )
    completions = FakeCompletions(
        [[chunk(content='{"answer":"你好","evidence":[]}', finish_reason="stop", usage=usage)]]
    )
    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=FakeOpenAI(completions),
    )

    result = list(client.stream([{"role": "user", "content": "你好"}], []))[-1]

    assert result.usage is not None
    assert result.usage.prompt_cache_hit_tokens is None
    assert result.usage.prompt_cache_miss_tokens is None


def test_cancel_closes_the_active_sdk_stream() -> None:
    entered = Event()
    closed = Event()

    class BlockingStream:
        def __iter__(self):
            entered.set()
            closed.wait(5)
            return iter(())

        def close(self) -> None:
            closed.set()

    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=FakeOpenAI(FakeCompletions([BlockingStream()])),
    )
    thread = Thread(
        target=lambda: list(
            client.stream([{"role": "user", "content": "问题"}], [])
        )
    )

    thread.start()
    assert entered.wait(1)
    client.cancel()
    thread.join(1)

    assert closed.is_set()
    assert not thread.is_alive()


def test_cancel_closes_client_while_sdk_create_is_blocked() -> None:
    entered = Event()
    released = Event()
    caught: list[BaseException] = []

    class EmptyStream:
        def __iter__(self):
            return iter(())

        def close(self) -> None:
            pass

    class BlockingCompletions:
        def create(self, **kwargs: object) -> EmptyStream:
            entered.set()
            released.wait(5)
            return EmptyStream()

    class BlockingOpenAI:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=BlockingCompletions())

        def close(self) -> None:
            released.set()

    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=BlockingOpenAI(),
    )

    def execute() -> None:
        try:
            list(client.stream([{"role": "user", "content": "问题"}], []))
        except BaseException as error:
            caught.append(error)

    thread = Thread(target=execute)
    thread.start()
    assert entered.wait(1)
    client.cancel()
    thread.join(1)

    assert not thread.is_alive()
    assert len(caught) == 1
    assert isinstance(caught[0], ModelRequestCancelled)


def test_cancel_closes_client_while_summary_is_blocked() -> None:
    entered = Event()
    released = Event()
    caught: list[BaseException] = []

    class BlockingCompletions:
        def create(self, **kwargs: object) -> object:
            entered.set()
            released.wait(5)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="摘要"))]
            )

    class BlockingOpenAI:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=BlockingCompletions())

        def close(self) -> None:
            released.set()

    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=BlockingOpenAI(),
    )

    def execute() -> None:
        try:
            client.summarize([{"role": "user", "content": "旧对话"}])
        except BaseException as error:
            caught.append(error)

    thread = Thread(target=execute)
    thread.start()
    assert entered.wait(1)
    client.cancel()
    thread.join(1)

    assert not thread.is_alive()
    assert len(caught) == 1
    assert isinstance(caught[0], ModelRequestCancelled)


def test_cancel_closes_client_while_connection_test_is_blocked() -> None:
    entered = Event()
    released = Event()
    caught: list[BaseException] = []

    class BlockingCompletions:
        def create(self, **kwargs: object) -> object:
            entered.set()
            released.wait(5)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
            )

    class BlockingOpenAI:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=BlockingCompletions())

        def close(self) -> None:
            released.set()

    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=BlockingOpenAI(),
    )

    def execute() -> None:
        try:
            client.test_connection()
        except BaseException as error:
            caught.append(error)

    thread = Thread(target=execute)
    thread.start()
    assert entered.wait(1)
    client.cancel()
    thread.join(1)

    assert not thread.is_alive()
    assert len(caught) == 1
    assert isinstance(caught[0], ModelRequestCancelled)


def test_cancel_before_connection_test_prevents_request_from_starting() -> None:
    completions = FakeCompletions([])
    client = DeepSeekClient(
        ModelSettings(),
        "secret",
        client=FakeOpenAI(completions),
    )

    client.cancel()

    with pytest.raises(ModelRequestCancelled):
        client.test_connection()
    assert completions.calls == []


def test_owned_sdk_client_is_rebuilt_after_create_stage_cancel(monkeypatch) -> None:
    entered = Event()
    released = Event()
    created: list[object] = []

    class EmptyStream:
        def __iter__(self):
            return iter(())

        def close(self) -> None:
            pass

    class BlockingClient:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=self)

        def create(self, **kwargs: object) -> EmptyStream:
            entered.set()
            released.wait(5)
            return EmptyStream()

        def close(self) -> None:
            released.set()

    healthy_stream = [
        chunk(content='{"answer":"恢复","evidence":[]}', finish_reason="stop")
    ]

    def factory(**kwargs: object) -> object:
        if not created:
            value: object = BlockingClient()
        else:
            value = FakeOpenAI(FakeCompletions([healthy_stream]))
        created.append(value)
        return value

    monkeypatch.setattr("persona_atlas.llm.client.OpenAI", factory)
    client = DeepSeekClient(ModelSettings(), "secret")
    first_errors: list[BaseException] = []

    def first_request() -> None:
        try:
            list(client.stream([{"role": "user", "content": "问题"}], []))
        except BaseException as error:
            first_errors.append(error)

    thread = Thread(target=first_request)
    thread.start()
    assert entered.wait(1)
    client.cancel()
    thread.join(1)

    second = list(client.stream([{"role": "user", "content": "再试"}], []))

    assert isinstance(first_errors[0], ModelRequestCancelled)
    assert second[-1].finish_reason == "stop"
    assert len(created) == 2
