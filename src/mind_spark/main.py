"""Mind Spark desktop application startup."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from mind_spark.logging_setup import configure_application_logging as _configure_logging
from mind_spark.paths import AppPaths, DataDirectoryUnavailableError, resolve_app_paths
from mind_spark.ui.desktop_window import DesktopWindow
from mind_spark.ui.icons import load_application_icon
from mind_spark.ui.messages import configure_answer_rendering, prepare_answer_renderer
from mind_spark.ui.style import APP_STYLE, WindowChromeEventFilter, ui_font
from mind_spark.windows_process import hold_installer_marker


def configure_application_logging(paths: AppPaths) -> logging.Logger:
    return _configure_logging(paths, filename="client.log")


def configure_application_appearance(application: QApplication) -> None:
    """Apply the shared Warm Obsidian & Antique Bronze visual style and 1:1 font stack."""

    application.setFont(ui_font(14))
    application.setStyleSheet(APP_STYLE)
    application.setWindowIcon(load_application_icon())
    if not hasattr(application, "_mind_spark_window_chrome_filter"):
        chrome_filter = WindowChromeEventFilter(application)
        application._mind_spark_window_chrome_filter = chrome_filter
        application.installEventFilter(chrome_filter)


def main() -> int:
    """Start the desktop application."""

    hold_installer_marker("Desktop")
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", type=Path, help=argparse.SUPPRESS)
    options, qt_arguments = parser.parse_known_args()
    configure_answer_rendering()
    application = QApplication([sys.argv[0], *qt_arguments])
    configure_application_appearance(application)
    paths: AppPaths | None = None
    logger: logging.Logger | None = None
    try:
        paths = (
            resolve_app_paths(options.data_dir)
            if options.data_dir is not None
            else resolve_app_paths()
        )
        logger = configure_application_logging(paths)
        logger.info("application starting; data_root=%s", paths.root)
        window = DesktopWindow(paths, data_dir=options.data_dir)
        prepare_answer_renderer(window)
    except Exception as error:
        if isinstance(error, DataDirectoryUnavailableError):
            message = str(error)
        elif logger is None:
            data_root = str(paths.root) if paths is not None else "本地应用数据目录"
            message = (
                "无法访问应用数据目录：\n"
                f"{data_root}\n\n"
                "请从开始菜单或桌面快捷方式重新打开 Mind Spark。"
            )
        else:
            logger.exception("application startup failed")
            message = "界面初始化失败，请重启应用后重试。"
        QMessageBox.critical(None, "Mind Spark 无法启动", message)
        return 1

    def log_unhandled_exception(error_type, error, traceback) -> None:
        assert logger is not None
        logger.error(
            "unhandled application error",
            exc_info=(error_type, error, traceback),
        )

    sys.excepthook = log_unhandled_exception
    window.show()
    try:
        return application.exec()
    finally:
        window.stop_backend()
        window.backend.wait_closed(11)


if __name__ == "__main__":
    raise SystemExit(main())
