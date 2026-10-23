import json
from hashlib import sha256
from pathlib import Path

import pytest

from persona_atlas.agent.context import (
    ContextBuilder,
    ContextTooLongError,
    ConversationSummary,
    SummaryCallError,
)
from persona_atlas.agent.runner import SEARCH_TOOL
from persona_atlas.agent.turn import _context_run_error
from persona_atlas.llm.client import ModelRequestCancelled, SummaryResult
from persona_atlas.corpus.indexing import build_index
from persona_atlas.retrieval.search import SearchResponse, SearchSession
from persona_atlas.storage.conversations import StoredMessage


class FakeSummarizer:
    def __init__(
        self,
        result: str = "较早对话的摘要",
        *,
        finish_reason: str = "stop",
        tool_calls: tuple[dict[str, object], ...] = (),
    ) -> None:
        self.result = result
        self.finish_reason = finish_reason
        self.tool_calls = tool_calls
        self.calls: list[tuple[str | None, list[dict[str, object]]]] = []

    @staticmethod
    def _count(messages, tools=()) -> int:
        return len(
            json.dumps(
                {"messages": messages, "tools": tools},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    def count_stream_input(self, messages, tools) -> int:
        return self._count(messages, tools)

    def count_summary_input(self, messages) -> int:
        return self._count(messages)

    @staticmethod
    def build_summary_request(messages):
        return {
            "messages": list(messages),
            "max_tokens": 50,
        }

    def summarize(
        self,
        messages: list[dict[str, object]],
    ) -> SummaryResult:
        previous_summary = None
        if len(messages) > 1 and messages[1]["role"] == "system":
            previous_summary = str(messages[1]["content"])
        self.calls.append((previous_summary, messages))
        return SummaryResult(
            content=self.result,
            response_id="summary-response",
            model="deepseek-flash",
            usage=None,
            elapsed_ms=12,
            finish_reason=self.finish_reason,
            tool_calls=self.tool_calls,
        )


def stored(
    sequence: int,
    kind: str,
    api_message: dict[str, object],
    metadata: dict[str, object] | None = None,
) -> StoredMessage:
    return StoredMessage(
        id=f"msg-{sequence}",
        run_id=f"run-{sequence}",
        sequence=sequence,
        kind=kind,
        api_message=api_message,
        display_text=None,
        created_at="2026-10-12T00:00:00+00:00",
        metadata=dict(metadata or {}),
    )


def build_index_with_one_fragment(tmp_path: Path) -> tuple[Path, object, str]:
    source = b"source"
    digest = sha256(source).hexdigest()
    source_file = f"originals/test/{digest}.txt"
    source_path = tmp_path / source_file
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(source)
    works = tmp_path / "works"
    works.mkdir()
    (works / "test.md").write_text(
        f"""---
title: 测试作品
authors: [卡尔·马克思]
contributors: []
edition: 测试版
dates: {{written: 1844}}
text_status: 完整
source: 测试
source_file: {source_file}
source_sha256: "{digest}"
checked_on: 2026-10-12
---
# 正文

异化劳动表现为劳动者同自己的劳动产品相分离。
""",
        encoding="utf-8",
    )
    index_path = tmp_path / "index.db"
    built = build_index(works, index_path, tmp_path)
    result = SearchSession(index_path).search("异化")
    return index_path, result.fragments[0], built.corpus_digest


def tool_history(fragment: object, corpus_digest: str) -> list[StoredMessage]:
    call = {
        "role": "assistant",
        "content": "",
        "reasoning_content": "查找材料",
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
    }
    payload = SearchResponse(
        query="异化",
        fragments=(fragment,),
        corpus_digest=corpus_digest,
    ).to_tool_dict()
    return [
        stored(0, "user", {"role": "user", "content": "解释异化"}),
        stored(1, "assistant_tool", call),
        stored(
            2,
            "tool",
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": json.dumps(payload, ensure_ascii=False),
            },
            {"corpus_digest": corpus_digest},
        ),
        stored(
            3,
            "assistant_final",
            {
                "role": "assistant",
                "content": '{"answer":"旧回答","evidence":[]}',
            },
        ),
    ]


def test_default_system_prompt_states_evidence_output_boundaries(
    tmp_path: Path,
) -> None:
    index_path, _material, _digest = build_index_with_one_fragment(tmp_path)
    plan = ContextBuilder(index_path, FakeSummarizer()).build(
        [],
        {"role": "user", "content": "你好"},
    )

    prompt = str(plan.messages[0]["content"]).replace("\n", "")
    assert "基于内部材料构建的卡尔·马克思思想模型" in prompt
    assert "不是真实的马克思" in prompt
    assert "当前人物是卡尔·马克思" not in prompt
    assert "先写完 answer，再从 answer 中逐字复制 claim_text" in prompt
    assert "在开始输出最终 JSON 前，先决定本次 evidence 是否为空" in prompt
    assert "明确不归属于马克思的一般分析" in prompt
    assert "可以使用只描述当前对话的第一人称" in prompt
    assert "不能声称自己经历过真实历史事件" in prompt


def test_context_keeps_valid_tool_pair_and_loads_visible_material(
    tmp_path: Path,
) -> None:
    index_path, material, digest = build_index_with_one_fragment(tmp_path)
    history = tool_history(material, digest)
    builder = ContextBuilder(index_path, FakeSummarizer(), system_prompt="规则")

    plan = builder.build(history, {"role": "user", "content": "只说结论"})

    assert [message["role"] for message in plan.messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
    ]
    assert plan.visible_fragments == {material.fragment_id: material}
    assert plan.summary_update is None


def test_context_restores_a_complete_multi_tool_group(tmp_path: Path) -> None:
    index_path, material, digest = build_index_with_one_fragment(tmp_path)
    first_payload = SearchResponse(
        query="异化",
        fragments=(material,),
        corpus_digest=digest,
    ).to_tool_dict()
    second_payload = SearchResponse(
        query="劳动",
        fragments=(),
        corpus_digest=digest,
    ).to_tool_dict()
    history = [
        stored(0, "user", {"role": "user", "content": "解释异化"}),
        stored(
            1,
            "assistant_tool",
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "search_corpus",
                            "arguments": '{"query":"异化"}',
                        },
                    },
                    {
                        "id": "call-2",
                        "type": "function",
                        "function": {
                            "name": "search_corpus",
                            "arguments": '{"query":"劳动"}',
                        },
                    },
                ],
            },
        ),
        stored(
            2,
            "tool",
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": json.dumps(first_payload, ensure_ascii=False),
            },
            {"corpus_digest": digest},
        ),
        stored(
            3,
            "tool",
            {
                "role": "tool",
                "tool_call_id": "call-2",
                "content": json.dumps(second_payload, ensure_ascii=False),
            },
            {"corpus_digest": digest},
        ),
        stored(
            4,
            "assistant_final",
            {"role": "assistant", "content": '{"answer":"回答","evidence":[]}'},
        ),
    ]
    builder = ContextBuilder(index_path, FakeSummarizer(), system_prompt="规则")

    plan = builder.build(history, {"role": "user", "content": "继续"})

    assert [message["role"] for message in plan.messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "tool",
        "assistant",
        "user",
    ]
    assert plan.visible_fragments == {material.fragment_id: material}


def test_context_removes_stale_tool_call_and_result_as_one_pair(
    tmp_path: Path,
) -> None:
    index_path, material, _digest = build_index_with_one_fragment(tmp_path)
    history = tool_history(material, "old-corpus")
    builder = ContextBuilder(index_path, FakeSummarizer(), system_prompt="规则")

    plan = builder.build(history, {"role": "user", "content": "继续"})

    assert [message["role"] for message in plan.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert plan.visible_fragments == {}


@pytest.mark.parametrize("invalid_content", ["[]", '"text"', "1"])
def test_context_discards_non_object_tool_history(
    tmp_path: Path,
    invalid_content: str,
) -> None:
    index_path, material, digest = build_index_with_one_fragment(tmp_path)
    history = tool_history(material, digest)
    old_tool = history[2]
    history[2] = stored(
        old_tool.sequence,
        old_tool.kind,
        {
            "role": "tool",
            "tool_call_id": "call-1",
            "content": invalid_content,
        },
        {"corpus_digest": digest},
    )
    builder = ContextBuilder(index_path, FakeSummarizer(), system_prompt="规则")

    plan = builder.build(history, {"role": "user", "content": "继续"})

    assert [message["role"] for message in plan.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert plan.visible_fragments == {}


def test_context_compresses_oldest_complete_turn_only_after_threshold(
    tmp_path: Path,
) -> None:
    index_path, _material, _digest = build_index_with_one_fragment(tmp_path)
    summarizer = FakeSummarizer("保留用户早先要求和未解决问题。")
    history = [
        stored(0, "user", {"role": "user", "content": "第一问" * 25}),
        stored(
            1,
            "assistant_final",
            {"role": "assistant", "content": "第一答" * 25},
        ),
        stored(2, "user", {"role": "user", "content": "最近一问"}),
        stored(
            3,
            "assistant_final",
            {"role": "assistant", "content": "最近一答"},
        ),
    ]
    builder = ContextBuilder(
        index_path,
        summarizer,
        context_window=500,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="固定规则",
        tools=(),
    )

    plan = builder.build(history, {"role": "user", "content": "当前问题"})

    assert len(summarizer.calls) == 1
    assert [message["content"] for message in summarizer.calls[0][1][1:]] == [
        "第一问" * 25,
        "第一答" * 25,
    ]
    assert plan.summary_update is not None
    assert plan.summary_update.through_sequence == 1
    assert plan.messages[1] == {
        "role": "system",
        "content": "此前会话摘要：\n保留用户早先要求和未解决问题。",
    }
    assert {message["content"] for message in plan.messages[-3:]} == {
        "最近一问",
        "最近一答",
        "当前问题",
    }


def test_summary_content_is_not_rejected_by_brittle_identifier_matching() -> None:
    summarizer = FakeSummarizer("错误摘要 frag_1234567890abcdef")
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=800,
        max_output_tokens=20,
        summary_max_output_tokens=20,
        system_prompt="规则",
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )
    history = [
        stored(2, "user", {"role": "user", "content": "旧问题" * 20}),
        stored(
            3,
            "assistant_final",
            {"role": "assistant", "content": "旧回答" * 20},
        ),
        stored(4, "user", {"role": "user", "content": "最新问题"}),
        stored(
            5,
            "assistant_final",
            {"role": "assistant", "content": "最新回答"},
        ),
    ]
    old = ConversationSummary("更早的摘要", 1)

    plan = builder.build(history, {"role": "user", "content": "继续"}, old)

    assert plan.summary_update is not None
    assert plan.summary_update.content == "错误摘要 frag_1234567890abcdef"


@pytest.mark.parametrize(
    ("finish_reason", "tool_calls"),
    [
        ("length", ()),
        (
            "stop",
            (
                {
                    "id": "summary-tool",
                    "type": "function",
                    "function": {"name": "unexpected", "arguments": "{}"},
                },
            ),
        ),
    ],
)
def test_invalid_summary_response_is_rejected_before_history_position_advances(
    finish_reason: str,
    tool_calls: tuple[dict[str, object], ...],
) -> None:
    summarizer = FakeSummarizer(
        "不能接受的非空摘要",
        finish_reason=finish_reason,
        tool_calls=tool_calls,
    )
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=500,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="固定规则",
        tools=(),
    )
    history = [
        stored(0, "user", {"role": "user", "content": "第一问" * 25}),
        stored(
            1,
            "assistant_final",
            {"role": "assistant", "content": "第一答" * 25},
        ),
        stored(2, "user", {"role": "user", "content": "最近一问"}),
        stored(
            3,
            "assistant_final",
            {"role": "assistant", "content": "最近一答"},
        ),
    ]

    with pytest.raises(SummaryCallError) as caught:
        builder.build(history, {"role": "user", "content": "当前问题"})

    assert caught.value.details == {
        "source": "model_response",
        "finish_reason": finish_reason,
        "tool_calls": list(tool_calls),
    }
    assert caught.value.response is not None
    assert caught.value.response.content == "不能接受的非空摘要"


def test_context_fails_without_dropping_history_when_it_cannot_fit() -> None:
    builder = ContextBuilder(
        Path("unused.db"),
        FakeSummarizer(),
        context_window=120,
        max_output_tokens=20,
        summary_max_output_tokens=20,
        system_prompt="规则",
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )
    history = [stored(0, "user", {"role": "user", "content": "未解决" * 30})]

    with pytest.raises(ContextTooLongError, match="shorten"):
        builder.build(history, {"role": "user", "content": "当前问题"})


def test_ordinary_context_does_not_require_a_deployed_corpus(tmp_path: Path) -> None:
    builder = ContextBuilder(
        tmp_path / "missing-index.db",
        FakeSummarizer(),
        system_prompt="规则",
    )

    plan = builder.build([], {"role": "user", "content": "你好"})

    assert plan.messages[-1] == {"role": "user", "content": "你好"}
    assert plan.visible_fragments == {}


def test_context_budget_includes_the_tool_definition() -> None:
    history = [
        stored(0, "user", {"role": "user", "content": "较早问题" * 12}),
        stored(
            1,
            "assistant_final",
            {"role": "assistant", "content": "较早回答" * 12},
        ),
        stored(2, "user", {"role": "user", "content": "最近问题"}),
        stored(
            3,
            "assistant_final",
            {"role": "assistant", "content": "最近回答"},
        ),
    ]
    messages = [
        {"role": "system", "content": "规则"},
        *(message.api_message for message in history),
        {"role": "user", "content": "当前问题"},
    ]
    class ToolSensitiveSummarizer(FakeSummarizer):
        def count_stream_input(self, current_messages, current_tools) -> int:
            has_old_turn = any(
                str(message.get("content", "")).startswith("较早问题")
                for message in current_messages
            )
            if current_tools and has_old_turn:
                return 800
            return 300

        def count_summary_input(self, current_messages) -> int:
            return 200

    summarizer = ToolSensitiveSummarizer()
    without_tools = summarizer.count_stream_input(messages, ())
    with_tools = summarizer.count_stream_input(messages, [SEARCH_TOOL])
    assert with_tools > without_tools
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=1000,
        max_output_tokens=20,
        summary_max_output_tokens=20,
        system_prompt="规则",
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )

    plan = builder.build(history, {"role": "user", "content": "当前问题"})

    assert plan.summary_update is not None
    assert len(summarizer.calls) == 1


def test_context_summarizes_old_failed_request_as_unresolved_and_keeps_recent_turns(
) -> None:
    summarizer = FakeSummarizer("旧请求尚未解决。")
    history = [
        stored(0, "user", {"role": "user", "content": "很早的失败请求" * 30}),
        stored(1, "user", {"role": "user", "content": "最近完成的问题"}),
        stored(
            2,
            "assistant_final",
            {"role": "assistant", "content": "最近完成的回答"},
        ),
        stored(3, "user", {"role": "user", "content": "最近失败的问题"}),
    ]
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=550,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="规则",
        tools=(),
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )

    plan = builder.build(history, {"role": "user", "content": "当前问题"})

    assert plan.summary_update is not None
    assert [message["content"] for message in summarizer.calls[0][1][1:]] == [
        "很早的失败请求" * 30
    ]
    assert [message["content"] for message in plan.messages[-4:]] == [
        "最近完成的问题",
        "最近完成的回答",
        "最近失败的问题",
        "当前问题",
    ]
    assert "尚未解决" in summarizer.calls[0][1][0]["content"]


def test_summary_request_is_counted_before_it_is_sent() -> None:
    class SummaryTooLong(FakeSummarizer):
        def count_stream_input(self, messages, tools) -> int:
            return 800 if any(
                message.get("content") == "旧问题" for message in messages
            ) else 300

        def count_summary_input(self, messages) -> int:
            return 1001

    summarizer = SummaryTooLong()
    history = [
        stored(0, "user", {"role": "user", "content": "旧问题"}),
        stored(1, "assistant_final", {"role": "assistant", "content": "旧回答"}),
        stored(2, "user", {"role": "user", "content": "最近问题"}),
        stored(3, "assistant_final", {"role": "assistant", "content": "最近回答"}),
    ]
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=1000,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="规则",
        tools=(),
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )

    with pytest.raises(ContextTooLongError, match="summary request"):
        builder.build(history, {"role": "user", "content": "当前问题"})

    assert summarizer.calls == []


@pytest.mark.parametrize(
    "failure, expected_code",
    [
        (RuntimeError("network failed"), "provider_error"),
        (ModelRequestCancelled("request closed"), "cancelled"),
    ],
)
def test_summary_failure_keeps_elapsed_time_and_cancellation_classification(
    failure: Exception, expected_code: str,
) -> None:
    class FailingSummarizer:
        def count_stream_input(self, messages, tools):
            return 400 if len(messages) > 4 else 150

        def count_summary_input(self, messages):
            return 200

        def build_summary_request(self, messages):
            return {"messages": list(messages), "max_tokens": 20}

        def summarize(self, messages):
            raise failure

    times = iter((10.0, 10.05))
    builder = ContextBuilder(
        Path("unused.db"),
        FailingSummarizer(),
        context_window=500,
        max_output_tokens=20,
        summary_max_output_tokens=20,
        system_prompt="规则",
        tools=(),
        clock=lambda: next(times),
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )
    history = [
        stored(0, "user", {"role": "user", "content": "旧问题" * 20}),
        stored(
            1,
            "assistant_final",
            {"role": "assistant", "content": "旧回答" * 20},
        ),
        stored(2, "user", {"role": "user", "content": "最近问题"}),
        stored(
            3,
            "assistant_final",
            {"role": "assistant", "content": "最近回答"},
        ),
    ]

    with pytest.raises(SummaryCallError) as caught:
        builder.build(history, {"role": "user", "content": "继续"})

    assert getattr(caught.value, "elapsed_ms") == 50
    run_error = _context_run_error(caught.value)
    assert run_error.code == expected_code
    assert [event.kind for event in run_error.trace] == ["model_request", "error"]
    assert run_error.trace[-1].payload["code"] == expected_code
    assert run_error.trace[-1].duration_seconds == 0.05


@pytest.mark.parametrize("failures", [1, 5])
def test_summary_retries_the_same_request_and_keeps_each_attempt(failures) -> None:
    class RetryableError(RuntimeError):
        status_code = 503

    class RetryingSummarizer(FakeSummarizer):
        def __init__(self) -> None:
            super().__init__("压缩完成")
            self.failures = failures

        def summarize(self, messages):
            if self.failures:
                self.failures -= 1
                self.calls.append((None, messages))
                raise RetryableError("temporary outage")
            return super().summarize(messages)

    waits: list[float] = []
    summarizer = RetryingSummarizer()
    history = [
        stored(0, "user", {"role": "user", "content": "第一问" * 25}),
        stored(1, "assistant_final", {"role": "assistant", "content": "第一答" * 25}),
        stored(2, "user", {"role": "user", "content": "最近一问"}),
        stored(3, "assistant_final", {"role": "assistant", "content": "最近一答"}),
    ]
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=500,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="规则",
        tools=(),
        retry_waiter=lambda seconds: waits.append(seconds) or False,
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )

    plan = builder.build(history, {"role": "user", "content": "当前问题"})

    assert waits == [0.5, 1, 2, 4, 8][:failures]
    assert len(plan.summary_attempts) == failures + 1
    assert plan.summary_attempts[0].error_type == "RetryableError"
    assert plan.summary_attempts[-1].response is not None


def test_summary_retry_stops_at_original_run_deadline():
    from persona_atlas.agent.runner import AgentErrorCode, AgentRunError
    class TemporaryFailure(RuntimeError):
        status_code = 503
    class UnavailableSummarizer(FakeSummarizer):
        def summarize(self, messages):
            self.calls.append((None, messages))
            raise TemporaryFailure("temporary")
    summarizer = UnavailableSummarizer()
    checks = []
    def limits():
        checks.append(True)
        if len(checks) > 1:
            raise AgentRunError("timeout", code=AgentErrorCode.UNEXPECTED_ERROR,
                                details={"error_type": "TimeoutError"})
    builder = ContextBuilder(Path("unused.db"), summarizer, context_window=500,
                             max_output_tokens=50, summary_max_output_tokens=50,
                             system_prompt="规则", tools=(), retry_waiter=lambda _: False,
                             check_run_limits=limits)
    history = [stored(0, "user", {"role": "user", "content": "较早的问题" * 40}),
               stored(1, "assistant_final", {"role": "assistant", "content": "答"}),
               stored(2, "user", {"role": "user", "content": "最近问题"}),
               stored(3, "assistant_final", {"role": "assistant", "content": "最近答"})]
    with pytest.raises(SummaryCallError) as caught:
        builder.build(history, {"role": "user", "content": "当前问题"})
    assert len(summarizer.calls) == 1
    error = _context_run_error(caught.value)
    assert error.code == AgentErrorCode.UNEXPECTED_ERROR
    assert error.trace[-1].payload["details"]["error_type"] == "TimeoutError"
    assert any(e.payload.get("details", {}).get("status_code") == 503 for e in error.trace)


def test_context_error_after_summary_keeps_the_completed_attempt() -> None:
    class OversizedSummary(FakeSummarizer):
        def count_stream_input(self, messages, tools) -> int:
            if any(
                str(message.get("content", "")).startswith("此前会话摘要")
                for message in messages
            ):
                return 650
            if any(message.get("content") == "旧问题" for message in messages):
                return 800
            return 300

        def count_summary_input(self, messages) -> int:
            return 200

    summarizer = OversizedSummary("摘要仍然太长")
    history = [
        stored(0, "user", {"role": "user", "content": "旧问题"}),
        stored(1, "assistant_final", {"role": "assistant", "content": "旧回答"}),
        stored(2, "user", {"role": "user", "content": "最近问题"}),
        stored(3, "assistant_final", {"role": "assistant", "content": "最近回答"}),
    ]
    builder = ContextBuilder(
        Path("unused.db"),
        summarizer,
        context_window=1000,
        max_output_tokens=50,
        summary_max_output_tokens=50,
        system_prompt="规则",
        tools=(),
        corpus_digest_reader=lambda _path: "digest",
        fragment_loader=lambda _path, _ids: {},
    )

    with pytest.raises(ContextTooLongError) as caught:
        builder.build(history, {"role": "user", "content": "当前问题"})

    assert len(caught.value.summary_attempts) == 1
    assert caught.value.summary_attempts[0].response is not None
