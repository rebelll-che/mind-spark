from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
import pytest

from mind_spark import main as app_main
from mind_spark.paths import resolve_app_paths
from mind_spark.storage.database import DatabaseMigrationError
from mind_spark.ui.style import APP_STYLE


def test_create_main_window_initializes_storage_and_window(
    qtbot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    monkeypatch.setattr(app_main, "read_corpus_digest", lambda _index: "fixture")

    window = app_main.create_main_window(paths)
    qtbot.addWidget(window)

    assert paths.user_db.is_file()
    assert window.windowTitle() == "Mind Spark"
    assert window.size() == QSize(1200, 800)
    assert window.minimumSize() == QSize(900, 600)
    assert window.centralWidget() is not None


def test_application_appearance_uses_the_shared_global_style(qapp) -> None:
    qapp.setWindowIcon(QIcon())
    app_main.configure_application_appearance(qapp)
    chrome_filter = qapp._mind_spark_window_chrome_filter
    app_main.configure_application_appearance(qapp)

    assert qapp.styleSheet() == APP_STYLE
    assert not qapp.windowIcon().isNull()
    assert qapp._mind_spark_window_chrome_filter is chrome_filter


def test_database_upgrade_failure_stops_before_window_creation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    window_was_created = False
    monkeypatch.setattr(app_main, "read_corpus_digest", lambda _index: "fixture")

    def fail_database_upgrade(_paths) -> None:
        raise DatabaseMigrationError("deliberate upgrade failure")

    def record_window_creation():
        nonlocal window_was_created
        window_was_created = True

    monkeypatch.setattr(app_main, "initialize_user_database", fail_database_upgrade)
    monkeypatch.setattr(app_main, "MainWindow", record_window_creation)

    with pytest.raises(DatabaseMigrationError, match="upgrade failure"):
        app_main.create_main_window(paths)

    assert not window_was_created


def test_create_main_window_uses_frozen_index_before_database(
    qtbot, monkeypatch, tmp_path
):
    from mind_spark.corpus.deployment import prepare_corpus
    from tests.integration.corpus.test_deployment import create_complete_package

    paths = resolve_app_paths(tmp_path / "user-data")
    source = tmp_path / "fixture-source"
    create_complete_package(source)
    package = tmp_path / "corpus-package"
    prepare_corpus(source, package)
    monkeypatch.setenv("MINDSPARK_CORPUS_PACKAGE", str(source))
    monkeypatch.setattr(app_main.sys, "_MEIPASS", str(tmp_path), raising=False)

    window = app_main.create_main_window(paths)
    qtbot.addWidget(window)

    assert window.paths.index_db == package / "index.db"
    assert not paths.index_db.exists()
    assert paths.user_db.is_file()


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

    def record_window_creation(_paths=None):
        nonlocal window_was_created
        window_was_created = True

    monkeypatch.setattr(app_main, "QApplication", FakeApplication)
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(app_main, "configure_application_logging", fail_logging)
    monkeypatch.setattr(app_main, "create_main_window", record_window_creation)
    monkeypatch.setattr(
        app_main.QMessageBox,
        "critical",
        lambda _parent, title, message: messages.append((title, message)),
    )

    assert app_main.main() == 1
    assert not window_was_created
    assert messages == [
        (
            "Mind Spark 无法启动",
            "当前启动方式无法访问统一数据目录：\n"
            f"{paths.root}\n\n"
            "程序没有创建另一套数据。请从文件资源管理器运行应用，"
            "或让 Codex 使用 Windows 桌面启动方式。",
        )
    ]
    assert not paths.user_db.exists()


def test_window_migrates_old_history_before_checking_corpus(qtbot, monkeypatch, tmp_path):
    from mind_spark.agent.context import ConversationSummary
    from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
    from mind_spark.agent.runner import TraceEvent
    from mind_spark.llm.settings import ModelSettings
    from mind_spark.storage.conversations import ConversationStore
    from mind_spark.storage.database import initialize_user_database
    from tests.unit.storage.test_conversations import fragment

    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation("改名前的会话")
    started = store.start_run(conversation.id, "历史问题")
    evidence = fragment()
    response = FinalResponse("历史回答", (EvidenceClaim("历史回答", "direct", (evidence,)),))
    trace = (TraceEvent(0, "context_compressed", 1, {"through_sequence": 1}),
             TraceEvent(1, "model_response", 12, {"content": "历史响应"}))
    messages = [{"role": "assistant", "content": '{"answer":"历史回答","evidence":[]}',
                 "reasoning_content": "历史思考"}]
    store.complete_run(started.run_id, messages, response, trace,
                       summary_update=ConversationSummary("历史摘要", 1))
    store.save_model_settings(ModelSettings(max_agent_iterations=12), key_revision=3)
    saved_messages = store.load_messages(conversation.id)
    answer_id = saved_messages[-1].id
    saved_evidence = store.load_evidence(answer_id)
    assert saved_evidence[0].fragments[0].fragment_id == evidence.fragment_id
    store.close()
    original = paths.corpus / evidence.source_file
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(b"original source")
    old = tmp_path / "PersonaAtlas"
    if paths.root != old:
        paths.root.rename(old)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob("*") if p.is_file()}

    def check_corpus(_index):
        migrated = resolve_app_paths(tmp_path)
        assert migrated.root == tmp_path / "MindSpark"
        assert not old.exists()
        assert all((migrated.root / relative).read_bytes() == content
                   for relative, content in before.items())

        return "fixture"

    monkeypatch.setattr(app_main, "read_corpus_digest", check_corpus)
    window = app_main.create_main_window(resolve_app_paths(tmp_path))
    qtbot.addWidget(window)
    restored = ConversationStore(resolve_app_paths(tmp_path).user_db)
    assert restored.load_messages(conversation.id) == saved_messages
    assert restored.load_evidence(answer_id) == saved_evidence
    assert restored.load_trace(started.run_id) == trace
    assert restored.load_summary(conversation.id).content == "历史摘要"
    assert restored.load_model_settings().settings.max_agent_iterations == 12
    assert restored.load_model_settings().key_revision == 3
    restored.close()


def test_main_reports_both_conflicting_data_paths_without_creating_logs(monkeypatch, tmp_path):
    old, new = tmp_path / "PersonaAtlas", tmp_path / "MindSpark"
    old.mkdir()
    new.mkdir()
    paths = resolve_app_paths(tmp_path)
    messages = []
    monkeypatch.setattr(app_main, "QApplication", lambda _args: object())
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(app_main.QMessageBox, "critical", lambda _p, title, msg: messages.append(msg))
    class FakeWindow:
        def show(self):
            pytest.fail("conflicting data directories must prevent startup")
    monkeypatch.setattr(app_main, "create_main_window", lambda _p: FakeWindow())

    assert app_main.main() == 1
    assert str(old) in messages[0] and str(new) in messages[0]
    assert not (old / "logs").exists() and not (new / "logs").exists()


def test_main_reports_redirection_before_logging_or_database(monkeypatch, tmp_path):
    monkeypatch.setattr(app_main.sys, "platform", "win32")
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir()
    (paths.root / "user.db").write_bytes(b"untouched existing history")
    messages = []
    original_resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path == paths.root:
            return tmp_path / "private-cache" / "MindSpark"
        return original_resolve(path, *args, **kwargs)

    class FakeApplication:
        def exec(self):
            return 0

    class FakeWindow:
        def show(self):
            pass

    monkeypatch.setattr(Path, "resolve", redirected)
    monkeypatch.setattr(app_main, "QApplication", lambda _args: FakeApplication())
    monkeypatch.setattr(app_main, "configure_application_appearance", lambda _app: None)
    monkeypatch.setattr(app_main, "resolve_app_paths", lambda: paths)
    monkeypatch.setattr(app_main, "create_main_window", lambda _p: FakeWindow())
    monkeypatch.setattr(app_main.QMessageBox, "critical",
                        lambda _p, title, msg: messages.append(msg))

    assert app_main.main() == 1
    assert "重定向" in messages[0]
    assert (paths.root / "user.db").read_bytes() == b"untouched existing history"
    assert list(paths.root.iterdir()) == [paths.root / "user.db"]


@pytest.mark.parametrize("with_index", [True, False])
def test_source_startup_uses_explicit_corpus_even_with_ready_old_index(
    qtbot, monkeypatch, tmp_path, with_index
):
    from mind_spark.corpus.deployment import prepare_corpus
    from mind_spark.retrieval.search import RetrievalError
    from tests.integration.corpus.test_deployment import create_complete_package

    paths = resolve_app_paths(tmp_path / "user-data")
    package = tmp_path / "selected-package"
    monkeypatch.setenv("MINDSPARK_CORPUS_PACKAGE", str(package))
    old_package = tmp_path / "old-package"
    create_complete_package(old_package)
    prepare_corpus(old_package, paths.corpus)
    original_index = paths.index_db.read_bytes()

    if with_index:
        package.mkdir()
        selected_index = package / "index.db"
        selected_index.write_bytes(original_index)
        window = app_main.create_main_window(paths)
        qtbot.addWidget(window)
        assert window.paths.index_db == selected_index
        assert window.paths.user_db == paths.user_db
        assert window.paths.index_db.read_bytes() == original_index
    else:
        with pytest.raises(RetrievalError, match="corpus metadata"):
            app_main.create_main_window(paths)
        assert not paths.user_db.exists()

    assert paths.index_db.read_bytes() == original_index
