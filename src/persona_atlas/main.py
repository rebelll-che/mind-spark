"""Persona Atlas application startup."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from persona_atlas.paths import AppPaths, resolve_app_paths
from persona_atlas.storage.database import initialize_user_database
from persona_atlas.ui.main_window import MainWindow


def create_main_window(paths: AppPaths | None = None) -> MainWindow:
    """Initialize local storage and return the main window."""

    resolved_paths = paths or resolve_app_paths()
    initialize_user_database(resolved_paths)
    return MainWindow()


def main() -> int:
    """Start the desktop application."""

    application = QApplication(sys.argv)
    window = create_main_window()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
