import json
from pathlib import Path
from threading import Event
from dataclasses import asdict
import pytest

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QLabel, QPushButton

from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import FinalResponse
from mind_spark.agent.runner import TraceEvent
from mind_spark.agent.turn import AgentTurnResult
from mind_spark.llm.configuration import ModelConnectionManager
from mind_spark.llm.credentials import ApiKeyStore
from mind_spark.llm.settings import ModelSettings
from mind_spark.paths import resolve_app_paths
from mind_spark.storage import conversations
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import (
    AssistantMessage,
    ContextCompressedMessage,
    UserMessage,
)
from mind_spark.ui.settings_dialog import SettingsDialog


def make_window(tmp_path: Path, qtbot) -> MainWindow:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    return window


def test_wrapup_notice_restores_from_trace_on_completed_and_failed_runs(tmp_path, qtbot):
    window = make_window(tmp_path, qtbot)
    conversation = window.store.create_conversation()
    event = TraceEvent(0, "error", 0, {"code": "react_iteration_limit",
                       "details": {"max_iterations": 3}})
    started = window.store.start_run(conversation.id, "问题")
    window.store.fail_run(started.run_id, "failed", "最后一次请求失败", (event,))
    window.reload_conversations(select_id=conversation.id)
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert any("执行迭代上限（3 轮）" in label for label in labels)
    new_run = window.store.retry_run(started.run_id)
    window.store.complete_run(new_run.run_id, [{"role": "assistant", "content": "{}"}],
                              FinalResponse("材料不足，以下是一般分析。", ()), (event,))
    window.reload_conversations(select_id=conversation.id)
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert any("以下为基于已有信息的收尾回答" in label for label in labels)
    window.store.close()


@pytest.mark.parametrize("bad_value", ["invalid_json", None, 7, [], {}])
def test_bad_settings_file_still_allows_history_reading(tmp_path, qtbot, bad_value):
    window = make_window(tmp_path, qtbot)
    conversation = window.store.create_conversation()
    raw = "bad json" if bad_value == "invalid_json" else json.dumps({**asdict(ModelSettings()), "base_url": bad_value})
    (window.paths.root / "settings.json").write_text(raw, encoding="utf-8")
    assert window._ready_api_key() is None
    assert "settings.json" in window.run_status.text()
    window.reload_conversations(select_id=conversation.id)
    window.open_settings()
    assert "settings.json" in window.run_status.text()


def test_main_window_matches_approved_desktop_structure(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)

    assert window.size() == QSize(1200, 800)
    assert window.minimumSize() == QSize(900, 600)
    assert window.findChild(object, "conversationTree") is not None
    assert window.findChild(object, "newConversationButton") is not None
    assert window.findChild(object, "messageScroll") is not None
    assert window.findChild(object, "composer") is not None
    assert window.findChild(object, "sendButton") is not None
    assert window.findChild(object, "settingsButton") is not None
    brand_icon = window.findChild(QLabel, "brandIcon")
    assert brand_icon is None
    application_mark = window.findChild(QLabel, "applicationMark")
    assert application_mark is not None
    assert not application_mark.pixmap().isNull()
    assert application_mark.text() == ""
    assert window.findChild(QLabel, "subjectBadge").text() == "马"
    assert window.identity_label.text() == "与思想对话"
    assert "从一个问题开始" in window.identity_note.text()
    assert not any("语料尚未准备" in item.text() for item in window.findChildren(QLabel))


def test_first_local_message_names_and_lists_conversation(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)

    conversation, _ = window.store.start_new_conversation(
        "marxism", "这是一个足够清楚的第一条问题",
    )
    window.reload_conversations(select_id=conversation.id)

    assert window.conversation_tree.topLevelItemCount() == 1
    group = window.conversation_tree.topLevelItem(0)
    assert group.childCount() == 1
    assert "这是一个足够清楚的第一条问题" in group.child(0).text(0)


def test_composer_draft_survives_opening_and_closing_reader(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)
    window.composer.setPlainText("尚未发送的草稿")
    work = window.paths.works / "test.md"
    work.parent.mkdir(parents=True, exist_ok=True)
    work.write_text("这是材料更新后的正文", encoding="utf-8")

    reader = window.open_reader(
        {
            "title": "测试作品",
            "text": "回答生成时保存的材料上下文",
            "work_path": "works/test.md",
            "source_file": "originals/test.pdf",
            "heading_path": ["第一章"],
        }
    )
    assert reader.parent() is window.main_panel
    assert "回答生成时保存的材料上下文" in reader.viewer.toPlainText()
    assert "材料更新后的正文" not in reader.viewer.toPlainText()
    reader.close()

    assert window.composer.toPlainText() == "尚未发送的草稿"


def test_reader_shows_saved_adjacent_context_and_hides_internal_source_path(
    tmp_path: Path,
    qtbot,
) -> None:
    window = make_window(tmp_path, qtbot)
    reader = window.open_reader(
        {
            "title": "测试作品",
            "authors": ["卡尔·马克思"],
            "contributors": [{"name": "弗里德里希·恩格斯", "role": "修订者"}],
            "edition": "1891 年修订版",
            "dates": {"written": "1844", "revised": "1891"},
            "text_status": "恩格斯修订",
            "context_before": "引用前的相邻内容",
            "text": "本次回答引用的片段",
            "context_after": "引用后的相邻内容",
            "source_file": "originals/private/hash.pdf",
        }
    )

    assert reader.viewer.toPlainText() == (
        "引用前的相邻内容\n\n本次回答引用的片段\n\n引用后的相邻内容"
    )
    assert reader.viewer.textCursor().selectedText() == "本次回答引用的片段"
    labels = [label.text() for label in reader.findChildren(QLabel)]
    assert "已保存的原文件" in labels
    assert not any("originals/private/hash.pdf" in label for label in labels)
    assert any("恩格斯（修订者）" in label for label in labels)
    assert any("1891 年修订版" in label for label in labels)
    assert any("恩格斯修订" in label for label in labels)
    assert any("写作：1844" in label and "修订：1891" in label for label in labels)
    reader.close()


def test_window_can_close_while_reader_layer_is_open(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)
    window.open_reader({"title": "测试作品", "text": "材料上下文"})

    window.close()

    assert not window.isVisible()


class ReadyConnection:
    def is_ready(self) -> bool:
        return True

    def load_api_key(self) -> str:
        return "test-key"


class FakeCredentialBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def test_settings_window_is_singleton(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)

    first = window.open_settings()
    second = window.open_settings()

    assert second is first
    assert sum(1 for dialog in window._dialogs if dialog is first) == 1
    first.close()


def test_closing_main_window_also_closes_settings_window(tmp_path: Path, qtbot) -> None:
    window = make_window(tmp_path, qtbot)
    window.show()
    settings = window.open_settings()
    settings.show()

    window.close()

    assert not window.isVisible()
    assert not settings.isVisible()


def test_closing_main_window_cancels_settings_connection_test(
    tmp_path: Path,
    qtbot,
) -> None:
    window = make_window(tmp_path, qtbot)
    window.connection_manager = ModelConnectionManager(
        window.store,
        ApiKeyStore(FakeCredentialBackend()),
    )
    entered = Event()
    cancelled = Event()

    class BlockingClient:
        def test_connection(self) -> bool:
            entered.set()
            cancelled.wait(5)
            return False

        def cancel(self) -> None:
            cancelled.set()

    settings = window.open_settings()
    settings._client_factory = lambda _settings, _key: BlockingClient()
    settings.api_key_edit.setText("secret-key")
    settings.enabled_checkbox.setChecked(True)
    settings.show()
    settings.test_button.click()
    qtbot.waitUntil(entered.is_set)

    window.close()

    assert cancelled.is_set()
    assert not window.isVisible()
    assert not settings.isVisible()


class SuccessfulWorker(QObject):
    status_changed = Signal(str)
    reasoning_delta = Signal(str)
    reasoning_reset = Signal(int)
    succeeded = Signal(object)
    failed = Signal(str, object, object)
    cancelled = Signal(object, object)
    finished = Signal()

    def run(self) -> None:
        self.status_changed.emit("正在生成")
        self.reasoning_delta.emit("测试思考")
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


class SummarySuccessfulWorker(SuccessfulWorker):
    def run(self) -> None:
        self.succeeded.emit(
            AgentTurnResult(
                response=FinalResponse("带摘要的回答", ()),
                api_messages=(
                    {
                        "role": "assistant",
                        "content": '{"answer":"带摘要的回答","evidence":[]}',
                    },
                ),
                message_metadata=({},),
                summary_update=ConversationSummary("新的会话摘要", 5),
                trace=(
                    TraceEvent(
                        0,
                        "context_compressed",
                        1,
                        {"through_sequence": 5},
                    ),
                ),
            )
        )
        self.finished.emit()


def test_success_path_does_not_save_summary_as_a_second_write(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    assert not hasattr(store, "save_summary")
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: SummarySuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("触发摘要")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    summary = store.load_summary(window.current_conversation_id)
    assert summary is not None
    assert summary.content == "新的会话摘要"


class CloseCancellationWorker(SuccessfulWorker):
    def __init__(self, entered: Event, released: Event) -> None:
        super().__init__()
        self.entered = entered
        self.released = released

    def run(self) -> None:
        self.entered.set()
        self.released.wait(5)
        self.cancelled.emit(
            (
                TraceEvent(
                    0,
                    "context_compressed",
                    4,
                    {"through_sequence": 3},
                ),
                TraceEvent(
                    1,
                    "error",
                    8,
                    {"stage": "model", "error_type": "cancelled"},
                ),
            ),
            ConversationSummary("关闭前形成的摘要", 3),
        )
        self.finished.emit()

    def cancel(self) -> None:
        self.released.set()


class AlreadyFinishedWorker(SuccessfulWorker):
    def __init__(self, emitted: Event) -> None:
        super().__init__()
        self.emitted = emitted

    def run(self) -> None:
        self.succeeded.emit(
            AgentTurnResult(
                response=FinalResponse("线程已完成的回答", ()),
                api_messages=(
                    {
                        "role": "assistant",
                        "content": '{"answer":"线程已完成的回答","evidence":[]}',
                    },
                ),
                message_metadata=({},),
                summary_update=None,
                trace=(
                    TraceEvent(
                        0,
                        "model_response",
                        3,
                        {"content": "线程已完成的回答"},
                    ),
                ),
            )
        )
        self.finished.emit()
        self.emitted.set()


def test_normal_close_uses_the_worker_cancellation_result(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    entered = Event()
    released = Event()
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: CloseCancellationWorker(
            entered, released
        ),
    )
    qtbot.addWidget(window)
    window.show()
    window.composer.setPlainText("关闭中的问题")
    window.send_button.click()
    qtbot.waitUntil(entered.is_set)
    conversation_id = window.current_conversation_id

    window.close()

    reopened = ConversationStore(paths.user_db)
    run = reopened.list_runs(conversation_id)[0]
    assert run.status == "cancelled"
    error_event = next(
        event for event in reopened.load_trace(run.id) if event.kind == "error"
    )
    assert error_event.payload["error_type"] == "cancelled"
    summary = reopened.load_summary(conversation_id)
    assert summary is not None
    assert summary.content == "关闭前形成的摘要"
    reopened.close()


def test_close_processes_queued_result_after_worker_thread_has_stopped(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    emitted = Event()
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: AlreadyFinishedWorker(emitted),
    )
    qtbot.addWidget(window)
    window.show()
    window.composer.setPlainText("恰好完成时关闭")
    window.send_button.click()
    assert emitted.wait(2)
    conversation_id = window.current_conversation_id
    thread = window._worker_thread
    assert thread is not None
    thread.quit()
    assert thread.wait(2000)
    assert window.active_run_id is not None

    window.close()

    reopened = ConversationStore(paths.user_db)
    run = reopened.list_runs(conversation_id)[0]
    assert run.status == "completed"
    assert reopened.load_messages(conversation_id)[-1].display_text == (
        "线程已完成的回答"
    )
    reopened.close()


def test_compression_marker_is_restored_once_across_retries(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "触发压缩的问题")
    store.fail_run(
        first.run_id,
        "failed",
        "第一次失败",
        (
            TraceEvent(
                0,
                "context_compressed",
                2,
                {"through_sequence": 3},
            ),
        ),
        summary_update=ConversationSummary("已经保存的摘要", 3),
    )
    second = store.retry_run(first.run_id)
    store.fail_run(second.run_id, "failed", "重试仍失败", ())

    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.reload_conversations(select_id=conversation.id)

    layout_widgets = [
        window.message_layout.itemAt(index).widget()
        for index in range(window.message_layout.count())
    ]
    markers = [
        widget
        for widget in layout_widgets
        if isinstance(widget, ContextCompressedMessage)
    ]
    users = [widget for widget in layout_widgets if isinstance(widget, UserMessage)]
    assert len(markers) == 1
    assert len(users) == 1
    assert layout_widgets.index(markers[0]) < layout_widgets.index(users[0])


def test_rendering_compression_marker_does_not_load_trace_payloads(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    run = store.start_run(conversation.id, "触发压缩")
    store.fail_run(
        run.run_id,
        "failed",
        "测试",
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 3}),),
        summary_update=ConversationSummary("摘要", 3),
    )
    monkeypatch.setattr(
        store,
        "load_trace",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("render must not load Trace payload JSON")
        ),
    )

    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.reload_conversations(select_id=conversation.id)

    layout_widgets = [
        window.message_layout.itemAt(index).widget()
        for index in range(window.message_layout.count())
    ]
    assert sum(
        isinstance(widget, ContextCompressedMessage)
        for widget in layout_widgets
    ) == 1


class CancelledWorker(SuccessfulWorker):
    def run(self) -> None:
        self.cancelled.emit((), None)
        self.finished.emit()


class FailedWorker(SuccessfulWorker):
    def run(self) -> None:
        self.failed.emit(
            "模型请求失败",
            (TraceEvent(0, "error", 12, {"stage": "model", "message": "network"}),),
            None,
        )
        self.finished.emit()


class FailedWithSummaryWorker(SuccessfulWorker):
    def run(self) -> None:
        self.failed.emit(
            "模型请求失败",
            (
                TraceEvent(
                    0,
                    "context_compressed",
                    4,
                    {"through_sequence": 3},
                ),
                TraceEvent(
                    1,
                    "error",
                    6,
                    {"stage": "model_request", "error_type": "RuntimeError"},
                ),
            ),
            ConversationSummary("必须随失败状态保存的摘要", 3),
        )
        self.finished.emit()


class AuthenticationFailedWorker(SuccessfulWorker):
    def run(self) -> None:
        self.failed.emit(
            "模型服务请求失败（HTTP 401）：invalid key",
            (
                TraceEvent(
                    0,
                    "error",
                    12,
                    {
                        "stage": "model",
                        "code": "provider_error",
                        "message": "model request failed",
                        "details": {
                            "source": "provider_exception",
                            "status_code": 401,
                            "message": "invalid key",
                        },
                    },
                ),
            ),
            None,
        )
        self.finished.emit()


def configured_manager(store: ConversationStore) -> ModelConnectionManager:
    connection = ModelConnectionManager(
        store,
        ApiKeyStore(FakeCredentialBackend()),
    )
    connection.save_key(ModelSettings(enabled=True), "test-key")
    return connection


def test_send_starts_without_running_connection_test(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    connection = configured_manager(store)
    assert not store.load_model_settings().connection_tested
    window = MainWindow(
        paths,
        store,
        connection_manager=connection,
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("不先测试也直接发送")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    assert [message.display_text for message in store.load_messages(window.current_conversation_id)] == [
        "不先测试也直接发送",
        "测试回答",
    ]
    assert not any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)


def test_missing_key_keeps_draft_and_offers_settings_without_forced_popup(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    connection = ModelConnectionManager(store, ApiKeyStore(FakeCredentialBackend()))
    connection.save_settings(ModelSettings(enabled=True))
    window = MainWindow(paths, store, connection_manager=connection)
    qtbot.addWidget(window)
    window.composer.setPlainText("不要丢掉这段输入")

    window.send_button.click()

    assert window.composer.toPlainText() == "不要丢掉这段输入"
    assert "API Key" in window.run_status.text()
    assert "打开设置" in window.run_status.text()
    assert not any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)

    window.run_status.linkActivated.emit("settings")
    assert any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)


def test_disabled_connection_keeps_draft_without_forced_popup(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    connection = ModelConnectionManager(store, ApiKeyStore(FakeCredentialBackend()))
    connection.save_key(ModelSettings(enabled=False), "test-key")
    window = MainWindow(paths, store, connection_manager=connection)
    qtbot.addWidget(window)
    window.composer.setPlainText("连接关闭时保留输入")

    window.send_button.click()

    assert window.composer.toPlainText() == "连接关闭时保留输入"
    assert "尚未启用" in window.run_status.text()
    assert "打开设置" in window.run_status.text()
    assert not any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)


def test_enter_sends_and_shift_enter_inserts_newline(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(
        paths,
        store,
        connection_manager=configured_manager(store),
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.show()
    window.composer.setFocus()
    window.composer.setPlainText("第一行")
    cursor = window.composer.textCursor()
    cursor.movePosition(cursor.MoveOperation.End)
    window.composer.setTextCursor(cursor)
    qtbot.keyClick(
        window.composer,
        Qt.Key.Key_Return,
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )
    window.composer.insertPlainText("第二行")

    assert window.composer.toPlainText() == "第一行\n第二行"

    qtbot.keyClick(window.composer, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    assert store.load_messages(window.current_conversation_id)[0].display_text == "第一行\n第二行"


def test_enter_does_not_start_another_run_while_one_is_active(
    tmp_path: Path,
    qtbot,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(
        paths,
        store,
        connection_manager=configured_manager(store),
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("不要重复发送")
    window.active_run_id = "existing-run"

    qtbot.keyClick(window.composer, Qt.Key.Key_Return)

    assert window.composer.toPlainText() == "不要重复发送"
    assert store.list_conversations() == ()
    window.active_run_id = None


def test_failed_connection_test_does_not_block_real_send(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    connection = ModelConnectionManager(store, ApiKeyStore(FakeCredentialBackend()))
    window = MainWindow(
        paths,
        store,
        connection_manager=connection,
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)

    class FailedConnectionTestClient:
        def test_connection(self) -> bool:
            raise RuntimeError("test connection failed")

    settings = window.open_settings()
    settings._client_factory = lambda _settings, _key: FailedConnectionTestClient()
    settings.api_key_edit.setText("test-key")
    settings.enabled_checkbox.setChecked(True)
    settings.test_button.click()
    qtbot.waitUntil(lambda: settings._thread is None)

    assert "连接测试失败" in settings.feedback_label.text()
    assert not store.load_model_settings().connection_tested
    settings.close()
    window.composer.setPlainText("测试失败后仍然直接发送")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    assert [message.display_text for message in store.load_messages(window.current_conversation_id)] == [
        "测试失败后仍然直接发送",
        "测试回答",
    ]


def test_connection_failure_card_offers_settings_link(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(
        paths,
        store,
        connection_manager=configured_manager(store),
        worker_factory=lambda *_args, **_kwargs: AuthenticationFailedWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("使用错误凭据时说明问题")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    settings_links = [
        label for label in window.findChildren(QLabel) if "打开设置" in label.text()
    ]
    assert len(settings_links) == 1
    assert not any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)
    settings_links[0].linkActivated.emit("settings")
    assert any(isinstance(dialog, SettingsDialog) for dialog in window._dialogs)


class CancelledWithTraceWorker(SuccessfulWorker):
    def run(self) -> None:
        self.cancelled.emit(
            (TraceEvent(0, "error", 8, {"stage": "model", "error_type": "cancelled"}),),
            None,
        )
        self.finished.emit()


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
    qtbot.waitUntil(window.send_button.isEnabled)

    messages = store.load_messages(window.current_conversation_id)
    assert [message.display_text for message in messages] == ["你好", "测试回答"]
    assert window.run_status.text() == "已完成"
    assert window.composer.toPlainText() == ""
    assert not any(
        button.text() == "查看运行过程"
        for button in window.findChildren(QPushButton)
    )

    window.developer_action.setChecked(True)

    assert any(
        button.text() == "查看运行过程"
        for button in window.findChildren(QPushButton)
    )


def test_completed_answer_duration_is_restored_from_saved_run(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    timestamps = iter(
        (
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:12.500000+00:00",
        )
    )
    monkeypatch.setattr(conversations, "_now", lambda: next(timestamps))
    started = store.start_run(conversation.id, "计时问题")
    store.complete_run(
        started.run_id,
        [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
        FinalResponse("回答", ()),
        (),
    )

    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.show()
    window.reload_conversations(select_id=conversation.id)
    qtbot.wait(20)

    answers = [
        message
        for message in window.findChildren(AssistantMessage)
        if message.isVisible()
    ]
    assert len(answers) == 1
    panel = answers[0].reasoning_panel
    assert panel is not None
    assert [label.text() for label in panel.findChildren(QLabel) if label.isVisible()] == [
        "用时 13 秒",
    ]


def test_cancelled_turn_keeps_question_but_no_temporary_answer(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: CancelledWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("取消这个问题")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    runs = store.list_runs(window.current_conversation_id)
    messages = store.load_messages(window.current_conversation_id)
    assert runs[-1].status == "cancelled"
    assert [message.kind for message in messages] == ["user"]
    assert window.run_status.text() == "已取消"


def test_retry_reuses_question_without_duplicate_history(tmp_path: Path, qtbot) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "请解释异化劳动")
    store.fail_run(first.run_id, "failed", "网络失败", ())
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.reload_conversations(select_id=conversation.id)

    retry_button = next(
        button
        for button in window.findChildren(QPushButton)
        if button.text() == "重试"
    )
    retry_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    messages = store.load_messages(conversation.id)
    assert [message.kind for message in messages] == ["user", "assistant_final"]
    assert len(window.findChildren(UserMessage)) == 1


def test_reopened_summary_is_used_when_sending_and_retrying(
    tmp_path: Path, qtbot, monkeypatch,
) -> None:
    from mind_spark.ui import worker as worker_module
    from tests.unit.agent.test_runner import FakeClient, final_delta
    from tests.unit.retrieval.test_search import build_small_index

    paths = resolve_app_paths(tmp_path)
    (paths.corpus / "guides/marxism").mkdir(parents=True, exist_ok=True)
    (paths.corpus / "guides/expression-guide.md").write_text("共同表达指引", encoding="utf-8")
    (paths.corpus / "guides/marxism/overview.md").write_text("马克思主义简介", encoding="utf-8")
    initialize_user_database(paths)
    build_small_index(paths.corpus)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    for question, answer in [("早先的问题", "早先的回答"), ("近期的问题", "近期的回答")]:
        started = store.start_run(conversation.id, question)
        store.complete_run(
            started.run_id,
            [{"role": "assistant", "content": json.dumps({"answer": answer, "evidence": []})}],
            FinalResponse(answer, ()),
            ([TraceEvent(0, "context_compressed", 0, {"through_sequence": 1})]
             if question == "近期的问题" else []),
            summary_update=(ConversationSummary("用户先前讨论了劳动问题。", 1)
                            if question == "近期的问题" else None),
        )
    old_messages = store.load_messages(conversation.id)
    old_summary = store.load_summary(conversation.id)
    original = MainWindow(paths, store, connection_manager=ReadyConnection())
    qtbot.addWidget(original)
    original.close()

    class AuthenticationFailure(RuntimeError):
        status_code = 401
        body = {"error": {"message": "offline authentication failure"}}

    client = FakeClient([
        AuthenticationFailure("offline authentication failure"),
        [final_delta("我们可以接着聊。", [])],
    ])
    monkeypatch.setattr(worker_module, "DeepSeekClient", lambda *_args: client)
    reopened = ConversationStore(paths.user_db)
    window = MainWindow(paths, reopened, connection_manager=ReadyConnection())
    qtbot.addWidget(window)
    window.reload_conversations(select_id=conversation.id)

    window.send_message("继续刚才的话题")
    qtbot.waitUntil(lambda: window._worker_thread is None, timeout=10000)
    failed = reopened.list_runs(conversation.id)[-1]
    assert failed.status == "failed"
    assert failed.failure_code == "provider_error"
    assert failed.failure_details["status_code"] == 401
    assert failed.final_message_id is None
    assert reopened.load_trace(failed.id)[-1].payload["code"] == "provider_error"

    retry_button = next(button for button in window.findChildren(QPushButton)
                        if button.text() == "重试")
    retry_button.click()
    qtbot.waitUntil(lambda: window._worker_thread is None, timeout=10000)
    completed = reopened.list_runs(conversation.id)[-1]
    assert completed.status == "completed"
    assert completed.user_message_id == failed.user_message_id
    assert all(run.status != "running" for run in reopened.list_runs(conversation.id))
    assert reopened.load_trace(completed.id)
    assert len(client.calls) == 2
    for request, _tools in client.calls:
        # Check the real context sent to the model, not just a fake worker's input.
        assert {"role": "system", "content": "此前会话摘要：\n用户先前讨论了劳动问题。"} in request
        assert not any(message.get("content") == "早先的问题" for message in request)
        assert {"role": "user", "content": "近期的问题"} in request
        assert request[-1] == {"role": "user", "content": "继续刚才的话题"}
    messages = reopened.load_messages(conversation.id)
    assert messages[:len(old_messages)] == old_messages
    assert [message.kind for message in messages[len(old_messages):]] == ["user", "assistant_final"]
    assert messages[-1].display_text == "我们可以接着聊。"
    assert reopened.load_summary(conversation.id) == old_summary
    window.close()
    restored = ConversationStore(paths.user_db)
    assert restored.load_messages(conversation.id) == messages
    assert restored.load_summary(conversation.id) == old_summary
    assert restored.get_run(completed.id).status == "completed"
    restored.close()


def test_unsaved_completed_answer_stays_visible_as_retryable_failure(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)

    def fail_write(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(store, "complete_run", fail_write)
    monkeypatch.setattr(store, "fail_run", fail_write)
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("无法保存时也要留下失败卡片")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    visible_text = "\n".join(
        label.text() for label in window.message_container.findChildren(QLabel)
    )
    assert "回答已经生成，但无法保存到本地" in visible_text
    assert any(
        button.text() == "重试"
        for button in window.findChildren(QPushButton)
    )


def test_completed_answer_save_failure_persists_structured_error(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)

    def fail_complete(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(store, "complete_run", fail_complete)
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: SuccessfulWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("保存失败需要结构化记录")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    run = store.list_runs(window.current_conversation_id)[0]
    assert run.status == "failed"
    assert run.failure_code == "unexpected_error"
    assert run.failure_details == {
        "error_type": "OSError",
        "message": "completed answer could not be saved",
        "cause": "disk unavailable",
    }
    assert store.load_trace(run.id)[-1].payload["stage"] == "result_persistence"


def test_unsaved_model_failure_keeps_failure_card_and_trace(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    monkeypatch.setattr(
        store,
        "fail_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk unavailable")),
    )
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: FailedWorker(),
    )
    qtbot.addWidget(window)
    window.developer_action.setChecked(True)
    window.composer.setPlainText("失败状态不能消失")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    visible_text = "\n".join(
        label.text() for label in window.message_container.findChildren(QLabel)
    )
    assert "模型请求失败" in visible_text
    trace_button = next(
        button
        for button in window.findChildren(QPushButton)
        if button.text() == "查看运行过程"
    )
    trace_button.click()
    trace_dialog = window._dialogs[-1]
    assert "error" in trace_dialog.step_list.item(0).text()
    trace_dialog.close()


def test_unsaved_cancel_keeps_cancelled_card(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    monkeypatch.setattr(
        store,
        "fail_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk unavailable")),
    )
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: CancelledWithTraceWorker(),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("取消状态不能消失")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    visible_text = "\n".join(
        label.text() for label in window.message_container.findChildren(QLabel)
    )
    assert "本次回答已取消" in visible_text
    assert any(
        button.text() == "重试"
        for button in window.findChildren(QPushButton)
    )


def test_retrying_ephemeral_failure_reuses_original_question_and_trace(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    original_fail_run = store.fail_run
    fail_attempts = 0

    def fail_once(*args, **kwargs):
        nonlocal fail_attempts
        fail_attempts += 1
        if fail_attempts == 1:
            raise OSError("disk temporarily unavailable")
        return original_fail_run(*args, **kwargs)

    workers = iter((FailedWorker(), SuccessfulWorker()))
    monkeypatch.setattr(store, "fail_run", fail_once)
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: next(workers),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("复用这个原问题")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)
    first_run = store.list_runs(window.current_conversation_id)[0]
    retry_button = next(
        button
        for button in window.findChildren(QPushButton)
        if button.text() == "重试"
    )

    retry_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    messages = store.load_messages(window.current_conversation_id)
    assert [message.display_text for message in messages] == ["复用这个原问题", "测试回答"]
    assert store.load_trace(first_run.id)[0].kind == "error"
    assert len(window.findChildren(UserMessage)) == 1


def test_retrying_ephemeral_failure_restores_its_summary_and_marker(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    original_fail_run = store.fail_run
    attempts = 0

    def fail_once(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("disk temporarily unavailable")
        return original_fail_run(*args, **kwargs)

    workers = iter((FailedWithSummaryWorker(), SuccessfulWorker()))
    monkeypatch.setattr(store, "fail_run", fail_once)
    window = MainWindow(
        paths,
        store,
        connection_manager=ReadyConnection(),
        worker_factory=lambda *_args, **_kwargs: next(workers),
    )
    qtbot.addWidget(window)
    window.composer.setPlainText("摘要不能丢")

    window.send_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)
    retry_button = next(
        button for button in window.findChildren(QPushButton) if button.text() == "重试"
    )
    retry_button.click()
    qtbot.waitUntil(lambda: window.active_run_id is None)
    qtbot.waitUntil(window.send_button.isEnabled)

    summary = store.load_summary(window.current_conversation_id)
    assert summary is not None
    assert summary.content == "必须随失败状态保存的摘要"
    runs = store.list_runs(window.current_conversation_id)
    assert any(
        event.kind == "context_compressed"
        for event in store.load_trace(runs[0].id)
    )
    window.render_conversation()
    layout_widgets = [
        window.message_layout.itemAt(index).widget()
        for index in range(window.message_layout.count())
    ]
    assert sum(
        isinstance(widget, ContextCompressedMessage)
        for widget in layout_widgets
    ) == 1
