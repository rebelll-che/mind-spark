"""Keep reading in place while the run grows or finishes; no online API."""
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolButton, QMessageBox
import shiboken6
from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
from mind_spark.agent.turn import AgentTurnResult
from mind_spark.paths import resolve_app_paths
from mind_spark.retrieval.search import CorpusFragment
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import AssistantMessage, RunStateMessage

ANSWER = "\n\n".join(["已有回答中的一段内容，用来保留用户的阅读位置。" * 15] * 4)


def settle():
    # Each answer bubble measures its height via an async round trip to the
    # separate QtWebEngineProcess; processEvents() alone never lets real wall
    # time pass for that reply to arrive, so this also does a few short,
    # event-pumping waits (QTest.qWait), not just a tight event-loop spin.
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
        fragment_id="frag_0123456789abcdef", text="原文材料第一段。\n\n原文材料第二段。",
        title="测试作品", authors=("马克思",), contributors=(), edition="测试版",
        dates={}, text_status="", heading_path=("第一章",), paragraph_start=1,
        paragraph_end=2, character_start=0, character_end=20, page_start=None,
        page_end=None, work_path="works/test.md", source_file="",
    )
    for index in range(7):
        run = store.start_run(chat.id, f"问题{index}")
        response = FinalResponse(ANSWER, (EvidenceClaim("已有回答", "direct", (fragment,)),))
        store.complete_run(run.run_id, [{"role": "assistant", "content": ANSWER}], response, ())
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.show()
    window.reload_conversations(select_id=chat.id)
    settle()
    return window, chat


def begin_run(window, chat):
    run = window.store.start_run(chat.id, "接着讨论")
    window.active_run_id, window.active_conversation_id = run.run_id, chat.id
    window.reload_conversations(select_id=chat.id)
    window._append_live_reasoning()
    settle()
    return run


def complete(window):
    window._run_succeeded(AgentTurnResult(
        FinalResponse(ANSWER, ()), ({"role": "assistant", "content": ANSWER},), (), None, (),
    ))
    settle()


def test_history_and_completed_answer_follow_bottom(reading):
    window, chat = reading
    bar = window.message_scroll.verticalScrollBar()
    assert bar.maximum() > 1000
    assert bar.value() == bar.maximum()
    begin_run(window, chat)
    window._on_reasoning_delta("思考中的一段内容。" * 100)
    settle()
    assert bar.value() == bar.maximum()
    complete(window)
    assert bar.value() == bar.maximum()
    assert not window.findChild(QToolButton, "scrollToBottomButton").isVisible()


def test_welcome_round_trip_keeps_the_loaded_answer_page(reading):
    window, chat = reading
    original = window.message_container.findChildren(AssistantMessage)[0]
    original.evidence_panel.toggle_button.click()
    window.show_welcome()
    settle()
    assert window.welcome_page.isVisible()
    window.reload_conversations(select_id=chat.id)
    settle()
    reopened = window.message_container.findChildren(AssistantMessage)[0]
    assert reopened is original, "reopening the same chat must not reload its browser pages"
    assert reopened.evidence_panel.cards.isVisible()
    other = window.store.create_conversation("另一会话")
    window.reload_conversations(select_id=other.id)
    settle()
    assert not shiboken6.isValid(original), "only the most recently displayed chat is retained"


def test_deleting_a_chat_while_on_welcome_releases_its_answer_views(reading, monkeypatch):
    window, chat = reading
    original = window.message_container.findChildren(AssistantMessage)[0]
    window.show_welcome()
    settle()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.delete_conversation(chat.id)
    settle()
    assert window.welcome_page.isVisible()
    assert window.store.get_conversation(chat.id) is None
    assert not shiboken6.isValid(original)


def test_reading_and_open_material_survive_final_answer(reading):
    window, chat = reading
    begin_run(window, chat)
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
    complete(window)
    assert window.message_container.findChildren(AssistantMessage)[0] is first
    assert first.evidence_panel.cards.isVisible()
    assert bar.value() == position
    assert first.mapTo(window.message_scroll.viewport(), first.rect().topLeft()).y() == anchor


def test_button_returns_to_bottom_and_restores_follow(reading, qtbot):
    window, chat = reading
    begin_run(window, chat)
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    button = window.findChild(QToolButton, "scrollToBottomButton")
    assert button is not None and button.isVisible()
    window.resize(1050, 700)
    settle()
    assert window.message_scroll.viewport().rect().contains(button.geometry())
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    settle()
    assert bar.value() == bar.maximum() and not button.isVisible()
    window._on_reasoning_delta("更多思考内容。" * 300)
    settle()
    assert bar.value() == bar.maximum()
    complete(window)
    assert bar.value() == bar.maximum()


def test_user_returns_to_bottom_before_finish(reading):
    window, chat = reading
    begin_run(window, chat)
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    window._on_reasoning_delta("思考。" * 100)
    settle()
    bar.setValue(bar.maximum())
    complete(window)
    assert bar.value() == bar.maximum()


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failure_and_retry_keep_reading_position(reading, status):
    window, chat = reading
    run = begin_run(window, chat)
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    position = bar.value()
    window.store.fail_run(run.run_id, status, "local test", ())
    window._finish_run_ui("失败")
    settle()
    assert bar.value() == position
    retry = window.store.retry_run(run.run_id)
    window.active_run_id, window.active_conversation_id = retry.run_id, chat.id
    window.reload_conversations(select_id=chat.id)
    window._append_live_reasoning()
    settle()
    assert bar.value() == position
    complete(window)
    assert bar.value() == position


def test_welcome_short_chat_and_switching_history(reading):
    window, chat = reading
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    button = window.findChild(QToolButton, "scrollToBottomButton")
    assert button is not None and button.isVisible()
    window.show_welcome()
    assert not button.isVisible()
    short = window.store.create_conversation("短会话")
    window.reload_conversations(select_id=short.id)
    settle()
    assert bar.maximum() == 0 and not button.isVisible()
    window.reload_conversations(select_id=chat.id)
    settle()
    assert bar.value() == bar.maximum() > 1000


def test_only_material_description_is_shown(reading):
    window, _chat = reading
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert window.identity_note.text() == "回答的知识与理论依据来自马克思、恩格斯及列宁著作。"
    assert not any("本地语料" in text or "历史回答保留" in text or "当前可用体系已选中" in text for text in labels)


def test_citation_jump_is_not_overridden_by_bottom_follow(reading):
    window, _chat = reading
    first = window.message_container.findChildren(AssistantMessage)[0]
    first._open_citation(QUrl("evidence:1"))
    settle()
    card = first.evidence_panel.cards
    assert card.isVisible()
    bar = window.message_scroll.verticalScrollBar()
    assert bar.value() < bar.maximum() // 2
    assert window.findChild(QToolButton, "scrollToBottomButton").isVisible()


def test_keyboard_scroll_during_layout_stops_follow(reading, qtbot):
    window, chat = reading
    begin_run(window, chat)
    window.resize(1040, 710)
    qtbot.keyClick(window.message_scroll, Qt.Key.Key_PageUp)
    settle()
    bar = window.message_scroll.verticalScrollBar()
    position = bar.value()
    assert position < bar.maximum()
    window._on_reasoning_delta("新的思考。" * 200)
    settle()
    assert bar.value() == position


def test_reasoning_reset_does_not_move_history_reader(reading):
    window, chat = reading
    begin_run(window, chat)
    window._on_reasoning_delta("本轮思考。" * 300)
    settle()
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 4)
    position = bar.value()
    window._on_reasoning_reset(0)
    settle()
    assert bar.value() == position
    complete(window)
    assert bar.value() == position


def test_reasoning_reset_that_reaches_bottom_resumes_follow(reading):
    window, chat = reading
    begin_run(window, chat)
    window._on_reasoning_delta("很长的思考。" * 1800)
    settle()
    bar = window.message_scroll.verticalScrollBar()
    bar.setValue(bar.maximum() - 80)
    window._on_reasoning_reset(0)
    settle()
    assert bar.value() == bar.maximum()
    assert not window.message_scroll.bottom_button.isVisible()
    window._on_reasoning_delta("新一轮的思考。" * 500)
    settle()
    assert bar.value() == bar.maximum()


def ephemeral_failure(window, chat, monkeypatch):
    run = begin_run(window, chat)
    original = window.store.fail_run
    def unavailable(*_args, **_kwargs):
        raise OSError("isolated write failure")
    monkeypatch.setattr(window.store, "fail_run", unavailable)
    window._run_failed("local failure", (), None)
    monkeypatch.setattr(window.store, "fail_run", original)
    settle()
    return run


def test_ephemeral_retry_reuses_credentials_and_starts_once(reading, monkeypatch):
    window, chat = reading
    run = ephemeral_failure(window, chat, monkeypatch)
    credentials = []
    starts = []
    def ready():
        credentials.append(True)
        return "test-key" if len(credentials) == 1 else None
    monkeypatch.setattr(window, "_ready_api_key", ready)
    monkeypatch.setattr(window, "_start_worker", lambda *args, **kwargs: starts.append(args))
    state = window.message_container.findChildren(RunStateMessage)[-1]
    state.retry_button.click()
    settle()
    assert len(credentials) == 1
    assert len(starts) == 1
    assert window.store.get_run(run.run_id).status == "failed"
    assert run.run_id not in window._ephemeral_failures
    assert len(window.store.list_runs(chat.id)) == 9


def test_persisted_failure_replaces_ephemeral_retry_action(reading, monkeypatch):
    window, chat = reading
    run = ephemeral_failure(window, chat, monkeypatch)
    # The disk recovers: a saved failure must use the ordinary retry action.
    window.store.fail_run(run.run_id, "failed", "local failure", ())
    window._ephemeral_failures.pop(run.run_id)
    window.render_conversation()
    settle()
    dispatched = []
    monkeypatch.setattr(window, "retry_run", lambda run_id: dispatched.append(run_id))
    state = window.message_container.findChildren(RunStateMessage)[-1]
    state.retry_button.click()
    assert dispatched == [run.run_id]


def test_ephemeral_retry_stays_usable_after_repeated_write_failures(reading, monkeypatch, qtbot):
    window, chat = reading
    run = ephemeral_failure(window, chat, monkeypatch)
    original_retry = window.store.retry_run
    attempts = []
    starts = []
    def retry_when_disk_recovers(run_id):
        attempts.append(run_id)
        if len(attempts) <= 2:
            raise OSError("isolated retry write failure")
        return original_retry(run_id)
    monkeypatch.setattr(window.store, "retry_run", retry_when_disk_recovers)
    monkeypatch.setattr(window, "_ready_api_key", lambda: "test-key")
    monkeypatch.setattr(window, "_start_worker", lambda *args, **kwargs: starts.append(args))
    for _ in range(2):
        with qtbot.captureExceptions() as exceptions:
            state = window.message_container.findChildren(RunStateMessage)[-1]
            state.retry_button.click()
            settle()
        assert not exceptions
        assert run.run_id in window._ephemeral_failures
        assert window.store.get_run(run.run_id).status == "failed"
        assert not starts
    state = window.message_container.findChildren(RunStateMessage)[-1]
    state.retry_button.click()
    settle()
    assert len(starts) == 1
    assert len(attempts) == 3
    assert run.run_id not in window._ephemeral_failures
