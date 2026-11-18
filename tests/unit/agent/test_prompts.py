"""Exercise selected profiles through actual context and Agent requests."""
from pathlib import Path

import pytest

from mind_spark.agent.prompts import build_system_prompt, load_prompt_guides, PromptResourcesError
from mind_spark.agent.context import ContextBuilder, ConversationSummary
from mind_spark.agent.runner import AgentRunner
from mind_spark.retrieval.search import SearchResponse
from mind_spark.thought_systems import ThoughtSystem
from test_runner import FakeClient, FakeSearch, final_delta, tool_response, checker_response


def test_common_prefix_is_reused_and_only_selected_overview_is_added():
    first = build_system_prompt(ThoughtSystem("marxism", "马克思主义", "原著来源一"),
                                expression_guide="共同表达方法", overview="体系一的介绍")
    second = build_system_prompt(ThoughtSystem("test", "测试体系", "原著来源二"),
                                 expression_guide="共同表达方法", overview="体系二的介绍")
    assert first.split("共同表达方法")[0] == second.split("共同表达方法")[0]
    assert first.index("共同表达方法") < first.index("体系一的介绍")
    assert "体系一的介绍" not in second and "体系二的介绍" in second
    assert "马克思" not in second and "异化劳动" not in second


def test_loader_reads_shared_expression_and_the_requested_profile(tmp_path):
    (tmp_path / "guides/test").mkdir(parents=True)
    (tmp_path / "guides/marxism").mkdir()
    (tmp_path / "guides/expression-guide.md").write_text("表达方法", encoding="utf-8")
    (tmp_path / "guides/test/overview.md").write_text("所选体系", encoding="utf-8")
    (tmp_path / "guides/marxism/overview.md").write_text("另一个体系", encoding="utf-8")
    assert load_prompt_guides(tmp_path, "test") == ("表达方法", "所选体系")


@pytest.mark.parametrize("content", [None, b"  ", b"\xff"])
def test_missing_empty_or_unreadable_profile_is_reported(tmp_path, content):
    (tmp_path / "guides/test").mkdir(parents=True)
    (tmp_path / "guides/expression-guide.md").write_text("共同方法", encoding="utf-8")
    if content is not None:
        (tmp_path / "guides/test/overview.md").write_bytes(content)
    with pytest.raises(PromptResourcesError, match="overview.md"):
        load_prompt_guides(tmp_path, "test")


@pytest.mark.parametrize("case", ["direct", "tools", "checker", "limit"])
def test_profile_is_kept_in_actual_main_requests_including_wrapup(tmp_path, case):
    system = build_system_prompt(ThoughtSystem("test", "测试体系", "测试原著"),
                                 expression_guide="共用方法标记", overview="测试体系简介标记")
    final = [final_delta("现有资料无法确认。", [])]
    responses = [final] if case == "direct" else [tool_response(), final]
    if case == "checker":
        responses = [[final_delta("没有核实的回答。", [])], final]
    client = FakeClient(responses, [checker_response("retry", "改写未证实的内容"), checker_response("pass")]
                        if case == "checker" else None)
    builder = ContextBuilder(tmp_path / "index.db", client, system_prompt=system,
                             corpus_digest_reader=lambda _: "digest")
    context = builder.build((), {"role": "user", "content": "请解释"}, ConversationSummary("此前问题", 1))
    runner = AgentRunner(client, FakeSearch([SearchResponse("异化劳动", (), "digest")]),
                         max_iterations=1 if case == "limit" else 10)
    runner.run(context.messages)
    assert len(client.calls) == (1 if case == "direct" else 2)
    for messages, _tools in client.calls:
        assert messages[0] == {"role": "system", "content": system}
        assert sum(m.get("content") == system for m in messages) == 1
        assert messages[1]["content"] == "此前会话摘要：\n此前问题"
        assert "马克思立场" not in str(messages)
    assert all("共用方法标记" not in str(request) for request in client.checker_calls)


def test_selected_profile_remains_outside_compaction_and_can_be_rebuilt(tmp_path):
    from test_context import FakeSummarizer, build_index_with_one_fragment, stored
    index, _material, _digest = build_index_with_one_fragment(tmp_path)
    system = build_system_prompt(ThoughtSystem("test", "测试体系", "测试原著"),
                                 expression_guide="共同方法标记", overview="所选体系标记")
    summarizer = FakeSummarizer("保留用户的讨论要求。")
    history = [stored(0, "user", {"role": "user", "content": "早期问题" * (len(system) // 8)}),
               stored(1, "assistant_final", {"role": "assistant", "content": "早期回答" * (len(system) // 8)}),
               stored(2, "user", {"role": "user", "content": "最近问题"}),
               stored(3, "assistant_final", {"role": "assistant", "content": "最近回答"})]
    builder = ContextBuilder(index, summarizer, system_prompt=system, tools=(),
                             context_window=len(system) * 2, max_output_tokens=100,
                             summary_max_output_tokens=100)
    plan = builder.build(history, {"role": "user", "content": "继续"})
    assert len(summarizer.calls) == 1
    assert plan.messages[0] == {"role": "system", "content": system}
    assert "共同方法标记" not in str(summarizer.calls[0])
    assert plan.summary_update is not None
    reopened = builder.build(history[2:], {"role": "user", "content": "再继续"}, plan.summary_update)
    assert reopened.messages[0] == plan.messages[0]
    assert "保留用户的讨论要求" in reopened.messages[1]["content"]
