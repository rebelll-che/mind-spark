"""Manage the clicked chat while preserving the active chat and its draft."""
import sqlite3

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QInputDialog, QMenu, QMessageBox

from mind_spark.paths import resolve_app_paths
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.agent.final_response import FinalResponse
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui import main_window as window_module


@pytest.fixture
def chats(tmp_path, qtbot):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    first, run = store.start_new_conversation("marxism", "会话A")
    store.complete_run(run.run_id, [{"role": "assistant", "content": "保留A的回答"}],
                       FinalResponse("保留A的回答", ()), ())
    second = store.create_conversation("会话B")
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.show()
    window.reload_conversations(select_id=first.id)
    window.composer.setPlainText("A的草稿")
    return window, first, second


def item_for(window, chat_id):
    group = window.conversation_tree.topLevelItem(0)
    return next(group.child(i) for i in range(group.childCount())
                if group.child(i).data(0, Qt.ItemDataRole.UserRole) == chat_id)


def choose(monkeypatch, label):
    def create_menu(parent):
        menu = QMenu(parent)
        def respond():
            assert [action.text() for action in menu.actions()] == ["重命名", "删除"]
            if label is None:
                menu.close()
                return
            action = next(action for action in menu.actions() if action.text() == label)
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                             pos=menu.actionGeometry(action).center())
        QTimer.singleShot(10, respond)
        return menu
    monkeypatch.setattr(window_module, "QMenu", create_menu)


def test_right_click_renames_clicked_chat_without_switching_active_chat(chats, qtbot, monkeypatch):
    window, first, second = chats
    tree = window.conversation_tree
    current_message = window.message_layout.itemAt(0).widget()
    position = tree.visualItemRect(item_for(window, second.id)).center()
    choose(monkeypatch, None)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.RightButton, pos=position)
    assert window.current_conversation_id == first.id
    assert window.composer.toPlainText() == "A的草稿"
    choose(monkeypatch, "重命名")
    def accept(dialog):
        assert dialog.textValue() == "会话B"
        dialog.setTextValue("我的新名称")
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QInputDialog, "exec", accept)
    window._show_conversation_menu(position)
    assert window.store.get_conversation(second.id).title == "我的新名称"
    assert item_for(window, second.id).text(0) == "我的新名称"
    assert item_for(window, second.id).toolTip(0) == "我的新名称"
    assert window.store.get_conversation(first.id).title == "会话A"
    assert window.current_conversation_id == first.id
    assert window.composer.toPlainText() == "A的草稿"
    assert window.findChild(object, "deleteConversationButton") is None
    assert window.message_layout.itemAt(0).widget() is current_message


def test_menu_delete_other_chat_preserves_active_chat_and_draft(chats, monkeypatch):
    window, first, second = chats
    current_message = window.message_layout.itemAt(0).widget()
    choose(monkeypatch, "删除")
    def confirm(_parent, _title, message):
        assert "会话B" in message
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", confirm)
    position = window.conversation_tree.visualItemRect(item_for(window, second.id)).center()
    window._show_conversation_menu(position)
    assert window.store.get_conversation(second.id) is None
    assert window.current_conversation_id == first.id
    assert window.composer.toPlainText() == "A的草稿"
    assert window.message_layout.itemAt(0).widget() is current_message


@pytest.mark.parametrize("accepted,value", [(False, "其他"), (True, "   ")])
def test_cancel_or_blank_rename_keeps_name(chats, monkeypatch, accepted, value):
    window, _, second = chats
    def respond(dialog):
        dialog.setTextValue(value)
        return QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected
    monkeypatch.setattr(QInputDialog, "exec", respond)
    window.rename_conversation(second.id)
    assert window.store.get_conversation(second.id).title == "会话B"


def test_cancel_delete_or_dismiss_menu_keeps_both_chats(chats, monkeypatch):
    window, first, second = chats
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    window.delete_conversation(second.id)
    choose(monkeypatch, None)
    window._show_conversation_menu(window.conversation_tree.visualItemRect(item_for(window, second.id)).center())
    assert {chat.id for chat in window.store.list_conversations()} == {first.id, second.id}
    assert window.current_conversation_id == first.id


def test_group_blank_and_running_state_have_no_management_menu(chats, monkeypatch):
    window, _, second = chats
    tree = window.conversation_tree
    def unexpected(*_args):
        pytest.fail("management UI must not open")
    monkeypatch.setattr(window_module, "QMenu", unexpected)
    monkeypatch.setattr(QInputDialog, "exec", unexpected)
    monkeypatch.setattr(QMessageBox, "question", unexpected)
    window._show_conversation_menu(tree.visualItemRect(tree.topLevelItem(0)).center())
    window._show_conversation_menu(QPoint(5, tree.viewport().height() - 2))
    for attribute in ("active_run_id", "_worker_thread"):
        setattr(window, attribute, object())
        try:
            window._show_conversation_menu(tree.visualItemRect(item_for(window, second.id)).center())
            window.rename_conversation(second.id)
            window.delete_conversation(second.id)
        finally:
            setattr(window, attribute, None)


def test_rename_write_failure_preserves_display(chats, monkeypatch):
    window, _, second = chats
    def accept(dialog):
        dialog.setTextValue("无法保存的新名")
        return QDialog.DialogCode.Accepted
    def fail(*_args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(QInputDialog, "exec", accept)
    monkeypatch.setattr(window.store, "rename_conversation", fail)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    window.rename_conversation(second.id)
    assert window.store.get_conversation(second.id).title == "会话B"
    assert item_for(window, second.id).text(0) == "会话B"
    assert warnings


def test_run_starting_while_rename_dialog_open_prevents_write(chats, monkeypatch):
    window, _, second = chats
    def accept(dialog):
        dialog.setTextValue("不应保存")
        window.active_run_id = "running"
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QInputDialog, "exec", accept)
    try:
        window.rename_conversation(second.id)
        assert window.store.get_conversation(second.id).title == "会话B"
    finally:
        window.active_run_id = None


@pytest.mark.parametrize("operation", ["rename", "delete"])
def test_manage_other_chat_keeps_cursor_selection_and_undo(chats, monkeypatch, operation):
    window, _, second = chats
    editor = window.composer
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.insertPlainText("继续写")
    cursor = editor.textCursor()
    cursor.setPosition(1)
    cursor.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    before = editor.toPlainText()
    assert editor.document().isUndoAvailable()
    if operation == "rename":
        def accept(dialog):
            dialog.setTextValue("新的名称")
            return QDialog.DialogCode.Accepted
        monkeypatch.setattr(QInputDialog, "exec", accept)
        window.rename_conversation(second.id)
    else:
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
        window.delete_conversation(second.id)
    assert editor.toPlainText() == before
    assert (editor.textCursor().position(), editor.textCursor().anchor()) == (4, 1)
    assert editor.document().isUndoAvailable()
    editor.undo()
    assert editor.toPlainText() == "A的草稿"
