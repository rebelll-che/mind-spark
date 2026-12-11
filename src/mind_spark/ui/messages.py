"""Conversation message widgets and the native 5-color mineral ink Trace view."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
import json
import math
import os
import re
from typing import Any
import unicodedata

from markdown_it import MarkdownIt
from markdown_it.rules_inline import emphasis
from markdown_it.rules_inline.state_inline import StateInline

from PySide6.QtCore import QPoint, QRectF, QSize, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QKeySequence,
    QPainter,
    QPen,
    QShortcut,
    QTextCursor,
)
from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mind_spark.ui.conversation_scroll import ConversationScrollArea
from mind_spark.ui.evidence import EvidencePanel
from mind_spark.ui.icons import flash_copy_button, rotated_icon, ui_icon
from mind_spark.ui.style import (
    TRACE_KIND_COLORS,
    ElidingLabel,
    animations_enabled,
    mono_font,
    repolish,
    ui_font,
)


CITATION_MARKER = re.compile(r"\[\^(frag_[0-9a-f]{16})\]")
_SECRET_FIELD_NAMES = {
    "authorization",
    "api_key",
    "apikey",
    "api-key",
    "access_token",
    "access-token",
    "credentials",
}


def _redact_authentication(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if str(key).casefold() in _SECRET_FIELD_NAMES
                else _redact_authentication(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_authentication(item) for item in value]
    return value


class UserMessage(QFrame):
    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        self._bubble = QFrame(self)
        self._bubble.setObjectName("userMessage")
        bubble_layout = QVBoxLayout(self._bubble)
        bubble_layout.setContentsMargins(16, 10, 16, 10)
        self._label = QLabel(text, self._bubble)
        self._label.setFont(ui_font(14))
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setWordWrap(True)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_layout.addWidget(self._label)
        layout.addWidget(self._bubble)
        self._sync_bubble_width(580)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().sizeHint().height())

    def _sync_bubble_width(self, available_width: int) -> None:
        maximum = min(560, max(160, round(available_width * 0.78)))
        metrics = self._label.fontMetrics()
        natural_width = max(
            (metrics.horizontalAdvance(line) for line in self._label.text().splitlines()),
            default=0,
        )
        padding = self._bubble.layout().contentsMargins()
        target = min(maximum, natural_width + padding.left() + padding.right() + 8)
        inner = max(80, target - padding.left() - padding.right())
        self._label.setFixedWidth(inner)
        self._bubble.setFixedWidth(target)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._sync_bubble_width(event.size().width())
        super().resizeEvent(event)


class ContextCompressedMessage(QFrame):
    """Quiet hairline summary divider matching prototype_v2.html .summary-line."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("contextCompressedMessage")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 10)
        layout.setSpacing(10)
        left_rule = QFrame(self)
        left_rule.setObjectName("horizontalRule")
        left_rule.setFixedHeight(1)
        layout.addWidget(left_rule, 1)
        label = QLabel("已整理较早的对话上下文", self)
        label.setObjectName("metaLabel")
        label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(label)
        right_rule = QFrame(self)
        right_rule.setObjectName("horizontalRule")
        right_rule.setFixedHeight(1)
        layout.addWidget(right_rule, 1)


def _format_short_duration(seconds: float) -> str:
    rounded_seconds = math.floor(max(0.0, seconds) + 0.5)
    hours, remaining = divmod(rounded_seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分钟 {seconds} 秒"
    if minutes:
        return f"{minutes} 分钟 {seconds} 秒"
    return f"{seconds} 秒"


def _format_duration(seconds: float) -> str:
    return f"用时 {_format_short_duration(seconds)}"


class ReasoningPanel(QFrame):
    """Model-authored thinking text; tools and Checker output stay in Trace."""

    def __init__(
        self,
        text: str = "",
        *,
        expanded: bool = True,
        duration_seconds: float | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reasoningPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 4)
        layout.setSpacing(4)
        if text and duration_seconds is not None:
            title = f"思考过程 · {_format_short_duration(duration_seconds)}"
        elif duration_seconds is not None:
            title = _format_duration(duration_seconds)
        else:
            title = "思考过程"
        self.toggle: QToolButton | None = None
        if text or duration_seconds is None:
            self.toggle = QToolButton(self)
            self.toggle.setObjectName("reasoningToggle")
            self.toggle.setText(title)
            self.toggle.setIconSize(QSize(13, 13))
            self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.toggle.setCheckable(True)
            self.toggle.setChecked(expanded)
            self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            self.toggle.toggled.connect(self._set_expanded)
            layout.addWidget(self.toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        else:
            label = QLabel(title, self)
            label.setObjectName("metaLabel")
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
        self.text_label = QLabel(text, self)
        self.text_label.setObjectName("reasoningText")
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self.text_label.setWordWrap(True)
        self.text_label.setMaximumWidth(680)
        self.text_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.text_label)
        self._set_expanded(expanded)
        self.setVisible(bool(text) or duration_seconds is not None)

    def _set_expanded(self, expanded: bool) -> None:
        if self.toggle is not None:
            self.toggle.setIcon(
                ui_icon("down" if expanded else "chevron-right", "#8C8378")
            )
        self.text_label.setVisible(self.toggle is not None and expanded)

    def append_text(self, text: str) -> None:
        self.text_label.setText(self.text_label.text() + text)
        self.setVisible(bool(self.text_label.text()))

    def reset_to(self, length: int) -> None:
        self.text_label.setText(self.text_label.text()[:length])
        self.setVisible(bool(self.text_label.text()))


_CITATION_GROUP = re.compile(f"(?:{CITATION_MARKER.pattern})+")
_HTML_TAG_OR_CITATION = re.compile(
    rf"<[^>]*>|(?P<tail>[\u4e00-\u9fff，。！？；：「」『』（）]{{0,3}})(?P<citation>{_CITATION_GROUP.pattern})"
)

# html=False: raw HTML and script-looking text in the model's own answer must
# render as literal, inert text, never be interpreted. Citations are inserted
# afterwards as trusted markup, not by relaxing this flag.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


def _cjk_emphasis(state: StateInline, silent: bool) -> bool:
    """Allow star emphasis beside CJK text/punctuation without rewriting text."""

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
*, *::before, *::after {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; overflow: hidden; background: transparent; }}
body {{
  padding-right: 1px;
  font-family: "Segoe UI Variable Text", "Segoe UI", -apple-system, BlinkMacSystemFont, "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
  font-size: 14.5px; line-height: 1.76; color: #221E1A; overflow-wrap: anywhere;
  -webkit-font-smoothing: antialiased;
}}
::selection {{ background: rgba(125, 91, 56, 0.22); color: #221E1A; }}
h1, h2, h3, h4, h5, h6 {{ font-weight: 650; margin: 18px 0 8px; letter-spacing: -0.015em; color: #221E1A; }}
h1 {{ font-size: 21px; line-height: 1.42; margin: 0 0 12px; }}
h2 {{ font-size: 17.5px; }}
h3, h4, h5, h6 {{ font-size: 15.5px; margin-top: 16px; }}
body > :first-child {{ margin-top: 0 !important; }}
body > :last-child {{ margin-bottom: 0 !important; }}
p {{ margin: 10px 0; }}
strong {{ font-weight: 650; color: #221E1A; }}
blockquote {{
  margin: 14px 0; padding: 6px 0 6px 15px; background: transparent; color: #544D44;
  border-left: 2.5px solid #7D5B38; font-size: 14px; line-height: 1.72;
}}
blockquote p {{ margin: 4px 0; }}
ul, ol {{ margin: 10px 0; padding-left: 1.38em; }}
li {{ margin: 4px 0; }}
.table-scroll {{
  max-width: 100%; overflow-x: auto; margin: 14px 0;
  border: 1px solid rgba(34, 30, 26, 0.13); border-radius: 10px;
}}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; text-align: left; }}
th, td {{ border-bottom: 1px solid rgba(34, 30, 26, 0.10); padding: 8px 13px; text-align: start; min-width: 6rem; }}
tr:last-child td {{ border-bottom: none; }}
th {{ background: rgba(34, 30, 26, 0.04); font-weight: 600; color: #4A433B; }}
code {{
  font-family: "Cascadia Mono", Consolas, "Courier New", monospace;
  font-size: 12.5px; background: #EAE5DB; padding: 1.5px 5px; border-radius: 5px;
}}
pre {{
  background: #F4F1EA; border: 1px solid rgba(34, 30, 26, 0.12); padding: 12px 14px;
  border-radius: 8px; margin: 12px 0; overflow-x: auto;
}}
pre code {{ background: transparent; padding: 0; }}
a {{ color: #3C3630; text-decoration: underline; text-underline-offset: 2px; }}
.citation-inline {{ white-space: nowrap; }}
span.citation {{
  display: inline-block; vertical-align: super; line-height: 1; margin: 0 2px;
}}
span.citation a {{
  box-sizing: border-box;
  font-family: "Cascadia Mono", Consolas, monospace;
  display: inline-flex; width: auto; min-width: 18px; height: 18px;
  padding: 0 3.5px; flex-shrink: 0; align-items: center; justify-content: center;
  border-radius: 5px;
  color: #73512E; background: rgba(125, 91, 56, 0.14); border: 1px solid rgba(125, 91, 56, 0.34);
  text-decoration: none; font-weight: 700; font-size: 10.5px; line-height: 1;
  font-variant-numeric: tabular-nums;
  outline: none;
  transition: background 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}}
span.citation a:hover, span.citation a:focus-visible {{
  background: rgba(125, 91, 56, 0.24); border-color: rgba(125, 91, 56, 0.50); color: #5E4022;
}}
span.citation a:focus-visible {{
  outline: 2px solid #3C3630; outline-offset: 1px;
}}
span.citation a.is-active {{
  background: #7D5B38; border-color: #7D5B38; color: #FFFFFF;
}}
</style></head><body>{body}</body></html>"""


def _citation_markup(numbers: Sequence[int]) -> str:
    return "".join(
        f'<span class="citation"><a href="evidence:{number}">{number}</a></span>'
        for number in numbers
    )


def _citation_plain(numbers: Sequence[int]) -> str:
    return ", ".join(str(number) for number in numbers)


def _render_answer(
    answer: str,
    fragment_numbers: Mapping[str, int],
) -> tuple[str, str]:
    """Return (page_html, plain_text) for an answer; never executes model text."""

    def replace_group(group: re.Match[str]) -> str:
        citation = group.group("citation")
        if citation is None:
            return group.group(0)
        tail = group.group("tail") or ""
        numbers = [
            fragment_numbers[identifier]
            for identifier in CITATION_MARKER.findall(citation)
            if identifier in fragment_numbers
        ]
        if not numbers:
            return tail
        badges = _citation_markup(numbers)
        return f'<span class="citation-inline">{tail}{badges}</span>' if tail else badges

    rendered = _MARKDOWN.render(answer)
    rendered = rendered.replace("<table>", '<div class="table-scroll"><table>').replace(
        "</table>", "</table></div>"
    )
    body = _HTML_TAG_OR_CITATION.sub(replace_group, rendered)
    page_html = _ANSWER_PAGE_TEMPLATE.format(body=body)

    def replace_group_plain(group: re.Match[str]) -> str:
        numbers = [
            fragment_numbers[identifier]
            for identifier in CITATION_MARKER.findall(group.group(0))
            if identifier in fragment_numbers
        ]
        return _citation_plain(numbers) if numbers else ""

    plain_text = _extract_plain_text(
        _MARKDOWN.parse(_CITATION_GROUP.sub(replace_group_plain, answer))
    )
    return page_html, plain_text


def _extract_plain_text(tokens: Sequence[Any]) -> str:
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
        settings = self.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, False)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802
        if nav_type != QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            return True
        if url.scheme() == "evidence":
            self.citation_activated.emit(url)
        return False


class _AnswerText(QWebEngineView):
    """Render Markdown at the document's full content height, via real CSS."""

    citation_activated = Signal(QUrl)
    citation_hovered = Signal(int, QPoint)
    initial_load_failed = Signal()

    def __init__(
        self,
        answer: str,
        fragment_numbers: Mapping[str, int],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("answerText")
        self.block_offsets: tuple[int, ...] = ()
        self._selected_citation: int | None = None
        self._initial_load_done = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        page = _CitationPage(self)
        page.setBackgroundColor(QColor("#FAF8F4"))
        page.citation_activated.connect(self.citation_activated)
        page.linkHovered.connect(self._on_link_hovered)
        self.setPage(page)
        self.answer_html, self._plain_text = _render_answer(answer, fragment_numbers)
        self.setFixedHeight(1)
        page.loadFinished.connect(self._on_loaded)
        page.contentsSizeChanged.connect(self._fit_height)
        page.setHtml(self.answer_html)

    def _on_link_hovered(self, url: str) -> None:
        if url.startswith("evidence:"):
            raw = url.split(":", 1)[1]
            if raw.isdigit():
                self.citation_hovered.emit(int(raw), QCursor.pos())
                return
        self.citation_hovered.emit(0, QPoint())

    def toPlainText(self) -> str:
        return self._plain_text

    def set_selected_citation(self, number: int | None) -> None:
        self._selected_citation = number
        self._sync_selected_citation()

    def _sync_selected_citation(self) -> None:
        target = (
            f"evidence:{self._selected_citation}"
            if self._selected_citation is not None and self._selected_citation > 0
            else ""
        )
        self.page().runJavaScript(
            f"for (const el of document.querySelectorAll('span.citation a')) "
            f"el.classList.toggle('is-active', el.getAttribute('href') === {json.dumps(target)});"
        )

    def _on_loaded(self, ok: bool) -> None:
        if self._initial_load_done:
            return
        self._initial_load_done = True
        if not ok:
            self.initial_load_failed.emit()
            return
        self._fit_height(ok)
        if self._selected_citation is not None:
            self._sync_selected_citation()

    def _fit_height(self, _size_or_ok: object = None) -> None:
        self.page().runJavaScript(
            "JSON.stringify([document.body.scrollHeight, Array.from(document.body.children, "
            "element => Math.round(element.getBoundingClientRect().top))])",
            self._apply_layout,
        )

    def _apply_layout(self, geometry: object) -> None:
        if not isinstance(geometry, str) or not geometry:
            return
        height, blocks = json.loads(geometry)
        new_offsets = tuple(blocks)
        changed = new_offsets != self.block_offsets
        self.block_offsets = new_offsets
        self._apply_height(height)
        if changed:
            ancestor = self.parentWidget()
            while ancestor is not None:
                if isinstance(ancestor, ConversationScrollArea):
                    ancestor.answer_reflowed()
                    break
                ancestor = ancestor.parentWidget()

    def _apply_height(self, height: object) -> None:
        try:
            pixels = max(1, math.ceil(float(height)))
        except (TypeError, ValueError):
            return
        if pixels != self.height():
            self.setFixedHeight(pixels)


def configure_answer_rendering() -> None:
    """Use raster composition for this app's static HTML answer surfaces."""

    QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags.split():
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{flags} --disable-gpu".strip()


def prepare_answer_renderer(parent: QWidget) -> None:
    """Initialize the first browser surface before its native window is shown."""

    bootstrap = _AnswerText("", {}, parent)
    bootstrap.hide()
    bootstrap.deleteLater()


class AssistantMessage(QFrame):
    def __init__(
        self,
        answer: str,
        evidence: Sequence[Mapping[str, Any]] = (),
        *,
        on_open_sources: Callable[[int | None, QWidget], object] | None = None,
        on_open_trace: Callable[[], object] | None = None,
        on_copy: Callable[[str], object] | None = None,
        on_hover_citation: Callable[[int, Mapping[str, Any] | None, QPoint], object] | None = None,
        reasoning: str = "",
        duration_seconds: float | None = None,
        notice: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("assistantMessage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._on_open_sources = on_open_sources
        self._on_copy = on_copy
        self._on_hover_citation = on_hover_citation

        if notice:
            notice_label = QLabel(notice, self)
            notice_label.setObjectName("subtleLabel")
            notice_label.setWordWrap(True)
            layout.addWidget(notice_label)

        self.reasoning_panel: ReasoningPanel | None = None
        if reasoning or duration_seconds is not None:
            self.reasoning_panel = ReasoningPanel(
                reasoning,
                expanded=False,
                duration_seconds=duration_seconds,
                parent=self,
            )
            layout.addWidget(self.reasoning_panel)

        self.evidence_panel = EvidencePanel(
            evidence,
            on_open_sources=on_open_sources,
            parent=self,
        )
        self._citation_targets = {
            str(number): identifier
            for identifier, number in self.evidence_panel.fragment_numbers.items()
        }
        self.answer_label = _AnswerText(
            answer,
            self.evidence_panel.fragment_numbers,
            self,
        )
        self.answer_label.citation_activated.connect(self._open_citation)
        self.answer_label.citation_hovered.connect(self._hover_citation)
        layout.addWidget(self.answer_label)
        self._answer_fallback: QTextBrowser | None = None
        self.answer_label.initial_load_failed.connect(
            lambda: self._use_fallback_on_failure(False),
        )
        self.answer_label.renderProcessTerminated.connect(
            lambda *_args: self._use_fallback_on_failure(False),
        )

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(6)
        if self.evidence_panel.toggle_button is not None:
            actions.addWidget(self.evidence_panel)

        self.copy_button = QPushButton(ui_icon("copy", "#5C554C"), "", self)
        self.copy_button.setObjectName("iconButton")
        self.copy_button.setIconSize(QSize(15, 15))
        self.copy_button.setFixedSize(30, 30)
        self.copy_button.setAccessibleName("复制回答")
        self.copy_button.setToolTip("复制回答")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._copy_answer)
        actions.addWidget(self.copy_button)

        self.trace_button: QPushButton | None = None
        if on_open_trace is not None:
            self.trace_button = QPushButton(ui_icon("pulse", "#5C554C"), "", self)
            self.trace_button.setObjectName("iconButton")
            self.trace_button.setIconSize(QSize(15, 15))
            self.trace_button.setFixedSize(30, 30)
            self.trace_button.setAccessibleName("运行详情")
            self.trace_button.setToolTip("运行诊断 (Trace)")
            self.trace_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.trace_button.clicked.connect(on_open_trace)
            actions.addWidget(self.trace_button)
        actions.addStretch(1)
        layout.addLayout(actions)

    def _copy_answer(self) -> None:
        text = self.visible_text()
        QApplication.clipboard().setText(text)
        flash_copy_button(self.copy_button)
        if self._on_copy is not None:
            self._on_copy(text)

    def set_selected_citation(self, number: int | None) -> None:
        self.answer_label.set_selected_citation(number)

    def set_sources_active(self, active: bool) -> None:
        self.evidence_panel.set_active(active)

    def set_actions_enabled(self, enabled: bool) -> None:
        if self.trace_button is not None:
            self.trace_button.setEnabled(enabled)

    def visible_text(self) -> str:
        """Return ordinary answer text; internal evidence IDs are never included."""

        return self.answer_label.toPlainText()

    def _use_fallback_on_failure(self, ok: bool) -> None:
        if ok or self._answer_fallback is not None:
            return
        browser = QTextBrowser(self)
        browser.setObjectName("answerFallback")
        browser.setOpenLinks(False)
        browser.setOpenExternalLinks(False)
        browser.setFrameShape(QFrame.Shape.NoFrame)
        browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.document().setDefaultFont(ui_font(14))
        browser.document().setDocumentMargin(0)
        document_layout = browser.document().documentLayout()
        document_layout.documentSizeChanged.connect(
            lambda size: browser.setFixedHeight(max(1, math.ceil(size.height()) + 4)),
        )
        fallback_html = re.sub(
            r'<span class="citation"><a href="evidence:(\d+)">(\d+)</a></span>',
            r'&nbsp;<a href="evidence:\1" style="color:#7D5B38;font-weight:700;text-decoration:none;">[\2]</a>',
            self.answer_label.answer_html,
        )
        browser.setHtml(fallback_html)
        browser.anchorClicked.connect(self._open_citation)
        self.layout().replaceWidget(self.answer_label, browser)
        self.answer_label.hide()
        self._answer_fallback = browser

    def _hover_citation(self, number: int, global_pos: QPoint) -> None:
        if self._on_hover_citation is None:
            return
        if 1 <= number <= len(self.evidence_panel.fragments):
            self._on_hover_citation(number, self.evidence_panel.fragments[number - 1], global_pos)
        else:
            self._on_hover_citation(0, None, QPoint())

    def _open_citation(self, url: QUrl) -> None:
        if url.scheme() != "evidence":
            return
        identifier = self._citation_targets.get(url.path())
        if identifier is None:
            return
        if self._on_open_sources is not None:
            self._on_open_sources(int(url.path()), self._answer_fallback or self.answer_label)


class RunProgressCard(QFrame):
    """In-thread live progress card with smoothly rotating spark emblem."""

    def __init__(
        self,
        title: str = "正在处理…",
        detail: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("runProgressCard")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 16, 10)
        layout.setSpacing(4)
        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(7)
        self._icon_label = QLabel(self)
        self._icon_label.setFixedSize(16, 16)
        self._angle = 0.0
        self._icon_label.setPixmap(ui_icon("spark", "#3C3630").pixmap(QSize(16, 16)))
        heading.addWidget(self._icon_label)

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("runProgressTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        heading.addWidget(self.title_label)
        heading.addStretch(1)
        layout.addLayout(heading)

        self.detail_label = QLabel(detail, self)
        self.detail_label.setObjectName("subtleLabel")
        self.detail_label.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_label.setWordWrap(len(detail) > 36 or "\n" in detail)
        self.detail_label.setVisible(bool(detail))
        layout.addWidget(self.detail_label)

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(55)
        self._spin_timer.timeout.connect(self._tick_spin)

    def _tick_spin(self) -> None:
        self._angle = (self._angle + 12.0) % 360.0
        self._icon_label.setPixmap(
            rotated_icon("spark", self._angle, "#3C3630", size=16).pixmap(QSize(16, 16))
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if animations_enabled():
            self._spin_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._spin_timer.stop()
        super().hideEvent(event)

    def set_phase(self, phase: str) -> None:
        raw = phase.strip() or "正在处理…"
        if "停止" in raw or "取消" in raw:
            title = "正在停止…"
        elif "检索" in raw or "查找" in raw or "搜索" in raw:
            title = "正在查找原著…"
        elif "生成" in raw or "整理" in raw or "回答" in raw:
            title = "正在生成回答…"
        else:
            title = raw
        self.title_label.setText(title)
        self.detail_label.setText("")
        self.detail_label.hide()


class RunStateMessage(QFrame):
    """Compact status bubble for a stopped, failed, or interrupted turn."""

    def __init__(
        self,
        status: str,
        detail: str = "",
        *,
        on_retry: Callable[[], object] | None = None,
        on_open_trace: Callable[[], object] | None = None,
        on_open_settings: Callable[[], object] | None = None,
        stopped: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("runStateMessage")
        self.setProperty("stopped", stopped)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.setMaximumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 10)
        layout.setSpacing(6)

        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(7)
        icon = QLabel(self)
        icon_name = "stop" if stopped else "warning"
        icon_color = "#5C554C" if stopped else "#B53B2E"
        icon.setPixmap(ui_icon(icon_name, icon_color).pixmap(QSize(16, 16)))
        heading.addWidget(icon)
        status_label = QLabel(status, self)
        status_label.setTextFormat(Qt.TextFormat.PlainText)
        status_label.setObjectName("runStateTitle")
        heading.addWidget(status_label)
        heading.addStretch(1)
        layout.addLayout(heading)

        if detail:
            detail_label = QLabel(detail, self)
            detail_label.setObjectName("subtleLabel")
            detail_label.setTextFormat(Qt.TextFormat.PlainText)
            detail_label.setWordWrap(len(detail) > 36 or "\n" in detail)
            layout.addWidget(detail_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(8)
        actions.addSpacing(-4)

        self.retry_button: QPushButton | None = None
        if on_retry is not None:
            self.retry_button = QPushButton("重试", self)
            self.retry_button.setObjectName("plainButton")
            self.retry_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.retry_button.clicked.connect(on_retry)
            actions.addWidget(self.retry_button)

        self.settings_button: QPushButton | None = None
        if on_open_settings is not None:
            self.settings_button = QPushButton("打开模型设置", self)
            self.settings_button.setObjectName("plainButton")
            self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.settings_button.clicked.connect(on_open_settings)
            actions.addWidget(self.settings_button)

        self.trace_button: QPushButton | None = None
        if on_open_trace is not None:
            self.trace_button = QPushButton(ui_icon("pulse", "#5C554C"), "运行详情", self)
            self.trace_button.setObjectName("traceButton")
            self.trace_button.setIconSize(QSize(15, 15))
            self.trace_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.trace_button.clicked.connect(on_open_trace)
            actions.addWidget(self.trace_button)

        actions.addStretch(1)
        if self.retry_button or self.settings_button or self.trace_button:
            layout.addLayout(actions)

    def set_actions_enabled(self, enabled: bool) -> None:
        for button in (self.retry_button, self.settings_button, self.trace_button):
            if button is not None:
                button.setEnabled(enabled)


# ================= Native 5-Color Mineral Ink Developer Trace =================

_TRACE_KIND_FILTER_ORDER: tuple[tuple[str, str], ...] = (
    ("model_request", "请求"),
    ("model_response", "响应"),
    ("tool_result", "工具"),
    ("context_compressed", "压缩"),
    ("error", "异常"),
)


def _trace_step_title(kind: str, payload: Mapping[str, Any], *, is_last_response: bool) -> str:
    purpose = payload.get("purpose")
    if kind == "model_request":
        if purpose == "empty_evidence_checker":
            return "内容检查请求"
        if purpose == "context_compression":
            return "上下文摘要请求"
        return "模型请求"
    if kind == "model_response":
        if purpose == "empty_evidence_checker":
            return "内容检查响应"
        if purpose == "context_compression":
            return "上下文摘要响应"
        if is_last_response and not payload.get("tool_calls"):
            return "完成回答"
        return "模型响应"
    if kind == "tool_result":
        raw_tool = payload.get("name") or payload.get("tool")
        tool_name = raw_tool.strip() if isinstance(raw_tool, str) else ""
        return f"工具响应 · {tool_name}" if tool_name else "工具响应"
    if kind == "context_compressed":
        return "整理上下文"
    if kind == "error":
        if payload.get("code") == "cancelled":
            return "停止运行"
        return "运行异常"
    return kind


def _trace_step_subtitle(kind: str, payload: Mapping[str, Any]) -> str:
    if kind == "model_request":
        req_no = payload.get("request_number")
        attempt = payload.get("attempt")
        if isinstance(req_no, int) and req_no > 0:
            suffix = f" · retry {attempt}" if isinstance(attempt, int) and attempt > 1 else ""
            return f"#{req_no}{suffix}"
    elif kind == "model_response":
        tool_calls = payload.get("tool_calls")
        if isinstance(tool_calls, Sequence) and not isinstance(tool_calls, (str, bytes)) and tool_calls:
            return f"tool_calls({len(tool_calls)})"
        finish = payload.get("finish_reason")
        if isinstance(finish, str) and finish:
            return finish
    elif kind == "tool_result":
        res = payload.get("result")
        frags = res.get("fragments") if isinstance(res, Mapping) else None
        if isinstance(frags, Sequence) and not isinstance(frags, (str, bytes)) and frags:
            return f"{len(frags)} 段"
        name = payload.get("name")
        if isinstance(name, str) and name:
            return name
    elif kind == "context_compressed":
        through_seq = payload.get("through_sequence")
        if isinstance(through_seq, int) and through_seq >= 0:
            return f"至 #{through_seq}"
        compressed = payload.get("compressed_messages")
        if isinstance(compressed, int) and compressed > 0:
            return f"{compressed} 条"
    elif kind == "error":
        code = payload.get("code")
        if isinstance(code, str) and code:
            return code
    return ""


def _trace_step_duration(event: Any) -> str:
    seconds = getattr(event, "duration_seconds", None)
    if isinstance(seconds, (int, float)) and seconds > 0:
        return f"{seconds:.2f}s"
    elapsed_ms = getattr(event, "elapsed_ms", None)
    if isinstance(elapsed_ms, (int, float)) and elapsed_ms >= 0:
        return f"+{elapsed_ms / 1000.0:.2f}s"
    return ""


def _kind_badge_style(kind: str) -> str:
    fg, bg, bd = TRACE_KIND_COLORS.get(
        kind, ("#5C554C", "rgba(92, 85, 76, 0.11)", "rgba(92, 85, 76, 0.24)")
    )
    return (
        f"color: {fg}; background: {bg}; border: 1px solid {bd}; border-radius: 5px; "
        f'padding: 1px 6px; font-family: "Cascadia Mono", Consolas, monospace; '
        f"font-size: 10.5px; font-weight: 600;"
    )


class _TraceTimelineNode(QWidget):
    """Custom-painted timeline row with vertical connector line and 5-color mineral dot."""

    def __init__(
        self,
        *,
        sequence_no: int,
        kind: str,
        title: str,
        subtitle: str,
        duration: str,
        is_first: bool,
        is_last: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._kind = kind
        self._is_first = is_first
        self._is_last = is_last
        self.setStyleSheet("background: transparent;")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 7, 10, 7)
        layout.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(6)
        badge = QLabel(f"#{sequence_no} {kind}", self)
        badge.setStyleSheet(_kind_badge_style(kind))
        row1.addWidget(badge)
        row1.addStretch(1)
        if duration:
            dur_lbl = QLabel(duration, self)
            dur_lbl.setFont(mono_font(11))
            dur_lbl.setStyleSheet("color: #6B6359; background: transparent;")
            row1.addWidget(dur_lbl)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        title_lbl = QLabel(title, self)
        title_lbl.setStyleSheet(
            "color: #221E1A; font-size: 12.5px; font-weight: 600; background: transparent;"
        )
        row2.addWidget(title_lbl, 1)
        if subtitle:
            sub_lbl = QLabel(subtitle, self)
            sub_lbl.setFont(mono_font(11))
            sub_lbl.setStyleSheet("color: #6B6359; background: transparent;")
            row2.addWidget(sub_lbl)
        layout.addLayout(row2)

        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        line_x = 13.5
        dot_cy = 16.5
        painter.setPen(QPen(QColor(34, 30, 26, 22), 1.0))
        top_y = dot_cy if self._is_first else 0.0
        bot_y = dot_cy if self._is_last else float(self.height())
        if bot_y > top_y:
            painter.drawLine(QRectF(line_x, top_y, 0.0, bot_y - top_y).topLeft(), QRectF(line_x, top_y, 0.0, bot_y - top_y).bottomLeft())

        fg_hex = TRACE_KIND_COLORS.get(self._kind, ("#5C554C", "", ""))[0]
        dot_color = QColor(fg_hex)
        dot_rect = QRectF(line_x - 4.5, dot_cy - 4.5, 9.0, 9.0)
        if self._kind == "model_request":
            painter.setPen(QPen(dot_color, 2.0))
            painter.setBrush(QColor("#FAF8F4"))
        else:
            painter.setPen(QPen(dot_color, 1.5))
            painter.setBrush(dot_color)
        painter.drawEllipse(dot_rect)


class _MineralDotButton(QPushButton):
    """Compact TraceKind filter pill with a 6.5px mineral color dot."""

    def __init__(self, text: str, dot_hex: str | None, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("traceKindFilter")
        self._dot_hex = dot_hex
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if dot_hex:
            self.setStyleSheet("padding-left: 18px; padding-right: 8px;")

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._dot_hex:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._dot_hex))
        cy = self.height() / 2.0
        painter.drawEllipse(QRectF(7.5, cy - 3.25, 6.5, 6.5))


class TraceCodeViewer(QPlainTextEdit):
    """Read-only fixed-width JSON viewer inside the unified Trace split card."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("traceViewer")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFont(mono_font(12))


class TraceDialog(QDialog):
    """Developer-only workspace page with native 5-color TraceKind badges and filters."""

    def __init__(
        self,
        events: Sequence[Any],
        parent: QWidget | None = None,
        *,
        context_text: str = "",
        on_copy: Callable[[str], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("traceDialog")
        self._on_copy = on_copy
        self._matches: list[tuple[int, int]] = []
        self._match_index = -1
        self._kind_filter = "all"
        self._filter_buttons: dict[str, QPushButton] = {}

        outer = QHBoxLayout(self)
        outer.setContentsMargins(24, 12, 24, 22)
        outer.addStretch(1)
        self._column = QWidget(self)
        self._column.setMaximumWidth(980)
        outer.addWidget(self._column, 100)
        outer.addStretch(1)

        layout = QVBoxLayout(self._column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Single-row Telemetry + Context + 5-Color TraceKind Filter Bar
        self.telemetry_bar = QWidget(self._column)
        tele_row = QHBoxLayout(self.telemetry_bar)
        tele_row.setContentsMargins(0, 0, 0, 0)
        tele_row.setSpacing(6)

        model_chip_text, dur_chip_text, tok_chip_text = self._extract_telemetry(events)
        for chip_text in filter(None, (model_chip_text, dur_chip_text, tok_chip_text)):
            chip = QLabel(chip_text, self.telemetry_bar)
            chip.setObjectName("teleChip")
            chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tele_row.addWidget(chip)

        self.context_label = ElidingLabel(context_text or "本次运行", self.telemetry_bar)
        self.context_label.setMinimumWidth(36)
        self.context_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.context_label.setToolTip(self.context_label.text())
        self.context_label.setObjectName("metaLabel")
        self.context_label.setTextFormat(Qt.TextFormat.PlainText)
        tele_row.addWidget(self.context_label, 1)

        counts: dict[str, int] = {}
        for ev in events:
            k = str(ev.kind)
            counts[k] = counts.get(k, 0) + 1

        if events:
            all_btn = _MineralDotButton(f"全部 {len(events)}", None, self.telemetry_bar)
            all_btn.setProperty("active", True)
            all_btn.clicked.connect(lambda: self._set_kind_filter("all"))
            tele_row.addWidget(all_btn)
            self._filter_buttons["all"] = all_btn

            for kind_key, short_name in _TRACE_KIND_FILTER_ORDER:
                cnt = counts.get(kind_key, 0)
                if not cnt:
                    continue
                dot_hex = TRACE_KIND_COLORS[kind_key][0]
                fbtn = _MineralDotButton(f"{short_name} {cnt}", dot_hex, self.telemetry_bar)
                fbtn.setToolTip(kind_key)
                fbtn.clicked.connect(lambda _c=False, k=kind_key: self._set_kind_filter(k))
                tele_row.addWidget(fbtn)
                self._filter_buttons[kind_key] = fbtn

        layout.addWidget(self.telemetry_bar)

        # Split Grid: Left Timeline (286px) + Right JSON Card
        self.trace_grid = QWidget(self._column)
        self._grid_layout = QHBoxLayout(self.trace_grid)
        self._grid_layout.setContentsMargins(0, 0, 0, 0)
        self._grid_layout.setSpacing(14)

        self.step_list = QListWidget(self.trace_grid)
        self.step_list.setObjectName("traceStepList")
        self.step_list.setMinimumWidth(240)
        self.step_list.setMaximumWidth(288)
        self.step_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        right_card = QFrame(self.trace_grid)
        right_card.setObjectName("traceJsonCard")
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        data_header = QFrame(right_card)
        data_header.setObjectName("traceDataHeader")
        data_header.setMinimumHeight(42)
        header_row = QHBoxLayout(data_header)
        header_row.setContentsMargins(14, 5, 10, 5)
        header_row.setSpacing(7)

        self._seq_label = QLabel("", data_header)
        self._seq_label.setFont(mono_font(12))
        self._seq_label.setStyleSheet("color: #8C8378; background: transparent;")
        header_row.addWidget(self._seq_label)

        self.type_label = QLabel("", data_header)
        self.type_label.setObjectName("traceTypeCode")
        self.type_label.setFixedHeight(22)
        self.type_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.type_label.setTextFormat(Qt.TextFormat.PlainText)
        header_row.addWidget(self.type_label)

        self._step_title_header = QLabel("", data_header)
        self._step_title_header.setStyleSheet("color: #8C8378; font-size: 12px; background: transparent;")
        header_row.addWidget(self._step_title_header)
        header_row.addStretch(1)

        self.search_bar = QFrame(data_header)
        self.search_bar.setObjectName("traceSearchBar")
        search_layout = QHBoxLayout(self.search_bar)
        search_layout.setContentsMargins(8, 1, 3, 1)
        search_layout.setSpacing(4)
        find_icon = QLabel(self.search_bar)
        find_icon.setPixmap(ui_icon("find", "#8C8378").pixmap(QSize(14, 14)))
        search_layout.addWidget(find_icon)
        self.search_edit = QLineEdit(self.search_bar)
        self.search_edit.setObjectName("traceSearch")
        self.search_edit.setPlaceholderText("筛选字段或关键词…")
        self.search_edit.setAccessibleName("查找本次运行")
        self.search_edit.setMinimumWidth(140)
        self.find_previous_button = QPushButton(ui_icon("up", "#5C554C"), "", self.search_bar)
        self.find_next_button = QPushButton(ui_icon("down", "#5C554C"), "", self.search_bar)
        self.find_previous_button.setAccessibleName("上一条匹配")
        self.find_next_button.setAccessibleName("下一条匹配")
        for button in (self.find_previous_button, self.find_next_button):
            button.setObjectName("iconButton")
            button.setIconSize(QSize(14, 14))
            button.setFixedSize(24, 24)
            button.setToolTip(button.accessibleName())
            button.setEnabled(False)
        self._match_status = QLabel("", self.search_bar)
        self._match_status.setObjectName("metaLabel")
        self._match_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        search_layout.addWidget(self.search_edit, 1)
        search_layout.addWidget(self._match_status)
        search_layout.addWidget(self.find_previous_button)
        search_layout.addWidget(self.find_next_button)
        header_row.addWidget(self.search_bar)

        self.copy_json_button = QPushButton(ui_icon("copy", "#5C554C"), "", data_header)
        self.copy_json_button.setObjectName("iconButton")
        self.copy_json_button.setIconSize(QSize(15, 15))
        self.copy_json_button.setFixedSize(28, 28)
        self.copy_json_button.setAccessibleName("复制 JSON")
        self.copy_json_button.setToolTip("复制 JSON")
        self.copy_json_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_json_button.clicked.connect(self._copy_current_json)
        header_row.addWidget(self.copy_json_button)
        right_layout.addWidget(data_header)

        self.viewer = TraceCodeViewer(right_card)
        right_layout.addWidget(self.viewer, 1)

        self._grid_layout.addWidget(self.step_list, 0)
        self._grid_layout.addWidget(right_card, 1)
        layout.addWidget(self.trace_grid, 1)

        QApplication.instance().focusChanged.connect(self._update_search_focus)

        self.empty_notice = QFrame(self._column)
        self.empty_notice.setObjectName("noticeCard")
        self.empty_notice.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        empty_layout = QVBoxLayout(self.empty_notice)
        empty_layout.setContentsMargins(14, 12, 14, 12)
        empty_label = QLabel("此运行没有诊断记录", self.empty_notice)
        empty_label.setObjectName("subtleLabel")
        empty_layout.addWidget(empty_label)
        layout.addWidget(self.empty_notice)

        self._sequences: list[int] = []
        self._kinds: list[str] = []
        self._titles: list[str] = []
        self._payloads: list[str] = []

        last_agent_response = -1
        for idx, event in enumerate(events):
            if str(event.kind) == "model_response":
                payload_dict = event.payload if isinstance(event.payload, Mapping) else {}
                if payload_dict.get("purpose", "agent") == "agent" and not payload_dict.get("tool_calls"):
                    last_agent_response = idx

        total_events = len(events)
        for position, event in enumerate(events, start=1):
            kind = str(event.kind)
            sequence_no = position
            raw_payload = event.payload if isinstance(event.payload, Mapping) else {}
            payload = deepcopy(_redact_authentication(dict(raw_payload)))
            title = _trace_step_title(
                kind, payload, is_last_response=(position - 1 == last_agent_response)
            )
            subtitle = _trace_step_subtitle(kind, payload)
            duration = _trace_step_duration(event)
            self._sequences.append(sequence_no)
            self._kinds.append(kind)
            self._titles.append(title)
            self._payloads.append(json.dumps(payload, ensure_ascii=False, indent=2))
            self._add_step_row(
                sequence_no=sequence_no,
                kind=kind,
                title=title,
                subtitle=subtitle,
                duration=duration,
                is_first=(position == 1),
                is_last=(position == total_events),
            )

        self.step_list.currentRowChanged.connect(self._show_event)
        self.find_next_button.clicked.connect(lambda: self._cycle_match(1))
        self.find_previous_button.clicked.connect(lambda: self._cycle_match(-1))
        self.search_edit.textChanged.connect(self._on_search_changed)
        self.search_edit.returnPressed.connect(
            lambda: self._cycle_match(
                -1
                if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
                else 1
            )
        )
        self.find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.find_shortcut.activated.connect(self._focus_search)

        if self._payloads:
            self.empty_notice.hide()
            self.step_list.setCurrentRow(0)
            self.step_list.setFocus()
        else:
            self.trace_grid.hide()
            self.search_bar.hide()
            self.viewer.setPlainText("此运行没有诊断记录")

    @staticmethod
    def _extract_telemetry(events: Sequence[Any]) -> tuple[str, str, str]:
        if not events:
            return "", "", ""
        model_label = ""
        effort_label = ""
        prompt_tok = 0
        hit_tok = 0
        comp_tok = 0
        max_ms = 0
        for ev in events:
            ms = getattr(ev, "elapsed_ms", 0)
            if isinstance(ms, (int, float)) and ms > max_ms:
                max_ms = int(ms)
            p = ev.payload if isinstance(ev.payload, Mapping) else {}
            if not model_label and str(ev.kind) == "model_request":
                req = p.get("request") if isinstance(p.get("request"), Mapping) else p
                m = req.get("model")
                eff = req.get("reasoning_effort")
                if isinstance(m, str) and m:
                    model_label = m
                if isinstance(eff, str) and eff and eff != "none":
                    effort_label = eff
            if str(ev.kind) == "model_response" and isinstance(p.get("usage"), Mapping):
                u = p["usage"]
                if isinstance(u.get("prompt_tokens"), int):
                    prompt_tok += u["prompt_tokens"]
                if isinstance(u.get("prompt_cache_hit_tokens"), int):
                    hit_tok += u["prompt_cache_hit_tokens"]
                if isinstance(u.get("completion_tokens"), int):
                    comp_tok += u["completion_tokens"]

        chip1 = f"{model_label} · {effort_label}" if (model_label and effort_label) else model_label
        chip2 = f"{max_ms / 1000.0:.1f}s" if max_ms > 0 else ""
        if prompt_tok > 0 or comp_tok > 0:
            hit_part = f" ({hit_tok:,} hit)" if hit_tok > 0 else ""
            chip3 = f"{prompt_tok:,} in{hit_part} / {comp_tok:,} out"
        else:
            chip3 = ""
        return chip1, chip2, chip3

    def _add_step_row(
        self,
        *,
        sequence_no: int,
        kind: str,
        title: str,
        subtitle: str,
        duration: str,
        is_first: bool,
        is_last: bool,
    ) -> None:
        item = QListWidgetItem(self.step_list)
        item.setSizeHint(QSize(0, 56))
        node = _TraceTimelineNode(
            sequence_no=sequence_no,
            kind=kind,
            title=title,
            subtitle=subtitle,
            duration=duration,
            is_first=is_first,
            is_last=is_last,
            parent=self.step_list,
        )
        self.step_list.setItemWidget(item, node)

    def _set_kind_filter(self, kind: str) -> None:
        self._kind_filter = kind
        for key, btn in self._filter_buttons.items():
            active = key == kind
            if bool(btn.property("active")) != active:
                btn.setProperty("active", active)
                repolish(btn)

        first_visible = -1
        for row, ev_kind in enumerate(self._kinds):
            visible = kind == "all" or ev_kind == kind
            item = self.step_list.item(row)
            if item is not None:
                item.setHidden(not visible)
            if visible and first_visible < 0:
                first_visible = row

        current = self.step_list.currentRow()
        if current < 0 or (self.step_list.item(current) and self.step_list.item(current).isHidden()):
            if first_visible >= 0:
                self.step_list.setCurrentRow(first_visible)

    def _update_search_focus(self, _previous: QWidget | None, current: QWidget | None) -> None:
        if not self.isVisible():
            return
        focused = current is not None and self.search_bar.isAncestorOf(current)
        if bool(self.search_bar.property("containsFocus")) != focused:
            self.search_bar.setProperty("containsFocus", focused)
            repolish(self.search_bar)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        gutter = max(20, min(36, round(event.size().width() * 0.03)))
        self.layout().setContentsMargins(gutter, 12, gutter, 22)
        narrow = event.size().width() < 760
        direction = QHBoxLayout.Direction.TopToBottom if narrow else QHBoxLayout.Direction.LeftToRight
        if self._grid_layout.direction() != direction:
            self._grid_layout.setDirection(direction)
            self.step_list.setMaximumWidth(16777215 if narrow else 288)
            self.step_list.setMaximumHeight(180 if narrow else 16777215)

    def _show_event(self, row: int) -> None:
        if 0 <= row < len(self._payloads):
            kind = self._kinds[row]
            self._seq_label.setText(f"#{self._sequences[row]} ·")
            self.type_label.setText(kind)
            self.type_label.setStyleSheet(_kind_badge_style(kind))
            self._step_title_header.setText(self._titles[row])
            self.viewer.setPlainText(self._payloads[row])

    def _copy_current_json(self) -> None:
        row = self.step_list.currentRow()
        if 0 <= row < len(self._payloads):
            text = self._payloads[row]
            QApplication.clipboard().setText(text)
            flash_copy_button(self.copy_json_button)
            if self._on_copy is not None:
                self._on_copy(text)

    def _focus_search(self) -> None:
        self.search_bar.show()
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def dismiss_search(self) -> bool:
        if self.search_edit.hasFocus() and self.search_edit.text():
            self.search_edit.clear()
            self.viewer.setFocus()
            return True
        return False

    def _on_search_changed(self, text: str) -> None:
        term = text.strip()
        self._matches.clear()
        self._match_index = -1
        if not term or not self._payloads:
            self._match_status.clear()
            self.find_previous_button.setEnabled(False)
            self.find_next_button.setEnabled(False)
            cursor = self.viewer.textCursor()
            cursor.clearSelection()
            self.viewer.setTextCursor(cursor)
            return
        needle = term.casefold()
        for row, payload in enumerate(self._payloads):
            haystack = payload.casefold()
            start = 0
            while True:
                position = haystack.find(needle, start)
                if position < 0:
                    break
                self._matches.append((row, position))
                start = position + len(needle)
        has_matches = bool(self._matches)
        self.find_previous_button.setEnabled(has_matches)
        self.find_next_button.setEnabled(has_matches)
        if not has_matches:
            self._match_status.setText("无匹配")
            return
        self._cycle_match(1, term=term)

    def _cycle_match(self, direction: int, *, term: str | None = None) -> None:
        query = (term if term is not None else self.search_edit.text()).strip()
        if not query or not self._matches:
            return
        if self._match_index < 0:
            self._match_index = 0 if direction > 0 else len(self._matches) - 1
        else:
            self._match_index = (self._match_index + direction) % len(self._matches)
        row, position = self._matches[self._match_index]
        item = self.step_list.item(row)
        if item is not None and item.isHidden():
            self._set_kind_filter("all")
        if self.step_list.currentRow() != row:
            self.step_list.setCurrentRow(row)
        self._match_status.setText(f"{self._match_index + 1} / {len(self._matches)} 项")
        cursor = self.viewer.textCursor()
        cursor.setPosition(position)
        cursor.setPosition(position + len(query), QTextCursor.MoveMode.KeepAnchor)
        self.viewer.setTextCursor(cursor)
        self.viewer.ensureCursorVisible()
