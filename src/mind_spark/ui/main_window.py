"""The main Mind Spark desktop window."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from html import escape
import logging
import sqlite3

from PySide6.QtCore import QCoreApplication, QPoint, QSize, QThread, Qt, QUrl, Signal, Slot
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mind_spark.paths import AppPaths, resolve_app_paths
from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import CITATION_MARKER
from mind_spark.agent.runner import TraceEvent
from mind_spark.agent.turn import AgentTurnResult
from mind_spark.llm.configuration import ModelConnectionManager
from mind_spark.llm.settings import SettingsError
from mind_spark.agent.runner import execution_limit_notice
from mind_spark.llm.credentials import ApiKeyStore
from mind_spark.storage.conversations import ConversationStore
from mind_spark.thought_systems import DEFAULT_SUBJECT_ID, get_thought_system
from mind_spark.ui.evidence import format_dates, format_location, format_people
from mind_spark.ui.icons import ASSET_DIRECTORY, load_application_icon
from mind_spark.ui.messages import (
    AssistantMessage,
    ContextCompressedMessage,
    ReasoningPanel,
    RunStateMessage,
    TraceDialog,
    UserMessage,
)
from mind_spark.ui.conversation_scroll import ConversationScrollArea
from mind_spark.ui.settings_dialog import SettingsDialog
from mind_spark.ui.worker import AgentWorker, failure_needs_settings


@dataclass(frozen=True, slots=True)
class _EphemeralFailure:
    status: str
    detail: str
    trace: tuple[TraceEvent, ...]
    summary_update: ConversationSummary | None
    failure_code: str | None = None
    failure_details: dict[str, Any] | None = None

    @property
    def title(self) -> str:
        return "已取消" if self.status == "cancelled" else "失败"


def _failure_metadata(trace) -> tuple[str | None, dict[str, Any]]:
    for event in reversed(trace):
        if event.kind != "error":
            continue
        code = event.payload.get("code")
        details = event.payload.get("details")
        if isinstance(code, str) and isinstance(details, dict):
            return code, dict(details)
        break
    return None, {}


class ComposerTextEdit(QTextEdit):
    """A multiline composer where Enter sends and Shift+Enter adds a line."""

    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class ConversationTree(QTreeWidget):
    """Right-click manages a row without opening it or changing the draft."""

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SourceReaderLayer(QFrame):
    """Temporarily cover the conversation with its saved material snapshot."""

    closed = Signal()

    def __init__(
        self,
        paths: AppPaths,
        fragment: Mapping[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sourceReaderLayer")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        layout = QVBoxLayout(self)
        close_button = QPushButton("← 返回对话", self)
        close_button.setObjectName("readerCloseButton")
        close_button.clicked.connect(self.close)
        layout.addWidget(close_button, alignment=Qt.AlignmentFlag.AlignLeft)
        title = QLabel(str(fragment.get("title") or "未命名材料"), self)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setObjectName("identityName")
        layout.addWidget(title)

        metadata_parts = [
            format_people(fragment),
            str(fragment.get("edition") or ""),
            format_dates(fragment),
            str(fragment.get("text_status") or ""),
            format_location(fragment),
        ]
        metadata = QLabel(" · ".join(item for item in metadata_parts if item), self)
        metadata.setTextFormat(Qt.TextFormat.PlainText)
        metadata.setObjectName("subtleLabel")
        metadata.setWordWrap(True)
        layout.addWidget(metadata)

        context_before = str(fragment.get("context_before") or "")
        content = str(fragment.get("text") or "")
        context_after = str(fragment.get("context_after") or "")
        displayed_parts = [
            part for part in (context_before, content, context_after) if part
        ]
        displayed_content = "\n\n".join(displayed_parts)
        self.viewer = QTextEdit(self)
        self.viewer.setReadOnly(True)
        self.viewer.setPlainText(displayed_content)
        if content:
            content_start = len(context_before) + (2 if context_before else 0)
            cursor = self.viewer.textCursor()
            cursor.setPosition(content_start)
            cursor.setPosition(content_start + len(content), QTextCursor.MoveMode.KeepAnchor)
            highlight = QTextCharFormat()
            highlight.setBackground(QColor("#f3e6c8"))
            cursor.mergeCharFormat(highlight)
            self.viewer.setTextCursor(cursor)
            self.viewer.ensureCursorVisible()
        layout.addWidget(self.viewer)

        source_file = fragment.get("source_file")
        if isinstance(source_file, str) and source_file:
            source_path = (paths.corpus / Path(source_file)).resolve()
            corpus_root = paths.corpus.resolve()
            if source_path.is_relative_to(corpus_root):
                source_label = QLabel("已保存的原文件", self)
                source_label.setTextFormat(Qt.TextFormat.PlainText)
                source_label.setObjectName("subtleLabel")
                layout.addWidget(source_label)
                if source_path.exists():
                    open_location = QPushButton("打开原文件位置", self)
                    open_location.clicked.connect(
                        lambda _checked=False, value=source_path: QDesktopServices.openUrl(
                            QUrl.fromLocalFile(str(value.parent))
                        )
                    )
                    layout.addWidget(open_location, alignment=Qt.AlignmentFlag.AlignLeft)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.closed.emit()
        super().closeEvent(event)


class MainWindow(QMainWindow):
    """Top-level application window and owner of the UI-thread store."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        store: ConversationStore | None = None,
        *,
        connection_manager: ModelConnectionManager | None = None,
        worker_factory=AgentWorker,
    ) -> None:
        super().__init__()
        self.paths = paths or resolve_app_paths()
        self.store = store or ConversationStore(self.paths.user_db)
        self.connection_manager = connection_manager or ModelConnectionManager(
            self.store, ApiKeyStore()
        )
        self._worker_factory = worker_factory
        self.current_conversation_id: str | None = None
        self._new_subject_id = DEFAULT_SUBJECT_ID
        self._drafts: dict[str, str] = {}
        self._collapsed_subjects: set[str] = set()
        self._reader_layer: SourceReaderLayer | None = None
        self._dialogs: list[QDialog] = []
        self._ephemeral_failures: dict[str, _EphemeralFailure] = {}
        self._worker: AgentWorker | None = None
        self._worker_thread: QThread | None = None
        self._live_reasoning: ReasoningPanel | None = None
        self.active_run_id: str | None = None
        self.active_conversation_id: str | None = None
        self.developer_mode = False
        self._store_closed = False
        self._rendered_conversation_id: str | None = None
        self._rendered_developer_mode = False
        self._message_widgets: dict[tuple[str, str], QWidget] = {}
        self._visible_message_keys: set[tuple[str, str]] = set()

        self.setWindowTitle("Mind Spark")
        self.setMinimumSize(900, 600)
        self.resize(1200, 800)
        self._build_interface()
        self._build_menu()
        self.reload_conversations()

    def _build_menu(self) -> None:
        developer_menu = self.menuBar().addMenu("开发者")
        action = QAction("显示 Agent 运行过程", self)
        action.setCheckable(True)
        action.toggled.connect(self._set_developer_mode)
        developer_menu.addAction(action)
        self.developer_action = action

    def _set_developer_mode(self, enabled: bool) -> None:
        self.developer_mode = enabled
        self.render_conversation()

    def _build_interface(self) -> None:
        root = QWidget(self)
        root.setObjectName("appRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.setCentralWidget(root)

        sidebar = QFrame(root)
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(250)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 20, 12, 14)
        sidebar_layout.setSpacing(0)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(10, 0, 10, 0)
        brand = QLabel("Mind Spark", sidebar)
        brand.setObjectName("brand")
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        sidebar_layout.addLayout(brand_row)
        sidebar_layout.addSpacing(18)
        self.new_conversation_button = QPushButton("＋ 新对话", sidebar)
        self.new_conversation_button.setObjectName("newConversationButton")
        self.new_conversation_button.clicked.connect(self.create_conversation)
        sidebar_layout.addWidget(self.new_conversation_button)
        sidebar_layout.addSpacing(24)
        recent = QLabel("思想体系", sidebar)
        recent.setObjectName("sidebarSectionLabel")
        recent.setContentsMargins(10, 0, 10, 0)
        sidebar_layout.addWidget(recent)
        sidebar_layout.addSpacing(8)
        self.conversation_tree = ConversationTree(sidebar)
        self.conversation_tree.setObjectName("conversationTree")
        self.conversation_tree.setHeaderHidden(True)
        self.conversation_tree.setIndentation(0)
        self.conversation_tree.setRootIsDecorated(False)
        self.conversation_tree.setIconSize(QSize(12, 12))
        self.conversation_tree.setUniformRowHeights(False)
        self.conversation_tree.setExpandsOnDoubleClick(False)
        self.conversation_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.conversation_tree.customContextMenuRequested.connect(self._show_conversation_menu)
        self.conversation_tree.currentItemChanged.connect(self._select_item)
        self.conversation_tree.itemClicked.connect(self._toggle_subject)
        self.conversation_tree.itemCollapsed.connect(
            lambda item: self._remember_group(item, collapsed=True)
        )
        self.conversation_tree.itemExpanded.connect(
            lambda item: self._remember_group(item, collapsed=False)
        )
        sidebar_layout.addWidget(self.conversation_tree, 1)
        sidebar_layout.addSpacing(12)
        self.settings_button = QPushButton("设置", sidebar)
        self.settings_button.setObjectName("settingsButton")
        self.settings_button.clicked.connect(self.open_settings)
        sidebar_layout.addWidget(self.settings_button)
        root_layout.addWidget(sidebar)

        main = QWidget(root)
        self.main_panel = main
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(42, 24, 42, 26)
        main_layout.setSpacing(14)
        root_layout.addWidget(main, 1)

        identity = QHBoxLayout()
        avatar = QLabel(main)
        avatar.setObjectName("applicationMark")
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(40, 40)
        avatar.setPixmap(load_application_icon().pixmap(QSize(40, 40)))
        identity.addWidget(avatar)
        identity_text = QVBoxLayout()
        self.identity_label = QLabel("与思想对话", main)
        self.identity_label.setObjectName("identityName")
        self.identity_note = QLabel("从一个问题开始，理解、追问，也可以提出不同意见。", main)
        self.identity_note.setObjectName("identityNote")
        self.identity_note.setWordWrap(True)
        identity_text.addWidget(self.identity_label)
        identity_text.addWidget(self.identity_note)
        identity.addLayout(identity_text, 1)
        main_layout.addLayout(identity)

        self.content_stack = QStackedWidget(main)
        self.welcome_page = self._build_welcome_page()
        self.content_stack.addWidget(self.welcome_page)

        self.message_scroll = ConversationScrollArea(main)
        self.message_container = QWidget(self.message_scroll)
        self.message_layout = QVBoxLayout(self.message_container)
        self.message_layout.setContentsMargins(0, 10, 10, 10)
        self.message_layout.setSpacing(16)
        self.message_layout.addStretch(1)
        self.message_scroll.setWidget(self.message_container)
        self.content_stack.addWidget(self.message_scroll)
        main_layout.addWidget(self.content_stack, 1)

        self.run_status = QLabel("", main)
        self.run_status.setObjectName("subtleLabel")
        self.run_status.setTextFormat(Qt.TextFormat.RichText)
        self.run_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self.run_status.setOpenExternalLinks(False)
        self.run_status.linkActivated.connect(
            lambda _target: self.open_settings()
        )
        main_layout.addWidget(self.run_status)
        self.composer = ComposerTextEdit(main)
        self.composer.setObjectName("composer")
        self.composer.setPlaceholderText("输入想讨论的问题……")
        self.composer.setFixedHeight(96)
        self.composer.send_requested.connect(self.send_message)
        main_layout.addWidget(self.composer)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_button = QPushButton("停止", main)
        self.cancel_button.setObjectName("cancelButton")
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel_active_run)
        actions.addWidget(self.cancel_button)
        self.send_button = QPushButton("发送", main)
        self.send_button.setObjectName("sendButton")
        self.send_button.clicked.connect(self.send_message)
        actions.addWidget(self.send_button)
        main_layout.addLayout(actions)

    def _build_welcome_page(self) -> QWidget:
        page = QWidget(self.content_stack)
        page.setObjectName("welcomePage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 12)
        layout.setSpacing(14)
        layout.addStretch(2)
        title = QLabel("你想讨论什么？", page)
        title.setObjectName("welcomeTitle")
        layout.addWidget(title)
        intro = QLabel("选择一种思想体系，开始一次对话。", page)
        intro.setObjectName("subtleLabel")
        layout.addWidget(intro)
        subject = get_thought_system(self._new_subject_id)
        card = QFrame(page)
        card.setObjectName("subjectCard")
        card.setMaximumWidth(500)
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(14)
        badge = QLabel(subject.name[0], card)
        badge.setObjectName("subjectBadge")
        badge.setFixedSize(38, 38)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(badge)
        text_layout = QVBoxLayout()
        choice = QPushButton(subject.name, card)
        choice.setObjectName("subjectChoice")
        choice.clicked.connect(lambda: self.composer.setFocus())
        text_layout.addWidget(choice)
        note = QLabel(subject.materials_note + "。", card)
        note.setObjectName("subtleLabel")
        note.setWordWrap(True)
        text_layout.addWidget(note)
        card_layout.addLayout(text_layout, 1)
        selected = QLabel("✓", card)
        selected.setObjectName("subjectSelected")
        card_layout.addWidget(selected)
        layout.addWidget(card)
        layout.addStretch(3)
        return page

    def _draft_key(self) -> str:
        return self.current_conversation_id or f"new:{self._new_subject_id}"

    def _save_draft(self) -> None:
        self._drafts[self._draft_key()] = self.composer.toPlainText()

    def _restore_draft(self) -> None:
        self.composer.setPlainText(self._drafts.get(self._draft_key(), ""))

    def create_conversation(self) -> None:
        self.show_welcome()

    def show_welcome(self, *, remember_current: bool = True) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        if remember_current:
            self._save_draft()
        if self._reader_layer is not None:
            self._reader_layer.close()
        self.current_conversation_id = None
        self.conversation_tree.blockSignals(True)
        self.conversation_tree.setCurrentItem(None)
        self.conversation_tree.clearSelection()
        self.conversation_tree.blockSignals(False)
        self._restore_draft()
        self.run_status.clear()
        self.render_conversation()
        self.composer.setFocus()

    def reload_conversations(
        self, *, select_id: str | None = None, refresh_content: bool = True,
    ) -> None:
        self._save_draft()
        target_id = select_id or self.current_conversation_id
        self.conversation_tree.blockSignals(True)
        self.conversation_tree.clear()
        target_item: QTreeWidgetItem | None = None
        groups: dict[str, QTreeWidgetItem] = {}
        for conversation in self.store.list_conversations():
            if conversation.subject_id not in groups:
                subject = get_thought_system(conversation.subject_id)
                group = QTreeWidgetItem([subject.name])
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setData(0, Qt.ItemDataRole.UserRole + 1, subject.id)
                font = group.font(0)
                font.setBold(False)
                group.setFont(0, font)
                group.setSizeHint(0, QSize(0, 42))
                self.conversation_tree.addTopLevelItem(group)
                groups[subject.id] = group
            item = QTreeWidgetItem(groups[conversation.subject_id], [conversation.title])
            item.setData(0, Qt.ItemDataRole.UserRole, conversation.id)
            item.setToolTip(0, conversation.title)
            item.setSizeHint(0, QSize(0, 34))
            if conversation.id == target_id:
                target_item = item
        if target_item is not None:
            self.conversation_tree.setCurrentItem(target_item)
        for subject_id, group in groups.items():
            group.setExpanded(subject_id not in self._collapsed_subjects)
            self._update_group_icon(group)
        self.conversation_tree.blockSignals(False)
        next_id = target_id if target_item is not None else None
        conversation_changed = next_id != self.current_conversation_id
        if conversation_changed and self._reader_layer is not None:
            self._reader_layer.close()
        self.current_conversation_id = next_id
        if conversation_changed:
            self._restore_draft()
        if refresh_content:
            self.render_conversation()

    def _select_item(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None or self.active_run_id is not None or self._worker_thread is not None:
            return
        conversation_id = current.data(0, Qt.ItemDataRole.UserRole)
        if not conversation_id or conversation_id == self.current_conversation_id:
            return
        self._save_draft()
        if self._reader_layer is not None:
            self._reader_layer.close()
        self.current_conversation_id = str(conversation_id)
        self._restore_draft()
        self.run_status.clear()
        self.render_conversation()

    def _toggle_subject(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, Qt.ItemDataRole.UserRole + 1) is not None:
            item.setExpanded(not item.isExpanded())

    def _remember_group(self, item: QTreeWidgetItem, *, collapsed: bool) -> None:
        subject_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if subject_id is not None:
            self._update_group_icon(item)
            if collapsed:
                self._collapsed_subjects.add(str(subject_id))
            else:
                self._collapsed_subjects.discard(str(subject_id))

    @staticmethod
    def _update_group_icon(item: QTreeWidgetItem) -> None:
        name = "chevron-down.svg" if item.isExpanded() else "chevron-right.svg"
        item.setIcon(0, QIcon(str(ASSET_DIRECTORY / name)))

    def _clear_messages(self) -> None:
        while self.message_layout.count():
            item = self.message_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._message_widgets.clear()
        self._visible_message_keys.clear()

    def _reuse_message(self, key: tuple[str, str], create: Callable[[], QWidget]) -> None:
        widget = self._message_widgets.get(key)
        if widget is None:
            widget = create()
            self._message_widgets[key] = widget
        self._visible_message_keys.add(key)
        self.message_layout.addWidget(widget)

    @staticmethod
    def _evidence_for_display(claims) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "claim_text": claim.claim_text,
                "kind": claim.kind,
                "fragments": tuple(fragment.snapshot for fragment in claim.fragments),
            }
            for claim in claims
        )

    def render_conversation(self) -> None:
        if not hasattr(self, "message_layout"):
            return
        conversation_id = self.current_conversation_id
        if conversation_id is None:
            # The stack hides the last chat. Keep its loaded browser pages so
            # returning from welcome does not destroy/reload every answer.
            # Selecting another chat still releases them in the normal path.
            self.content_stack.setCurrentWidget(self.welcome_page)
            self.identity_label.setText("与思想对话")
            self.identity_note.setText("从一个问题开始，理解、追问，也可以提出不同意见。")
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            self.show_welcome()
            return
        subject = get_thought_system(conversation.subject_id)
        self.content_stack.setCurrentWidget(self.message_scroll)
        self.identity_label.setText(subject.name)
        self.identity_note.setText(subject.materials_note + "。")
        changed = conversation_id != self._rendered_conversation_id
        self.message_scroll.begin_update(reset=changed)
        if changed or self.developer_mode != self._rendered_developer_mode:
            self._message_widgets.clear()
        previous_widgets = []
        while self.message_layout.count():
            item = self.message_layout.takeAt(0)
            if item.widget() is not None:
                previous_widgets.append(item.widget())
        self._visible_message_keys.clear()
        self._rendered_conversation_id = conversation_id
        self._rendered_developer_mode = self.developer_mode
        messages = self.store.load_messages(conversation_id)
        by_id = {message.id: message for message in messages}
        runs = self.store.list_runs(conversation_id)
        latest_attempt = {run.user_message_id: run.id for run in runs}
        compressed_user_messages = self.store.compressed_user_message_ids(
            conversation_id
        )
        for run in runs:
            if latest_attempt[run.user_message_id] != run.id:
                continue
            user_message = by_id.get(run.user_message_id)
            if run.user_message_id in compressed_user_messages:
                self._reuse_message(
                    (run.user_message_id, "compressed"),
                    lambda: ContextCompressedMessage(self.message_container),
                )
            if user_message is not None and user_message.display_text is not None:
                self._reuse_message(
                    (user_message.id, "user"),
                    lambda: UserMessage(user_message.display_text, self.message_container),
                )
            ephemeral = self._ephemeral_failures.get(run.id)
            limit_notice = (
                execution_limit_notice(ephemeral.trace, completed=False)
                if ephemeral is not None else self.store.load_execution_limit_notice(
                    run.id, completed=run.status == "completed",
                )
            )
            if ephemeral is not None:
                open_settings = (
                    self.open_settings
                    if failure_needs_settings(
                        ephemeral.failure_code,
                        ephemeral.failure_details or {},
                    )
                    else None
                )
                self._reuse_message(
                    (run.id, "ephemeral"),
                    lambda: RunStateMessage(
                        ephemeral.title,
                        "\n".join(filter(None, (limit_notice, ephemeral.detail))),
                        on_retry=(
                            lambda _checked=False, value=run.id: self.retry_ephemeral_run(
                                value
                            )
                        ),
                        on_open_trace=(
                            (
                                lambda _checked=False, value=ephemeral.trace: self.open_trace_events(
                                    value
                                )
                            )
                            if self.developer_mode
                            else None
                        ),
                        on_open_settings=open_settings,
                        parent=self.message_container,
                    )
                )
                continue
            if run.status == "completed" and run.final_message_id:
                final_message = by_id.get(run.final_message_id)
                if final_message is not None and final_message.display_text is not None:
                    claims = self.store.load_evidence(final_message.id)
                    answer = final_message.display_text
                    raw_content = final_message.api_message.get("content")
                    if (
                        isinstance(raw_content, str)
                        and not raw_content.lstrip().startswith("{")
                        and CITATION_MARKER.search(raw_content)
                    ):
                        answer = raw_content
                    self._reuse_message(
                        (final_message.id, "answer"),
                        lambda: AssistantMessage(
                            answer,
                            self._evidence_for_display(claims),
                            on_open_trace=(
                                (lambda _checked=False, value=run.id: self.open_trace(value))
                                if self.developer_mode
                                else None
                            ),
                            duration_seconds=run.duration_seconds,
                            notice=limit_notice,
                            reasoning=self.store.load_reasoning(run.id),
                            parent=self.message_container,
                        )
                    )
            elif run.status in {"failed", "cancelled"}:
                status = "已取消" if run.status == "cancelled" else "失败"
                detail = (
                    "本次回答已取消，可以重新发送问题。"
                    if run.status == "cancelled"
                    else (run.error or "回答没有完成，可以重试。")
                )
                retry_text = user_message.display_text if user_message else ""
                detail = "\n".join(filter(None, (limit_notice, detail)))
                open_settings = (
                    self.open_settings
                    if failure_needs_settings(
                        run.failure_code,
                        run.failure_details,
                    )
                    else None
                )
                self._reuse_message(
                    (run.id, "state"),
                    lambda: RunStateMessage(
                        status,
                        detail,
                        on_retry=(
                            (lambda _checked=False, value=run.id: self.retry_run(value))
                            if retry_text
                            else None
                        ),
                        on_open_trace=(
                            (lambda _checked=False, value=run.id: self.open_trace(value))
                            if self.developer_mode
                            else None
                        ),
                        on_open_settings=open_settings,
                        parent=self.message_container,
                    )
                )
        retained = {self._message_widgets[key] for key in self._visible_message_keys}
        for widget in previous_widgets:
            if widget not in retained:
                widget.hide()
                widget.deleteLater()
        self._message_widgets = {
            key: widget for key, widget in self._message_widgets.items()
            if key in self._visible_message_keys
        }
        self.message_layout.addStretch(1)
        self.message_scroll.end_update()

    def _append_live_reasoning(self) -> None:
        self._live_reasoning = ReasoningPanel(parent=self.message_container)
        position = max(0, self.message_layout.count() - 1)
        self.message_layout.insertWidget(position, self._live_reasoning)
        self._live_reasoning.hide()

    def send_message(self, text: str | None = None) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        content = (text if isinstance(text, str) else self.composer.toPlainText()).strip()
        if not content:
            return
        api_key = self._ready_api_key()
        if not api_key:
            return

        if self.current_conversation_id is None:
            conversation, started = self.store.start_new_conversation(self._new_subject_id, content)
            conversation_id = conversation.id
            history = ()
        else:
            conversation_id = self.current_conversation_id
            history = self.store.load_messages(conversation_id)
            started = self.store.start_run(conversation_id, content)
        self._start_worker(conversation_id, content, history, started.run_id, api_key)

    def _ready_api_key(self) -> str | None:
        try:
            ready = self.connection_manager.is_ready()
        except SettingsError as error:
            self._show_settings_prompt(str(error))
            return None
        except Exception:
            self._show_settings_prompt("无法读取模型连接设置。")
            return None
        if not ready:
            try:
                enabled = self.store.load_model_settings().settings.enabled
            except Exception:
                enabled = False
            if not enabled:
                self._show_settings_prompt("在线模型连接尚未启用。")
            else:
                self._show_settings_prompt("尚未保存 API Key。")
            return None
        try:
            api_key = self.connection_manager.load_api_key()
        except Exception:
            self._show_settings_prompt("无法读取已保存的 API Key。")
            return None
        if not api_key:
            self._show_settings_prompt("尚未保存 API Key。")
            return None
        return api_key

    def _show_settings_prompt(self, message: str) -> None:
        self.run_status.setText(
            f'{escape(message)} <a href="settings">打开设置</a>'
        )

    def retry_run(self, run_id: str, *, api_key: str | None = None) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        if api_key is None:
            api_key = self._ready_api_key()
        if not api_key:
            return
        run = self.store.get_run(run_id)
        messages = self.store.load_messages(run.conversation_id)
        user_message = next(
            (message for message in messages if message.id == run.user_message_id),
            None,
        )
        if user_message is None or not user_message.display_text:
            self.run_status.setText("原问题已经不存在，无法重试。")
            return
        history = tuple(
            message for message in messages if message.id != user_message.id
        )
        started = self.store.retry_run(run_id)
        self._start_worker(
            run.conversation_id,
            user_message.display_text,
            history,
            started.run_id,
            api_key,
            clear_composer=False,
        )

    def retry_ephemeral_run(self, run_id: str) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        failure = self._ephemeral_failures.get(run_id)
        if failure is None:
            return
        api_key = self._ready_api_key()
        if not api_key:
            return
        try:
            run = self.store.get_run(run_id)
            if run.status == "running":
                self.store.fail_run(
                    run_id,
                    failure.status,
                    failure.detail if failure.status != "cancelled" else None,
                    failure.trace,
                    summary_update=failure.summary_update,
                )
            self._ephemeral_failures.pop(run_id, None)
            self.retry_run(run_id, api_key=api_key)
            if self.active_run_id is None:
                self.render_conversation()
        except Exception:
            self._ephemeral_failures[run_id] = failure
            self.run_status.setText("本地保存仍不可用，暂时无法重试。")

    def _start_worker(
        self,
        conversation_id: str,
        content: str,
        history,
        run_id: str,
        api_key: str,
        *,
        clear_composer: bool = True,
    ) -> None:
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError("conversation does not exist")
        subject_id = conversation.subject_id
        stored_summary = self.store.load_summary(conversation_id)
        summary = (
            ConversationSummary(stored_summary.content, stored_summary.through_sequence)
            if stored_summary is not None
            else None
        )
        self.active_run_id = run_id
        self.active_conversation_id = conversation_id
        if clear_composer:
            self.composer.clear()
            self._drafts[self._draft_key()] = ""
        self.reload_conversations(select_id=conversation_id)
        self._append_live_reasoning()
        self.run_status.setText("处理中")
        self.send_button.setEnabled(False)
        self.cancel_button.show()
        self.conversation_tree.setEnabled(False)
        self.new_conversation_button.setEnabled(False)
        self.settings_button.setEnabled(False)
        self.developer_action.setEnabled(False)

        settings = self.store.load_model_settings().settings
        worker = self._worker_factory(
            self.paths,
            settings,
            api_key,
            history,
            {"role": "user", "content": content},
            summary,
            subject_id=subject_id,
        )
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.status_changed.connect(self.run_status.setText)
        worker.reasoning_delta.connect(self._on_reasoning_delta)
        worker.reasoning_reset.connect(self._on_reasoning_reset)
        worker.succeeded.connect(self._run_succeeded)
        worker.failed.connect(self._run_failed)
        worker.cancelled.connect(self._run_cancelled)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._worker_finished)
        self._worker = worker
        self._worker_thread = thread
        thread.start()

    @Slot(str)
    def _on_reasoning_delta(self, text: str) -> None:
        if self._live_reasoning is not None:
            self._live_reasoning.append_text(text)

    @Slot(int)
    def _on_reasoning_reset(self, length: int) -> None:
        if self._live_reasoning is not None:
            self._live_reasoning.reset_to(length)

    @Slot(object)
    def _run_succeeded(self, result: AgentTurnResult) -> None:
        run_id = self.active_run_id
        if run_id is None:
            return
        try:
            self.store.complete_run(
                run_id,
                result.api_messages,
                result.response,
                result.trace,
                message_metadata=result.message_metadata,
                summary_update=result.summary_update,
            )
        except Exception as error:
            logging.getLogger("mind_spark").exception(
                "completed answer could not be saved"
            )
            details = {
                "error_type": type(error).__name__,
                "message": "completed answer could not be saved",
                "cause": str(error),
            }
            failure_trace = (
                *result.trace,
                TraceEvent(
                    len(result.trace),
                    "error",
                    0,
                    {
                        "stage": "result_persistence",
                        "code": "unexpected_error",
                        "message": "completed answer could not be saved",
                        "details": details,
                    },
                ),
            )
            try:
                self.store.fail_run(
                    run_id,
                    "failed",
                    "回答已经生成，但无法保存到本地，可以重试。",
                    failure_trace,
                    summary_update=result.summary_update,
                )
            except Exception:
                logging.getLogger("mind_spark").exception(
                    "failed run state could not be saved"
                )
                self._ephemeral_failures[run_id] = _EphemeralFailure(
                    "failed",
                    "回答已经生成，但无法保存到本地，可以重试。",
                    tuple(failure_trace),
                    result.summary_update,
                    "unexpected_error",
                    details,
                )
            self._finish_run_ui("失败")
            return
        self._finish_run_ui("已完成")

    @Slot(str, object, object)
    def _run_failed(self, message: str, trace, summary_update) -> None:
        run_id = self.active_run_id
        if run_id is None:
            return
        failure_code, failure_details = _failure_metadata(trace)
        try:
            self.store.fail_run(
                run_id,
                "failed",
                message,
                trace,
                summary_update=summary_update,
            )
        except Exception:
            logging.getLogger("mind_spark").exception(
                "failed run state could not be saved"
            )
            self._ephemeral_failures[run_id] = _EphemeralFailure(
                "failed",
                message,
                tuple(trace),
                summary_update,
                failure_code,
                failure_details,
            )
        self._finish_run_ui("失败")

    @Slot(object, object)
    def _run_cancelled(self, trace, summary_update) -> None:
        run_id = self.active_run_id
        if run_id is None:
            return
        try:
            self.store.fail_run(
                run_id,
                "cancelled",
                None,
                trace,
                summary_update=summary_update,
            )
        except Exception:
            logging.getLogger("mind_spark").exception(
                "cancelled run state could not be saved"
            )
            self._ephemeral_failures[run_id] = _EphemeralFailure(
                "cancelled",
                "本次回答已取消，可以重新发送问题。",
                tuple(trace),
                summary_update,
            )
        self._finish_run_ui("已取消")

    def _finish_run_ui(self, status: str) -> None:
        conversation_id = self.active_conversation_id
        self.active_run_id = None
        self.active_conversation_id = None
        self._live_reasoning = None
        self.run_status.setText(status)
        self.cancel_button.hide()
        self.reload_conversations(select_id=conversation_id or self.current_conversation_id)

    def _worker_finished(self) -> None:
        thread = self._worker_thread
        self._worker_thread = None
        self._worker = None
        if self.active_run_id is None:
            self.send_button.setEnabled(True)
            self.conversation_tree.setEnabled(True)
            self.new_conversation_button.setEnabled(True)
            self.settings_button.setEnabled(True)
            self.developer_action.setEnabled(True)
        if thread is not None:
            thread.deleteLater()

    def cancel_active_run(self) -> None:
        if self._worker is not None:
            self.run_status.setText("正在取消……")
            self._worker.cancel()

    def open_trace(self, run_id: str) -> TraceDialog:
        return self.open_trace_events(self.store.load_trace(run_id))

    def open_trace_events(self, events) -> TraceDialog:
        dialog = TraceDialog(events, self)
        self._dialogs.append(dialog)
        dialog.finished.connect(lambda _value, item=dialog: self._forget_dialog(item))
        dialog.show()
        return dialog

    def open_settings(self) -> SettingsDialog | None:
        for existing in self._dialogs:
            if isinstance(existing, SettingsDialog):
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return existing
        try:
            dialog = SettingsDialog(self.store, self.connection_manager, self)
        except (SettingsError, OSError) as error:
            self._show_settings_prompt(str(error))
            return None
        self._dialogs.append(dialog)
        dialog.finished.connect(lambda _value, item=dialog: self._forget_dialog(item))
        dialog.show()
        return dialog

    def _forget_dialog(self, dialog: QDialog) -> None:
        if dialog in self._dialogs:
            self._dialogs.remove(dialog)

    def _show_conversation_menu(self, position: QPoint) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        item = self.conversation_tree.itemAt(position)
        conversation_id = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if conversation_id is None:
            return
        menu = QMenu(self)
        menu.setObjectName("conversationMenu")
        rename_action = menu.addAction("重命名")
        delete_action = menu.addAction("删除")
        selected = menu.exec(self.conversation_tree.viewport().mapToGlobal(position))
        menu.deleteLater()
        if selected is rename_action:
            self.rename_conversation(str(conversation_id))
        elif selected is delete_action:
            self.delete_conversation(str(conversation_id))

    def rename_conversation(self, conversation_id: str) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            return
        dialog = QInputDialog(self)
        dialog.setWindowTitle("重命名对话")
        dialog.setLabelText("对话名称")
        dialog.setTextValue(conversation.title)
        dialog.setOkButtonText("保存")
        dialog.setCancelButtonText("取消")
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        title = dialog.textValue().strip()
        dialog.deleteLater()
        if (not accepted or not title
                or self.active_run_id is not None or self._worker_thread is not None):
            return
        try:
            self.store.rename_conversation(conversation_id, title)
        except (KeyError, sqlite3.Error):
            logging.getLogger("mind_spark").exception("conversation rename failed")
            QMessageBox.warning(self, "未能重命名", "名称未保存，请重试。")
            return
        self.reload_conversations(refresh_content=False)

    def delete_conversation(self, conversation_id: str) -> None:
        if self.active_run_id is not None or self._worker_thread is not None:
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            return
        answer = QMessageBox.question(
            self,
            "删除对话",
            f"确定删除“{conversation.title}”吗？这会同时删除回答、依据和运行过程。",
        )
        if (answer != QMessageBox.StandardButton.Yes
                or self.active_run_id is not None or self._worker_thread is not None):
            return
        try:
            self.store.delete_conversation(conversation_id)
        except sqlite3.Error:
            logging.getLogger("mind_spark").exception("conversation deletion failed")
            QMessageBox.warning(self, "未能删除", "删除失败，请重试。")
            return
        self._drafts.pop(conversation_id, None)
        if conversation_id == self._rendered_conversation_id:
            self._clear_messages()
            self._rendered_conversation_id = None
        if conversation_id == self.current_conversation_id:
            self.show_welcome(remember_current=False)
            self.reload_conversations()
        else:
            self.reload_conversations(refresh_content=False)

    def open_reader(self, fragment: Mapping[str, Any]) -> SourceReaderLayer:
        if self._reader_layer is not None:
            self._reader_layer.close()
        scroll_position = self.message_scroll.verticalScrollBar().value()
        reader = SourceReaderLayer(self.paths, fragment, self.main_panel)
        reader.setGeometry(self.main_panel.rect())
        reader.closed.connect(lambda: self._restore_after_reader(scroll_position))
        self._reader_layer = reader
        reader.show()
        reader.raise_()
        return reader

    def _restore_after_reader(self, scroll_position: int) -> None:
        self._reader_layer = None
        self.message_scroll.verticalScrollBar().setValue(scroll_position)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._reader_layer is not None:
            self._reader_layer.setGeometry(self.main_panel.rect())

    def closeEvent(self, event) -> None:  # noqa: N802
        dialogs = tuple(self._dialogs)
        for dialog in dialogs:
            if isinstance(dialog, SettingsDialog) and not dialog.shutdown():
                self.run_status.setText("正在停止连接测试，请稍候再关闭。")
                event.ignore()
                return
        for dialog in dialogs:
            dialog.close()
        if self._worker is not None:
            self._worker.cancel()
        worker_thread = self._worker_thread
        if worker_thread is not None:
            if worker_thread.isRunning():
                worker_thread.quit()
                if not worker_thread.wait(5000):
                    self.run_status.setText("正在取消回答，请稍候再关闭。")
                    event.ignore()
                    return
            QCoreApplication.processEvents()
        if self.active_run_id is not None:
            try:
                self.store.fail_run(self.active_run_id, "cancelled", None, ())
            except Exception:
                logging.getLogger("mind_spark").exception(
                    "cancelled run state could not be saved while closing"
                )
            self.active_run_id = None
        if not self._store_closed:
            self.store.close()
            self._store_closed = True
        super().closeEvent(event)
