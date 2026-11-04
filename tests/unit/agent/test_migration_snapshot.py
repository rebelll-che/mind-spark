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


CASES = ("direct", "limit", "checker", "bad_json")
BASELINE = Path(__file__).with_name("v010_runner_baseline.json")


@pytest.mark.parametrize("case", CASES)
def test_v010_runner_snapshot(case, monkeypatch):
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))[case]
    # Compare orchestration with the original tool definition. Prompt changes
    # have separate tests and must not rewrite the v0.1.0 snapshot.
    [original_tool] = baseline["requests"][0][1]
    monkeypatch.setattr(runner_module, "SEARCH_TOOL", original_tool)
    assert capture(case) == baseline
