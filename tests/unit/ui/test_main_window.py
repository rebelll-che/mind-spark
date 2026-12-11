from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import QLabel, QPushButton

from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
from mind_spark.agent.runner import TraceEvent
from mind_spark.paths import resolve_app_paths
from mind_spark.retrieval.search import CorpusFragment
from mind_spark.storage import conversations
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui import desktop_window as desktop_module
from mind_spark.ui.api_client import ApiClient
from mind_spark.ui.desktop_window import ConversationCache, DesktopWindow
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import (
    AssistantMessage,
    ContextCompressedMessage,
    RunProgressCard,
    RunStateMessage,
    TraceDialog,
    UserMessage,
)
from mind_spark.ui.model_settings_page import ModelSettingsPage


def make_window(tmp_path: Path, qtbot) -> tuple[MainWindow, ConversationStore]:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    return window, store


def test_wrapup_notice_restores_from_trace_on_completed_and_failed_runs(tmp_path, qtbot):
    window, store = make_window(tmp_path, qtbot)
    conversation = store.create_conversation()
    event = TraceEvent(
        0,
        "error",
        0,
        {"code": "react_iteration_limit", "details": {"max_iterations": 3}},
    )
    started = store.start_run(conversation.id, "问题")
    store.fail_run(started.run_id, "failed", "最后一次请求失败", (event,))
    window.reload_conversations(select_id=conversation.id)
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert any("单轮查找上限（3 轮）" in label for label in labels)

    new_run = store.retry_run(started.run_id)
    store.complete_run(
        new_run.run_id,
        [{"role": "assistant", "content": "{}"}],
        FinalResponse("材料不足，以下是一般分析。", ()),
        (event,),
    )
    window.reload_conversations(select_id=conversation.id)
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert any("以下基于已有材料作答" in label for label in labels)
    store.close()


def test_empty_history_placeholder_and_starter_fill(tmp_path, qtbot):
    window, store = make_window(tmp_path, qtbot)
    window.show()
    assert not window._empty_history.isHidden()
    assert window.conversation_tree.isHidden()

    assert window.composer.isVisible()

    starters = window.welcome_page.findChildren(QPushButton, "starterQuestion")
    assert starters
    window.composer.setPlainText("已有草稿")
    for starter in starters:
        assert starter.accessibleName()
        qtbot.mouseClick(starter, Qt.MouseButton.LeftButton)
        assert window.composer.toPlainText() == starter.accessibleName()

    window._collapse_sidebar.click()
    assert not window.sidebar.isVisible()
    assert window._expand_sidebar.isVisible()
    window._expand_sidebar.click()
    assert window.sidebar.isVisible()
    assert not window._expand_sidebar.isVisible()
    store.close()


def test_composer_enter_shift_enter_and_ime_composing_guard(tmp_path, qtbot):
    window, store = make_window(tmp_path, qtbot)
    sent: list[str] = []
    window.send_message = lambda text=None: sent.append(
        text if isinstance(text, str) else window.composer.toPlainText()
    )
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

    window.composer.inputMethodEvent(QInputMethodEvent("shuru", []))
    qtbot.keyClick(window.composer, Qt.Key.Key_Return)
    assert sent == []

    window.composer.inputMethodEvent(QInputMethodEvent("", []))
    qtbot.keyClick(window.composer, Qt.Key.Key_Return)
    assert sent == ["第一行\n第二行\n"]
    store.close()


def test_compression_marker_and_duration_restore_without_loading_trace_payloads(
    tmp_path, qtbot, monkeypatch
):
    window, store = make_window(tmp_path, qtbot)
    conversation = store.create_conversation()
    timestamps = iter(("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:12.500000+00:00"))
    monkeypatch.setattr(conversations, "_now", lambda: next(timestamps))
    first = store.start_run(conversation.id, "触发压缩的问题")
    store.complete_run(
        first.run_id,
        [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
        FinalResponse("回答", ()),
        (TraceEvent(0, "context_compressed", 2, {"through_sequence": 3}),),
        summary_update=ConversationSummary("已经保存的摘要", 3),
    )
    monkeypatch.setattr(
        store,
        "load_trace",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("render must not load Trace payload JSON")
        ),
    )
    window.show()
    window.reload_conversations(select_id=conversation.id)

    layout_widgets = [
        window.message_layout.itemAt(index).widget()
        for index in range(window.message_layout.count())
    ]
    markers = [w for w in layout_widgets if isinstance(w, ContextCompressedMessage)]
    users = [w for w in layout_widgets if isinstance(w, UserMessage)]
    answers = [w for w in layout_widgets if isinstance(w, AssistantMessage)]
    assert len(markers) == 1 and len(users) == 1 and len(answers) == 1
    assert layout_widgets.index(markers[0]) < layout_widgets.index(users[0])
    assert answers[0].reasoning_panel is not None
    store.close()


def _sample_fragment() -> CorpusFragment:
    return CorpusFragment(
        fragment_id="frag_0123456789abcdef",
        text="工作日不是一个不变量。",
        title="资本论",
        authors=("马克思",),
        contributors=(),
        edition="测试版",
        dates={},
        text_status="",
        heading_path=("第十章",),
        paragraph_start=1,
        paragraph_end=1,
        character_start=0,
        character_end=11,
        page_start=None,
        page_end=None,
        work_path="works/test.md",
        source_file="",
    )


def test_evidence_toggle_citation_sync_and_keyboard_dismissal(tmp_path, qtbot):
    window, store = make_window(tmp_path, qtbot)
    chat, run = store.start_new_conversation("marxism", "测试依据")
    frag = _sample_fragment()
    store.complete_run(
        run.run_id,
        [{"role": "assistant", "content": "结论。[^frag_0123456789abcdef]"}],
        FinalResponse("结论。[^frag_0123456789abcdef]", (EvidenceClaim("结论", "citation", (frag,)),)),
        (),
    )
    window.resize(1280, 800)
    window.show()
    window.reload_conversations(select_id=chat.id)
    answer = window.findChild(AssistantMessage)
    assert answer is not None

    answer.evidence_panel.toggle_button.click()
    assert window._evidence_workspace.isVisible()
    assert answer.answer_label._selected_citation == 1
    answer.evidence_panel.toggle_button.click()
    assert not window._evidence_workspace.isVisible()
    assert answer.answer_label._selected_citation is None

    window.resize(920, 620)
    answer._open_citation(QUrl("evidence:1"))
    assert window._evidence_workspace.isVisible()
    qtbot.keyClick(window._evidence_workspace.close_button, Qt.Key.Key_Escape)
    assert not window._evidence_workspace.isVisible()
    store.close()


class FakeBackend(QObject):
    ready = Signal(str, str)
    failed = Signal(str)

    def __init__(self, _command, parent=None) -> None:
        super().__init__(parent)
        self.started = 0

    def start(self) -> bool:
        self.started += 1
        return True

    def stop(self) -> None:
        pass

    def wait_closed(self, _timeout: float) -> bool:
        return True


class ScriptedApi:
    connection_error = ApiClient.connection_error

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {
            "base_url": "https://api.deepseek.com",
            "has_key": False,
            "enabled": False,
            "auto_discover": False,
            "default_model": None,
            "models": [],
            "reasoning_effort": "high",
            "max_agent_iterations": 10,
            "developer_mode": True,
            "refreshing": False,
            "issue": None,
        }
        self.conversations: list[dict[str, Any]] = []
        self.details: dict[str, dict[str, Any]] = {}
        self.traces: dict[str, list[dict[str, Any]]] = {}
        self.post_runs_handler = None
        self.stream_callback = None

    def request(self, method: str, path: str, body=None, *, on_success=None, on_error=None) -> None:
        if method == "GET" and path == "/settings/models":
            on_success(dict(self.settings))
        elif method == "PUT" and path == "/settings/models":
            self.settings.update(
                {
                    "base_url": body["base_url"],
                    "enabled": body["enabled"],
                    "auto_discover": body["auto_discover"],
                    "default_model": body["default_model"],
                    "reasoning_effort": body["reasoning_effort"],
                    "max_agent_iterations": body["max_agent_iterations"],
                    "developer_mode": body["developer_mode"],
                }
            )
            if body.get("key_action") == "replace":
                self.settings["has_key"] = True
            elif body.get("key_action") == "clear":
                self.settings["has_key"] = False
            on_success(dict(self.settings))
        elif method == "POST" and path == "/settings/models/credential-status":
            on_success({"base_url": body["base_url"], "has_key": False, "issue": None})
        elif method == "POST" and path == "/settings/models/reveal-key":
            on_success({"api_key": "sk-revealed"})
        elif method == "POST" and path == "/settings/models/test-connection":
            on_success({"message": "连接成功。"})
        elif method == "POST" and path == "/settings/models/discover":
            models = [
                {
                    "id": "deepseek-flash",
                    "name": "DeepSeek-V4.1-Flash",
                    "supported": True,
                    "context_window": 1_048_576,
                    "effort_levels": ["low", "high", "max"],
                    "default_effort": "high",
                },
                {
                    "id": "deepseek-v4-pro",
                    "name": "DeepSeek-V4-Pro",
                    "supported": True,
                    "context_window": 1_048_576,
                    "effort_levels": ["medium", "max"],
                    "default_effort": "max",
                },
            ]
            self.settings["models"] = models
            on_success(
                {
                    "catalog_token": "tok-1",
                    "models": models,
                    "default_model": "deepseek-flash",
                    "message": "发现 2 个模型。确认默认模型后点保存。",
                }
            )
        elif method == "GET" and path == "/conversations":
            on_success(list(self.conversations))
        elif method == "GET" and path.startswith("/conversations/"):
            conv_id = path.rsplit("/", 1)[-1]
            on_success(self.details[conv_id])
        elif method == "POST" and path == "/runs":
            self.post_runs_handler(body, on_success, on_error)
        elif method == "GET" and path.endswith("/trace"):
            run_id = path.split("/")[2]
            on_success(self.traces.get(run_id, []))
        elif method == "DELETE" and path.startswith("/conversations/"):
            conv_id = path.rsplit("/", 1)[-1]
            self.conversations = [c for c in self.conversations if c["id"] != conv_id]
            self.details.pop(conv_id, None)
            on_success({"deleted": True})

    def subscribe(self, _path: str, on_event, _on_closed):
        self.stream_callback = on_event
        return object()

    def unsubscribe(self, _reply) -> None:
        self.stream_callback = None

    def disconnect_all(self) -> None:
        self.stream_callback = None


def _bind_fake_desktop(monkeypatch, fake_api: Any) -> None:
    class FakeApiFactory:
        connection_error = ApiClient.connection_error

        def __new__(cls, *_args, **_kwargs):
            return fake_api

    monkeypatch.setattr(desktop_module, "LocalBackend", FakeBackend)
    monkeypatch.setattr(desktop_module, "ApiClient", FakeApiFactory)


def test_desktop_window_status_prompts_idempotent_submit_live_progress_and_trace(
    tmp_path, qtbot, monkeypatch
):
    fake_api = ScriptedApi()
    _bind_fake_desktop(monkeypatch, fake_api)

    window = DesktopWindow(resolve_app_paths(tmp_path))
    qtbot.addWidget(window)
    window.show()
    window._backend_ready("http://127.0.0.1:43210", "tok")
    assert window.run_status.text() == "在线模型未启用。"
    assert window.status_action_button.text() == "打开模型设置"

    fake_api.settings["enabled"] = True
    window._load_settings()
    assert window.run_status.text() == "还没有 API Key。"

    fake_api.settings["has_key"] = True
    window._load_settings()
    assert window.run_status.text() == "还没有可用模型。请先发现并保存模型。"

    fake_api.settings["models"] = [{"id": "deepseek-flash", "name": "deepseek-flash", "supported": True}]
    window._load_settings()
    assert not window._status_row.isVisible()

    submissions: list[str] = []

    def handle_post(body, on_success, on_error):
        submissions.append(body["submission_id"])
        if len(submissions) == 1:
            on_error(ApiClient.connection_error)
            return
        conv = {
            "id": "conv-1",
            "title": "工作效率",
            "created_at": "2026-11-20T00:00:00+00:00",
            "updated_at": "2026-11-20T00:00:00+00:00",
            "subject_id": "marxism",
            "legacy_identity": False,
        }
        fake_api.conversations = [conv]
        fake_api.details["conv-1"] = {
            "conversation": conv,
            "messages": [
                {
                    "id": "msg-u1",
                    "run_id": "run-1",
                    "sequence": 1,
                    "kind": "user",
                    "display_text": "为什么还是没有空闲时间？",
                    "created_at": "2026-11-20T00:00:00+00:00",
                    "api_message": {"content": "为什么还是没有空闲时间？"},
                    "metadata": {},
                }
            ],
            "runs": [
                {
                    "id": "run-1",
                    "conversation_id": "conv-1",
                    "user_message_id": "msg-u1",
                    "status": "running",
                    "started_at": "2026-11-20T00:00:00+00:00",
                }
            ],
            "compressed": [],
            "reasoning": {},
            "notices": {},
            "evidence": {},
        }
        on_success({"conversation_id": "conv-1", "user_message_id": "msg-u1", "run_id": "run-1"})

    fake_api.post_runs_handler = handle_post
    window.composer.setPlainText("为什么还是没有空闲时间？")
    window.send_button.click()
    assert window.composer.toPlainText() == "为什么还是没有空闲时间？"
    assert window.status_action_button.text() == "重试发送"

    window.status_action_button.click()
    assert len(submissions) == 2 and submissions[0] == submissions[1]
    assert window.composer.toPlainText() == ""
    progress = window.findChild(RunProgressCard)
    assert progress is not None
    fake_api.stream_callback(
        {
            "type": "phase",
            "run_id": "run-1",
            "sequence": 1,
            "status": "running",
            "value": "正在检索原著",
        }
    )
    assert progress.title_label.text() == "正在查找原著…"

    fake_api.details["conv-1"]["messages"].append(
        {
            "id": "msg-a1",
            "run_id": "run-1",
            "sequence": 2,
            "kind": "assistant_final",
            "display_text": "这是回答。",
            "created_at": "2026-11-20T00:00:04+00:00",
            "api_message": {"content": "这是回答。"},
            "metadata": {},
        }
    )
    fake_api.details["conv-1"]["runs"][0].update(
        {
            "status": "completed",
            "completed_at": "2026-11-20T00:00:04+00:00",
            "final_message_id": "msg-a1",
        }
    )
    fake_api.traces["run-1"] = [
        {"sequence": 0, "kind": "model_request", "elapsed_ms": 0, "payload": {"model": "deepseek-flash"}}
    ]
    fake_api.stream_callback(
        {"type": "finished", "run_id": "run-1", "sequence": 2, "status": "completed"}
    )
    answer = window.findChild(AssistantMessage)
    assert answer is not None and answer.trace_button is not None
    answer.trace_button.click()
    assert isinstance(window._workspace_page, TraceDialog)
    assert window.identity_label.text() == "开发者"
    assert window.header_subtitle.text() == "工作效率"
    assert "第 1 轮 · 回答完成 · 为什么还是没有空闲时间？" in window._workspace_page.context_label.text()
    window.close_workspace_page()
    window._delete_confirmed("conv-1")
    assert window.current_conversation_id is None


def test_model_settings_page_discovers_saves_and_discards_unsaved_edits(qtbot):
    fake_api = ScriptedApi()
    fake_api.settings["has_key"] = True
    fake_api.settings["enabled"] = True
    committed: list[bool] = []
    page = ModelSettingsPage(fake_api, on_commit=lambda: committed.append(True))
    qtbot.addWidget(page)
    page.resize(960, 700)
    page.show()
    page.reload()

    assert page.key.text() == "••••••••"
    assert not page.pending_label.isVisible()

    page.eye.click()
    assert page.key.text() == "sk-revealed"
    page.eye.click()
    assert page.key.text() == "••••••••"

    page.discover_button.click()
    assert page.model.count() == 2
    assert page.model.currentText() == "DeepSeek-V4.1-Flash"
    assert page.model.currentData() == "deepseek-flash"
    second_item = page.model.model().item(1)
    assert second_item.text() == "DeepSeek-V4-Pro"
    assert bool(second_item.flags() & Qt.ItemFlag.ItemIsEnabled)
    assert [page.reasoning.itemText(i) for i in range(page.reasoning.count())] == ["low", "high", "max"]
    assert page.reasoning.currentData() == "high"

    page.model.setCurrentIndex(1)
    assert page.model.currentText() == "DeepSeek-V4-Pro"
    assert page.model.currentData() == "deepseek-v4-pro"
    assert [page.reasoning.itemText(i) for i in range(page.reasoning.count())] == ["medium", "max"]
    assert page.reasoning.currentData() == "max"
    assert page.pending_label.isVisible()
    assert not page.dirty_dot.isHidden()

    page.save_button.click()
    assert committed == [True]
    assert fake_api.settings["default_model"] == "deepseek-v4-pro"
    assert fake_api.settings["reasoning_effort"] == "max"
    assert page._toast.isVisible()
    assert not page.pending_label.isVisible()

    page.key.setText("unsaved-secret")
    page.key.textEdited.emit("unsaved-secret")
    assert page.pending_label.isVisible()
    assert not page.dirty_dot.isHidden()
    page.hide()
    assert page.key.text() == ""


def test_conversation_cache_consumes_real_backend_conversation_detail_payload(tmp_path, qtbot):
    from mind_spark.server.api import Service
    from mind_spark.server.local_data import open_local_data

    paths = resolve_app_paths(tmp_path / "profile")
    with open_local_data(paths) as data:
        service = Service(paths, data)
        frag = _sample_fragment()
        conv, run1 = service.store.start_new_conversation("marxism", "真实载荷测试")
        service.store.complete_run(
            run1.run_id,
            [
                {
                    "role": "assistant",
                    "content": "回答正文。[^frag_0123456789abcdef]",
                    "reasoning_content": "思考内容",
                }
            ],
            FinalResponse(
                "回答正文。[^frag_0123456789abcdef]",
                (EvidenceClaim("回答正文", "citation", (frag,)),),
            ),
            (),
        )
        run2 = service.store.start_run(conv.id, "第二轮失败")
        service.store.fail_run(run2.run_id, "failed", "连接中断", ())

        index_payload = [
            {"id": c.id, "title": c.title, "created_at": c.created_at, "updated_at": c.updated_at,
             "subject_id": c.subject_id, "legacy_identity": c.legacy_identity}
            for c in service.store.list_conversations()
        ]
        detail_payload = service.conversation_detail(conv.id)

    cache = ConversationCache()
    cache.replace_index(index_payload)
    cache.apply(detail_payload)
    window = MainWindow(paths, cache)
    qtbot.addWidget(window)
    window.show()
    window.reload_conversations(select_id=conv.id)

    answers = window.message_container.findChildren(AssistantMessage)
    states = window.message_container.findChildren(RunStateMessage)
    assert len(answers) == 1
    assert len(states) == 1
    assert "回答正文" in answers[0].visible_text()
    assert len(cache.load_evidence(detail_payload["runs"][0]["final_message_id"])) == 1


def test_subject_card_separates_selection_from_detail_modal(tmp_path, qtbot, monkeypatch):
    from mind_spark.ui import main_window as main_window_module

    window, store = make_window(tmp_path, qtbot)
    window.show()

    card = window._subject_cards["marxism"]
    assert card.detail_button.text() == "134 篇"

    selected_ids: list[str] = []
    card.selected_clicked.connect(selected_ids.append)
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.rect().topLeft() + Qt.Point(16, 16) if hasattr(Qt, "Point") else card.rect().adjusted(16, 16, 0, 0).topLeft())
    assert selected_ids == ["marxism"]

    captured_dialogs: list[tuple[str, tuple[Any, ...], bool, bool, bool]] = []

    def fake_exec(self):
        captured_dialogs.append(
            (
                self.windowTitle() or "",
                tuple(lbl.text() for lbl in self.findChildren(QLabel)),
                bool(self.windowFlags() & Qt.WindowType.FramelessWindowHint),
                self.confirm_button.isHidden(),
                not self.close_icon_button.isHidden(),
            )
        )
        return self.DialogCode.Accepted

    monkeypatch.setattr(main_window_module.WorkspaceDialog, "exec", fake_exec)
    card.detail_button.click()
    assert len(captured_dialogs) == 1
    _win_title, labels, is_frameless, confirm_hidden, close_shown = captured_dialogs[0]
    all_text = " ".join(labels)
    assert is_frameless is True
    assert confirm_hidden is True
    assert close_shown is True
    assert "马克思主义 · 体系详情" in all_text
    assert "马克思" in all_text
    assert "恩格斯" in all_text
    assert "列宁" in all_text
    assert "严格区分直接引证与跨段归纳" not in all_text
    store.close()


def test_cascade_model_effort_submission_and_stale_session_pruning(tmp_path, qtbot, monkeypatch):
    fake_api = ScriptedApi()
    fake_api.settings.update(
        {
            "enabled": True,
            "has_key": True,
            "default_model": "deepseek-flash",
            "reasoning_effort": "high",
            "models": [
                {
                    "id": "deepseek-flash",
                    "name": "DeepSeek-V4.1-Flash",
                    "supported": True,
                    "effort_levels": ["low", "high", "max"],
                    "default_effort": "high",
                },
                {
                    "id": "deepseek-v4-pro",
                    "name": "DeepSeek-V4-Pro",
                    "supported": True,
                    "effort_levels": ["medium", "max"],
                    "default_effort": "max",
                },
            ],
        }
    )

    _bind_fake_desktop(monkeypatch, fake_api)

    window = DesktopWindow(resolve_app_paths(tmp_path))
    qtbot.addWidget(window)
    window.show()
    window._backend_ready("http://127.0.0.1:43210", "tok")

    window._on_cascade_selection("deepseek-v4-pro", "medium")
    assert window._um_name_label.text() == "DeepSeek-V4-Pro"
    assert window._um_effort_label.text() == "medium"

    sent_bodies: list[dict[str, Any]] = []

    def handle_post(body, on_success, _on_error):
        sent_bodies.append(dict(body))
        conv = {
            "id": "conv-eff",
            "title": "推理档位测试",
            "created_at": "2026-11-20T00:00:00+00:00",
            "updated_at": "2026-11-20T00:00:00+00:00",
            "subject_id": "marxism",
            "legacy_identity": False,
        }
        fake_api.conversations = [conv]
        fake_api.details["conv-eff"] = {
            "conversation": conv,
            "messages": [
                {
                    "id": "msg-u1",
                    "run_id": "run-eff",
                    "sequence": 1,
                    "kind": "user",
                    "display_text": "测试档位",
                    "created_at": "2026-11-20T00:00:00+00:00",
                    "api_message": {"content": "测试档位"},
                    "metadata": {},
                }
            ],
            "runs": [
                {
                    "id": "run-eff",
                    "conversation_id": "conv-eff",
                    "user_message_id": "msg-u1",
                    "status": "completed",
                    "started_at": "2026-11-20T00:00:00+00:00",
                    "completed_at": "2026-11-20T00:00:02+00:00",
                }
            ],
            "compressed": [],
            "reasoning": {},
            "notices": {},
            "evidence": {},
        }
        on_success({"conversation_id": "conv-eff", "user_message_id": "msg-u1", "run_id": "run-eff"})

    fake_api.post_runs_handler = handle_post
    window.composer.setPlainText("测试档位")
    window.send_button.click()
    fake_api.stream_callback(
        {"type": "finished", "run_id": "run-eff", "sequence": 1, "status": "completed"}
    )
    assert len(sent_bodies) == 1
    assert sent_bodies[0]["model_id"] == "deepseek-v4-pro"
    assert sent_bodies[0]["reasoning_effort"] == "medium"

    # When catalog refreshes and removes "medium", stale per-session effort is pruned to valid default "max"
    fake_api.settings["models"][1]["effort_levels"] = ["max"]
    window._load_settings()
    assert window.model_choice() == "deepseek-v4-pro"
    assert window.effort_choice() == "max"
    assert window._um_effort_label.text() == "max"


def test_model_settings_inline_notices_and_unsaved_exit_guard(tmp_path, qtbot, monkeypatch):
    from mind_spark.ui import main_window as main_window_module

    fake_api = ScriptedApi()
    fake_api.settings.update(
        {
            "enabled": True,
            "has_key": True,
            "default_model": "deepseek-flash",
            "reasoning_effort": "high",
            "models": [
                {
                    "id": "deepseek-flash",
                    "name": "DeepSeek-V4.1-Flash",
                    "supported": True,
                    "effort_levels": ["low", "high", "max"],
                    "default_effort": "high",
                }
            ],
        }
    )
    test_conn_mode = {"state": "ok"}
    discover_mode = {"state": "empty"}
    put_mode = {"state": "fail"}
    orig_request = fake_api.request

    def custom_request(method: str, path: str, body=None, *, on_success=None, on_error=None):
        if method == "POST" and path == "/settings/models/test-connection":
            if test_conn_mode["state"] == "warn":
                on_success({"verified": False, "message": "服务已响应，但尚未填写 Key。"})
            elif test_conn_mode["state"] == "err":
                on_error("401 凭据无效")
            else:
                on_success({"verified": True, "message": "连接正常。"})
            return
        if method == "POST" and path == "/settings/models/discover":
            if discover_mode["state"] == "empty":
                on_success({"models": [], "default_model": None, "message": "服务没有返回模型。"})
            elif discover_mode["state"] == "err":
                on_error("502 上游网关不可达")
            else:
                orig_request(method, path, body, on_success=on_success, on_error=on_error)
            return
        if method == "PUT" and path == "/settings/models":
            if put_mode["state"] == "fail":
                on_error("保存失败：凭据库暂时无法写入")
                return
        orig_request(method, path, body, on_success=on_success, on_error=on_error)

    fake_api.request = custom_request  # type: ignore[method-assign]

    _bind_fake_desktop(monkeypatch, fake_api)

    window = DesktopWindow(resolve_app_paths(tmp_path))
    qtbot.addWidget(window)
    window.resize(1180, 760)
    window.show()
    window._backend_ready("http://127.0.0.1:43210", "tok")

    page = window.open_settings()
    assert isinstance(page, ModelSettingsPage)
    assert page.model.count() == 1

    # 3-tier InlineNoticePill verification + preserving cached models on empty/error discover
    page.test_button.click()
    assert page.connection_status.isVisible()
    assert page.connection_status.level() == "ok"

    test_conn_mode["state"] = "warn"
    page.test_button.click()
    assert page.connection_status.level() == "warn"

    discover_mode["state"] = "empty"
    page.discover_button.click()
    assert page.discovery_status.level() == "warn"
    assert page.model.count() == 1

    discover_mode["state"] = "err"
    page.discover_button.click()
    assert page.discovery_status.level() == "err"
    assert page.model.count() == 1

    # Dirty the page and test UnsavedChangesDialog: stay -> failed save -> successful save -> discard
    page.iterations.setValue(14)
    assert page.is_dirty()

    next_choice = {"value": "stay"}

    def fake_unsaved_exec(self):
        self.choice = next_choice["value"]
        return self.DialogCode.Accepted

    monkeypatch.setattr(main_window_module.UnsavedChangesDialog, "exec", fake_unsaved_exec)

    window._back_to_chat.click()
    assert window._workspace_page is page
    assert page.is_dirty()

    next_choice["value"] = "save"
    put_mode["state"] = "fail"
    window._back_to_chat.click()
    assert window._workspace_page is page
    assert page.save_status.isVisible()
    assert "保存失败" in page.save_status.text()

    put_mode["state"] = "ok"
    window._back_to_chat.click()
    assert window._workspace_page is None
    assert fake_api.settings["max_agent_iterations"] == 14

    page2 = window.open_settings()
    assert isinstance(page2, ModelSettingsPage)
    page2.iterations.setValue(20)
    assert page2.is_dirty()
    next_choice["value"] = "discard"
    window._back_to_chat.click()
    assert window._workspace_page is None
    assert fake_api.settings["max_agent_iterations"] == 14


def test_modal_dialog_keyboard_enter_activates_focused_action(qtbot):
    from mind_spark.ui.main_window import UnsavedChangesDialog, WorkspaceDialog

    unsaved = UnsavedChangesDialog()
    qtbot.addWidget(unsaved)
    unsaved.show()
    unsaved.discard_button.setFocus()
    qtbot.keyClick(unsaved.discard_button, Qt.Key.Key_Return)
    assert unsaved.choice == "discard"

    unsaved_stay = UnsavedChangesDialog()
    qtbot.addWidget(unsaved_stay)
    unsaved_stay.show()
    unsaved_stay.stay_button.setFocus()
    qtbot.keyClick(unsaved_stay.stay_button, Qt.Key.Key_Return)
    assert unsaved_stay.choice == "stay"

    danger_dlg = WorkspaceDialog(None, "删除这条对话？", "确认删除", "删除对话", danger=True)
    qtbot.addWidget(danger_dlg)
    danger_dlg.show()
    rejected: list[bool] = []
    danger_dlg.rejected.connect(lambda: rejected.append(True))
    qtbot.keyClick(danger_dlg.cancel_button, Qt.Key.Key_Return)
    assert rejected == [True]


def test_sidebar_distinguishes_history_loading_failure_and_empty_result(
    tmp_path, qtbot, monkeypatch
):
    fake_api = ScriptedApi()
    index_callbacks: list[tuple[Any, Any]] = []
    orig_request = fake_api.request

    def delayed_request(method, path, body=None, *, on_success=None, on_error=None):
        if method == "GET" and path == "/conversations":
            index_callbacks.append((on_success, on_error))
            return
        orig_request(method, path, body, on_success=on_success, on_error=on_error)

    fake_api.request = delayed_request  # type: ignore[method-assign]
    _bind_fake_desktop(monkeypatch, fake_api)

    window = DesktopWindow(resolve_app_paths(tmp_path))
    qtbot.addWidget(window)
    window.show()

    # Backend starts immediately in __init__; sidebar shows loading box, NOT "还没有会话"
    assert window.backend.started == 1
    assert window._loading_history.isVisible()
    assert not window._empty_history.isVisible()
    assert not window.conversation_tree.isVisible()

    # Connecting backend dispatches GET /conversations while keeping loading indicator active
    window._backend_ready("http://127.0.0.1:43210", "tok")
    assert len(index_callbacks) == 1
    assert window._loading_history.isVisible()
    assert not window._empty_history.isVisible()

    # If initial history load fails, do not falsely claim "还没有会话"
    index_callbacks[0][1]("会话索引读取超时")
    assert not window._loading_history.isVisible()
    assert window._empty_history.isVisible()
    assert window._empty_history.text() == "暂无法读取历史对话"

    # Retrying history restores loading indicator, then shows "还没有会话" when truly empty
    window._load_index()
    assert len(index_callbacks) == 2
    assert window._loading_history.isVisible()
    assert not window._empty_history.isVisible()

    index_callbacks[1][0]([])
    assert not window._loading_history.isVisible()
    assert window._empty_history.isVisible()
    assert window._empty_history.text() == "还没有会话"


def test_unconfigured_settings_page_leaves_url_and_reasoning_empty(qtbot):
    fake_api = ScriptedApi()
    fake_api.settings = {
        "base_url": "",
        "enabled": False,
        "reasoning_effort": "",
        "max_agent_iterations": 10,
        "default_model": None,
        "models": [],
        "auto_discover": False,
        "developer_mode": False,
        "has_key": False,
        "issue": "",
        "refreshing": False,
    }
    page = ModelSettingsPage(fake_api)
    qtbot.addWidget(page)
    page.reload()

    assert page.address.text() == ""
    assert page.model.count() == 0
    assert not page.model.isEnabled()
    assert page.reasoning.count() == 0
    assert page.reasoning.currentIndex() == -1
    assert not page.reasoning.isEnabled()
    assert not page.is_dirty()
