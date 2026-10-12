from pathlib import Path

from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.turn import AgentTurnError, AgentTurnResult
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.paths import resolve_app_paths
from persona_atlas.ui.worker import AgentWorker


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

    assert failures[0][0] == "连接在线模型失败，可以重试。"
    assert failures[0][1] == ()
