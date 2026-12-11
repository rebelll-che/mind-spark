from pathlib import Path

import pytest

from mind_spark import main as app_main
from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
from mind_spark.agent.runner import TraceEvent
from mind_spark.paths import ensure_app_directories, resolve_app_paths
from mind_spark.server.local_data import open_local_data
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from tests.unit.storage.test_conversations import fragment


def test_main_shows_a_log_independent_error_when_data_directory_is_unwritable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    messages: list[tuple[str, str]] = []
    window_was_created = False

    class FakeApplication:
        def __init__(self, _arguments) -> None:
            pass

    def fail_logging(_paths) -> None:
        raise PermissionError("access denied")

    def record_window_creation(*_args, **_kwargs):
        nonlocal window_was_created
        window_was_created = True

    monkeypatch.setattr(app_main, "QApplication", FakeApplication)
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(app_main, "configure_application_logging", fail_logging)
    monkeypatch.setattr(app_main, "DesktopWindow", record_window_creation)
    monkeypatch.setattr(
        app_main.QMessageBox,
        "critical",
        lambda _parent, title, message: messages.append((title, message)),
    )

    assert app_main.main() == 1
    assert not window_was_created
    assert messages and messages[0][0] == "Mind Spark 无法启动"
    assert str(paths.root) in messages[0][1]
    assert not paths.user_db.exists()


def test_local_data_migrates_legacy_persona_atlas_history_and_assigns_owner(tmp_path: Path):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation("改名前的会话")
    started = store.start_run(conversation.id, "历史问题")
    evidence = fragment()
    response = FinalResponse("历史回答", (EvidenceClaim("历史回答", "direct", (evidence,)),))
    trace = (
        TraceEvent(0, "context_compressed", 1, {"through_sequence": 1}),
        TraceEvent(1, "model_response", 12, {"content": "历史响应"}),
    )
    messages = [
        {
            "role": "assistant",
            "content": '{"answer":"历史回答","evidence":[]}',
            "reasoning_content": "历史思考",
        }
    ]
    store.complete_run(
        started.run_id,
        messages,
        response,
        trace,
        summary_update=ConversationSummary("历史摘要", 1),
    )
    saved_messages = store.load_messages(conversation.id)
    answer_id = saved_messages[-1].id
    saved_evidence = store.load_evidence(answer_id)
    store.close()

    old = tmp_path / "PersonaAtlas"
    if paths.root != old:
        paths.root.rename(old)

    migrated_paths = resolve_app_paths(tmp_path)
    ensure_app_directories(migrated_paths)
    assert migrated_paths.root == tmp_path / "MindSpark"
    assert not old.exists()

    with open_local_data(migrated_paths, directories_ready=True) as data:
        restored = ConversationStore(
            migrated_paths.user_db,
            connection=data.connection,
            owner_id=data.user_id,
        )
        assert [c.id for c in restored.list_conversations()] == [conversation.id]
        assert restored.load_messages(conversation.id) == saved_messages
        assert restored.load_evidence(answer_id) == saved_evidence
        assert restored.load_trace(started.run_id) == trace
        assert restored.load_summary(conversation.id).content == "历史摘要"


def test_main_reports_both_conflicting_data_paths_without_creating_logs(monkeypatch, tmp_path):
    old, new = tmp_path / "PersonaAtlas", tmp_path / "MindSpark"
    old.mkdir()
    new.mkdir()
    paths = resolve_app_paths(tmp_path)
    messages: list[str] = []
    monkeypatch.setattr(app_main, "QApplication", lambda _args: object())
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(app_main.QMessageBox, "critical", lambda _p, _title, msg: messages.append(msg))
    monkeypatch.setattr(
        app_main,
        "DesktopWindow",
        lambda *_args, **_kwargs: pytest.fail("conflicting data directories must prevent startup"),
    )

    assert app_main.main() == 1
    assert str(old) in messages[0] and str(new) in messages[0]
    assert not (old / "logs").exists() and not (new / "logs").exists()


def test_main_reports_redirection_before_logging_or_database(monkeypatch, tmp_path):
    monkeypatch.setattr(app_main.sys, "platform", "win32")
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir()
    (paths.root / "user.db").write_bytes(b"untouched existing history")
    messages: list[str] = []
    original_resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path == paths.root:
            return tmp_path / "private-cache" / "MindSpark"
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    monkeypatch.setattr(app_main, "QApplication", lambda _args: object())
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(
        app_main,
        "DesktopWindow",
        lambda *_args, **_kwargs: pytest.fail("redirected path must prevent startup"),
    )
    monkeypatch.setattr(app_main.QMessageBox, "critical", lambda _p, _title, msg: messages.append(msg))

    assert app_main.main() == 1
    assert "数据目录" in messages[0]
    assert (paths.root / "user.db").read_bytes() == b"untouched existing history"
    assert list(paths.root.iterdir()) == [paths.root / "user.db"]
