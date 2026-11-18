import json

import pytest

from mind_spark.agent.runner import TraceEvent
from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtGui import QFont, QKeySequence, QPaintEvent
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QToolButton, QScrollArea

from mind_spark.ui.messages import (
    AssistantMessage,
    ReasoningPanel,
    RunStateMessage,
    TraceDialog,
    _render_answer,
)


def test_assistant_message_shows_answer_and_folded_evidence_without_ids(qtbot) -> None:
    opened: list[dict[str, object]] = []
    message = AssistantMessage(
        "人的活动会在异化劳动中与自己相分离。",
        (
            {
                "claim_text": "人的活动会在异化劳动中与自己相分离",
                "kind": "direct",
                "fragments": (
                    {
                        "fragment_id": "frag_1234567890abcdef",
                        "title": "1844年经济学哲学手稿",
                        "text": "人的活动成为异己的活动。",
                    },
                ),
            },
        ),
        on_open_reader=opened.append,
        on_open_trace=lambda: None,
    )
    qtbot.addWidget(message)

    assert "人的活动会在异化劳动中与自己相分离" in message.answer_label.toPlainText()
    assert message.evidence_panel.cards.isHidden()
    assert "frag_1234567890abcdef" not in message.visible_text()
    assert message.trace_button.text() == "查看运行过程"


@pytest.mark.parametrize(
    ("duration_seconds", "expected"),
    [
        (0, "用时 0 秒"),
        (12.4, "用时 12 秒"),
        (12.5, "用时 13 秒"),
        (59.4, "用时 59 秒"),
        (59.5, "用时 1 分钟 0 秒"),
        (65, "用时 1 分钟 5 秒"),
        (3599.4, "用时 59 分钟 59 秒"),
        (3599.5, "用时 1 小时 0 分钟 0 秒"),
        (3661, "用时 1 小时 1 分钟 1 秒"),
    ],
)
def test_assistant_message_formats_rounded_duration_in_process_toggle(
    qtbot,
    duration_seconds,
    expected,
) -> None:
    message = AssistantMessage("回答", reasoning="思考文字", duration_seconds=duration_seconds)
    qtbot.addWidget(message)

    assert message.reasoning_panel.toggle.text() == expected


def test_duration_is_the_only_process_heading_above_answer(qtbot) -> None:
    message = AssistantMessage("正式回答", reasoning="中间过程", duration_seconds=65)
    qtbot.addWidget(message)
    message.show()
    panel = message.reasoning_panel
    assert panel is not None
    assert message.layout().indexOf(panel) < message.layout().indexOf(message.answer_label)
    headings = [
        widget.text()
        for widget in message.findChildren(QLabel) + message.findChildren(QToolButton)
        if widget.isVisible() and (widget.text().startswith("用时") or widget.text() == "思考过程")
    ]
    assert headings == ["用时 1 分钟 5 秒"]
    assert panel.toggle.text() == headings[0]
    assert panel.text_label.isHidden()
    assert panel.toggle.arrowType() == Qt.ArrowType.RightArrow
    qtbot.mouseClick(panel.toggle, Qt.MouseButton.LeftButton)
    assert not panel.text_label.isHidden()
    assert panel.toggle.arrowType() == Qt.ArrowType.DownArrow
    qtbot.mouseClick(panel.toggle, Qt.MouseButton.LeftButton)
    assert panel.text_label.isHidden()
    assert panel.toggle.arrowType() == Qt.ArrowType.RightArrow
    assert message.visible_text() == "正式回答"


def test_duration_without_reasoning_is_text_above_answer_not_empty_toggle(qtbot) -> None:
    message = AssistantMessage("直接回答", duration_seconds=65)
    qtbot.addWidget(message)
    message.show()
    panel = message.reasoning_panel
    assert panel is not None
    assert message.layout().indexOf(panel) < message.layout().indexOf(message.answer_label)
    assert panel.findChildren(QToolButton) == []
    assert [label.text() for label in panel.findChildren(QLabel) if label.isVisible()] == [
        "用时 1 分钟 5 秒",
    ]


def test_live_reasoning_expands_on_first_delta_and_can_roll_back(qtbot) -> None:
    panel = ReasoningPanel()
    qtbot.addWidget(panel)
    assert panel.isHidden()
    panel.append_text("先考虑 frag_1234567890abcdef。")
    assert panel.toggle.text() == "思考过程"
    assert not panel.isHidden()
    assert not panel.text_label.isHidden()
    assert panel.toggle.arrowType() == Qt.ArrowType.DownArrow
    original = panel.text_label.text()
    panel.append_text("\n\n断流的尝试")
    panel.reset_to(len(original))
    assert panel.text_label.text() == original
    panel.reset_to(0)
    assert panel.isHidden()


def test_saved_reasoning_is_collapsed_and_plain_text(qtbot) -> None:
    message = AssistantMessage("正式回答", reasoning="<b>模型的原始思考</b>")
    qtbot.addWidget(message)
    panel = message.reasoning_panel
    assert panel is not None
    assert panel.toggle.text() == "思考过程"
    assert panel.text_label.isHidden()
    assert panel.toggle.arrowType() == Qt.ArrowType.RightArrow
    panel.toggle.click()
    assert not panel.text_label.isHidden()
    assert panel.text_label.text() == "<b>模型的原始思考</b>"
    assert panel.text_label.textFormat() == Qt.TextFormat.PlainText
    assert message.visible_text() == "正式回答"


def test_answer_without_reasoning_has_no_empty_process_panel(qtbot) -> None:
    message = AssistantMessage("直接回答")
    qtbot.addWidget(message)
    assert message.reasoning_panel is None


def test_run_state_message_explains_retry_and_trace(qtbot) -> None:
    retried: list[bool] = []
    message = RunStateMessage(
        "失败",
        "连接在线模型失败，可以重试。",
        on_retry=lambda: retried.append(True),
        on_open_trace=lambda: None,
    )
    qtbot.addWidget(message)

    message.retry_button.click()
    assert retried == [True]
    assert message.trace_button is not None


def test_run_state_message_can_offer_settings_link(qtbot) -> None:
    opened: list[bool] = []
    message = RunStateMessage(
        "失败",
        "API Key 无效或没有访问权限，请检查模型设置。",
        on_open_settings=lambda: opened.append(True),
    )
    qtbot.addWidget(message)

    assert message.settings_link is not None
    assert "打开设置" in message.settings_link.text()
    message.settings_link.linkActivated.emit("settings")

    assert opened == [True]


def test_run_state_message_omits_settings_link_for_unrelated_failure(qtbot) -> None:
    message = RunStateMessage("失败", "本地材料库暂时不可用，请检查材料库后重试。")
    qtbot.addWidget(message)

    assert message.settings_link is None


def test_trace_dialog_renders_ordered_events_for_developers(qtbot) -> None:
    dialog = TraceDialog(
        (
            TraceEvent(0, "model_request", 0, {"model": "deepseek-flash"}),
            TraceEvent(
                1,
                "tool_result",
                32,
                {"query": "异化劳动"},
                duration_seconds=1.26,
            ),
        )
    )
    qtbot.addWidget(dialog)

    assert dialog.step_list.count() == 2
    assert dialog.step_list.item(0).text() == "1. model_request"
    assert dialog.step_list.item(1).text() == "2. tool_result · 1.3 秒"
    assert '"model": "deepseek-flash"' in dialog.viewer.toPlainText()
    assert "异化劳动" not in dialog.viewer.toPlainText()

    dialog.step_list.setCurrentRow(1)

    assert '"query": "异化劳动"' in dialog.viewer.toPlainText()
    assert "deepseek-flash" not in dialog.viewer.toPlainText()


def test_trace_dialog_uses_the_shared_dialog_style(qtbot) -> None:
    dialog = TraceDialog(())
    qtbot.addWidget(dialog)

    assert dialog.objectName() == "traceDialog"
    assert dialog.viewer.objectName() == "traceViewer"


def test_trace_dialog_wraps_long_json_without_changing_logical_lines_or_copy(
    qtbot,
    monkeypatch,
) -> None:
    payload = {
        "content": "第一行\n第二行",
        "long_value": "x" * 500,
        "finish_reason": "stop",
    }
    expected_json = json.dumps(payload, ensure_ascii=False, indent=2)
    dialog = TraceDialog(
        (
            TraceEvent(
                0,
                "model_response",
                10,
                payload,
            ),
        )
    )
    qtbot.addWidget(dialog)
    dialog.resize(680, 500)
    dialog.show()
    qtbot.wait(20)

    assert isinstance(dialog.viewer, QPlainTextEdit)
    assert dialog.viewer.font().fixedPitch()
    assert dialog.viewer.font().styleHint() == QFont.StyleHint.Monospace
    assert (
        dialog.viewer.lineWrapMode()
        == QPlainTextEdit.LineWrapMode.WidgetWidth
    )
    assert (
        dialog.viewer.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    assert dialog.viewer.horizontalScrollBar().maximum() == 0
    assert dialog.viewer.line_number_area.objectName() == "traceLineNumberArea"
    assert dialog.viewer.line_number_area_width() > 0

    assert dialog.viewer.toPlainText() == expected_json
    logical_line_count = expected_json.count("\n") + 1
    assert dialog.viewer.blockCount() == logical_line_count
    long_value_block = dialog.viewer.document().firstBlock()
    while (
        long_value_block.isValid()
        and '"long_value"' not in long_value_block.text()
    ):
        long_value_block = long_value_block.next()
    assert long_value_block.isValid()
    narrow_height = dialog.viewer.blockBoundingRect(long_value_block).height()
    assert narrow_height > (
        dialog.viewer.blockBoundingRect(dialog.viewer.document().firstBlock()).height()
    )

    dialog.resize(1200, 500)
    qtbot.wait(20)
    assert dialog.viewer.toPlainText() == expected_json
    assert dialog.viewer.blockCount() == logical_line_count
    assert dialog.viewer.blockBoundingRect(long_value_block).height() < narrow_height
    assert dialog.viewer.horizontalScrollBar().maximum() == 0

    drawn_line_numbers: list[tuple[str, int]] = []

    class RecordingPainter:
        def __init__(self, _target) -> None:
            pass

        def fillRect(self, *_args) -> None:  # noqa: N802
            pass

        def setPen(self, *_args) -> None:  # noqa: N802
            pass

        def drawText(  # noqa: N802
            self,
            _x,
            y,
            _width,
            _height,
            _alignment,
            label,
        ) -> None:
            drawn_line_numbers.append((label, y))

    monkeypatch.setattr("mind_spark.ui.messages.QPainter", RecordingPainter)
    dialog.viewer.paint_line_number_area(
        QPaintEvent(dialog.viewer.line_number_area.rect())
    )
    assert [label for label, _y in drawn_line_numbers] == [
        str(number) for number in range(1, logical_line_count + 1)
    ]
    line_positions = dict(drawn_line_numbers)
    assert line_positions["4"] - line_positions["3"] >= round(
        dialog.viewer.blockBoundingRect(long_value_block).height()
    ) - 1

    dialog.viewer.selectAll()
    dialog.viewer.copy()
    assert QApplication.clipboard().text() == expected_json


def test_html_in_answer_is_shown_as_literal_text(qtbot) -> None:
    message = AssistantMessage("<b>这不是格式</b>")
    qtbot.addWidget(message)

    assert message.answer_label.toPlainText() == "<b>这不是格式</b>"


def test_trace_preserves_provider_null_usage(qtbot) -> None:
    dialog = TraceDialog(
        (TraceEvent(0, "model_response", 10, {"usage": None}),)
    )
    qtbot.addWidget(dialog)

    assert '"usage": null' in dialog.viewer.toPlainText()


def test_trace_preserves_missing_cache_usage_fields_as_null(qtbot) -> None:
    dialog = TraceDialog(
        (
            TraceEvent(
                0,
                "model_response",
                10,
                {
                    "usage": {
                        "prompt_tokens": 12,
                        "prompt_cache_hit_tokens": None,
                        "prompt_cache_miss_tokens": None,
                    }
                },
            ),
        )
    )
    qtbot.addWidget(dialog)

    assert dialog.viewer.toPlainText().count("null") == 2


def test_trace_ctrl_f_finds_across_steps_and_moves_between_matches(qtbot) -> None:
    dialog = TraceDialog(
        (
            TraceEvent(0, "model_request", 0, {"content": "第一步"}),
            TraceEvent(1, "tool_result", 10, {"content": "寻找异化劳动"}),
            TraceEvent(2, "model_response", 20, {"content": "解释异化"}),
        )
    )
    qtbot.addWidget(dialog)
    dialog.show()

    assert (
        dialog.find_shortcut.key().matches(QKeySequence("Ctrl+F"))
        == QKeySequence.SequenceMatch.ExactMatch
    )
    dialog.find_shortcut.activated.emit()
    assert dialog.search_edit.isVisible()
    dialog.search_edit.setText("异化")
    dialog.find_next_button.click()
    assert dialog.step_list.currentRow() == 1
    assert dialog.viewer.textCursor().selectedText() == "异化"

    dialog.find_next_button.click()
    assert dialog.step_list.currentRow() == 2
    dialog.find_previous_button.click()
    assert dialog.step_list.currentRow() == 1


def test_in_memory_trace_redacts_authentication_fields(qtbot) -> None:
    dialog = TraceDialog(
        (
            TraceEvent(
                0,
                "model_request",
                10,
                {
                    "Authorization": "Bearer secret",
                    "nested": {"api_key": "secret-key", "content": "保留"},
                },
            ),
        )
    )
    qtbot.addWidget(dialog)

    text = dialog.viewer.toPlainText()
    assert "secret" not in text
    assert text.count("[REDACTED]") == 2
    assert "保留" in text


def test_inline_citations_open_deduplicated_material_cards(qtbot) -> None:
    first = "frag_1234567890abcdef"
    second = "frag_abcdef1234567890"
    message = AssistantMessage(
        f"第一句。[^{first}]\n\n第二句。[^{first}][^{second}]",
        ({"fragments": [
            {"fragment_id": first, "title": "作品甲", "text": "甲材料"},
            {"fragment_id": second, "title": "作品乙", "text": "乙材料"},
        ]},),
    )
    qtbot.addWidget(message)
    message.resize(650, 450)
    message.show()
    panel = message.evidence_panel
    assert "frag_" not in message.visible_text()
    assert "frag_" not in message.answer_label.toPlainText()
    assert "1, 2" in message.answer_label.toPlainText()
    assert panel.cards.layout().count() == 2
    assert panel.cards.isHidden()

    message.answer_label.citation_activated.emit(QUrl("evidence:2"))
    assert not panel.cards.isHidden()
    target = panel.cards.layout().itemAt(1).widget()
    assert target.property("highlighted")


def test_answer_markdown_renders_but_literal_html_remains_visible(qtbot) -> None:
    message = AssistantMessage("**关键观点**\n\n<b>字面标签</b>")
    qtbot.addWidget(message)
    assert message.answer_label.toPlainText() == "关键观点\n<b>字面标签</b>"
    page_html, _ = _render_answer("**关键观点**\n\n<b>字面标签</b>", {})
    assert "<strong>关键观点</strong>" in page_html
    assert "<b>字面标签</b>" not in page_html  # literal HTML stays escaped, inert text
    assert "&lt;b&gt;字面标签&lt;/b&gt;" in page_html
    assert "<script" not in page_html


def test_markdown_comparison_table_renders_rows_with_citations() -> None:
    identifier = "frag_1234567890abcdef"
    answer = f"| 作品 | 主题 |\n| --- | --- |\n| 国家与革命[^{identifier}] | 国家理论 |"

    page_html, plain_text = _render_answer(answer, {identifier: 1})

    assert "<table>" in page_html
    assert "<th>作品</th>" in page_html
    assert '<td>国家与革命<sup class="citation"><a href="evidence:1">1</a></sup></td>' in page_html
    assert "国家与革命1" in plain_text


def test_citations_in_markdown_link_titles_leave_the_link_intact() -> None:
    identifier = "frag_1234567890abcdef"
    answer = f'[章节](https://example.com/ "章节说明 [^{identifier}]")和依据[^{identifier}]'

    page_html, plain_text = _render_answer(answer, {identifier: 1})

    assert f'<a href="https://example.com/" title="章节说明 [^{identifier}]">章节</a>' in page_html
    assert page_html.count('<sup class="citation">') == 1
    assert plain_text == "章节和依据1"


@pytest.mark.parametrize("answer, emphasized", [
    ("**效率提高了，省下来的时间却不归你支配——这是问题的关键。**工具把一件活压缩了。",
     "效率提高了，省下来的时间却不归你支配——这是问题的关键。"),
    ("这是**“重点”**后面的解释。", "“重点”"),
    ("这是**（重点）**后面的解释。", "（重点）"),
    ("这是**重点。**Next", "重点。"),
])
def test_chinese_emphasis_beside_punctuation_renders_without_changing_text(answer, emphasized):
    page_html, plain = _render_answer(answer, {})
    assert f"<strong>{emphasized}</strong>" in page_html
    assert plain == answer.replace("**", "")


@pytest.mark.parametrize("answer, literal", [
    (r"\*\*重点。\*\*继续", "**重点。**继续"),
    ("`**重点。**继续`", "**重点。**继续"),
    ("```text\n**重点。**继续\n```", "**重点。**继续"),
    ("**foo.**bar", "**foo.**bar"),
    ("中__文。__继续", "中__文。__继续"),
])
def test_chinese_emphasis_keeps_literal_markers_and_english_rules(answer, literal):
    page_html, plain = _render_answer(answer, {})
    assert "<strong>" not in page_html
    assert plain == literal


def test_citation_link_is_the_only_navigation_the_answer_page_allows(qtbot) -> None:
    message = AssistantMessage("正式回答")
    qtbot.addWidget(message)
    page = message.answer_label.page()
    received: list[QUrl] = []
    page.citation_activated.connect(received.append)

    allowed = page.acceptNavigationRequest(
        QUrl("evidence:1"), QWebEnginePage.NavigationType.NavigationTypeLinkClicked, True,
    )
    assert allowed is False
    assert received == [QUrl("evidence:1")]

    received.clear()
    blocked = page.acceptNavigationRequest(
        QUrl("https://example.com"), QWebEnginePage.NavigationType.NavigationTypeLinkClicked, True,
    )
    assert blocked is False
    assert received == []
    assert page.settings().testAttribute(
        QWebEngineSettings.WebAttribute.LocalStorageEnabled
    ) is False


def test_answer_height_follows_actual_browser_reflow_in_both_directions(qtbot) -> None:
    # Run with QT_QPA_PLATFORM=windows for native viewport/compositor coverage.
    # The former mock-only test hid a real ordering bug: resizeEvent queried
    # the OLD Chromium layout and nothing measured again after reflow.
    message = AssistantMessage("这是一段比较长的回答，需要在变窄时保持内容完整。" * 80)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(message)
    qtbot.addWidget(scroll)
    scroll.resize(1050, 650)
    scroll.show()
    answer = message.answer_label
    qtbot.waitUntil(lambda: answer.height() > 100, timeout=8000)
    wide_height = answer.height()
    scroll.resize(500, 650)
    qtbot.waitUntil(lambda: answer.height() > wide_height * 1.5, timeout=3000)
    scroll.resize(1050, 650)
    qtbot.waitUntil(lambda: abs(answer.height() - wide_height) <= 2, timeout=3000)


def test_answer_applies_the_measured_height_once_rounded(qtbot) -> None:
    message = AssistantMessage("正式回答")
    qtbot.addWidget(message)
    message.answer_label._apply_height(123.4)
    assert message.answer_label.height() == 124
    message.answer_label._apply_height("not a number")
    assert message.answer_label.height() == 124


def test_answer_page_disables_its_own_internal_scrollbar(qtbot) -> None:
    page_html, _ = _render_answer("正文", {})
    assert "overflow: hidden" in page_html


def test_citation_scrolls_to_top_of_a_long_material_card(qtbot) -> None:
    identifier = "frag_1234567890abcdef"
    message = AssistantMessage(
        f"这句有依据。[^{identifier}]",
        ({"fragments": [{
            "fragment_id": identifier,
            "title": "长材料的标题",
            "text": "这是一段很长的原文，需要向下滚动阅读。\n" * 150,
        }]},),
    )
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(message)
    scroll.resize(650, 400)
    qtbot.addWidget(scroll)
    scroll.show()
    qtbot.wait(20)
    message.answer_label.citation_activated.emit(QUrl("evidence:1"))
    qtbot.wait(40)
    heading = message.evidence_panel.findChild(QLabel, "evidenceHeading")
    point = heading.mapTo(scroll.viewport(), QPoint(0, 0))
    assert 0 <= point.y() <= 60


@pytest.mark.parametrize("wrapper", ["inline", "fenced"])
def test_citation_inside_markdown_code_is_a_clickable_number(qtbot, wrapper) -> None:
    identifier = "frag_1234567890abcdef"
    content = f"这句话。😀[^{identifier}]"
    if wrapper == "inline":
        answer = "引用 " + chr(96) + content + chr(96) + "。"
    else:
        fence = chr(96) * 3
        answer = fence + "text\n" + content + "\n" + fence
    page_html, plain_text = _render_answer(answer, {identifier: 1})
    assert "frag_" not in plain_text
    assert "evidence:" not in plain_text
    assert '<sup class="citation"><a href="evidence:1">1</a></sup>' in page_html

    message = AssistantMessage(answer, ({"fragments": [{
        "fragment_id": identifier, "title": "原文", "text": "材料",
    }]},))
    qtbot.addWidget(message)
    message.answer_label.citation_activated.emit(QUrl("evidence:1"))
    assert not message.evidence_panel.cards.isHidden()
    assert message.evidence_panel.cards.layout().itemAt(0).widget().property("highlighted")


def test_citation_placeholder_does_not_replace_original_answer_text(qtbot) -> None:
    identifier = "frag_1234567890abcdef"
    literal = "MINDSPARKCITATION0END"
    message = AssistantMessage(
        f"{literal} 是普通文字。它有依据。[^{identifier}]",
        ({"fragments": [{
            "fragment_id": identifier, "title": "原文", "text": "材料",
        }]},),
    )
    qtbot.addWidget(message)
    assert literal in message.answer_label.toPlainText()
    assert message.answer_label.toPlainText().endswith("1")
