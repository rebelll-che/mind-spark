"""Exercise the first WebEngine view in a fresh native application process."""

import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native surface transition")
def test_first_chat_keeps_the_welcome_window_native_surface(tmp_path):
    script = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from mind_spark import main
        from mind_spark.agent.final_response import FinalResponse
        from mind_spark.paths import resolve_app_paths
        from mind_spark.storage.conversations import ConversationStore
        from mind_spark.storage.database import initialize_user_database
        from mind_spark.ui.main_window import MainWindow
        from mind_spark.ui.messages import prepare_answer_renderer
        main.configure_answer_rendering()
        app = QApplication([])
        main.configure_application_appearance(app)
        paths = resolve_app_paths(Path(sys.argv[1]))
        initialize_user_database(paths)
        store = ConversationStore(paths.user_db)
        chat = store.create_conversation('本地显示测试')
        run = store.start_run(chat.id, '测试问题')
        answer = '**测试回答。**紧接中文。'
        store.complete_run(run.run_id,
            [{'role': 'assistant', 'content': answer}], FinalResponse(answer, ()), ())
        window = MainWindow(paths, store)
        prepare_answer_renderer(window)
        window.show()
        initial_handle = int(window.winId())
        result = []
        def open_chat():
            assert window.current_conversation_id is None
            window.reload_conversations(select_id=chat.id)
            QTimer.singleShot(200, check)
        def check():
            result.append(int(window.winId()) == initial_handle)
            print('STABLE_SURFACE', result[0], flush=True)
            window.close()
            app.quit()
        QTimer.singleShot(100, open_chat)
        QTimer.singleShot(10000, app.quit)
        app.exec()
        raise SystemExit(0 if result == [True] else 1)
        """
    )
    environment = dict(os.environ, QT_QPA_PLATFORM="windows")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", script, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "STABLE_SURFACE True" in result.stdout
