"""Connect the desktop workspace shell to the local backend without blocking Qt."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from mind_spark.paths import AppPaths
from mind_spark.ui.api_client import ApiClient
from mind_spark.ui.local_backend import LocalBackend, backend_command
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.model_settings_page import ModelSettingsPage


@dataclass(frozen=True, slots=True)
class _ConversationItem:
    id: str
    title: str
    created_at: str
    updated_at: str
    subject_id: str = "marxism"
    legacy_identity: bool = False


@dataclass(frozen=True, slots=True)
class _MessageItem:
    id: str
    run_id: str | None
    sequence: int
    kind: str
    display_text: str | None
    created_at: str
    api_message: dict[str, Any]
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _RunItem:
    id: str
    conversation_id: str
    user_message_id: str
    status: str
    started_at: str
    completed_at: str | None = None
    final_message_id: str | None = None
    error: str | None = None
    failure_code: str | None = None
    failure_details: dict[str, Any] | None = None

    @property
    def duration_seconds(self) -> float | None:
        if self.status != "completed" or self.completed_at is None:
            return None
        try:
            started = datetime.fromisoformat(self.started_at)
            completed = datetime.fromisoformat(self.completed_at)
        except ValueError:
            return None
        return max(0.0, (completed - started).total_seconds())


@dataclass(frozen=True, slots=True)
class _EvidenceFragmentItem:
    fragment_id: str
    snapshot: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _EvidenceClaimItem:
    claim_text: str
    kind: str
    fragments: tuple[_EvidenceFragmentItem, ...]


@dataclass(frozen=True, slots=True)
class _TraceEventItem:
    sequence: int
    kind: str
    elapsed_ms: int
    payload: dict[str, Any]
    duration_seconds: float | None = None


class ConversationCache:
    """In-memory view data for the desktop workspace renderer."""

    def __init__(self) -> None:
        self.conversations: dict[str, _ConversationItem] = {}
        self.details: dict[str, dict[str, Any]] = {}

    def replace_index(self, items: list[dict[str, Any]]) -> None:
        self.conversations = {item["id"]: _ConversationItem(**item) for item in items}
        self.details = {
            key: data for key, data in self.details.items() if key in self.conversations
        }

    def apply(self, detail: dict[str, Any]) -> None:
        item = _ConversationItem(**detail["conversation"])
        self.conversations[item.id] = item
        self.details[item.id] = {
            **detail,
            "messages": tuple(_MessageItem(**message) for message in detail["messages"]),
            "runs": tuple(_RunItem(**run) for run in detail["runs"]),
        }

    def list_conversations(self) -> tuple[_ConversationItem, ...]:
        return tuple(
            sorted(
                self.conversations.values(),
                key=lambda item: item.updated_at,
                reverse=True,
            )
        )

    def get_conversation(self, conversation_id: str | None) -> _ConversationItem | None:
        if conversation_id is None:
            return None
        return self.conversations.get(conversation_id)

    def load_messages(self, conversation_id: str) -> tuple[_MessageItem, ...]:
        return self.details[conversation_id]["messages"]

    def list_runs(self, conversation_id: str) -> tuple[_RunItem, ...]:
        return self.details[conversation_id]["runs"]

    def compressed_user_message_ids(self, conversation_id: str):
        return self.details[conversation_id]["compressed"]

    def _run_value(self, field: str, run_id: str, default: Any = ""):
        for detail in self.details.values():
            if run_id in detail[field]:
                return detail[field][run_id]
        return default

    def load_reasoning(self, run_id: str) -> str:
        return self._run_value("reasoning", run_id)

    def load_execution_limit_notice(self, run_id: str, *, completed: bool) -> str:
        del completed
        return self._run_value("notices", run_id)

    def load_evidence(self, message_id: str) -> tuple[_EvidenceClaimItem, ...]:
        return tuple(
            _EvidenceClaimItem(
                item["claim_text"],
                item["kind"],
                tuple(_EvidenceFragmentItem(**fragment) for fragment in item["fragments"]),
            )
            for item in self._run_value("evidence", message_id, ())
        )

    def close(self) -> None:
        self.details.clear()


def _unavailable_reason(settings: dict[str, Any]) -> str:
    issue = settings.get("issue")
    if issue:
        return str(issue)
    if not settings.get("enabled"):
        return "在线模型未启用。"
    if not settings.get("has_key"):
        return "还没有 API Key。"
    supported = [
        model
        for model in settings.get("models", ())
        if isinstance(model, dict) and model.get("supported", True) and model.get("id")
    ]
    if not supported:
        return "还没有可用模型。请先发现并保存模型。"
    return ""


class DesktopWindow(MainWindow):
    def __init__(self, paths: AppPaths, *, data_dir: Path | None = None) -> None:
        self._api: ApiClient | None = None
        self._cache = ConversationCache()
        self._pending_details: set[str] = set()
        self._details_version: dict[str, int] = {}
        self._history_ready = False
        self._catalog_refreshing = False
        self._submitting = False
        self._last_send: tuple[str, dict[str, Any], str, bool] | None = None
        self._stream = None
        self._sequence = -1
        self._finishing = False
        self._closing = False
        self._backend_message = ""
        super().__init__(paths, self._cache, history_loading=True)
        self.loading_page = QLabel("正在加载对话……", self.content_stack)
        self.loading_page.setObjectName("subtleLabel")
        self.loading_page.setContentsMargins(40, 28, 40, 28)
        self.loading_page.setWordWrap(True)
        self.content_stack.addWidget(self.loading_page)
        self.status_action_requested.disconnect()
        self.status_action_requested.connect(self._follow_status_action)

        command = backend_command()
        if data_dir is not None:
            command.extend(("--data-dir", str(data_dir)))
        self.backend = LocalBackend(command, parent=self)
        self.backend.ready.connect(self._backend_ready)
        self.backend.failed.connect(self._backend_failed)
        self.retry_stream_timer = QTimer(self)
        self.retry_stream_timer.setSingleShot(True)
        self.retry_stream_timer.timeout.connect(self._resume_stream)
        self.catalog_timer = QTimer(self)
        self.catalog_timer.setSingleShot(True)
        self.catalog_timer.timeout.connect(self._load_settings)
        self._status("正在启动本地服务……")
        self._sync_controls()
        self.backend.start()

    def _is_busy(self) -> bool:
        return self._submitting or self.active_run_id is not None

    def _status(
        self,
        text: str,
        *,
        problem: bool = False,
        link: str | None = None,
        label: str = "",
    ) -> None:
        self.set_status(
            text,
            problem=problem,
            action_target=link,
            action_label=label,
        )

    def _follow_status_action(self, target: str) -> None:
        if target == "settings":
            self._return_to_draft = True
            page = self.open_settings()
            if page is not None:
                page.focus_connection()
        elif target == "backend":
            self._retry_backend()
        elif target == "conversation" and self.current_conversation_id:
            self._load_conversation(self.current_conversation_id, force=True)
        elif target == "history":
            self._load_index()
        elif target == "submission":
            self._dispatch_submission()

    def _retry_backend(self) -> None:
        if self.backend.start():
            if not self._history_ready:
                self.set_history_loading(True)
            self._status("正在启动本地服务……")
        else:
            self._status("正在等待本地服务退出。", problem=True, link="backend", label="重试")

    def _backend_ready(self, endpoint: str, token: str) -> None:
        if self._closing:
            return
        self._api = ApiClient(endpoint, token, self)
        self._backend_message = ""
        if self._last_send is not None:
            self._status(
                "上一条发送结果尚未确认。",
                problem=True,
                link="submission",
                label="重试发送",
            )
        else:
            self._status("")
        self._load_index()
        self._load_settings()
        if self.active_run_id is not None:
            self._listen(self.active_run_id)
        elif self.current_conversation_id is not None:
            self._load_conversation(self.current_conversation_id, force=True)
        self._sync_controls()

    def _backend_failed(self, message: str) -> None:
        if self._closing:
            return
        self._backend_message = message
        old, self._api = self._api, None
        self._history_ready = False
        self.set_history_loading(False, failed=True)
        self.close_workspace_page()
        if old is not None:
            old.disconnect_all()
            old.deleteLater()
        self._stream = None
        self._submitting = self._finishing = False
        self._pending_details.clear()
        self._details_version.clear()
        self._status(message, problem=True, link="backend", label="重试")
        self._sync_controls()

    def _load_settings(self) -> None:
        if self._api is not None:
            self._api.request(
                "GET",
                "/settings/models",
                on_success=self._apply_settings,
                on_error=lambda message: self._status(message, problem=True),
            )

    def _apply_settings(self, settings: dict[str, Any]) -> None:
        self.developer_mode = bool(settings.get("developer_mode"))
        reason = _unavailable_reason(settings)
        self.set_available_models(
            settings.get("models", ()) if not reason else (),
            default_model=settings.get("default_model"),
            default_effort=settings.get("reasoning_effort"),
            unavailable_reason=reason,
        )
        self._sync_controls()
        if self._last_send is not None and not self._submitting:
            self._status(
                "上一条发送结果尚未确认。",
                problem=True,
                link="submission",
                label="重试发送",
            )
        if self.active_run_id is None:
            self.render_conversation()
        refreshing = bool(settings.get("refreshing"))
        if refreshing and not self._closing:
            self.catalog_timer.start(900)
        elif self._catalog_refreshing and isinstance(self._workspace_page, ModelSettingsPage):
            self._workspace_page.refresh()
        self._catalog_refreshing = refreshing

    def _load_index(self) -> None:
        if self._api is None:
            return
        if not self._history_ready:
            self.set_history_loading(True)

        def apply(items: list[dict[str, Any]]) -> None:
            self._history_ready = True
            self._history_loading = False
            self._history_load_failed = False
            self._cache.replace_index(items)
            self.reload_conversations(refresh_content=False)
            self._sync_controls()
            if self._last_send is not None and not self._submitting:
                self._status(
                    "上一条发送结果尚未确认。",
                    problem=True,
                    link="submission",
                    label="重试发送",
                )

        def error(message: str) -> None:
            if not self._history_ready:
                self.set_history_loading(False, failed=True)
            self._status(message, problem=True, link="history", label="重新加载")

        self._api.request(
            "GET",
            "/conversations",
            on_success=apply,
            on_error=error,
        )

    def render_conversation(self) -> None:
        conversation_id = self.current_conversation_id
        if conversation_id is None or conversation_id in self._cache.details:
            super().render_conversation()
        elif hasattr(self, "loading_page"):
            self._dock_composer(in_welcome=False)
            self._refresh_header()
            self.content_stack.setCurrentWidget(self.loading_page)
            self.composer.setPlaceholderText("继续追问…")
            self.loading_page.setText("正在加载对话……")
            if self._api is None:
                self.loading_page.setText("本地服务未连接。")
            else:
                self._load_conversation(conversation_id)

    def _load_conversation(
        self,
        conversation_id: str,
        *,
        force: bool = False,
        done=None,
    ) -> None:
        if self._api is None or (conversation_id in self._pending_details and not force):
            return
        self._pending_details.add(conversation_id)
        version = self._details_version.get(conversation_id, 0) + 1
        self._details_version[conversation_id] = version

        def apply(detail: dict[str, Any]) -> None:
            if self._details_version.get(conversation_id) != version:
                return
            self._pending_details.discard(conversation_id)
            self._cache.apply(detail)
            if done is not None:
                done()
            elif self.current_conversation_id == conversation_id and self.active_run_id is None:
                self.render_conversation()

        def error(message: str) -> None:
            if self._details_version.get(conversation_id) != version:
                return
            self._pending_details.discard(conversation_id)
            if done is not None:
                self._submitting = self._finishing = False
                self._sync_controls()
                if self.active_run_id and self._api is not None:
                    self.retry_stream_timer.start(600)
            if self.current_conversation_id == conversation_id or done is not None:
                self._status(message, problem=True, link="conversation", label="重新加载")

        self._api.request(
            "GET",
            f"/conversations/{conversation_id}",
            on_success=apply,
            on_error=error,
        )

    def send_message(self, text: str | None = None) -> None:
        if self._workspace_page is not None:
            return
        content = (text if isinstance(text, str) else self.composer.toPlainText()).strip()
        if not content:
            return
        self._submit(
            "/runs",
            {
                "text": content,
                "conversation_id": self.current_conversation_id,
                "subject_id": self._new_subject_id,
            },
            clear_draft=True,
        )

    def retry_run(self, run_id: str) -> None:
        self._submit(f"/runs/{run_id}/retry", {}, clear_draft=False)

    def _submit(self, path: str, values: dict[str, Any], *, clear_draft: bool) -> None:
        if self._is_busy():
            return
        if self._api is None:
            self._status(
                self._backend_message or "正在等待本地服务。",
                problem=True,
                link="backend",
                label="重试",
            )
            return
        if not self._history_ready:
            self._status(
                "正在读取会话列表。",
                problem=True,
                link="history",
                label="重新加载",
            )
            return
        model = self.model_choice()
        if not model or self._model_unavailable_reason:
            self._show_settings_prompt(
                self._model_unavailable_reason or "还没有可用模型。请先发现并保存模型。"
            )
            return
        effort = self.effort_choice()
        values = {**values, "model_id": model}
        if effort:
            values["reasoning_effort"] = effort
        if self._last_send is not None and self._last_send[:2] != (path, values):
            self._status(
                "请先确认上一条发送的结果。",
                problem=True,
                link="submission",
                label="重试发送",
            )
            return
        if self._last_send is None:
            self._last_send = (path, values, uuid4().hex, clear_draft)
        self._dispatch_submission()

    def _dispatch_submission(self) -> None:
        if (
            self._api is None
            or self._submitting
            or self.active_run_id is not None
            or self._last_send is None
        ):
            return
        path, values, submission_id, clear_draft = self._last_send
        body = {**values, "submission_id": submission_id}
        self._submitting = True
        self._status("正在发送……")
        self._sync_controls()

        def accepted(result: dict[str, Any]) -> None:
            self._last_send = None
            self._submitting = False
            conversation_id = result["conversation_id"]
            self.active_run_id = result["run_id"]
            self.active_conversation_id = conversation_id
            welcome_key = f"new:{self._new_subject_id}"
            if values.get("conversation_id") is None:
                chosen_model = self._model_choices.pop(welcome_key, None) or values.get("model_id")
                if chosen_model:
                    model_str = str(chosen_model)
                    self._model_choices[conversation_id] = model_str
                    chosen_eff = self._effort_choices.pop(
                        (welcome_key, model_str), None
                    ) or values.get("reasoning_effort")
                    if chosen_eff:
                        self._effort_choices[(conversation_id, model_str)] = str(chosen_eff)
            if (
                clear_draft
                and self.current_conversation_id == values.get("conversation_id")
                and self.composer.toPlainText().strip() == values.get("text")
            ):
                self.composer.clear()
                self._drafts[self._draft_key()] = ""
                if values.get("conversation_id") is None:
                    self._drafts.pop(welcome_key, None)
            self._sync_controls()
            self._load_conversation(conversation_id, force=True, done=self._show_active)

        def failed(message: str) -> None:
            if message != ApiClient.connection_error:
                self._last_send = None
            self._submitting = False
            self._sync_controls()
            if self._last_send is not None:
                self._status(
                    "发送结果尚未确认，草稿已保留。",
                    problem=True,
                    link="submission",
                    label="重试发送",
                )
            else:
                self._status(message, problem=True)

        self._api.request("POST", path, body, on_success=accepted, on_error=failed)

    def _show_active(self) -> None:
        if self.active_run_id is None or self.active_conversation_id is None:
            return
        self.reload_conversations(select_id=self.active_conversation_id)
        self._status("")
        self._sync_controls()
        self._listen(self.active_run_id)

    def _listen(self, run_id: str) -> None:
        if self._api is None or self._closing:
            return
        self._detach_stream()
        self._sequence = -1
        self._stream = self._api.subscribe(
            f"/runs/{run_id}/events",
            self._handle_event,
            lambda: self._stream_ended(run_id),
        )

    def _detach_stream(self) -> None:
        if self._api is not None and self._stream is not None:
            self._api.unsubscribe(self._stream)
        self._stream = None

    def _stream_ended(self, run_id: str) -> None:
        self._stream = None
        if self.active_run_id == run_id and not self._finishing and self._api is not None:
            self._status("正在恢复本轮进度……")
            self.retry_stream_timer.start(350)

    def _resume_stream(self) -> None:
        if self.active_run_id is not None:
            self._listen(self.active_run_id)

    def _handle_event(self, event: dict[str, Any]) -> None:
        if self.active_run_id != event.get("run_id") or self._finishing:
            return
        sequence = event["sequence"]
        kind = event["type"]
        if kind != "snapshot" and sequence <= self._sequence:
            return
        self._sequence = sequence
        status = event["status"]
        if status not in {"queued", "running", "cancelling"}:
            self._finish_remote_run(status)
            return
        if kind == "snapshot":
            if self._live_reasoning is not None:
                self._on_reasoning_reset(0)
                self._on_reasoning_delta(event.get("reasoning", ""))
            self.set_live_phase(event.get("phase", ""))
            self._status("")
        elif kind == "phase":
            self.set_live_phase(event["value"])
        elif kind == "reasoning_delta":
            self._on_reasoning_delta(event["value"])
        elif kind == "reasoning_reset":
            self._on_reasoning_reset(event["value"])
        self.cancel_button.setEnabled(status != "cancelling")

    def _finish_remote_run(self, status: str) -> None:
        conversation_id = self.active_conversation_id
        if conversation_id is None:
            return
        self._finishing = True
        self._detach_stream()

        def display() -> None:
            self.active_run_id = self.active_conversation_id = None
            self._live_progress = None
            self._live_reasoning = None
            self._finishing = False
            self.reload_conversations(select_id=conversation_id)
            if status == "storage_unavailable":
                self._status("暂时无法保存，请重新打开 Mind Spark。", problem=True)
            elif self._model_unavailable_reason:
                self._show_settings_prompt(self._model_unavailable_reason)
            else:
                self._status("")
            self._sync_controls()

        self._load_conversation(conversation_id, force=True, done=display)

    def cancel_active_run(self) -> None:
        if self.active_run_id is not None and self._api is not None:
            self.cancel_button.setEnabled(False)
            self.set_live_phase("正在停止")
            self._api.request(
                "POST",
                f"/runs/{self.active_run_id}/cancel",
                on_success=lambda _reply: None,
                on_error=self._cancel_failed,
            )

    def _cancel_failed(self, message: str) -> None:
        self.cancel_button.setEnabled(True)
        self._status(message, problem=True)

    def _sync_controls(self) -> None:
        busy = self._is_busy()
        for widget in (
            self.conversation_tree,
            self.new_conversation_button,
            self.conn_pill_button,
            self.settings_button,
        ):
            widget.setEnabled(not busy)
        self.set_message_actions_enabled(not busy)
        self.cancel_button.setVisible(self.active_run_id is not None)
        self.send_button.setVisible(self.active_run_id is None)
        self.cancel_button.setEnabled(self._api is not None and not self._finishing)
        self._update_composer_controls()

    def _update_composer_controls(self) -> None:
        super()._update_composer_controls()
        if self._api is None or self._submitting or not self._history_ready:
            self.send_button.setEnabled(False)
            if self._submitting:
                self.model_picker.setEnabled(False)
                self.unified_model_button.setEnabled(False)

    def open_settings(self):
        if self._is_busy():
            return None
        if self._api is None:
            self._status(
                self._backend_message or "正在等待本地服务。",
                problem=True,
                link="backend",
                label="重试",
            )
            return None
        if isinstance(self._workspace_page, ModelSettingsPage):
            return self._workspace_page
        page = ModelSettingsPage(self._api, self._workspace_stack, on_commit=self._load_settings)
        page.back_requested.connect(self._request_leave_workspace_page)
        self.show_workspace_page(page, "模型与运行设置")
        page.reload()
        return page

    def open_trace(self, run_id: str):
        if self._is_busy() or self._api is None:
            return None
        conversation_id = self.current_conversation_id

        def display(events: list[dict[str, Any]]) -> None:
            if self.current_conversation_id != conversation_id or self._workspace_page is not None:
                return
            conversation = self._cache.get_conversation(conversation_id)
            runs = self._cache.list_runs(conversation_id) if conversation_id else ()
            messages = self._cache.load_messages(conversation_id) if conversation_id else ()
            by_id = {msg.id: msg for msg in messages}
            order = tuple(dict.fromkeys(item.user_message_id for item in runs))
            run = next((value for value in runs if value.id == run_id), None)
            statuses = {
                "completed": "回答完成",
                "failed": "回答失败",
                "cancelled": "已停止回答",
                "interrupted": "回答已中断",
            }
            if run is not None:
                turn_no = order.index(run.user_message_id) + 1
                question = (by_id.get(run.user_message_id).display_text or "").strip() if run.user_message_id in by_id else ""
                context_parts = [f"第 {turn_no} 轮", statuses.get(run.status, "运行详情")]
                if question:
                    context_parts.append(" ".join(question.split()))
                context_text = " · ".join(context_parts)
            else:
                context_text = "本次运行"
            self.open_trace_events(
                tuple(_TraceEventItem(**entry) for entry in events),
                context_text=context_text,
                conversation_title=conversation.title if conversation is not None else "本次运行",
            )

        self._api.request(
            "GET",
            f"/runs/{run_id}/trace",
            on_success=display,
            on_error=lambda message: self._status(message, problem=True),
        )
        return None

    def _rename_confirmed(self, conversation_id: str, title: str) -> None:
        if self._api is None:
            return

        def apply(item: dict[str, Any]) -> None:
            self._cache.conversations[conversation_id] = _ConversationItem(**item)
            self.reload_conversations(refresh_content=False)

        self._api.request(
            "PATCH",
            f"/conversations/{conversation_id}",
            {"title": title},
            on_success=apply,
            on_error=lambda message: self._status(message, problem=True),
        )

    def _delete_confirmed(self, conversation_id: str) -> None:
        if self._api is None:
            return

        def apply(_result: dict[str, Any]) -> None:
            self._cache.conversations.pop(conversation_id, None)
            self._cache.details.pop(conversation_id, None)
            self._pending_details.discard(conversation_id)
            self._details_version.pop(conversation_id, None)
            self._purge_conversation_state(conversation_id)
            if conversation_id == self.current_conversation_id:
                self.show_welcome(remember_current=False)
            self.reload_conversations(refresh_content=False)

        self._api.request(
            "DELETE",
            f"/conversations/{conversation_id}",
            on_success=apply,
            on_error=lambda message: self._status(message, problem=True),
        )

    def stop_backend(self) -> None:
        self._closing = True
        self.retry_stream_timer.stop()
        self.catalog_timer.stop()
        if self._api is not None:
            self._api.disconnect_all()
        self.backend.stop()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stop_backend()
        self.active_run_id = None
        super().closeEvent(event)
