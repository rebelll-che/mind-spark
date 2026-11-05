from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QWidget

from mind_spark.ui.evidence import (
    EvidencePanel,
    _CachedWordWrapLabel,
    format_location,
)


def evidence() -> tuple[dict[str, object], ...]:
    return (
        {
            "claim_text": "劳动产品成为一种异己的存在。",
            "kind": "direct",
            "fragments": (
                {
                    "fragment_id": "frag_1234567890abcdef",
                    "title": "1844年经济学哲学手稿",
                    "authors": ["卡尔·马克思"],
                    "contributors": [{"name": "测试译者", "role": "译者"}],
                    "edition": "测试版",
                    "dates": {"written": "1844"},
                    "text_status": "完整",
                    "heading_path": ["1844年经济学哲学手稿", "异化劳动"],
                    "paragraph_start": 3,
                    "paragraph_end": 3,
                    "page_start": 7,
                    "page_end": 7,
                    "text": "劳动产品作为一种异己的存在同劳动相对立。",
                    "source_file": "originals/test.pdf",
                },
            ),
        },
    )


def test_wrapped_evidence_text_reuses_measurement_at_the_same_width(qtbot) -> None:
    label = _CachedWordWrapLabel("一段需要自动换行的材料文字。")
    qtbot.addWidget(label)
    measured_widths: list[int] = []
    original_measure = label._measure_height_for_width

    def measure(width: int) -> int:
        measured_widths.append(width)
        return original_measure(width)

    label._measure_height_for_width = measure

    first_height = label.heightForWidth(320)
    second_height = label.heightForWidth(320)
    label.heightForWidth(480)

    assert second_height == first_height
    assert measured_widths == [320, 480]

    label.setText("文字改变后需要重新计算。")
    label.heightForWidth(320)
    assert measured_widths == [320, 480, 320]


def test_evidence_expands_below_answer_without_showing_internal_id(qtbot) -> None:
    opened: list[dict[str, object]] = []
    panel = EvidencePanel(evidence(), on_open_reader=opened.append)
    qtbot.addWidget(panel)

    assert panel.cards.isHidden()
    assert panel.toggle_button.text() == "› 查看依据 · 1 条"
    panel.toggle_button.click()

    assert not panel.cards.isHidden()
    assert panel.toggle_button.text() == "⌄ 收起依据 · 1 条"
    visible_text = " ".join(
        widget.text()
        for widget in panel.findChildren(QWidget)
        if hasattr(widget, "text") and callable(widget.text)
    )
    assert "1844年经济学哲学手稿" in visible_text
    assert "1. 1844年经济学哲学手稿" in visible_text
    assert "材料直接表达" not in visible_text
    assert "综合多份材料" not in visible_text
    assert "依据思想框架推演" not in visible_text
    assert "版本：测试版" in visible_text
    assert "位置：异化劳动 · 第 7 页" in visible_text
    assert "卡尔·马克思" not in visible_text
    assert "测试译者" not in visible_text
    assert "写作：1844" not in visible_text
    label_text = " ".join(label.text() for label in panel.findChildren(QLabel))
    assert "完整" not in label_text
    assert "frag_1234567890abcdef" not in visible_text

    panel.reader_buttons[0].click()
    assert opened[0]["title"] == "1844年经济学哲学手稿"

    panel.toggle_button.click()
    assert panel.cards.isHidden()
    assert panel.toggle_button.text() == "› 查看依据 · 1 条"


def test_evidence_card_only_shows_material_and_deduplicates_old_claims(qtbot) -> None:
    first = evidence()[0]
    second = {**first, "claim_text": "另一句回答。"}
    panel = EvidencePanel((first, second))
    qtbot.addWidget(panel)
    panel.toggle_button.click()

    assert panel.toggle_button.text() == "⌄ 收起依据 · 1 条"
    assert panel.cards.layout().count() == 1
    assert panel.findChild(QFrame, "evidenceClaimBlock") is None
    assert panel.findChild(QLabel, "evidenceClaimHeading") is None
    assert panel.findChild(QLabel, "evidenceClaim") is None
    assert panel.findChild(QFrame, "evidenceSourceBlock") is not None
    excerpt = QTextDocument()
    excerpt.setHtml(panel.findChild(QLabel, "evidenceExcerpt").text())
    assert excerpt.toPlainText() == (
        "劳动产品作为一种异己的存在同劳动相对立。"
    )
    for object_name in (
        "evidenceHeading", "evidenceEdition", "evidenceLocation", "evidenceExcerpt",
    ):
        label = panel.findChild(QLabel, object_name)
        assert isinstance(label, _CachedWordWrapLabel)
        assert label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse


def test_open_fragment_expands_and_highlights_its_card(qtbot) -> None:
    panel = EvidencePanel(evidence())
    qtbot.addWidget(panel)
    panel.show()
    card = panel.open_fragment("frag_1234567890abcdef")
    assert card is panel.cards.layout().itemAt(0).widget()
    assert not panel.cards.isHidden()
    assert card.property("highlighted")
    qtbot.waitUntil(lambda: not card.property("highlighted"), timeout=2500)


def test_location_uses_chapter_and_honest_normalized_paragraph_without_page() -> None:
    assert format_location(
        {
            "title": "共产党宣言",
            "heading_path": ["共产党宣言", "一、资产者和无产者"],
            "paragraph_start": 12,
            "paragraph_end": 13,
            "page_start": None,
            "page_end": None,
        }
    ) == "一、资产者和无产者 · 整理文本第 12–13 段"


def test_location_uses_reliable_page_instead_of_normalized_paragraph() -> None:
    assert format_location(
        {
            "title": "共产党宣言",
            "heading_path": ["共产党宣言", "一、资产者和无产者"],
            "paragraph_start": 12,
            "paragraph_end": 13,
            "page_start": 7,
            "page_end": 8,
        }
    ) == "一、资产者和无产者 · 第 7–8 页"


def test_empty_evidence_has_no_entry(qtbot) -> None:
    panel = EvidencePanel(())
    qtbot.addWidget(panel)

    assert panel.toggle_button is None
    assert QApplication.instance() is not None
