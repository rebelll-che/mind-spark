"""Compare the production runner against the recorded v0.1.0 behavior."""

from dataclasses import asdict
import json
from pathlib import Path

import pytest

from mind_spark.agent import runner as runner_module
from mind_spark.agent.runner import AgentRunError, AgentRunner
from mind_spark.llm.client import ModelDelta
from mind_spark.retrieval.search import SearchResponse
from test_runner import FakeClient, FakeSearch, checker_response, final_delta, tool_response


def capture(case):
    final = [final_delta("现有材料不足。", [])]
    client = FakeClient(
        {
            "direct": [final],
            "limit": [tool_response(), final],
            "checker": [[final_delta("我小时候也经历过。", [])], final],
            "bad_json": [[ModelDelta(
                response_id="invalid-response", model="deepseek-flash", content="invalid json", finish_reason="stop"
            )], final],
        }[case],
        [checker_response("retry", "移除未证实的经历。"), checker_response("pass")]
        if case == "checker" else None,
    )
    search = FakeSearch([SearchResponse("异化劳动", (), "digest")] if case == "limit" else [])
    status = []
    runner = AgentRunner(client, search, max_iterations=1 if case == "limit" else 10,
                         on_status=status.append, retry_waiter=lambda _: False)
    try:
        result = runner.run([{"role": "user", "content": "请回答"}])
        output = {"response": asdict(result.response), "history": result.messages,
                  "metadata": result.message_metadata}
        trace = result.trace
    except AgentRunError as error:
        output = {"error": error.code, "cancelled": error.cancelled}
        trace = error.trace
    record = {"requests": client.calls, "checker": client.checker_calls,
              "queries": search.queries, "status": status, "outcome": output,
              "trace": [{"kind": event.kind, "payload": event.payload} for event in trace]}
    return json.loads(json.dumps(record, ensure_ascii=False))


# The former bad_json case required every final answer to be JSON. Markdown
# is now valid output; malformed-citation retry is covered in test_runner.
CASES = ("direct", "limit", "checker")
BASELINE = Path(__file__).with_name("v010_runner_baseline.json")


@pytest.mark.parametrize("case", CASES)
def test_v010_runner_snapshot(case, monkeypatch):
    snapshot = BASELINE.read_text(encoding="utf-8").replace(
        "直接形成最终 JSON 回答", "直接形成带文内引用的最终 Markdown 回答",
    )
    snapshot = snapshot.replace("不代表马克思立场的一般分析", "不冒充所选思想体系立场的一般分析")
    snapshot = snapshot.replace("已达到执行迭代上限，正在整理回答", "已达查找上限，正在整理回答")
    baseline = json.loads(snapshot)[case]
    # Only the approved output/system-neutral wording and derived fake token count
    # change. Preserve the original on-disk orchestration snapshot.
    for event in baseline["trace"]:
        payload = event["payload"]
        if event["kind"] == "model_request" and "input_tokens" in payload:
            request = payload["request"]
            payload["input_tokens"] = len(json.dumps({
                "messages": request["messages"], "tools": request.get("tools", []),
            }))
    # Compare orchestration with the original tool definition. Prompt changes
    # have separate tests and must not rewrite the v0.1.0 snapshot.
    [original_tool] = baseline["requests"][0][1]
    monkeypatch.setattr(runner_module, "SEARCH_TOOL", original_tool)
    assert capture(case) == baseline
