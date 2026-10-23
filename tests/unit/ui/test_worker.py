from pathlib import Path

from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.runner import AgentErrorCode, TraceEvent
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
        raise AgentTurnError(
            "provider failed",
            (
                TraceEvent(
                    0,
                    "error",
                    0,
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
            details={
                "source": "provider_exception",
                "status_code": 401,
                "message": "invalid key",
            },
        )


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

    assert failures[0][0] == "模型服务请求失败（HTTP 401）：invalid key"
    assert failures[0][1][0].payload["code"] == "provider_error"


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
    assert trace[0].kind == "error"
    assert trace[0].payload == {
        "stage": "initialization",
        "code": "unexpected_error",
        "message": "回答没有完整生成，可以重试。",
        "details": {"error_type": "RuntimeError"},
    }
    assert "secret setup detail" not in str(trace[0].payload)


def test_worker_cancel_during_initialization_is_not_a_program_failure(tmp_path: Path, qtbot) -> None:
    def cancel_during_setup(*_args, **_kwargs):
        worker.cancel()
        raise RuntimeError("setup interrupted")

    worker = AgentWorker(
        resolve_app_paths(tmp_path),
        ModelSettings(enabled=True),
        "key",
        (),
        {"role": "user", "content": "问题"},
        None,
        turn_factory=cancel_during_setup,
    )
    cancellations = []
    failures = []
    worker.cancelled.connect(lambda trace, summary: cancellations.append(trace))
    worker.failed.connect(lambda *args: failures.append(args))

    worker.run()

    assert failures == []
    assert len(cancellations) == 1
    assert cancellations[0][-1].payload["code"] == "cancelled"
    assert cancellations[0][-1].payload["details"]["error_type"] == "RuntimeError"


def test_model_failures_explain_whether_settings_can_help() -> None:
    authentication = {
        "source": "provider_exception",
        "status_code": 401,
        "message": "invalid key",
    }
    limited = {
        "source": "provider_exception",
        "status_code": 429,
        "message": "rate limited",
    }
    authentication_trace = (
        TraceEvent(
            0,
            "error",
            0,
            {
                "code": "provider_error",
                "details": authentication,
            },
        ),
    )
    limited_trace = (
        TraceEvent(
            0,
            "error",
            0,
            {"code": "provider_error", "details": limited},
        ),
    )

    assert _safe_failure(AgentErrorCode.PROVIDER_ERROR, authentication) == (
        "模型服务请求失败（HTTP 401）：invalid key"
    )
    assert _safe_failure(AgentErrorCode.MATERIAL_ERROR, {}) == (
        "本地材料库暂时不可用，请检查材料库后重试。"
    )
    assert failure_needs_settings("provider_error", authentication)
    assert not failure_needs_settings("provider_error", limited)
