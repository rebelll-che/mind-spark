import json

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWidgets import QApplication, QScrollArea

from mind_spark.agent.runner import TraceEvent
from mind_spark.ui.messages import (
    AssistantMessage,
    ReasoningPanel,
    RunProgressCard,
    RunStateMessage,
    TraceDialog,
    _render_answer,
)


def test_assistant_message_renders_actions_and_opens_sources_without_ids(qtbot) -> None:
    opened: list[int | None] = []
    traces: list[bool] = []
    copied: list[str] = []
    message = AssistantMessage(
        "人的活动会在异化劳动中与自己相分离。[^frag_1234567890abcdef]",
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
        on_open_sources=lambda number, _trigger: opened.append(number),
        on_open_trace=lambda: traces.append(True),
        on_copy=copied.append,
    )
    qtbot.addWidget(message)

    assert "人的活动会在异化劳动中与自己相分离" in message.answer_label.toPlainText()
    assert "frag_1234567890abcdef" not in message.visible_text()
    message.evidence_panel.toggle_button.click()
    message.answer_label.citation_activated.emit(QUrl("evidence:1"))
    assert opened == [None, 1]

    message.copy_button.click()
    assert copied and "人的活动会在异化劳动中与自己相分离" in copied[0]
    assert QApplication.clipboard().text() == copied[0]

    assert message.trace_button is not None
    message.trace_button.click()
    assert traces == [True]


@pytest.mark.parametrize(
    ("duration_seconds", "expected"),
    [
        (0, "思考过程 · 0 秒"),
        (12.4, "思考过程 · 12 秒"),
        (12.5, "思考过程 · 13 秒"),
        (59.4, "思考过程 · 59 秒"),
        (59.5, "思考过程 · 1 分钟 0 秒"),
        (65, "思考过程 · 1 分钟 5 秒"),
        (3599.5, "思考过程 · 1 小时 0 分钟 0 秒"),
    ],
)
def test_assistant_message_formats_rounded_duration_in_reasoning_toggle(
    qtbot,
    duration_seconds,
    expected,
) -> None:
    message = AssistantMessage("回答", reasoning="思考文字", duration_seconds=duration_seconds)
    qtbot.addWidget(message)

    assert message.reasoning_panel.toggle.text() == expected


def test_live_reasoning_expands_on_first_delta_and_can_roll_back(qtbot) -> None:
    panel = ReasoningPanel()
    qtbot.addWidget(panel)
    assert panel.isHidden()
    panel.append_text("先考虑 frag_1234567890abcdef。")
    assert not panel.isHidden()
    assert not panel.text_label.isHidden()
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
    assert panel.text_label.isHidden()
    panel.toggle.click()
    assert not panel.text_label.isHidden()
    assert panel.text_label.text() == "<b>模型的原始思考</b>"
    assert panel.text_label.textFormat() == Qt.TextFormat.PlainText
    panel.toggle.click()
    assert panel.text_label.isHidden()
    assert message.visible_text() == "正式回答"


def test_answer_without_reasoning_has_no_empty_process_panel(qtbot) -> None:
    message = AssistantMessage("直接回答")
    qtbot.addWidget(message)
    assert message.reasoning_panel is None


def test_run_progress_card_maps_phases_cleanly(qtbot) -> None:
    card = RunProgressCard()
    qtbot.addWidget(card)
    card.set_phase("正在检索相关原著")
    assert card.title_label.text() == "正在查找原著…"
    assert card.detail_label.isHidden()
    card.set_phase("正在生成回答")
    assert card.title_label.text() == "正在生成回答…"
    card.set_phase("正在停止")
    assert card.title_label.text() == "正在停止…"


def test_run_state_message_supports_retry_settings_and_trace_buttons(qtbot) -> None:
    retried: list[bool] = []
    opened: list[bool] = []
    traced: list[bool] = []
    message = RunStateMessage(
        "回答失败",
        "API Key 无效或没有访问权限，请检查模型设置。",
        on_retry=lambda: retried.append(True),
        on_open_settings=lambda: opened.append(True),
        on_open_trace=lambda: traced.append(True),
    )
    qtbot.addWidget(message)

    assert message.retry_button is not None
    assert message.settings_button is not None
    assert message.trace_button is not None
    message.retry_button.click()
    message.settings_button.click()
    message.trace_button.click()
    assert retried == [True]
    assert opened == [True]
    assert traced == [True]


def test_run_state_message_omits_settings_button_for_unrelated_failure(qtbot) -> None:
    message = RunStateMessage("回答失败", "本地材料库暂时不可用，请检查材料库后重试。")
    qtbot.addWidget(message)

    assert message.settings_button is None


def test_trace_dialog_renders_ordered_events_and_type_code(qtbot) -> None:
    copied: list[str] = []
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
        ),
        context_text="第 1 轮 · 回答完成 · 异化劳动",
        on_copy=copied.append,
    )
    qtbot.addWidget(dialog)

    assert dialog.step_list.count() == 2
    assert dialog.type_label.text() == "model_request"
    assert '"model": "deepseek-flash"' in dialog.viewer.toPlainText()
    assert "异化劳动" not in dialog.viewer.toPlainText()

    dialog.step_list.setCurrentRow(1)
    assert dialog.type_label.text() == "tool_result"
    assert '"query": "异化劳动"' in dialog.viewer.toPlainText()
    dialog.copy_json_button.click()
    assert copied and '"query": "异化劳动"' in copied[0]


def test_trace_dialog_wraps_long_json_without_changing_logical_lines_or_copy(qtbot) -> None:
    payload = {
        "content": "第一行\n第二行",
        "long_value": "x" * 500,
        "finish_reason": "stop",
    }
    expected_json = json.dumps(payload, ensure_ascii=False, indent=2)
    dialog = TraceDialog((TraceEvent(0, "model_response", 10, payload),))
    qtbot.addWidget(dialog)
    dialog.resize(680, 500)
    dialog.show()
    qtbot.wait(20)

    assert dialog.viewer.horizontalScrollBar().maximum() == 0
    assert dialog.viewer.toPlainText() == expected_json
    logical_line_count = expected_json.count("\n") + 1
    assert dialog.viewer.blockCount() == logical_line_count

    dialog.viewer.selectAll()
    dialog.viewer.copy()
    assert QApplication.clipboard().text() == expected_json


def test_trace_preserves_provider_null_usage_and_redacts_secrets(qtbot) -> None:
    dialog = TraceDialog(
        (
            TraceEvent(
                0,
                "model_request",
                10,
                {
                    "Authorization": "Bearer secret",
                    "nested": {"api_key": "secret-key", "content": "保留"},
                    "usage": {"prompt_tokens": 12, "prompt_cache_hit_tokens": None},
                },
            ),
        )
    )
    qtbot.addWidget(dialog)

    text = dialog.viewer.toPlainText()
    assert "secret" not in text
    assert text.count("[REDACTED]") == 2
    assert '"prompt_cache_hit_tokens": null' in text
    assert "保留" in text


def test_trace_search_finds_across_steps_and_cycles_matches(qtbot) -> None:
    host = QScrollArea()
    dialog = TraceDialog(
        (
            TraceEvent(0, "model_request", 0, {"content": "第一步"}),
            TraceEvent(1, "tool_result", 10, {"content": "寻找异化劳动"}),
            TraceEvent(2, "model_response", 20, {"content": "解释异化"}),
        ),
        host,
    )
    host.setWidget(dialog)
    qtbot.addWidget(host)
    host.show()
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)

    assert (
        dialog.find_shortcut.key().matches(QKeySequence("Ctrl+F"))
        == QKeySequence.SequenceMatch.ExactMatch
    )
    dialog.find_shortcut.activated.emit()
    dialog.search_edit.setText("异化")
    assert dialog.step_list.currentRow() == 1
    assert dialog.viewer.textCursor().selectedText() == "异化"
    assert dialog._match_status.text() == "1 / 2 项"

    dialog.find_next_button.click()
    assert dialog.step_list.currentRow() == 2
    assert dialog._match_status.text() == "2 / 2 项"

    dialog.find_previous_button.click()
    assert dialog.step_list.currentRow() == 1
    dialog.search_edit.setFocus()
    assert dialog.dismiss_search()
    assert dialog.search_edit.text() == ""


def test_trace_dialog_kind_filters_mineral_palette_and_search_auto_unfilter(qtbot) -> None:
    host = QScrollArea()
    dialog = TraceDialog(
        (
            TraceEvent(0, "model_request", 0, {"model": "deepseek-flash", "messages": [{"role": "user"}]}),
            TraceEvent(1, "tool_result", 120, {"tool": "search_corpus", "hits": [{"id": "frag_1"}]}, duration_seconds=0.12),
            TraceEvent(2, "context_compressed", 240, {"through_sequence": 6}),
            TraceEvent(3, "model_response", 500, {"content": "最终归纳回答", "usage": {"prompt_tokens": 100, "completion_tokens": 40}}),
            TraceEvent(4, "error", 520, {"code": "rate_limit", "message": "429"}),
        ),
        host,
    )
    host.setWidget(dialog)
    qtbot.addWidget(host)
    host.show()

    assert set(dialog._filter_buttons) == {
        "all",
        "model_request",
        "model_response",
        "tool_result",
        "context_compressed",
        "error",
    }
    assert dialog._filter_buttons["tool_result"].text() == "工具 1"
    tool_item = dialog.step_list.item(1)
    tool_widget = dialog.step_list.itemWidget(tool_item)
    assert tool_widget is not None
    tool_labels_text = " ".join(
        lbl.text() for lbl in tool_widget.findChildren(type(dialog.type_label))
    )
    assert "工具响应 · search_corpus" in tool_labels_text
    assert "原著检索" not in tool_labels_text

    compressed_item = dialog.step_list.item(2)
    compressed_widget = dialog.step_list.itemWidget(compressed_item)
    assert compressed_widget is not None
    labels_text = " ".join(lbl.text() for lbl in compressed_widget.findChildren(type(dialog.type_label)))
    assert "至 #6" in labels_text

    dialog._filter_buttons["error"].click()
    visible_rows = [i for i in range(dialog.step_list.count()) if not dialog.step_list.item(i).isHidden()]
    assert visible_rows == [4]
    assert dialog.type_label.text() == "error"

    dialog.search_edit.setText("最终归纳回答")
    assert dialog._kind_filter == "all"
    assert dialog.step_list.currentRow() == 3
    assert dialog.type_label.text() == "model_response"


def test_adjacent_citations_link_to_their_own_sources() -> None:
    first = "frag_1234567890abcdef"
    second = "frag_abcdef1234567890"
    page_html, plain_text = _render_answer(
        f"看马克思的区分。[^{first}][^{second}]",
        {first: 1, second: 2},
    )
    assert 'href="evidence:1"' in page_html
    assert 'href="evidence:2"' in page_html
    assert "1, 2" in plain_text


def test_answer_markdown_renders_tables_and_escapes_literal_html(qtbot) -> None:
    identifier = "frag_1234567890abcdef"
    message = AssistantMessage("**关键观点**\n\n<b>字面标签</b>")
    qtbot.addWidget(message)
    assert message.answer_label.toPlainText() == "关键观点\n<b>字面标签</b>"

    page_html, plain_text = _render_answer(
        f"| 作品 | 主题 |\n| --- | --- |\n| 国家与革命[^{identifier}] | 国家理论 |\n\n<b>字面标签</b>",
        {identifier: 1},
    )
    assert "<table" in page_html
    assert "<th>作品</th>" in page_html
    assert "&lt;b&gt;字面标签&lt;/b&gt;" in page_html
    assert "<script" not in page_html
    assert "国家与革命1" in plain_text


@pytest.mark.parametrize(
    ("answer", "emphasized"),
    [
        (
            "**效率提高了，省下来的时间却不归你支配——这是问题的关键。**工具把一件活压缩了。",
            "效率提高了，省下来的时间却不归你支配——这是问题的关键。",
        ),
        ("这是**“重点”**后面的解释。", "“重点”"),
        ("这是**（重点）**后面的解释。", "（重点）"),
        ("这是**重点。**Next", "重点。"),
    ],
)
def test_chinese_emphasis_beside_punctuation_renders_without_changing_text(answer, emphasized):
    page_html, plain = _render_answer(answer, {})
    assert f"<strong>{emphasized}</strong>" in page_html
    assert plain == answer.replace("**", "")


def test_citation_link_is_the_only_navigation_the_answer_page_allows(qtbot) -> None:
    message = AssistantMessage("正式回答")
    qtbot.addWidget(message)
    page = message.answer_label.page()
    received: list[QUrl] = []
    page.citation_activated.connect(received.append)

    assert (
        page.acceptNavigationRequest(
            QUrl("evidence:1"),
            QWebEnginePage.NavigationType.NavigationTypeLinkClicked,
            True,
        )
        is False
    )
    assert received == [QUrl("evidence:1")]

    received.clear()
    assert (
        page.acceptNavigationRequest(
            QUrl("https://example.com"),
            QWebEnginePage.NavigationType.NavigationTypeLinkClicked,
            True,
        )
        is False
    )
    assert received == []
    assert page.settings().testAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled) is False


def test_answer_stays_readable_when_narrowing_and_widening(qtbot) -> None:
    message = AssistantMessage("这是一段比较长的回答，需要在变窄时保持内容完整。" * 80)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(message)
    qtbot.addWidget(scroll)
    scroll.resize(1050, 650)
    answer = message.answer_label
    initial_height = answer.height()
    with qtbot.waitSignal(answer.loadFinished, timeout=8000) as load:
        scroll.show()
    assert load.args == [True]
    qtbot.waitUntil(lambda: answer.height() > initial_height, timeout=3000)

    wide_height = answer.height()
    scroll.resize(500, 650)
    qtbot.waitUntil(lambda: answer.height() > wide_height, timeout=3000)
    narrow_height = answer.height()
    scroll.resize(1050, 650)
    qtbot.waitUntil(lambda: answer.height() < narrow_height, timeout=3000)


def test_inline_citation_remains_clickable_after_opening_its_source(qtbot) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest

    opened: list[int | None] = []
    message = AssistantMessage(
        "把结论限于大陆、把英国除外。[^frag_1234567890abcdef]这恰好说明时代条件不同。",
        (
            {
                "claim_text": "",
                "kind": "citation",
                "fragments": (
                    {
                        "fragment_id": "frag_1234567890abcdef",
                        "title": "国家与革命",
                        "text": "原文内容。",
                    },
                ),
            },
        ),
        on_open_sources=lambda number, _trigger: opened.append(number),
    )
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(message)
    qtbot.addWidget(scroll)
    scroll.resize(720, 320)
    answer = message.answer_label
    with qtbot.waitSignal(answer.loadFinished, timeout=8000) as load:
        scroll.show()
    assert load.args == [True]
    for expected in ([1], [1, 1]):
        link_rect: list[dict[str, float]] = []
        answer.page().runJavaScript(
            "JSON.stringify(document.querySelector('a[href=\"evidence:1\"]').getBoundingClientRect())",
            lambda raw: link_rect.append(json.loads(raw)),
        )
        qtbot.waitUntil(lambda: bool(link_rect), timeout=3000)
        rect = link_rect[0]
        click_point = QPoint(
            round(rect["x"] + rect["width"] / 2),
            round(rect["y"] + rect["height"] / 2),
        )
        qtbot.waitUntil(lambda: answer.isVisible() and answer.rect().contains(click_point))
        target = answer.focusProxy() or answer
        QTest.mouseClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, click_point)
        qtbot.waitUntil(lambda: opened == expected, timeout=3000)

    assert answer.isVisible()
