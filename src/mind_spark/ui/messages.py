"""Conversation message widgets and the developer Trace reader."""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.rules_inline import emphasis
from markdown_it.rules_inline.state_inline import StateInline

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeySequence,
    QPainter,
    QShortcut,
    QTextCursor,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mind_spark.ui.conversation_scroll import ConversationScrollArea
from mind_spark.agent.final_response import CITATION_MARKER
from mind_spark.agent.runner import TraceRecord
from mind_spark.storage.conversations import redact_authentication
from mind_spark.ui.evidence import EvidencePanel


class _TraceLineNumberArea(QWidget):
    """A visual gutter that never becomes part of copied Trace JSON."""

    def __init__(self, editor: "TraceCodeViewer") -> None:
        super().__init__(editor)
        self._editor = editor
        self.setObjectName("traceLineNumberArea")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._editor.paint_line_number_area(event)


class TraceCodeViewer(QPlainTextEdit):
    """Read-only fixed-width JSON viewer with an independent line gutter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("traceViewer")
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        fixed_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        fixed_font.setStyleHint(QFont.StyleHint.Monospace)
        fixed_font.setFixedPitch(True)
        self.setFont(fixed_font)
        self.line_number_area = _TraceLineNumberArea(self)
        self.blockCountChanged.connect(self._update_line_number_area_width)
        self.updateRequest.connect(self._update_line_number_area)
        self._update_line_number_area_width()

    def line_number_area_width(self) -> int:
        digits = len(str(max(1, self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_area_width(self, _block_count: int = 0) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(
                0,
                rect.y(),
                self.line_number_area.width(),
                rect.height(),
            )
        if rect.contains(self.viewport().rect()):
            self._update_line_number_area_width()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        contents = self.contentsRect()
        self.line_number_area.setGeometry(
            QRect(
                contents.left(),
                contents.top(),
                self.line_number_area_width(),
                contents.height(),
            )
        )

    def paint_line_number_area(self, event) -> None:
        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), QColor("#e5e0d7"))
        painter.setPen(QColor("#817a70"))

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = round(
            self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        )
        bottom = top + round(self.blockBoundingRect(block).height())
        line_height = self.fontMetrics().height()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(
                    0,
                    top,
                    self.line_number_area.width() - 6,
                    line_height,
                    Qt.AlignmentFlag.AlignRight,
                    str(block_number + 1),
                )
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            block_number += 1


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


class ContextCompressedMessage(QFrame):
    """A quiet, restorable marker placed where context was compressed."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("contextCompressedMessage")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addStretch(1)
        label = QLabel("上下文已压缩", self)
        label.setObjectName("subtleLabel")
        label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(label)
        layout.addStretch(1)


def _format_duration(seconds: float) -> str:
    rounded_seconds = math.floor(max(0.0, seconds) + 0.5)
    hours, remaining = divmod(rounded_seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    if hours:
        return f"用时 {hours} 小时 {minutes} 分钟 {seconds} 秒"
    if minutes:
        return f"用时 {minutes} 分钟 {seconds} 秒"
    return f"用时 {seconds} 秒"


class ReasoningPanel(QFrame):
    """Model-authored thinking text; tools and Checker output stay in Trace."""

    def __init__(
        self, text: str = "", *, expanded: bool = True,
        duration_seconds: float | None = None, parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reasoningPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 8)
        title = _format_duration(duration_seconds) if duration_seconds is not None else "思考过程"
        self.toggle: QToolButton | None = None
        if text or duration_seconds is None:
            self.toggle = QToolButton(self)
            self.toggle.setObjectName("reasoningToggle")
            self.toggle.setText(title)
            self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.toggle.setCheckable(True)
            self.toggle.setChecked(expanded)
            self.toggle.toggled.connect(self._set_expanded)
            layout.addWidget(self.toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        else:
            label = QLabel(title, self)
            label.setObjectName("subtleLabel")
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
        self.text_label = QLabel(text, self)
        self.text_label.setObjectName("reasoningText")
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self.text_label.setWordWrap(True)
        self.text_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.text_label)
        self._set_expanded(expanded)
        self.setVisible(bool(text) or duration_seconds is not None)

    def _set_expanded(self, expanded: bool) -> None:
        if self.toggle is not None:
            self.toggle.setArrowType(
                Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
            )
        self.text_label.setVisible(self.toggle is not None and expanded)

    def append_text(self, text: str) -> None:
        self.text_label.setText(self.text_label.text() + text)
        self.setVisible(bool(self.text_label.text()))

    def reset_to(self, length: int) -> None:
        self.text_label.setText(self.text_label.text()[:length])
        self.setVisible(bool(self.text_label.text()))


_CITATION_GROUP = re.compile(f"(?:{CITATION_MARKER.pattern})+")
# MarkdownIt escapes angle brackets in both text and attributes. Match each
# generated tag as a whole so its attribute values stay untouched.
_HTML_TAG_OR_CITATION = re.compile(rf"<[^>]*>|(?P<citation>{_CITATION_GROUP.pattern})")

# html=False: raw HTML and script-looking text in the model's own answer must
# render as literal, inert text, never be interpreted. Citations are inserted
# afterwards as trusted markup, not by relaxing this flag.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


def _cjk_emphasis(state: StateInline, silent: bool) -> bool:
    """Allow star emphasis beside CJK text/punctuation without rewriting text.

    CommonMark rejects ``**中文。**继续`` because of its punctuation boundary.
    Extend only that boundary, retaining the parser's escaping, code handling,
    delimiter pairing and underscore rules. This is the local CJK subset of
    https://github.com/tats-u/markdown-cjk-friendly/blob/main/specification.md.
    """
    start = state.pos
    first_delimiter = len(state.delimiters)
    if not emphasis.tokenize(state, silent):
        return False
    if state.src[start] != "*":
        return True

    before = state.src[start - 1] if start else " "
    after = state.src[state.pos] if state.pos < state.posMax else " "

    def is_cjk(character: str) -> bool:
        return (
            unicodedata.east_asian_width(character) in ("W", "F", "H")
            and unicodedata.category(character)[0] in "LNP"
        )

    cjk_before, cjk_after = is_cjk(before), is_cjk(after)
    for delimiter in state.delimiters[first_delimiter:]:
        delimiter.open |= not after.isspace() and (
            cjk_before or (cjk_after and unicodedata.category(after).startswith("P"))
        )
        delimiter.close |= not before.isspace() and (
            cjk_after or (cjk_before and unicodedata.category(before).startswith("P"))
        )
    return True


_MARKDOWN.inline.ruler.at("emphasis", _cjk_emphasis)

_ANSWER_PAGE_TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><style>
html, body {{ margin: 0; padding: 0; overflow: hidden; background: transparent; }}
body {{
  font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
  font-size: 14px; line-height: 1.48; color: #272521; overflow-wrap: anywhere;
}}
h1, h2, h3, h4, h5, h6 {{ font-weight: 600; margin: 16px 0 6px; }}
h1 {{ font-size: 19px; margin-top: 0; }}
h2 {{ font-size: 17px; }}
h3, h4, h5, h6 {{ font-size: 15px; }}
p {{ margin: 10px 0; }}
p:first-child {{ margin-top: 0; }}
p:last-child {{ margin-bottom: 0; }}
strong {{ font-weight: 600; }}
blockquote {{
  margin: 10px 0; padding: 10px 14px; background: #f7f3eb; color: #4f4a43;
  border-left: 3px solid #934b3e; border-radius: 0 6px 6px 0;
}}
blockquote p {{ margin: 4px 0; }}
ul, ol {{ margin: 10px 0; padding-left: 22px; }}
li {{ margin: 4px 0; }}
table {{ border-collapse: collapse; margin: 10px 0; }}
th, td {{ border: 1px solid #e7dfd3; padding: 5px 9px; text-align: start; }}
th {{ background: #f7f3eb; font-weight: 600; }}
code {{
  font-family: "Cascadia Mono", Consolas, "Courier New", monospace;
  font-size: 0.92em; background: #eee8de; padding: 1px 5px; border-radius: 4px;
}}
pre {{ background: #eee8de; padding: 10px 12px; border-radius: 8px; margin: 10px 0; overflow-x: auto; }}
pre code {{ background: transparent; padding: 0; }}
a {{ color: #934b3e; text-decoration: none; }}
sup.citation a {{
  color: #b5452c; text-decoration: none; font-weight: 600; font-size: 0.78em;
}}
</style></head><body>{body}</body></html>"""


def _citation_markup(numbers: Sequence[int]) -> str:
    """Trusted replacement for a run of ``[^frag_id]`` markers: real anchors."""

    parts = [
        f'<sup class="citation"><a href="evidence:{number}">{number}</a></sup>'
        for number in numbers
    ]
    return ", ".join(parts)


def _citation_plain(numbers: Sequence[int]) -> str:
    return ", ".join(str(number) for number in numbers)


def _render_answer(
    answer: str, fragment_numbers: Mapping[str, int],
) -> tuple[str, str]:
    """Return (page_html, plain_text) for an answer; never executes model text."""

    def replace_group(group: re.Match[str]) -> str:
        citation = group.group("citation")
        if citation is None:
            return group.group(0)
        numbers = [
            fragment_numbers[identifier]
            for identifier in CITATION_MARKER.findall(citation)
            if identifier in fragment_numbers
        ]
        return _citation_markup(numbers) if numbers else ""

    body = _HTML_TAG_OR_CITATION.sub(replace_group, _MARKDOWN.render(answer))
    page_html = _ANSWER_PAGE_TEMPLATE.format(body=body)

    def replace_group_plain(group: re.Match[str]) -> str:
        numbers = [
            fragment_numbers[identifier]
            for identifier in CITATION_MARKER.findall(group.group(0))
            if identifier in fragment_numbers
        ]
        return _citation_plain(numbers) if numbers else ""

    plain_text = _extract_plain_text(_MARKDOWN.parse(_CITATION_GROUP.sub(replace_group_plain, answer)))
    return page_html, plain_text


def _extract_plain_text(tokens: Sequence[Any]) -> str:
    """Approximate the reading-order plain text of parsed Markdown tokens."""

    lines: list[str] = []

    def inline_text(token: Any) -> str:
        pieces: list[str] = []
        for child in token.children or ():
            if child.type in ("text", "code_inline"):
                pieces.append(child.content)
            elif child.type in ("softbreak", "hardbreak"):
                pieces.append("\n")
        return "".join(pieces)

    for token in tokens:
        if token.type == "inline":
            lines.append(inline_text(token))
        elif token.type in ("fence", "code_block"):
            lines.append(token.content.rstrip("\n"))

    return "\n".join(line for line in lines if line != "") if lines else "\n".join(lines)


class _CitationPage(QWebEnginePage):
    """Blocks all navigation; a click on a citation link is reported, not followed."""

    citation_activated = Signal(QUrl)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # JavaScript stays on: measuring content height for auto-resize needs
        # page().runJavaScript(), which Qt silently drops when JS is disabled.
        # _render_answer() escapes raw HTML. The generated Markdown tags may
        # include links and images, and citations are inserted into text only.
        settings = self.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, False)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802
        # setHtml()'s own initial load is a navigation too, reported with a
        # different type; only an actual link click should ever be blocked.
        if nav_type != QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            return True
        if url.scheme() == "evidence":
            self.citation_activated.emit(url)
        return False


class _AnswerText(QWebEngineView):
    """Render Markdown at the document's full content height, via real CSS."""

    citation_activated = Signal(QUrl)

    def __init__(
        self, answer: str, fragment_numbers: Mapping[str, int], parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("answerText")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        page = _CitationPage(self)
        page.setBackgroundColor(QColor("#f6f2ea"))
        page.citation_activated.connect(self.citation_activated)
        self.setPage(page)
        page_html, self._plain_text = _render_answer(answer, fragment_numbers)
        self.setFixedHeight(1)
        page.loadFinished.connect(self._fit_height)
        # QWidget's resizeEvent runs BEFORE Chromium reflows. Querying there
        # can leave the old height indefinitely, until another window resize.
        # This signal arrives after the browser's content size actually changes.
        page.contentsSizeChanged.connect(self._fit_height)
        page.setHtml(page_html)

    def toPlainText(self) -> str:
        return self._plain_text

    def _fit_height(self, _size_or_ok: object = None) -> None:
        self.page().runJavaScript("document.body.scrollHeight", self._apply_height)

    def _apply_height(self, height: object) -> None:
        try:
            pixels = max(1, math.ceil(float(height)))
        except (TypeError, ValueError):
            return
        if pixels != self.height():
            self.setFixedHeight(pixels)


def configure_answer_rendering() -> None:
    """Use raster composition for this app's static HTML answer surfaces.

    Call before the first Quick/WebEngine view. GPU-backed answer textures
    left black areas during interactive resize on the Windows acceptance
    machine; the software comparison removed them without changing CSS.
    """
    QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags.split():
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{flags} --disable-gpu".strip()


def prepare_answer_renderer(parent: QWidget) -> None:
    """Initialize the first browser surface before its native window is shown.

    Adding the first WebEngine view to an already visible raster window can
    recreate that window to enable GPU composition, pausing the first click.
    This empty, local view is discarded; no conversation is loaded or cached.
    """
    bootstrap = _AnswerText("", {}, parent)
    bootstrap.hide()
    bootstrap.deleteLater()


class AssistantMessage(QFrame):
    def __init__(
        self,
        answer: str,
        evidence: Sequence[Mapping[str, Any]] = (),
        *,
        on_open_reader: Callable[[dict[str, Any]], object] | None = None,
        on_open_trace: Callable[[], object] | None = None,
        reasoning: str = "",
        duration_seconds: float | None = None,
        notice: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("assistantMessage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        if notice:
            notice_label = QLabel(notice, self)
            notice_label.setObjectName("subtleLabel")
            notice_label.setWordWrap(True)
            layout.addWidget(notice_label)
        self.reasoning_panel: ReasoningPanel | None = None
        if reasoning or duration_seconds is not None:
            self.reasoning_panel = ReasoningPanel(
                reasoning, expanded=False, duration_seconds=duration_seconds, parent=self,
            )
            layout.addWidget(self.reasoning_panel)
        self.evidence_panel = EvidencePanel(
            evidence,
            on_open_reader=on_open_reader,
            parent=self,
        )

        self._citation_targets = {
            str(number): identifier
            for identifier, number in self.evidence_panel.fragment_numbers.items()
        }
        self.answer_label = _AnswerText(
            answer, self.evidence_panel.fragment_numbers, self,
        )
        self.answer_label.citation_activated.connect(self._open_citation)
        layout.addWidget(self.answer_label)
        layout.addWidget(self.evidence_panel)
        self.trace_button: QPushButton | None = None
        if on_open_trace is not None:
            self.trace_button = QPushButton("查看运行过程", self)
            self.trace_button.setObjectName("traceButton")
            self.trace_button.clicked.connect(on_open_trace)
            layout.addWidget(self.trace_button, alignment=Qt.AlignmentFlag.AlignLeft)

    def visible_text(self) -> str:
        """Return ordinary answer text; internal evidence IDs are never included."""

        return self.answer_label.toPlainText()

    def _open_citation(self, url) -> None:
        if url.scheme() != "evidence":
            return
        identifier = self._citation_targets.get(url.path())
        if identifier is None:
            return
        card = self.evidence_panel.open_fragment(identifier)
        if card is None:
            return
        ancestor = self.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, QScrollArea):
                def position_card(scroll=ancestor, target=card) -> None:
                    top = target.mapTo(scroll.widget(), QPoint(0, 0)).y()
                    position = max(0, top - 12)
                    if isinstance(scroll, ConversationScrollArea):
                        scroll.scroll_to_position(position)
                    else:
                        scroll.verticalScrollBar().setValue(position)

                QTimer.singleShot(0, self, position_card)
                break
            ancestor = ancestor.parentWidget()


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
        events: Sequence[TraceRecord],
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

        self.search_bar = QWidget(self)
        search_layout = QHBoxLayout(self.search_bar)
        search_layout.setContentsMargins(0, 0, 0, 0)
        self.search_edit = QLineEdit(self.search_bar)
        self.search_edit.setObjectName("traceSearch")
        self.search_edit.setPlaceholderText("查找当前运行过程")
        self.find_previous_button = QPushButton("上一个", self.search_bar)
        self.find_next_button = QPushButton("下一个", self.search_bar)
        search_layout.addWidget(self.search_edit, 1)
        search_layout.addWidget(self.find_previous_button)
        search_layout.addWidget(self.find_next_button)
        self.search_bar.hide()
        layout.addWidget(self.search_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.step_list = QListWidget(splitter)
        self.step_list.setObjectName("traceStepList")
        self.step_list.setMinimumWidth(250)
        self.viewer = TraceCodeViewer(self)
        splitter.addWidget(self.step_list)
        splitter.addWidget(self.viewer)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        self._payloads: list[str] = []
        for position, event in enumerate(events, start=1):
            payload = deepcopy(redact_authentication(event.payload))
            label = f"{position}. {event.kind}"
            if event.duration_seconds is not None:
                label += f" · {event.duration_seconds:.1f} 秒"
            self.step_list.addItem(label)
            self._payloads.append(
                json.dumps(payload, ensure_ascii=False, indent=2)
            )

        self.step_list.currentRowChanged.connect(self._show_event)
        self.find_next_button.clicked.connect(lambda: self._find(True))
        self.find_previous_button.clicked.connect(lambda: self._find(False))
        self.search_edit.returnPressed.connect(lambda: self._find(True))
        self.find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.find_shortcut.activated.connect(self._show_search)
        if self._payloads:
            self.step_list.setCurrentRow(0)
        else:
            self.viewer.setPlainText("本次运行没有可显示的事件。")

    def _show_event(self, row: int) -> None:
        if 0 <= row < len(self._payloads):
            self.viewer.setPlainText(self._payloads[row])

    def _show_search(self) -> None:
        self.search_bar.show()
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _find(self, forward: bool) -> None:
        term = self.search_edit.text()
        if not term or not self._payloads:
            return
        needle = term.casefold()
        matches: list[tuple[int, int]] = []
        for row, payload in enumerate(self._payloads):
            haystack = payload.casefold()
            start = 0
            while True:
                position = haystack.find(needle, start)
                if position < 0:
                    break
                matches.append((row, position))
                start = position + max(1, len(needle))
        if not matches:
            return

        current_row = max(0, self.step_list.currentRow())
        cursor = self.viewer.textCursor()
        if forward:
            boundary = cursor.selectionEnd()
            candidates = [
                match
                for match in matches
                if match[0] > current_row
                or (match[0] == current_row and match[1] >= boundary)
            ]
            row, position = candidates[0] if candidates else matches[0]
        else:
            boundary = cursor.selectionStart()
            candidates = [
                match
                for match in matches
                if match[0] < current_row
                or (match[0] == current_row and match[1] < boundary)
            ]
            row, position = candidates[-1] if candidates else matches[-1]

        self.step_list.setCurrentRow(row)
        cursor = self.viewer.textCursor()
        cursor.setPosition(position)
        cursor.setPosition(position + len(term), QTextCursor.MoveMode.KeepAnchor)
        self.viewer.setTextCursor(cursor)
        self.viewer.ensureCursorVisible()
