from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
import pytest

from persona_atlas import main as app_main
from persona_atlas.corpus.deployment import is_corpus_ready
from persona_atlas.paths import resolve_app_paths
from persona_atlas.storage.database import DatabaseMigrationError
from persona_atlas.ui.style import APP_STYLE


def test_create_main_window_initializes_storage_and_window(
    qtbot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    monkeypatch.setattr(app_main, "ensure_bundled_corpus_installed", lambda _paths: None)

    window = app_main.create_main_window(paths)
    qtbot.addWidget(window)

    assert paths.user_db.is_file()
    assert window.windowTitle() == "Persona Atlas"
    assert window.size() == QSize(1200, 800)
    assert window.minimumSize() == QSize(900, 600)
    assert window.centralWidget() is not None


def test_application_appearance_uses_the_shared_global_style(qapp) -> None:
    qapp.setWindowIcon(QIcon())
    app_main.configure_application_appearance(qapp)
    chrome_filter = qapp._persona_window_chrome_filter
    app_main.configure_application_appearance(qapp)

    assert qapp.styleSheet() == APP_STYLE
    assert not qapp.windowIcon().isNull()
    assert qapp._persona_window_chrome_filter is chrome_filter


def test_database_upgrade_failure_stops_before_window_creation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    window_was_created = False
    monkeypatch.setattr(app_main, "ensure_bundled_corpus_installed", lambda _paths: None)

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


def test_create_main_window_installs_bundled_corpus_before_database(
    qtbot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from tests.integration.corpus.test_deployment import create_complete_package

    paths = resolve_app_paths(tmp_path / "user-data")
    package = tmp_path / "package"
    create_complete_package(package)
    monkeypatch.setattr(app_main, "bundled_corpus_directory", lambda: package)

    window = app_main.create_main_window(paths)
    qtbot.addWidget(window)

    assert is_corpus_ready(paths.corpus)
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
            "Persona Atlas 无法启动",
            "当前启动方式无法访问统一数据目录：\n"
            f"{paths.root}\n\n"
            "程序没有创建另一套数据。请从文件资源管理器运行应用，"
            "或让 Codex 使用 Windows 桌面启动方式。",
        )
    ]
    assert not paths.user_db.exists()
