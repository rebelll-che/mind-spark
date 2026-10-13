"""Persona Atlas application startup."""

from __future__ import annotations

import sys
import logging

from PySide6.QtWidgets import QApplication, QMessageBox

from persona_atlas.logging_setup import configure_application_logging
from persona_atlas.paths import AppPaths, resolve_app_paths
from persona_atlas.storage.conversations import ConversationStore
from persona_atlas.storage.database import initialize_user_database
from persona_atlas.ui.icons import load_application_icon
from persona_atlas.ui.main_window import MainWindow
from persona_atlas.ui.style import APP_STYLE, WindowChromeEventFilter


def configure_application_appearance(application: QApplication) -> None:
    """Apply the shared visual style to every top-level window."""

    application.setStyleSheet(APP_STYLE)
    application.setWindowIcon(load_application_icon())
    if not hasattr(application, "_persona_window_chrome_filter"):
        chrome_filter = WindowChromeEventFilter(application)
        application._persona_window_chrome_filter = chrome_filter
        application.installEventFilter(chrome_filter)


def create_main_window(paths: AppPaths | None = None) -> MainWindow:
    """Initialize local storage and return the main window."""

    resolved_paths = paths or resolve_app_paths()
    initialize_user_database(resolved_paths)
    logging.getLogger("persona_atlas").info("local database ready")
    store = ConversationStore(resolved_paths.user_db)
    recovered = store.recover_interrupted_runs()
    if recovered:
        logging.getLogger("persona_atlas").info(
            "recovered %d interrupted run(s)", recovered
        )
    return MainWindow(resolved_paths, store)


def main() -> int:
    """Start the desktop application."""

    application = QApplication(sys.argv)
    configure_application_appearance(application)
    paths = resolve_app_paths()
    logger = configure_application_logging(paths)
    logger.info("application starting")
    try:
        window = create_main_window(paths)
    except Exception:
        logger.exception("application startup failed")
        QMessageBox.critical(
            None,
            "Persona Atlas 无法启动",
            "本地数据初始化失败。请查看应用数据目录中的 logs/app.log。",
        )
        return 1

    def log_unhandled_exception(error_type, error, traceback) -> None:
        logger.error(
            "unhandled application error",
            exc_info=(error_type, error, traceback),
        )

    sys.excepthook = log_unhandled_exception
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
