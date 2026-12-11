from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QLabel

from mind_spark.ui.evidence import (
    EvidencePanel,
    EvidenceWorkspace,
    format_location,
    source_preview,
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
                    "text": "劳动产品作为一种异己的存在同劳动相对立。" * 5,
                    "source_file": "originals/test.pdf",
                },
            ),
        },
    )


def test_evidence_panel_deduplicates_fragments_and_triggers_sources(qtbot) -> None:
    first = evidence()[0]
    second = {**first, "claim_text": "另一句回答。"}
    calls: list[tuple[int | None, object]] = []
    panel = EvidencePanel(
        (first, second),
        on_open_sources=lambda number, trigger: calls.append((number, trigger)),
    )
    qtbot.addWidget(panel)

    assert len(panel.fragments) == 1
    assert panel.fragment_numbers == {"frag_1234567890abcdef": 1}
    assert panel.toggle_button is not None
    assert panel.toggle_button.text() == "1 处原文"
    panel.toggle_button.click()
    assert calls == [(None, panel.toggle_button)]


def test_evidence_workspace_selects_card_previews_excerpt_and_expands_accordion(qtbot) -> None:
    copied_notices: list[str] = []
    panel = EvidencePanel(evidence())
    workspace = EvidenceWorkspace(on_copy=copied_notices.append)
    qtbot.addWidget(workspace)
    workspace.show()

    selected_signals: list[int] = []
    workspace.source_selected.connect(selected_signals.append)
    workspace.set_sources(1, panel.fragments)
    assert workspace.is_showing_list()
    assert workspace.heading.text() == "原著依据"
    assert workspace.count_badge.text() == "1"
    assert not hasattr(workspace, "metadata")

    excerpt_label = workspace.findChild(QLabel, "sourceExcerpt")
    assert excerpt_label is not None
    assert not excerpt_label.isHidden()
    doc = QTextDocument()
    doc.setHtml(excerpt_label.text())
    assert doc.toPlainText().endswith("…")
    assert len(doc.toPlainText()) == 65
    assert excerpt_label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse

    workspace.select_source(1)
    QApplication.processEvents()
    assert selected_signals == [1]
    assert excerpt_label.isHidden()

    visible_text = " ".join(
        label.text() for label in workspace.findChildren(QLabel) if not label.isHidden()
    )
    assert "1844年经济学哲学手稿" in visible_text
    assert "测试版" in visible_text
    assert "异化劳动 · 第 7 页" in visible_text
    assert "直接引证" in visible_text
    assert "frag_1234567890abcdef" not in visible_text
    assert "originals/test.pdf" not in visible_text

    reader_label = workspace.findChild(QLabel, "readerExcerptText")
    assert reader_label is not None and not reader_label.isHidden()
    reader_doc = QTextDocument()
    reader_doc.setHtml(reader_label.text())
    assert reader_doc.toPlainText() == panel.fragments[0]["text"]

    workspace._copy_buttons[1].click()
    clipboard_text = QApplication.clipboard().text()
    assert panel.fragments[0]["text"] in clipboard_text
    assert "《1844年经济学哲学手稿》" in clipboard_text
    assert "frag_1234567890abcdef" not in clipboard_text
    assert "originals/test.pdf" not in clipboard_text
    assert copied_notices == ["已复制引文与出处"]

    workspace._select_buttons[1].click()
    QApplication.processEvents()
    assert selected_signals == [1, 0]
    assert not excerpt_label.isHidden()
    assert workspace._expand_boxes[1].isHidden()
    assert not reader_label.isVisible()


def test_evidence_citation_kind_omits_legacy_claim_badge(qtbot) -> None:
    modern_claim = {
        "claim_text": "",
        "kind": "citation",
        "fragments": evidence()[0]["fragments"],
    }
    panel = EvidencePanel((modern_claim,))
    workspace = EvidenceWorkspace()
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.set_sources(1, panel.fragments)
    workspace.select_source(1)
    QApplication.processEvents()

    assert workspace.findChild(QLabel, "claimKindPill") is None
    assert workspace.findChild(QLabel, "claimSummaryLabel") is None


def test_evidence_workspace_shows_notice_when_fragment_text_missing(qtbot) -> None:
    workspace = EvidenceWorkspace()
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.set_sources(1, ({"fragment_id": "frag_0000000000000001", "title": "缺失片段", "text": ""},))

    assert 1 not in workspace._read_buttons
    labels = [label.text() for label in workspace.findChildren(QLabel) if not label.isHidden()]
    assert "此片段无法读取。" in labels


def test_source_preview_collapses_whitespace_and_truncates() -> None:
    assert source_preview("  第一句 \n  第二句  ", limit=10) == "第一句 第二句"
    assert source_preview("a" * 70, limit=64) == ("a" * 64) + "…"
    assert (
        source_preview(
            "绝对必要和**极其迫切**的任务[<sup>[1]</sup>](https://www.marxists.org/chinese/lenin-cworks/06/003.htm#_ftn1)。"
        )
        == "绝对必要和极其迫切的任务。"
    )


def test_location_uses_leaf_chapter_without_normalized_paragraph() -> None:
    assert (
        format_location(
            {
                "title": "资本论 第一卷",
                "heading_path": [
                    "资本论 第一卷",
                    "第四篇 相对剩余价值的生产",
                    "3. 机器生产对工人的直接影响",
                ],
                "paragraph_start": 1054,
                "paragraph_end": 1058,
                "page_start": None,
                "page_end": None,
            }
        )
        == "3. 机器生产对工人的直接影响"
    )
    assert (
        format_location(
            {
                "title": "怎么办？",
                "heading_path": [
                    "怎么办？",
                    "怎么办？我们运动中的迫切问题[<sup>[1]</sup>](https://www.marxists.org/chinese/lenin-cworks/06/003.htm#_ftn1)",
                    "（五）工人阶级是先进战士",
                ],
                "paragraph_start": 124,
                "paragraph_end": 126,
            }
        )
        == "（五）工人阶级是先进战士"
    )
    assert (
        format_location(
            {
                "title": "临时中央委员会就若干问题给代表的指示",
                "heading_path": [
                    "临时中央委员会就若干问题给代表的指示",
                    "正文及出版说明",
                    "6.工会（工联）。它们的过去、现在和未来",
                ],
            }
        )
        == "6.工会（工联）。它们的过去、现在和未来"
    )
    assert (
        format_location(
            {
                "title": "短文标题",
                "heading_path": ["短文标题", "正文与原出版说明"],
                "paragraph_start": 1,
                "paragraph_end": 3,
            }
        )
        == ""
    )


def test_evidence_workspace_prevents_horizontal_clipping_on_expand(qtbot) -> None:
    workspace = EvidenceWorkspace()
    qtbot.addWidget(workspace)
    workspace.setFixedSize(376, 680)
    fragments = (
        {
            "fragment_id": "frag_long_url_000001",
            "title": "资本论 第一卷",
            "authors": ["卡尔·马克思"],
            "heading_path": ["资本论 第一卷", "第四篇 相对剩余价值的生产", "3. 机器生产对工人的直接影响"],
            "text": (
                "测试超长链接与强调：**极其迫切** "
                "https://www.marxists.org/chinese/marx-engels/me23/me23_very_long_unbroken_anchor_identifier_for_test_1234567890.htm#_ftnref1234567890"
            ),
        },
        {
            "fragment_id": "frag_long_url_000002",
            "title": "临时中央委员会就若干问题给代表的指示",
            "authors": ["卡尔·马克思"],
            "heading_path": [
                "临时中央委员会就若干问题给代表的指示",
                "6.工会（工联）。它们的过去、现在和未来",
            ],
            "text": "资本是一种集中的社会力量。",
        },
    )
    workspace.set_sources(2, fragments)
    workspace.show()
    QApplication.processEvents()

    workspace.select_source(1)
    qtbot.wait(280)
    QApplication.processEvents()

    body = workspace._list_scroll.widget()
    viewport = workspace._list_scroll.viewport()
    assert body.width() <= viewport.width()
    assert workspace._list_scroll.horizontalScrollBar().value() == 0
    assert workspace._list_scroll.horizontalScrollBar().maximum() == 0
    for card in workspace._cards:
        assert card.x() >= 0
        assert card.x() + card.width() <= viewport.width()


def test_location_uses_reliable_page_instead_of_normalized_paragraph() -> None:
    assert (
        format_location(
            {
                "title": "共产党宣言",
                "heading_path": ["共产党宣言", "一、资产者和无产者"],
                "paragraph_start": 12,
                "paragraph_end": 13,
                "page_start": 7,
                "page_end": 8,
            }
        )
        == "一、资产者和无产者 · 第 7–8 页"
    )


def test_empty_evidence_has_no_entry(qtbot) -> None:
    panel = EvidencePanel(())
    qtbot.addWidget(panel)

    assert panel.toggle_button is None
