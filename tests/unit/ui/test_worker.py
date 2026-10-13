from pathlib import Path

from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.turn import AgentTurnError, AgentTurnResult
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.paths import resolve_app_paths
from persona_atlas.ui.worker import AgentWorker, _safe_failure, failure_needs_settings


class SuccessfulTurn:
    def execute(self, history, current_user_message, summary):
        return AgentTurnResult(
            response=FinalResponse("测试回答", ()),
            api_messages=({"role": "assistant", "content": "{}"},),
            message_metadata=({},),
            summary_update=None,
            trace=(),
        )


class FailedTurn:
    def execute(self, history, current_user_message, summary):
        raise AgentTurnError("network failed", (), None)


def test_worker_emits_success_without_touching_ui_database(tmp_path: Path, qtbot) -> None:
    worker = AgentWorker(
        resolve_app_paths(tmp_path),
        ModelSettings(enabled=True),
        "key",
        (),
        {"role": "user", "content": "问题"},
        None,
        turn_factory=lambda *_args, **_kwargs: (SuccessfulTurn(), None),
    )
    results = []
    worker.succeeded.connect(results.append)

    worker.run()

    assert results[0].response.answer == "测试回答"


def test_worker_returns_safe_failure_and_trace(tmp_path: Path, qtbot) -> None:
    worker = AgentWorker(
        resolve_app_paths(tmp_path),
        ModelSettings(enabled=True),
        "key",
        (),
        {"role": "user", "content": "问题"},
        None,
        turn_factory=lambda *_args, **_kwargs: (FailedTurn(), None),
    )
    failures: list[tuple[str, object, object]] = []
    worker.failed.connect(lambda message, trace, summary: failures.append((message, trace, summary)))

    worker.run()

    assert failures[0][0] == "无法连接在线模型，请检查网络或 API 地址。"
    assert failures[0][1] == ()


def test_worker_initialization_failure_has_a_safe_trace_event(tmp_path: Path, qtbot) -> None:
    def fail_to_create(*_args, **_kwargs):
        raise RuntimeError("secret setup detail")

    worker = AgentWorker(
        resolve_app_paths(tmp_path),
        ModelSettings(enabled=True),
        "key",
        (),
        {"role": "user", "content": "问题"},
        None,
        turn_factory=fail_to_create,
    )
    failures: list[tuple[str, object, object]] = []
    worker.failed.connect(lambda message, trace, summary: failures.append((message, trace, summary)))

    worker.run()

    trace = failures[0][1]
    assert len(trace) == 1
    assert trace[0].kind == "worker_error"
    assert trace[0].payload == {
        "stage": "initialization",
        "error_type": "RuntimeError",
    }
    assert "secret setup detail" not in str(trace[0].payload)


def test_model_failures_explain_whether_settings_can_help() -> None:
    authentication = _safe_failure("model request failed (AuthenticationError)")
    configuration = _safe_failure("model request failed (BadRequestError)")
    network = _safe_failure("model request failed (APIConnectionError)")
    materials = _safe_failure("material index unavailable")

    assert authentication == "API Key 无效或没有访问权限，请检查模型设置。"
    assert configuration == "API 地址或模型配置不可用，请检查模型设置。"
    assert network == "无法连接在线模型，请检查网络或 API 地址。"
    assert failure_needs_settings(authentication)
    assert failure_needs_settings(configuration)
    assert failure_needs_settings(network)
    assert not failure_needs_settings(materials)
