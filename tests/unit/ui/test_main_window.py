from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtCore import QObject, Signal

from persona_atlas.agent.final_response import FinalResponse
from persona_atlas.agent.turn import AgentTurnResult
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.paths import resolve_app_paths
from persona_atlas.storage.conversations import ConversationStore
from persona_atlas.storage.database import initialize_user_database
from persona_atlas.ui.main_window import MainWindow


def make_window(tmp_path: Path, qtbot) -> MainWindow:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    return window


def test_main_window_matches_approved_desktop_structure(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)

    assert window.size() == QSize(1200, 800)
    assert window.minimumSize() == QSize(900, 600)
    assert window.findChild(object, "conversationList") is not None
    assert window.findChild(object, "newConversationButton") is not None
    assert window.findChild(object, "messageScroll") is not None
    assert window.findChild(object, "composer") is not None
    assert window.findChild(object, "sendButton") is not None
    assert window.findChild(object, "settingsButton") is not None
    assert "卡尔·马克思" in window.identity_label.text()
    assert "基于已审材料构建的 AI 思想模型" in window.identity_note.text()


def test_first_local_message_names_and_lists_conversation(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)

    conversation = window.create_conversation()
    window.store.start_run(conversation.id, "这是一个足够清楚的第一条问题")
    window.reload_conversations(select_id=conversation.id)

    assert window.conversation_list.count() == 1
    assert "这是一个足够清楚的第一条问题" in window.conversation_list.item(0).text()


def test_composer_draft_survives_opening_and_closing_reader(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)
    window.composer.setPlainText("尚未发送的草稿")

    reader = window.open_reader(
        {
            "title": "测试作品",
            "text": "材料上下文",
            "source_file": "originals/test.pdf",
            "heading_path": ["第一章"],
        }
    )
    reader.close()

    assert window.composer.toPlainText() == "尚未发送的草稿"


class ReadyConnection:
    def is_ready(self) -> bool:
        return True

    def load_api_key(self) -> str:
        return "test-key"


class SuccessfulWorker(QObject):
    status_changed = Signal(str)
    answer_delta = Signal(str)
    answer_reset = Signal()
    succeeded = Signal(object)
    failed = Signal(str, object, object)
    cancelled = Signal(object, object)
    finished = Signal()

    def run(self) -> None:
        self.status_changed.emit("正在生成")
        self.answer_delta.emit("测试回答")
        self.succeeded.emit(
            AgentTurnResult(
                response=FinalResponse("测试回答", ()),
                api_messages=({"role": "assistant", "content": '{"answer":"测试回答","evidence":[]}'},),
                message_metadata=({},),
                summary_update=None,
                trace=(),
            )
        )
        self.finished.emit()

    def cancel(self) -> None:
        pass


def test_send_runs_in_worker_and_saves_completed_answer(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)

    def worker_factory(*_args, **_kwargs):
        return SuccessfulWorker()

    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=worker_factory,
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("你好")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)

    messages = store.load_messages(window.current_conversation_id)
    assert [message.display_text for message in messages] == ["你好", "测试回答"]
    assert window.run_status.text() == "已完成"
    assert window.composer.toPlainText() == ""
