"""Conversation message widgets and the developer Trace reader."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from persona_atlas.agent.runner import TraceEvent
from persona_atlas.storage.conversations import redact_authentication
from persona_atlas.ui.evidence import EvidencePanel


class UserMessage(QFrame):
    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("userMessage")
        layout = QVBoxLayout(self)
        label = QLabel(text, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)


class AssistantMessage(QFrame):
    def __init__(
        self,
        answer: str,
        evidence: Sequence[Mapping[str, Any]] = (),
        *,
        on_open_reader: Callable[[dict[str, Any]], object] | None = None,
        on_open_trace: Callable[[], object] | None = None,
        temporary: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("assistantMessage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.answer_label = QLabel(answer, self)
        self.answer_label.setTextFormat(Qt.TextFormat.PlainText)
        self.answer_label.setObjectName("temporaryAnswer" if temporary else "answerText")
        self.answer_label.setWordWrap(True)
        self.answer_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.answer_label)
        self.evidence_panel = EvidencePanel(
            evidence,
            on_open_reader=on_open_reader,
            parent=self,
        )
        layout.addWidget(self.evidence_panel)
        self.trace_button: QPushButton | None = None
        if on_open_trace is not None:
            self.trace_button = QPushButton("查看运行过程", self)
            self.trace_button.setObjectName("traceButton")
            self.trace_button.clicked.connect(on_open_trace)
            layout.addWidget(self.trace_button, alignment=Qt.AlignmentFlag.AlignLeft)

    def append_text(self, text: str) -> None:
        self.answer_label.setText(self.answer_label.text() + text)

    def reset_text(self) -> None:
        self.answer_label.clear()

    def visible_text(self) -> str:
        """Return ordinary answer text; internal evidence IDs are never included."""

        return self.answer_label.text()


class RunStateMessage(QFrame):
    def __init__(
        self,
        status: str,
        detail: str = "",
        *,
        on_retry: Callable[[], object] | None = None,
        on_open_trace: Callable[[], object] | None = None,
        on_open_settings: Callable[[], object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("runStateMessage")
        layout = QVBoxLayout(self)
        status_label = QLabel(status, self)
        status_label.setTextFormat(Qt.TextFormat.PlainText)
        status_label.setObjectName("runStateTitle")
        layout.addWidget(status_label)
        if detail:
            detail_label = QLabel(detail, self)
            detail_label.setTextFormat(Qt.TextFormat.PlainText)
            detail_label.setWordWrap(True)
            layout.addWidget(detail_label)
        actions = QHBoxLayout()
        self.settings_link: QLabel | None = None
        if on_open_settings is not None:
            self.settings_link = QLabel('<a href="settings">打开设置</a>', self)
            self.settings_link.setTextFormat(Qt.TextFormat.RichText)
            self.settings_link.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction
            )
            self.settings_link.setOpenExternalLinks(False)
            self.settings_link.linkActivated.connect(
                lambda _target: on_open_settings()
            )
            actions.addWidget(self.settings_link)
        self.retry_button: QPushButton | None = None
        if on_retry is not None:
            self.retry_button = QPushButton("重试", self)
            self.retry_button.clicked.connect(on_retry)
            actions.addWidget(self.retry_button)
        self.trace_button: QPushButton | None = None
        if on_open_trace is not None:
            self.trace_button = QPushButton("查看运行过程", self)
            self.trace_button.setObjectName("traceButton")
            self.trace_button.clicked.connect(on_open_trace)
            actions.addWidget(self.trace_button)
        actions.addStretch(1)
        layout.addLayout(actions)


class TraceDialog(QDialog):
    """Developer-only view of the recorded Agent interaction."""

    def __init__(
        self,
        events: Sequence[TraceEvent],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("traceDialog")
        self.setWindowTitle("Agent 运行过程")
        self.resize(860, 660)
        layout = QVBoxLayout(self)
        notice = QLabel("开发者视图：按实际发生顺序显示模型、工具和程序事件。", self)
        notice.setObjectName("subtleLabel")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.viewer = QTextEdit(self)
        self.viewer.setObjectName("traceViewer")
        self.viewer.setReadOnly(True)
        rendered: list[str] = []
        for position, event in enumerate(events, start=1):
            payload = deepcopy(redact_authentication(event.payload))
            if "usage" in payload and payload["usage"] is None:
                payload["usage"] = "供应商未提供"
            elif isinstance(payload.get("usage"), dict):
                for field in (
                    "prompt_cache_hit_tokens",
                    "prompt_cache_miss_tokens",
                ):
                    if payload["usage"].get(field) is None:
                        payload["usage"][field] = "供应商未提供"
            rendered.append(
                f"{position}. {event.kind} · {event.elapsed_ms} ms\n"
                + json.dumps(payload, ensure_ascii=False, indent=2)
            )
        self.viewer.setPlainText("\n\n".join(rendered) or "本次运行没有可显示的事件。")
        layout.addWidget(self.viewer)
