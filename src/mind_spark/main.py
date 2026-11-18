"""Mind Spark application startup."""

from __future__ import annotations

import sys
import logging
from dataclasses import replace

from PySide6.QtWidgets import QApplication, QMessageBox

from mind_spark.corpus.deployment import bundled_corpus_directory
from mind_spark.logging_setup import configure_application_logging
from mind_spark.paths import (
    AppPaths,
    DataDirectoryUnavailableError,
    ensure_app_directories,
    resolve_app_paths,
)
from mind_spark.retrieval.search import RetrievalError, read_corpus_digest
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.icons import load_application_icon
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import configure_answer_rendering, prepare_answer_renderer
from mind_spark.ui.style import APP_STYLE, WindowChromeEventFilter


def configure_application_appearance(application: QApplication) -> None:
    """Apply the shared visual style to every top-level window."""

    application.setStyleSheet(APP_STYLE)
    application.setWindowIcon(load_application_icon())
    if not hasattr(application, "_mind_spark_window_chrome_filter"):
        chrome_filter = WindowChromeEventFilter(application)
        application._mind_spark_window_chrome_filter = chrome_filter
        application.installEventFilter(chrome_filter)


def create_main_window(paths: AppPaths | None = None) -> MainWindow:
    """Initialize local storage and return the main window."""

    resolved_paths = paths or resolve_app_paths()
    ensure_app_directories(resolved_paths)
    package = bundled_corpus_directory()
    resolved_paths = replace(
        resolved_paths,
        corpus=package,
        originals=package / "originals",
        works=package / "works",
        index_db=package / "index.db",
    )
    read_corpus_digest(resolved_paths.index_db)
    initialize_user_database(resolved_paths)
    logging.getLogger("mind_spark").info("local database ready")
    store = ConversationStore(resolved_paths.user_db)
    recovered = store.recover_interrupted_runs()
    if recovered:
        logging.getLogger("mind_spark").info(
            "recovered %d interrupted run(s)", recovered
        )
    window = MainWindow(resolved_paths, store)
    prepare_answer_renderer(window)
    return window


def main() -> int:
    """Start the desktop application."""

    configure_answer_rendering()
    application = QApplication(sys.argv)
    configure_application_appearance(application)
    paths: AppPaths | None = None
    logger: logging.Logger | None = None
    try:
        paths = resolve_app_paths()
        logger = configure_application_logging(paths)
        logger.info("application starting; data_root=%s", paths.root)
        window = create_main_window(paths)
    except Exception as error:
        if isinstance(error, DataDirectoryUnavailableError):
            message = str(error)
        elif logger is None:
            data_root = (
                str(paths.root)
                if paths is not None
                else "Windows 当前用户的 LocalAppData 已知目录下的 MindSpark"
            )
            message = (
                "当前启动方式无法访问统一数据目录：\n"
                f"{data_root}\n\n"
                "程序没有创建另一套数据。请从文件资源管理器运行应用，"
                "或让 Codex 使用 Windows 桌面启动方式。"
            )
        elif isinstance(error, RetrievalError):
            logger.exception("application corpus could not be opened")
            index = bundled_corpus_directory() / "index.db"
            message = (
                f"无法读取本版知识库：\n{index}\n"
                "请准备当前版本的语料索引，或更换完整应用包。"
            )
        else:
            logger.exception("application startup failed")
            message = (
                "本地材料或数据初始化失败。"
                "请查看统一数据目录中的 logs/app.log。"
            )
        QMessageBox.critical(
            None,
            "Mind Spark 无法启动",
            message,
        )
        return 1

    def log_unhandled_exception(error_type, error, traceback) -> None:
        assert logger is not None
        logger.error(
            "unhandled application error",
            exc_info=(error_type, error, traceback),
        )

    sys.excepthook = log_unhandled_exception
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
