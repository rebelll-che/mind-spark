"""Exercise workspace thought-system navigation, history groups, drafts, and dialogs."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from mind_spark.paths import resolve_app_paths
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow, WorkspaceDialog


@pytest.fixture
def environment(tmp_path):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    yield paths, store
    store.close()


def open_window(qtbot, paths, store) -> MainWindow:
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.show()
    return window


def test_startup_and_new_keep_welcome_without_creating_empty_conversations(environment, qtbot):
    paths, store = environment
    stored = store.create_conversation("已有对话")
    window = open_window(qtbot, paths, store)
    assert window.current_conversation_id is None
    assert window.welcome_page.isVisible()
    window.new_conversation_button.click()
    window.new_conversation_button.click()
    window.send_message(" ")
    assert [chat.id for chat in store.list_conversations()] == [stored.id]


def test_folding_history_group_keeps_active_chat_and_draft(environment, qtbot):
    paths, store = environment
    stored = store.create_conversation("仍然阅读这条")
    window = open_window(qtbot, paths, store)
    window.reload_conversations(select_id=stored.id)
    window.composer.setPlainText("未发送的当前草稿")
    tree = window.conversation_tree
    group = tree.topLevelItem(0)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(group).center())
    assert not group.isExpanded()
    assert window.current_conversation_id == stored.id
    window.reload_conversations()
    group = tree.topLevelItem(0)
    assert not group.isExpanded()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(group).center())
    assert group.isExpanded()
    assert window.current_conversation_id == stored.id
    assert window.composer.toPlainText() == "未发送的当前草稿"


def test_switch_drafts_and_delete_current_return_to_welcome(environment, qtbot, monkeypatch):
    paths, store = environment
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
    monkeypatch.setattr(WorkspaceDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    window.delete_conversation(first.id)
    assert window.current_conversation_id is None
    assert window.composer.toPlainText() == "新对话草稿"
    assert store.get_conversation(first.id) is None
    assert store.get_conversation(second.id) is not None
    window.reload_conversations(select_id=second.id)
    assert window.composer.toPlainText() == "会话B草稿"


def test_subject_info_button_shows_materials_dialog(environment, qtbot, monkeypatch):
    paths, store = environment
    stored = store.create_conversation("材料范围测试")
    window = open_window(qtbot, paths, store)
    window.reload_conversations(select_id=stored.id)
    assert window.identity_note.isVisible()
    titles: list[str] = []

    def record(dialog: WorkspaceDialog):
        titles.append(dialog.title_label.text())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(WorkspaceDialog, "exec", record)
    window.identity_note.click()
    assert titles == ["马克思主义 · 体系详情"]
