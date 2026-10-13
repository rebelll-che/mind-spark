from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
import pytest

from persona_atlas import main as app_main
from persona_atlas.paths import resolve_app_paths
from persona_atlas.storage.database import DatabaseMigrationError
from persona_atlas.ui.style import APP_STYLE


def test_create_main_window_initializes_storage_and_window(
    qtbot,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)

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
