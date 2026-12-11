"""Answer source pill, right-side / drawer accordion source inspector, and citation copy."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from html import escape
import math
import re
from typing import Any

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mind_spark.ui.icons import flash_copy_button, ui_icon
from mind_spark.ui.style import LayoutButton, animations_enabled, clear_layout, repolish, ui_font


_DATE_LABELS = {
    "written": "写作",
    "first_published": "首次发表",
    "published": "发表",
    "revised": "修订",
}

_KIND_LABELS = {
    "direct": "直接引证",
    "synthesis": "跨段归纳",
    "summary": "跨段归纳",
}

_TABLE_DELIMITER = re.compile(r"(?m)^\s*\|?\s*:?-{3,}:?\s*\|\s*:?-{3,}")
_HTML_ANCHOR = re.compile(r"<a\b[^>]*>.*?</a>", re.IGNORECASE | re.DOTALL)
_MD_SUP_LINK = re.compile(r"\[<sup\b[^>]*>.*?</sup>\]\([^)]*\)", re.IGNORECASE | re.DOTALL)
_HTML_SUP = re.compile(r"<sup\b[^>]*>.*?</sup>", re.IGNORECASE | re.DOTALL)
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]+>")
_FOOTNOTE_NUM = re.compile(r"\[\d+\]|〔\d+〕")
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_LONG_ASCII_TOKEN = re.compile(r"[A-Za-z0-9_./:?#&=~%-]{24,}")
_GENERIC_HEADINGS = {
    "正文",
    "正文及出版说明",
    "正文与出版说明",
    "正文与原出版说明",
    "正文与原页出版说明",
    "2009文集正文",
    "书信正文",
}


def _strip_markup_noise(text: str) -> str:
    cleaned = _HTML_ANCHOR.sub("", text)
    cleaned = _MD_SUP_LINK.sub("", cleaned)
    while True:
        updated = _HTML_SUP.sub("", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    cleaned = _MD_LINK.sub(r"\1", cleaned)
    cleaned = _HTML_TAG.sub("", cleaned)
    return cleaned


def _clean_heading(text: str) -> str:
    cleaned = _FOOTNOTE_NUM.sub("", _strip_markup_noise(text))
    return " ".join(cleaned.split()).strip()


def format_location(fragment: Mapping[str, Any]) -> str:
    parts: list[str] = []
    title = _clean_heading(str(fragment.get("title") or ""))
    headings = fragment.get("heading_path") or ()
    if isinstance(headings, Sequence) and not isinstance(headings, (str, bytes)):
        heading_parts = [
            cleaned
            for item in headings
            if item
            and (cleaned := _clean_heading(str(item)))
            and cleaned != title
            and cleaned not in _GENERIC_HEADINGS
        ]
        if heading_parts:
            parts.append(heading_parts[-1])
    page_start = fragment.get("page_start")
    page_end = fragment.get("page_end")
    if page_start is not None:
        pages = f"第 {page_start} 页"
        if page_end not in (None, page_start):
            pages = f"第 {page_start}–{page_end} 页"
        parts.append(pages)
    return " · ".join(parts)


def format_people(fragment: Mapping[str, Any]) -> str:
    people = [str(item) for item in fragment.get("authors") or () if item]
    for contributor in fragment.get("contributors") or ():
        if not isinstance(contributor, Mapping):
            continue
        name = contributor.get("name")
        role = contributor.get("role")
        if name:
            people.append(f"{name}（{role}）" if role else str(name))
    return "、".join(people)


def format_dates(fragment: Mapping[str, Any]) -> str:
    values = fragment.get("dates") or {}
    if not isinstance(values, Mapping):
        return ""
    return "、".join(
        f"{_DATE_LABELS.get(str(key), str(key))}：{value}"
        for key, value in values.items()
        if value
    )


def _break_long_tokens(text: str) -> str:
    def _insert_breaks(match: re.Match[str]) -> str:
        token = match.group(0)
        return "\u200b".join(token[i : i + 16] for i in range(0, len(token), 16))

    return _LONG_ASCII_TOKEN.sub(_insert_breaks, text)


def source_preview(text: str, limit: int = 64) -> str:
    cleaned = _strip_markup_noise(text)
    cleaned = cleaned.replace("**", "").replace("__", "")
    collapsed = " ".join(cleaned.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "…"


def _rich_lines(text: str, *, line_height: int = 165, render_bold: bool = False) -> str:
    prepared = _break_long_tokens(_strip_markup_noise(text))
    escaped = escape(prepared)
    if render_bold:
        escaped = _MD_BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = escaped.replace("\n", "<br>")
    return f'<div style="line-height: {line_height}%;">{escaped}</div>'


def _source_label(
    text: str,
    name: str,
    parent: QWidget | None = None,
    *,
    selectable: bool = True,
) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class _SourceHeaderButton(LayoutButton):
    """Source accordion header button that always wraps within the inspector width."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())


class _EvidenceScrollArea(QScrollArea):
    """Vertical-only scroll area that locks its body width to the viewport width."""

    def _sync_body_width(self) -> None:
        body = self.widget()
        if body is not None:
            width = max(0, self.viewport().width())
            if width > 0 and body.width() != width:
                body.setFixedWidth(width)
            self.horizontalScrollBar().setValue(0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_body_width()

    def viewportEvent(self, event) -> bool:  # noqa: N802
        handled = super().viewportEvent(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._sync_body_width()
        return handled


class EvidencePanel(QWidget):
    """Deduplicated fragment index and the champagne-gilt answer-footer source pill."""

    def __init__(
        self,
        claims: Sequence[Mapping[str, Any]],
        *,
        on_open_sources: Callable[[int | None, QWidget], object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_open_sources = on_open_sources
        self.fragment_numbers: dict[str, int] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        fragments: list[dict[str, Any]] = []
        by_id: dict[str, dict[str, Any]] = {}
        for claim in claims:
            claim_text = str(claim.get("claim_text") or "").strip()
            raw_kind = str(claim.get("kind") or "").strip()
            claim_kind = _KIND_LABELS.get(raw_kind, "")
            for fragment in claim.get("fragments") or ():
                if not isinstance(fragment, Mapping):
                    continue
                identifier = str(fragment.get("fragment_id") or "")
                if identifier and identifier in by_id:
                    existing = by_id[identifier]
                    if claim_text and not existing.get("_claim_text"):
                        existing["_claim_text"] = claim_text
                    if claim_kind and not existing.get("_claim_kind"):
                        existing["_claim_kind"] = claim_kind
                    continue
                entry = dict(fragment)
                if claim_text:
                    entry.setdefault("_claim_text", claim_text)
                if claim_kind:
                    entry.setdefault("_claim_kind", claim_kind)
                if identifier:
                    by_id[identifier] = entry
                fragments.append(entry)

        self.fragments = tuple(fragments)
        for number, fragment in enumerate(self.fragments, 1):
            if fragment.get("fragment_id"):
                self.fragment_numbers[str(fragment["fragment_id"])] = number

        if not self.fragments:
            self.toggle_button: QPushButton | None = None
            self.hide()
            return

        self.toggle_button = QPushButton(
            ui_icon("quote", "#7D5B38"),
            f"{len(self.fragments)} 处原文",
            self,
        )
        self.toggle_button.setObjectName("evidenceToggle")
        self.toggle_button.setIconSize(QSize(14, 14))
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.clicked.connect(self._activate)
        layout.addWidget(self.toggle_button)

    def set_active(self, active: bool) -> None:
        if self.toggle_button is None:
            return
        if bool(self.toggle_button.property("active")) != active:
            self.toggle_button.setProperty("active", active)
            repolish(self.toggle_button)

    def _activate(self) -> None:
        if self._on_open_sources is not None and self.toggle_button is not None:
            self._on_open_sources(None, self.toggle_button)


class EvidenceWorkspace(QFrame):
    """Right-side / drawer source inspector with smooth in-place accordion source sheets."""

    close_requested = Signal()
    source_selected = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_copy: Callable[[str], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_copy = on_copy
        self.setObjectName("evidenceWorkspace")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("evidenceHeader")
        header.setFixedHeight(46)
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 6, 10, 6)
        row.setSpacing(7)

        self.heading = QLabel("原著依据", header)
        self.heading.setObjectName("identityName")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.count_badge = QLabel("0", header)
        self.count_badge.setObjectName("evidenceCountPill")
        self.count_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count_badge.setFixedHeight(18)
        self.count_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        row.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.count_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)

        self.close_button = self._icon_button(header, "close", "收起依据")
        self.close_button.clicked.connect(self.close_requested)
        row.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(header)

        self._list_scroll = _EvidenceScrollArea(self)
        self._list_scroll.setObjectName("evidenceScroll")
        self._list_scroll.setWidgetResizable(True)
        self._list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        container = QWidget(self._list_scroll)
        container.setObjectName("evidenceScrollBody")
        container.setMinimumWidth(0)
        self._list = QVBoxLayout(container)
        self._list.setContentsMargins(12, 12, 12, 16)
        self._list.setSpacing(8)
        self._list_scroll.setWidget(container)
        layout.addWidget(self._list_scroll, 1)

        self._answer = 0
        self._fragments: Sequence[Mapping[str, Any]] = ()
        self._cards: list[QFrame] = []
        self._select_buttons: dict[int, QPushButton] = {}
        self._chevrons: dict[int, QLabel] = {}
        self._excerpts: dict[int, QLabel] = {}
        self._expand_boxes: dict[int, QFrame] = {}
        self._expand_anims: dict[int, QPropertyAnimation] = {}
        self._editions: list[QLabel] = []
        self._read_buttons: dict[int, QPushButton] = {}
        self._copy_buttons: dict[int, QPushButton] = {}
        self._open_numbers: set[int] = set()
        self._selected: int | None = None

    @staticmethod
    def _icon_button(parent: QWidget, icon: str, title: str) -> QPushButton:
        button = QPushButton(ui_icon(icon), "", parent)
        button.setObjectName("iconButton")
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(30, 30)
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def is_showing_list(self) -> bool:
        return True

    def set_sources(self, answer: int, fragments: Sequence[Mapping[str, Any]]) -> None:
        self._answer = answer
        self._fragments = fragments
        self._selected = None
        self._open_numbers.clear()
        self._cards.clear()
        self._select_buttons.clear()
        self._chevrons.clear()
        self._excerpts.clear()
        self._expand_boxes.clear()
        self._expand_anims.clear()
        self._editions.clear()
        self._read_buttons.clear()
        self._copy_buttons.clear()
        clear_layout(self._list)
        self.count_badge.setText(str(len(fragments)))

        for number, fragment in enumerate(fragments, 1):
            card = QFrame()
            card.setObjectName("evidenceCard")
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 11, 12, 11)
            layout.setSpacing(7)

            select_button = _SourceHeaderButton(card)
            select_button.setObjectName("sourceSelect")
            select_button.setCursor(Qt.CursorShape.PointingHandCursor)
            work_title = str(fragment.get("title") or "未命名材料")
            select_button.setAccessibleName(f"依据 {number}，{work_title}")
            select_button.clicked.connect(
                lambda _checked=False, item=number: self.toggle_source(item)
            )
            heading_row = QHBoxLayout(select_button)
            heading_row.setContentsMargins(0, 0, 0, 0)
            heading_row.setSpacing(10)

            index = QLabel(str(number), select_button)
            index.setAlignment(Qt.AlignmentFlag.AlignCenter)
            index.setObjectName("evidenceNumber")
            index.setFixedSize(20, 20)
            heading_row.addWidget(index, alignment=Qt.AlignmentFlag.AlignTop)

            title_col = QVBoxLayout()
            title_col.setContentsMargins(0, 0, 0, 0)
            title_col.setSpacing(2)
            title_label = _source_label(work_title, "evidenceHeading", select_button, selectable=False)
            title_col.addWidget(title_label)
            location = " · ".join(
                filter(None, (format_people(fragment), format_location(fragment)))
            )
            if location:
                loc_label = _source_label(location, "metaLabel", select_button, selectable=False)
                title_col.addWidget(loc_label)
            heading_row.addLayout(title_col, 1)

            chevron = QLabel(select_button)
            chevron.setPixmap(ui_icon("down", "#786F65").pixmap(QSize(14, 14)))
            chevron.setFixedSize(16, 16)
            heading_row.addWidget(chevron, alignment=Qt.AlignmentFlag.AlignTop)
            self._chevrons[number] = chevron

            for child in select_button.findChildren(QLabel):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(select_button)
            self._select_buttons[number] = select_button

            raw_text = str(fragment.get("text") or "")
            preview = source_preview(raw_text)
            if preview:
                excerpt = QLabel(_rich_lines(preview, line_height=158), card)
                excerpt.setObjectName("sourceExcerpt")
                excerpt.setTextFormat(Qt.TextFormat.RichText)
                excerpt.setWordWrap(True)
                excerpt.setMinimumWidth(0)
                excerpt.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                excerpt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                layout.addWidget(excerpt)
                self._excerpts[number] = excerpt

                expand_box = QFrame(card)
                expand_box.setObjectName("sheetExpandedArea")
                expand_box.setMinimumWidth(0)
                expand_layout = QVBoxLayout(expand_box)
                expand_layout.setContentsMargins(0, 9, 0, 0)
                expand_layout.setSpacing(8)

                claim_kind = str(fragment.get("_claim_kind") or "").strip()
                claim_text = str(fragment.get("_claim_text") or "").strip()
                if claim_kind or claim_text:
                    claim_row = QHBoxLayout()
                    claim_row.setContentsMargins(0, 0, 0, 0)
                    claim_row.setSpacing(6)
                    if claim_kind:
                        kind_pill = QLabel(claim_kind, expand_box)
                        kind_pill.setObjectName("claimKindPill")
                        claim_row.addWidget(kind_pill, 0, Qt.AlignmentFlag.AlignTop)
                    if claim_text:
                        claim_lbl = _source_label(claim_text, "claimSummaryLabel", expand_box)
                        claim_row.addWidget(claim_lbl, 1)
                    else:
                        claim_row.addStretch(1)
                    expand_layout.addLayout(claim_row)

                quote_box = QFrame(expand_box)
                quote_box.setObjectName("readerExcerpt")
                quote_layout = QVBoxLayout(quote_box)
                quote_layout.setContentsMargins(12, 2, 2, 2)
                if _TABLE_DELIMITER.search(raw_text):
                    browser = QTextBrowser(quote_box)
                    browser.setObjectName("readerTableBrowser")
                    browser.setFrameShape(QFrame.Shape.NoFrame)
                    browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    browser.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
                    browser.document().setDefaultFont(ui_font(13))
                    browser.document().setDocumentMargin(0)
                    browser.document().setMarkdown(
                        raw_text,
                        QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                        | QTextDocument.MarkdownFeature.MarkdownNoHTML,
                    )
                    browser.document().documentLayout().documentSizeChanged.connect(
                        lambda size, view=browser: view.setFixedHeight(
                            max(36, math.ceil(size.height()) + 18)
                        )
                    )
                    quote_layout.addWidget(browser)
                else:
                    full_label = QLabel(
                        _rich_lines(raw_text, line_height=176, render_bold=True),
                        quote_box,
                    )
                    full_label.setObjectName("readerExcerptText")
                    full_label.setTextFormat(Qt.TextFormat.RichText)
                    full_label.setWordWrap(True)
                    full_label.setMinimumWidth(0)
                    full_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                    full_label.setTextInteractionFlags(
                        Qt.TextInteractionFlag.TextSelectableByMouse
                    )
                    quote_layout.addWidget(full_label)
                expand_layout.addWidget(quote_box)

                foot_frame = QFrame(expand_box)
                foot_frame.setObjectName("sheetFooterRow")
                foot_row = QHBoxLayout(foot_frame)
                foot_row.setContentsMargins(0, 6, 0, 0)
                foot_row.setSpacing(8)
                edition_text = " · ".join(
                    filter(None, (str(fragment.get("edition") or ""), format_dates(fragment)))
                )
                edition = _source_label(edition_text, "metaLabel", foot_frame)
                foot_row.addWidget(edition, 1)
                self._editions.append(edition)

                copy_btn = QPushButton(ui_icon("copy", "#6B6359"), "", foot_frame)
                copy_btn.setObjectName("iconButton")
                copy_btn.setIconSize(QSize(14, 14))
                copy_btn.setFixedSize(26, 26)
                copy_btn.setAccessibleName(f"复制依据 {number} 引文与出处")
                copy_btn.setToolTip("复制引文与出处")
                copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                copy_btn.clicked.connect(
                    lambda _checked=False, item=number, btn=copy_btn: self._copy_source(item, btn)
                )
                foot_row.addWidget(copy_btn)
                self._copy_buttons[number] = copy_btn
                expand_layout.addWidget(foot_frame)

                expand_box.hide()
                layout.addWidget(expand_box)
                self._expand_boxes[number] = expand_box
                self._read_buttons[number] = select_button

                anim = QPropertyAnimation(expand_box, b"maximumHeight", card)
                anim.setDuration(220)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.finished.connect(
                    lambda idx=number, box=expand_box: (
                        box.setMaximumHeight(16777215) if idx in self._open_numbers else None
                    )
                )
                self._expand_anims[number] = anim
            else:
                notice = QFrame(card)
                notice.setObjectName("noticeCard")
                notice_layout = QVBoxLayout(notice)
                notice_layout.setContentsMargins(14, 11, 14, 11)
                notice_layout.addWidget(_source_label("此片段无法读取。", "subtleLabel", notice))
                layout.addWidget(notice)
                edition = _source_label(str(fragment.get("edition") or ""), "metaLabel", card)
                edition.hide()
                layout.addWidget(edition)
                self._editions.append(edition)

            self._cards.append(card)
            self._list.addWidget(card)

        self._list.addStretch(1)
        self.show_list(restore_focus=False)
        self._list_scroll.verticalScrollBar().setValue(0)

    def _copy_source(self, number: int, button: QPushButton) -> None:
        if not 1 <= number <= len(self._fragments):
            return
        fragment = self._fragments[number - 1]
        raw_text = str(fragment.get("text") or "").strip()
        work_title = str(fragment.get("title") or "未命名材料")
        people = format_people(fragment)
        location = format_location(fragment)
        edition = str(fragment.get("edition") or "").strip()
        citation_parts = [part for part in (people, f"《{work_title}》", location, edition) if part]
        copied = f"{raw_text}\n—— {' · '.join(citation_parts)}" if raw_text else " · ".join(citation_parts)
        QApplication.clipboard().setText(copied)
        flash_copy_button(button, default_color="#6B6359")
        if self._on_copy is not None:
            self._on_copy("已复制引文与出处")

    def _sync_card_visuals(self, *, animate_number: int | None = None) -> None:
        for index, card in enumerate(self._cards, 1):
            is_open = index in self._open_numbers
            is_selected = index == self._selected or is_open
            card.setProperty("selected", is_selected)
            repolish(card)
            for badge in card.findChildren(QLabel, "evidenceNumber"):
                repolish(badge)
            chev = self._chevrons.get(index)
            if chev is not None:
                chev.setPixmap(
                    ui_icon("up" if is_open else "down", "#7D5B38" if is_open else "#786F65").pixmap(
                        QSize(14, 14)
                    )
                )
            excerpt = self._excerpts.get(index)
            if excerpt is not None:
                excerpt.setVisible(not is_open)
            expand_box = self._expand_boxes.get(index)
            if expand_box is not None:
                anim = self._expand_anims.get(index)
                if anim is not None:
                    anim.stop()
                if is_open:
                    expand_box.setMaximumHeight(16777215)
                    expand_box.show()
                    if animate_number == index and animations_enabled() and self.isVisible():
                        target_h = max(48, expand_box.sizeHint().height())
                        expand_box.setMaximumHeight(0)
                        anim.setStartValue(0)
                        anim.setEndValue(target_h)
                        anim.start()
                else:
                    expand_box.hide()
                    expand_box.setMaximumHeight(16777215)
            else:
                self._editions[index - 1].setVisible(
                    index == self._selected and bool(self._editions[index - 1].text())
                )

    def _scroll_card_into_view(self, target: QWidget) -> None:
        self._list_scroll._sync_body_width()
        vbar = self._list_scroll.verticalScrollBar()
        vp_height = self._list_scroll.viewport().height()
        top = target.y()
        bottom = top + target.height()
        margin = 8
        if top - margin < vbar.value():
            vbar.setValue(max(0, top - margin))
        elif bottom + margin > vbar.value() + vp_height:
            vbar.setValue(min(vbar.maximum(), max(0, top - margin)))
        self._list_scroll.horizontalScrollBar().setValue(0)

    def toggle_source(self, number: int) -> None:
        if not 1 <= number <= len(self._cards):
            return
        if number in self._open_numbers:
            self._open_numbers.discard(number)
            if self._selected == number:
                self._selected = next(iter(sorted(self._open_numbers)), None)
            self._sync_card_visuals()
            self.source_selected.emit(self._selected or 0)
        else:
            self._open_numbers.add(number)
            self._selected = number
            self._sync_card_visuals(animate_number=number)
            self.source_selected.emit(number)
            target = self._cards[number - 1]
            QTimer.singleShot(0, target, lambda t=target: self._scroll_card_into_view(t))

    def select_source(self, number: int) -> None:
        if not 1 <= number <= len(self._cards):
            return
        self._open_numbers = {number}
        self._selected = number
        self._sync_card_visuals(animate_number=number)
        self.source_selected.emit(number)
        target = self._cards[number - 1]
        QTimer.singleShot(0, target, lambda t=target: self._scroll_card_into_view(t))

    def show_list(self, *, restore_focus: bool = True) -> None:
        _ = restore_focus
        self.heading.setText("原著依据")
        self._list_scroll._sync_body_width()

    def reading_state(self) -> tuple[int, int | None, tuple[int, ...], int]:
        return (
            self._answer,
            self._selected,
            tuple(sorted(self._open_numbers)),
            self._list_scroll.verticalScrollBar().value(),
        )

    def restore_reading_state(self, state) -> None:
        _, selected, open_items, listing_position, *_ = state
        if isinstance(open_items, (tuple, list, set)):
            self._open_numbers = {int(n) for n in open_items if 1 <= int(n) <= len(self._cards)}
            self._selected = selected
            self._sync_card_visuals()
        elif isinstance(open_items, int) and open_items in self._read_buttons:
            self.select_source(open_items)

        QTimer.singleShot(
            0, self, lambda: self._list_scroll.verticalScrollBar().setValue(listing_position)
        )
