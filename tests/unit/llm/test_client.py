from types import SimpleNamespace

from persona_atlas.llm.client import DeepSeekClient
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
    assert request["model"] == "deepseek-flash"
    assert request["messages"] == messages
    assert request["tools"] == tools
    assert request["stream"] is True
    assert request["response_format"] == {"type": "json_object"}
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


def test_summary_call_has_no_tools_or_thinking() -> None:
    summary_response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="保留的摘要"))]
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

    assert result == "保留的摘要"
    request = completions.calls[0]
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
