from PySide6.QtWidgets import QApplication, QWidget

from persona_atlas.ui.evidence import EvidencePanel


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
                    "heading_path": ["异化劳动"],
                    "paragraph_start": 3,
                    "paragraph_end": 3,
                    "page_start": 7,
                    "page_end": 7,
                    "text": "劳动产品成为一种异己的存在。",
                    "source_file": "originals/test.pdf",
                },
            ),
        },
    )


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
    assert "1844" in visible_text
    assert "完整" in visible_text
    assert "frag_1234567890abcdef" not in visible_text

    panel.reader_buttons[0].click()
    assert opened[0]["title"] == "1844年经济学哲学手稿"

    panel.toggle_button.click()
    assert panel.cards.isHidden()
    assert panel.toggle_button.text() == "› 查看依据 · 1 条"


def test_empty_evidence_has_no_entry(qtbot) -> None:
    panel = EvidencePanel(())
    qtbot.addWidget(panel)

    assert panel.toggle_button is None
    assert QApplication.instance() is not None
