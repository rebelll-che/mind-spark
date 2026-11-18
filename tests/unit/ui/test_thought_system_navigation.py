"""Exercise navigation with real Qt, storage, context and Agent execution."""

from copy import deepcopy
from threading import Event

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel, QMessageBox

from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import FinalResponse
from mind_spark.agent.runner import TraceEvent
from mind_spark.llm.client import CheckerResult, ModelDelta
from mind_spark.paths import resolve_app_paths
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui import worker as worker_module


class ReadyConnection:
    def is_ready(self):
        return True

    def load_api_key(self):
        return "test-key"


class LocalModel:
    def __init__(self):
        self.requests = []
        self.release = None

    def count_stream_input(self, messages, tools):
        return 100

    def stream(self, messages, tools):
        self.requests.append(deepcopy(messages))
        if self.release is not None:
            assert self.release.wait(5)
        yield ModelDelta(None, None, content="我们可以继续讨论。", finish_reason="stop")

    def build_checker_request(self, original_user_content, candidate_answer):
        return {"messages": [{"role": "user", "content": candidate_answer}]}

    def check_empty_evidence(self, original_user_content, candidate_answer):
        return CheckerResult('{"decision":"pass","feedback":""}',
                             "check", "local", None, 0, finish_reason="stop")


@pytest.fixture
def environment(tmp_path, monkeypatch):
    paths = resolve_app_paths(tmp_path)
    (paths.corpus / "guides/marxism").mkdir(parents=True)
    (paths.corpus / "guides/expression-guide.md").write_text("共同表达指引", encoding="utf-8")
    (paths.corpus / "guides/marxism/overview.md").write_text("体系简介", encoding="utf-8")
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    client = LocalModel()
    monkeypatch.setattr(worker_module, "DeepSeekClient", lambda *_args: client)
    return paths, store, client


def open_window(qtbot, paths, store):
    window = MainWindow(paths, store, connection_manager=ReadyConnection())
    qtbot.addWidget(window)
    window.show()
    return window


def finish_turn(window, qtbot):
    qtbot.waitUntil(lambda: window._worker_thread is None, timeout=7000)


def test_startup_and_new_keep_welcome_without_creating_empty_conversations(environment, qtbot):
    paths, store, client = environment
    stored = store.create_conversation("已有对话")
    window = open_window(qtbot, paths, store)
    assert window.current_conversation_id is None
    assert window.welcome_page.isVisible()
    assert window.identity_label.text() == "与思想对话"
    window.new_conversation_button.click()
    window.new_conversation_button.click()
    window.send_message(" ")
    assert [chat.id for chat in store.list_conversations()] == [stored.id]
    assert client.requests == []
    assert window.findChild(object, "deleteConversationButton") is None


def test_first_send_stores_one_question_and_passes_system_identity(environment, qtbot):
    paths, store, client = environment
    window = open_window(qtbot, paths, store)
    window.send_message("你好")
    finish_turn(window, qtbot)
    assert len(store.list_conversations()) == 1
    conversation = store.get_conversation(window.current_conversation_id)
    assert conversation.subject_id == "marxism"
    assert conversation.legacy_identity is False
    assert [message.display_text for message in store.load_messages(conversation.id)] == [
        "你好", "我们可以继续讨论。",
    ]
    request = client.requests[0]
    assert "马克思主义" in request[0]["content"]
    assert "回答的知识与理论依据来自马克思、恩格斯及列宁著作。" in request[0]["content"]
    assert "。。" not in request[0]["content"]
    assert "调用 search_corpus" in request[0]["content"]
    assert [message for message in request if message["role"] == "user"] == [
        {"role": "user", "content": "你好"},
    ]
    assert window.identity_label.text() == "马克思主义"
    assert not window.welcome_page.isVisible()


def test_tree_header_and_arrow_fold_without_changing_active_chat(environment, qtbot):
    paths, store, _ = environment
    stored = store.create_conversation("仍然阅读这条")
    window = open_window(qtbot, paths, store)
    window.reload_conversations(select_id=stored.id)
    window.composer.setPlainText("未发送的当前草稿")
    tree = window.conversation_tree
    group = tree.topLevelItem(0)
    assert group.text(0) == "马克思主义"
    assert group.childCount() == 1
    assert tree.indentation() == 0
    assert not group.icon(0).isNull()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=tree.visualItemRect(group).center())
    assert not group.isExpanded()
    assert window.current_conversation_id == stored.id
    window.reload_conversations()
    group = tree.topLevelItem(0)
    assert not group.isExpanded()
    rect = tree.visualItemRect(group)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(rect.left() + 14, rect.center().y()))
    assert group.isExpanded()
    assert window.current_conversation_id == stored.id
    assert window.composer.toPlainText() == "未发送的当前草稿"


def test_switch_drafts_and_delete_current_return_to_welcome(environment, qtbot, monkeypatch):
    paths, store, _ = environment
    first = store.create_conversation("会话A")
    second = store.create_conversation("会话B")
    window = open_window(qtbot, paths, store)
    window.composer.setPlainText("新对话草稿")
    window.reload_conversations(select_id=first.id)
    assert window.composer.toPlainText() == ""
    window.composer.setPlainText("会话A草稿")
    window.reload_conversations(select_id=second.id)
    window.composer.setPlainText("会话B草稿")
    window.new_conversation_button.click()
    assert window.welcome_page.isVisible()
    assert window.composer.toPlainText() == "新对话草稿"
    window.reload_conversations(select_id=first.id)
    assert window.composer.toPlainText() == "会话A草稿"
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.delete_conversation(first.id)
    assert window.current_conversation_id is None
    assert window.composer.toPlainText() == "新对话草稿"
    assert store.get_conversation(first.id) is None
    assert store.get_conversation(second.id) is not None
    window.reload_conversations(select_id=second.id)
    assert window.composer.toPlainText() == "会话B草稿"


def test_legacy_history_and_summary_survive_continue_and_restart(environment, qtbot):
    paths, store, client = environment
    old = store.create_conversation("原人物对话")
    store._connection.execute("UPDATE conversations SET legacy_identity=1 WHERE id=?", (old.id,))
    store._connection.commit()
    original = store.start_run(old.id, "你是谁？")
    trace = (
        TraceEvent(0, "model_response", 0, {"content": "旧原始响应"}),
        TraceEvent(1, "context_compressed", 0, {"through_sequence": 1}),
    )
    store.complete_run(original.run_id, [{"role": "assistant", "content": "我是马克思。"}],
                       FinalResponse("我是马克思。", ()), trace,
                       summary_update=ConversationSummary("旧摘要：我是马克思。", 1))
    before = store.load_messages(old.id)
    window = open_window(qtbot, paths, store)
    window.reload_conversations(select_id=old.id)
    notice = window.findChild(QLabel, "legacyIdentityNotice")
    assert notice is None
    window.send_message("我们继续聊聊")
    finish_turn(window, qtbot)
    assert store.load_messages(old.id)[:2] == before
    assert store.load_trace(original.run_id) == trace
    assert store.load_summary(old.id).content == "旧摘要：我是马克思。"
    assert "马克思主义" in client.requests[0][0]["content"]
    assert any("旧摘要：我是马克思。" in str(message.get("content")) for message in client.requests[0])
    window.close()
    reopened = open_window(qtbot, paths, ConversationStore(paths.user_db))
    assert reopened.current_conversation_id is None
    reopened.reload_conversations(select_id=old.id)
    assert reopened.findChild(QLabel, "legacyIdentityNotice") is None
    assert len(reopened.store.load_messages(old.id)) == 4


def test_active_worker_keeps_new_and_conversation_switch_disabled(environment, qtbot):
    paths, store, client = environment
    other = store.create_conversation("另一条")
    client.release = Event()
    window = open_window(qtbot, paths, store)
    try:
        window.send_message("正在运行")
        qtbot.waitUntil(lambda: bool(client.requests))
        current = window.current_conversation_id
        assert not window.new_conversation_button.isEnabled()
        assert not window.conversation_tree.isEnabled()
        window.create_conversation()
        assert window.current_conversation_id == current
        assert current != other.id
    finally:
        client.release.set()
        finish_turn(window, qtbot)
