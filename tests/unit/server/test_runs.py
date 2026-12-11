from pathlib import Path

from mind_spark.agent.final_response import FinalResponse
from mind_spark.agent.runner import AgentErrorCode, TraceEvent
from mind_spark.agent.turn import AgentTurnError, AgentTurnResult
from mind_spark.llm.settings import ModelSettings, failure_needs_settings
from mind_spark.paths import resolve_app_paths
from mind_spark.server import runs as runs_module
from mind_spark.server.runs import (
    TurnExecution,
    _default_turn,
    _safe_failure,
)


def test_turn_can_publish_progress_and_return_answer_without_qt(tmp_path):
    progress = []
    reasoning = []

    class FakeTurn:
        def execute(self, history, current_message, summary):
            assert history == () and summary is None
            assert current_message == {"role": "user", "content": "问题"}
            return AgentTurnResult(
                response=FinalResponse("回答", ()),
                api_messages=({"role": "assistant", "content": "回答"},),
                message_metadata=({},),
                summary_update=None,
                trace=(),
            )

    def create_turn(*args, **callbacks):
        callbacks["on_status"]("检索中")
        callbacks["on_reasoning_delta"]("思考")
        return FakeTurn(), None

    execution = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "问题"}, None,
        subject_id="marxism", turn_factory=create_turn,
    )
    outcome = execution.run(on_status=progress.append, on_reasoning_delta=reasoning.append)
    assert outcome.status == "completed"
    assert outcome.result.response.answer == "回答"
    assert progress == ["处理中", "检索中"]
    assert reasoning == ["思考"]


def test_cancel_before_start_does_not_create_a_model_connection(tmp_path):
    def create_turn(*args, **kwargs):
        raise AssertionError("cancelled work created a model connection")

    execution = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "问题"}, None,
        subject_id="marxism", turn_factory=create_turn,
    )
    execution.cancel()
    assert execution.run().status == "cancelled"


def test_runtime_settings_reach_runner_context_and_client(tmp_path):
    settings = ModelSettings(
        max_agent_iterations=3, max_auto_retries=2, run_timeout_seconds=99,
        max_output_tokens=1000, summary_max_output_tokens=300,
        checker_max_output_tokens=200, connect_timeout_seconds=7,
        read_timeout_seconds=31,
    )
    paths = resolve_app_paths(tmp_path)
    (paths.corpus / "guides/marxism").mkdir(parents=True)
    (paths.corpus / "guides/expression-guide.md").write_text("共用表达方法标记", encoding="utf-8")
    (paths.corpus / "guides/marxism/overview.md").write_text("当前体系简介标记", encoding="utf-8")
    turn, runner = _default_turn(
        paths, settings, "fake-key", subject_id="marxism",
        on_reasoning_delta=lambda _: None, on_reasoning_reset=lambda _: None,
        on_status=lambda _: None, is_cancelled=lambda: False,
    )
    assert runner._max_iterations == 3 and runner._max_auto_retries == 2
    assert runner._max_run_seconds == 99 and runner._max_output_tokens == 1000
    context = turn._context_builder
    assert "共用表达方法标记" in context._system_prompt
    assert "当前体系简介标记" in context._system_prompt
    assert "马克思主义" in context._system_prompt
    assert "回答的知识与理论依据来自马克思、恩格斯及列宁著作" in context._system_prompt
    assert context._summary_max_output_tokens == 300 and context._max_output_tokens == 1000
    assert context._max_auto_retries == 2
    client = runner._client
    assert client._client.timeout.connect == 7 and client._client.timeout.read == 31
    assert client.build_stream_request([], [])["max_tokens"] == 1000
    assert client.build_summary_request([])["max_tokens"] == 300
    assert client.build_checker_request("问", "答")["max_tokens"] == 200
    client._client.close()


def test_turn_execution_returns_safe_failure_and_trace(tmp_path: Path) -> None:
    class FailedTurn:
        def execute(self, history, current_user_message, summary):
            raise AgentTurnError(
                "provider failed",
                (
                    TraceEvent(
                        0, "error", 0,
                        {
                            "stage": "model_request",
                            "code": "provider_error",
                            "message": "model request failed",
                            "details": {
                                "source": "provider_exception",
                                "status_code": 401,
                                "message": "invalid key",
                            },
                        },
                    ),
                ),
                None,
                code=AgentErrorCode.PROVIDER_ERROR,
                details={"source": "provider_exception", "status_code": 401, "message": "invalid key"},
            )

    outcome = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "问题"}, None,
        subject_id="marxism", turn_factory=lambda *_a, **_k: (FailedTurn(), None),
    ).run()
    assert outcome.status == "failed"
    assert outcome.error == "模型服务请求失败（HTTP 401）：invalid key"
    assert outcome.trace[0].payload["code"] == "provider_error"


def test_initialization_failure_has_safe_trace_and_cancel_is_not_failure(tmp_path: Path) -> None:
    outcome = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "问题"}, None,
        subject_id="marxism",
        turn_factory=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("secret setup detail")),
    ).run()
    assert outcome.status == "failed"
    assert outcome.trace[0].payload == {
        "stage": "initialization",
        "code": "unexpected_error",
        "message": "回答没有完整生成，可以重试。",
        "details": {"error_type": "RuntimeError"},
    }
    assert "secret setup detail" not in str(outcome.trace[0].payload)

    execution: TurnExecution | None = None

    def cancel_during_setup(*_args, **_kwargs):
        assert execution is not None
        execution.cancel()
        raise RuntimeError("setup interrupted")

    execution = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "问题"}, None,
        subject_id="marxism", turn_factory=cancel_during_setup,
    )
    cancelled = execution.run()
    assert cancelled.status == "cancelled"
    assert cancelled.trace[-1].payload["code"] == "cancelled"


def test_model_failures_explain_whether_settings_can_help() -> None:
    authentication = {"source": "provider_exception", "status_code": 401, "message": "invalid key"}
    limited = {"source": "provider_exception", "status_code": 429, "message": "rate limited"}
    assert _safe_failure(AgentErrorCode.PROVIDER_ERROR, authentication) == (
        "模型服务请求失败（HTTP 401）：invalid key"
    )
    assert _safe_failure(AgentErrorCode.MATERIAL_ERROR, {}) == (
        "本地资料库暂时不可用，请重启或重新安装应用。"
    )
    assert failure_needs_settings("provider_error", authentication)
    assert not failure_needs_settings("provider_error", limited)


def test_missing_prompt_resources_fail_without_creating_model_client(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(runs_module, "DeepSeekClient", lambda *args: calls.append(args))
    outcome = TurnExecution(
        resolve_app_paths(tmp_path), ModelSettings(enabled=True), "key",
        (), {"role": "user", "content": "你好"}, None, subject_id="marxism",
    ).run()
    assert not calls
    assert outcome.status == "failed"
    assert "原著资料" in outcome.error
    assert outcome.trace[0].payload["code"] == "material_error"
    assert outcome.trace[0].payload["stage"] == "prompt_preparation"
    assert "expression-guide.md" in str(outcome.trace[0].payload)
