from hashlib import sha256
from pathlib import Path

from mind_spark.agent.runner import SEARCH_TOOL
from mind_spark.llm.client import DeepSeekClient
from mind_spark.llm.deepseek_v41.encoding import encode_messages
from mind_spark.llm.settings import ModelSettings
from mind_spark.llm.token_counting import DeepSeekV41TokenCounter


def test_pinned_renderer_and_tokenizer_match_the_fixed_offline_sample() -> None:
    resources = Path(__file__).parents[3] / "src" / "mind_spark" / "llm" / "deepseek_v41"
    renderer_path = resources / "encoding.py"
    tokenizer_path = resources / "tokenizer.json"

    assert sha256(renderer_path.read_bytes()).hexdigest() == (
        "13231c592e958fb39e2af6001dae69d90e7a36b265702b9b390236fb387599e2"
    )
    assert tokenizer_path.stat().st_size == 6_367_257
    assert sha256(tokenizer_path.read_bytes()).hexdigest() == (
        "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
    )
    prompt = encode_messages(
        [
            {"role": "system", "content": "规则"},
            {"role": "user", "content": "你好"},
        ],
        thinking_mode="chat",
    )
    assert prompt == (
        "<｜begin▁of▁sentence｜><｜System｜>规则"
        "<｜User｜>你好<｜Assistant｜></think>"
    )
    counter = DeepSeekV41TokenCounter.from_bundled_resources()
    assert counter.count_request(
        {
            "messages": [
                {"role": "system", "content": "规则"},
                {"role": "user", "content": "你好"},
            ],
            "extra_body": {"thinking": {"type": "disabled"}},
        }
    ) == 7


def test_counter_counts_the_exact_main_and_summary_requests() -> None:
    client = DeepSeekClient(ModelSettings(), "secret", client=object())
    messages = [
        {"role": "system", "content": "规则"},
        {"role": "user", "content": "解释异化"},
    ]

    summary_tokens = client.count_summary_input(messages)
    main_tokens = client.count_stream_input(messages, [SEARCH_TOOL])

    assert summary_tokens > 0
    assert main_tokens > summary_tokens


def test_counter_does_not_modify_the_request_it_counts() -> None:
    counter = DeepSeekV41TokenCounter.from_bundled_resources()
    request = {
        "messages": [
            {"role": "system", "content": "规则"},
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "需要查资料",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "search_corpus",
                            "arguments": '{"query":"异化"}',
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": '{"fragments":[]}',
            },
        ],
        "tools": [SEARCH_TOOL],
        "response_format": {"type": "json_object"},
        "reasoning_effort": "high",
        "extra_body": {"thinking": {"type": "enabled"}},
    }
    original = repr(request)

    assert counter.count_request(request) > 0
    assert repr(request) == original


def test_counter_accepts_non_standard_reasoning_effort_levels() -> None:
    counter = DeepSeekV41TokenCounter.from_bundled_resources()
    for effort in ("minimal", "medium", "xhigh"):
        tokens = counter.count_request(
            {
                "messages": [
                    {"role": "system", "content": "规则"},
                    {"role": "user", "content": "你好"},
                ],
                "reasoning_effort": effort,
                "extra_body": {"thinking": {"type": "enabled"}},
            }
        )
        assert tokens > 0
