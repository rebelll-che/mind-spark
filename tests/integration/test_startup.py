from pathlib import Path

from PySide6.QtCore import QSize

from persona_atlas.main import create_main_window
from persona_atlas.paths import resolve_app_paths


def test_create_main_window_initializes_storage_and_window(
    qtbot,
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)

    window = create_main_window(paths)
    qtbot.addWidget(window)

    assert paths.user_db.is_file()
    assert window.windowTitle() == "Persona Atlas"
    assert window.size() == QSize(1200, 800)
    assert window.minimumSize() == QSize(900, 600)
    assert window.centralWidget() is not None
