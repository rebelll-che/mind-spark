"""Keep reading in place while a run grows, finishes, or switches views; no online API."""

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
from mind_spark.paths import resolve_app_paths
from mind_spark.retrieval.search import CorpusFragment
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow, WorkspaceDialog
from mind_spark.ui.messages import AssistantMessage

ANSWER = "\n\n".join(["已有回答中的一段内容，用来保留用户的阅读位置。" * 15] * 4)


def settle():
    for _ in range(10):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
    for _ in range(10):
        QTest.qWait(30)


@pytest.fixture
def reading(tmp_path, qtbot):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    chat = store.create_conversation("长会话")
    fragment = CorpusFragment(
        fragment_id="frag_0123456789abcdef",
        text="原文材料第一段。\n\n原文材料第二段。",
        title="测试作品",
        authors=("马克思",),
        contributors=(),
        edition="测试版",
        dates={},
        text_status="",
        heading_path=("第一章",),
        paragraph_start=1,
        paragraph_end=2,
        character_start=0,
        character_end=20,
        page_start=None,
        page_end=None,
        work_path="works/test.md",
        source_file="",
    )
    for index in range(7):
        run = store.start_run(chat.id, f"问题{index}")
        response = FinalResponse(ANSWER, (EvidenceClaim("已有回答", "direct", (fragment,)),))
        store.complete_run(
            run.run_id,
            [{"role": "assistant", "content": f"{ANSWER}[^frag_0123456789abcdef]"}],
            response,
            (),
        )
    window = MainWindow(paths, store)
    window.resize(1280, 800)
    qtbot.addWidget(window)
    window.show()
    window.reload_conversations(select_id=chat.id)
    settle()
    yield window, chat
    store.close()


def begin_run(window, chat):
    run = window.store.start_run(chat.id, "接着讨论")
    window.active_run_id, window.active_conversation_id = run.run_id, chat.id
    window.reload_conversations(select_id=chat.id)
    settle()
    return run


def complete(window, run_id, chat_id):
    window.store.complete_run(
        run_id,
        [{"role": "assistant", "content": ANSWER}],
        FinalResponse(ANSWER, ()),
        (),
    )
    window.active_run_id = window.active_conversation_id = None
    window.reload_conversations(select_id=chat_id)
    settle()


def test_history_and_completed_answer_follow_bottom(reading):
    window, chat = reading
    bar = window.message_scroll.verticalScrollBar()
    assert bar.maximum() > bar.minimum()
    assert bar.value() == bar.maximum()
    run = begin_run(window, chat)
    window._on_reasoning_delta("思考中的一段内容。" * 100)
    settle()
    assert bar.value() == bar.maximum()
    complete(window, run.run_id, chat.id)
    assert bar.value() == bar.maximum()
    assert not window.message_scroll.bottom_button.isVisible()


def test_welcome_and_utility_round_trip_preserve_open_evidence_and_scroll(reading):
    window, chat = reading
    first = window.message_container.findChildren(AssistantMessage)[0]
    first.evidence_panel.toggle_button.click()
    settle()
    assert window._evidence_workspace.isVisible()

    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    position = bar.value()

    window.show_welcome()
    settle()
    assert window.welcome_page.isVisible()
    assert not window._evidence_workspace.isVisible()

    window.reload_conversations(select_id=chat.id)
    settle()
    assert window._evidence_workspace.isVisible()
    assert abs(bar.value() - position) <= 4

    window.open_trace_events((), context_text="第 1 轮", conversation_title=chat.title)
    settle()
    assert not window._evidence_workspace.isVisible()
    window.close_workspace_page()
    settle()
    assert window._evidence_workspace.isVisible()
    assert abs(bar.value() - position) <= 4


def test_deleting_a_chat_while_on_welcome_releases_its_answer_views(reading, monkeypatch):
    window, chat = reading
    original = window.message_container.findChildren(AssistantMessage)[0]
    window.show_welcome()
    settle()
    monkeypatch.setattr(WorkspaceDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    window.delete_conversation(chat.id)
    settle()
    assert window.welcome_page.isVisible()
    assert window.store.get_conversation(chat.id) is None
    assert not shiboken6.isValid(original)


def test_reading_and_open_evidence_survive_final_answer(reading):
    window, chat = reading
    run = begin_run(window, chat)
    first = window.message_container.findChildren(AssistantMessage)[0]
    first.evidence_panel.toggle_button.click()
    settle()
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    position = bar.value()
    anchor = first.mapTo(window.message_scroll.viewport(), first.rect().topLeft()).y()
    window._on_reasoning_delta("生成期间继续思考。" * 150)
    settle()
    assert bar.value() == position
    complete(window, run.run_id, chat.id)
    reopened = window.message_container.findChildren(AssistantMessage)[0]
    assert window._evidence_workspace.isVisible()
    assert bar.value() == position
    assert reopened.mapTo(window.message_scroll.viewport(), reopened.rect().topLeft()).y() == anchor


def test_composer_scroll_button_returns_to_bottom_and_restores_follow(reading, qtbot):
    window, chat = reading
    run = begin_run(window, chat)
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    button = window.message_scroll.bottom_button
    assert button.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    settle()
    assert bar.value() == bar.maximum() and not button.isVisible()
    window._on_reasoning_delta("更多思考内容。" * 300)
    settle()
    assert bar.value() == bar.maximum()
    complete(window, run.run_id, chat.id)
    assert bar.value() == bar.maximum()


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failure_and_retry_keep_reading_position(reading, status):
    window, chat = reading
    run = begin_run(window, chat)
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    position = bar.value()
    window.store.fail_run(run.run_id, status, "local test", ())
    window.active_run_id = window.active_conversation_id = None
    window.reload_conversations(select_id=chat.id)
    settle()
    assert bar.value() == position
    retry = window.store.retry_run(run.run_id)
    window.active_run_id, window.active_conversation_id = retry.run_id, chat.id
    window.reload_conversations(select_id=chat.id)
    settle()
    assert bar.value() == position
    complete(window, retry.run_id, chat.id)
    assert bar.value() == position


def test_citation_opens_workspace_without_jumping_to_bottom(reading):
    window, _chat = reading
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    settle()
    first = window.message_container.findChildren(AssistantMessage)[0]
    first._open_citation(QUrl("evidence:1"))
    settle()
    assert window._evidence_workspace.isVisible()
    assert bar.value() < bar.maximum()
    assert window.message_scroll.bottom_button.isVisible()


def test_reasoning_reset_does_not_move_history_reader(reading):
    window, chat = reading
    run = begin_run(window, chat)
    window._on_reasoning_delta("本轮思考。" * 300)
    settle()
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 4)
    position = bar.value()
    window._on_reasoning_reset(0)
    settle()
    assert bar.value() == position
    complete(window, run.run_id, chat.id)
    assert bar.value() == position
