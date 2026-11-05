"""Evidence cards shown below a completed answer."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from html import escape
from typing import Any

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


_DATE_LABELS = {
    "written": "写作",
    "first_published": "首次发表",
    "published": "发表",
    "revised": "修订",
}


def _format_excerpt(text: str) -> str:
    paragraphs = [line.lstrip(" \t\u3000") for line in text.splitlines() if line.strip()]
    formatted = []
    for index, paragraph in enumerate(paragraphs):
        spacing = 12 if index < len(paragraphs) - 1 else 0
        content = escape(paragraph)
        formatted.append(
            f'<p align="left" style="margin-top: 0; margin-bottom: {spacing}px; '
            f'text-indent: 28px; line-height: 150%; white-space: pre-wrap;">{content}</p>'
        )
    return "".join(formatted)


class _CachedWordWrapLabel(QLabel):
    """Reuse Qt's wrapped-text height while the text and width are unchanged."""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        self._height_for_width_cache: dict[int, int] = {}
        super().__init__(text, parent)

    def _clear_height_cache(self) -> None:
        self._height_for_width_cache.clear()

    def _measure_height_for_width(self, width: int) -> int:
        return super().heightForWidth(width)

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt API name
        if width not in self._height_for_width_cache:
            self._height_for_width_cache[width] = self._measure_height_for_width(width)
        return self._height_for_width_cache[width]

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API name
        self._clear_height_cache()
        super().setText(text)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt API name
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.ContentsRectChange,
        }:
            self._clear_height_cache()
        super().changeEvent(event)


def format_location(fragment: Mapping[str, Any]) -> str:
    parts: list[str] = []
    title = str(fragment.get("title") or "").strip()
    headings = fragment.get("heading_path") or ()
    if isinstance(headings, Sequence) and not isinstance(headings, (str, bytes)):
        heading_parts = [str(item).strip() for item in headings if item]
        while heading_parts and title and heading_parts[0] == title:
            heading_parts.pop(0)
        parts.extend(heading_parts)
    page_start = fragment.get("page_start")
    page_end = fragment.get("page_end")
    if page_start is not None:
        pages = f"第 {page_start} 页"
        if page_end not in (None, page_start):
            pages = f"第 {page_start}–{page_end} 页"
        parts.append(pages)
    else:
        paragraph_start = fragment.get("paragraph_start")
        paragraph_end = fragment.get("paragraph_end")
        if paragraph_start is not None:
            paragraphs = f"整理文本第 {paragraph_start} 段"
            if paragraph_end not in (None, paragraph_start):
                paragraphs = f"整理文本第 {paragraph_start}–{paragraph_end} 段"
            parts.append(paragraphs)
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


class EvidencePanel(QWidget):
    """A small expandable list of material used by one answer."""

    def __init__(
        self,
        claims: Sequence[Mapping[str, Any]],
        *,
        on_open_reader: Callable[[dict[str, Any]], object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.reader_buttons: list[QPushButton] = []
        self._on_open_reader = on_open_reader
        self.fragment_numbers: dict[str, int] = {}
        self._cards_by_fragment: dict[str, QFrame] = {}
        self._highlighted_card: QFrame | None = None
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.timeout.connect(self._clear_highlight)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)
        self.cards = QWidget(self)
        cards_layout = QVBoxLayout(self.cards)
        cards_layout.setContentsMargins(0, 0, 0, 0)
        cards_layout.setSpacing(8)

        fragments: list[dict[str, Any]] = []
        seen: set[str] = set()
        for claim in claims:
            for fragment in claim.get("fragments") or ():
                if not isinstance(fragment, Mapping):
                    continue
                identifier = str(fragment.get("fragment_id") or "")
                if identifier and identifier in seen:
                    continue
                if identifier:
                    seen.add(identifier)
                fragments.append(dict(fragment))
        self._material_count = len(fragments)
        if not fragments:
            self.toggle_button = None
            self.cards.hide()
            return

        material_count = len(fragments)
        self.toggle_button = QPushButton(
            f"› 查看依据 · {material_count} 条", self
        )
        self.toggle_button.setObjectName("evidenceToggle")
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.clicked.connect(self._toggle_cards)
        layout.addWidget(self.toggle_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.cards)

        for card_number, fragment in enumerate(fragments, start=1):
            card = QFrame(self.cards)
            card.setObjectName("evidenceCard")
            identifier = str(fragment.get("fragment_id") or "")
            if identifier:
                self.fragment_numbers[identifier] = card_number
                self._cards_by_fragment[identifier] = card
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 14, 16, 14)
            card_layout.setSpacing(6)
            heading = _CachedWordWrapLabel(
                f"{card_number}. {fragment.get('title', '未命名材料')}",
                card,
            )
            heading.setTextFormat(Qt.TextFormat.PlainText)
            heading.setObjectName("evidenceHeading")
            heading.setWordWrap(True)
            heading.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            card_layout.addWidget(heading)

            edition = str(fragment.get("edition") or "")
            if edition:
                edition_label = _CachedWordWrapLabel(f"版本：{edition}", card)
                edition_label.setTextFormat(Qt.TextFormat.PlainText)
                edition_label.setObjectName("evidenceEdition")
                edition_label.setWordWrap(True)
                edition_label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                card_layout.addWidget(edition_label)

            location = format_location(fragment)
            if location:
                location_label = _CachedWordWrapLabel(f"位置：{location}", card)
                location_label.setTextFormat(Qt.TextFormat.PlainText)
                location_label.setObjectName("evidenceLocation")
                location_label.setWordWrap(True)
                location_label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                card_layout.addWidget(location_label)

            source_block = QFrame(card)
            source_block.setObjectName("evidenceSourceBlock")
            source_layout = QVBoxLayout(source_block)
            source_layout.setContentsMargins(14, 12, 14, 12)
            source_layout.setSpacing(8)
            source_heading = QLabel("原文材料", source_block)
            source_heading.setObjectName("evidenceSourceHeading")
            source_heading.setTextFormat(Qt.TextFormat.PlainText)
            source_heading.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            source_layout.addWidget(source_heading)
            excerpt = _CachedWordWrapLabel(
                _format_excerpt(str(fragment.get("text") or "")), source_block
            )
            excerpt.setTextFormat(Qt.TextFormat.RichText)
            excerpt.setObjectName("evidenceExcerpt")
            excerpt.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            excerpt.setWordWrap(True)
            excerpt.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            source_layout.addWidget(excerpt)
            card_layout.addWidget(source_block)

            if self._on_open_reader is not None:
                reader_button = QPushButton("查看完整上下文", card)
                reader_button.setObjectName("readerButton")
                reader_button.clicked.connect(
                    lambda _checked=False, value=fragment: self._open_reader(value)
                )
                card_layout.addWidget(reader_button, alignment=Qt.AlignmentFlag.AlignLeft)
                self.reader_buttons.append(reader_button)
            cards_layout.addWidget(card)
        self.cards.hide()

    def _toggle_cards(self) -> None:
        expanding = self.cards.isHidden()
        self.cards.setVisible(expanding)
        if self.toggle_button is not None:
            self.toggle_button.setText(
                (
                    f"⌄ 收起依据 · {self._material_count} 条"
                    if expanding
                    else f"› 查看依据 · {self._material_count} 条"
                )
            )

    def open_fragment(self, fragment_id: str) -> QFrame | None:
        card = self._cards_by_fragment.get(fragment_id)
        if card is None:
            return None
        if self.cards.isHidden():
            self._toggle_cards()
        self._clear_highlight()
        self._highlighted_card = card
        card.setProperty("highlighted", True)
        card.setStyleSheet(
            "QFrame#evidenceCard { border: 2px solid #9b765e; }"
        )
        self._highlight_timer.start(1400)
        return card

    def _clear_highlight(self) -> None:
        if self._highlighted_card is not None:
            self._highlighted_card.setProperty("highlighted", False)
            self._highlighted_card.setStyleSheet("")
            self._highlighted_card = None

    def _open_reader(self, fragment: dict[str, Any]) -> None:
        if self._on_open_reader is not None:
            self._on_open_reader(fragment)
