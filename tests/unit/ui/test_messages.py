from persona_atlas.agent.runner import TraceEvent
from PySide6.QtCore import Qt

from persona_atlas.ui.messages import AssistantMessage, RunStateMessage, TraceDialog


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

    assert "人的活动会在异化劳动中与自己相分离" in message.answer_label.text()
    assert message.evidence_panel.cards.isHidden()
    assert "frag_1234567890abcdef" not in message.visible_text()
    assert message.trace_button.text() == "查看运行过程"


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
            TraceEvent(1, "tool_result", 32, {"query": "异化劳动"}),
        )
    )
    qtbot.addWidget(dialog)

    text = dialog.viewer.toPlainText()
    assert "1. model_request" in text
    assert "2. tool_result" in text
    assert "32 ms" in text
    assert text.index("model_request") < text.index("tool_result")


def test_trace_dialog_uses_the_shared_dialog_style(qtbot) -> None:
    dialog = TraceDialog(())
    qtbot.addWidget(dialog)

    assert dialog.objectName() == "traceDialog"
    assert dialog.viewer.objectName() == "traceViewer"


def test_message_text_is_always_shown_as_literal_plain_text(qtbot) -> None:
    message = AssistantMessage("<b>这不是格式</b>")
    qtbot.addWidget(message)

    assert message.answer_label.textFormat() == Qt.TextFormat.PlainText
    assert message.answer_label.text() == "<b>这不是格式</b>"


def test_trace_explains_when_provider_did_not_return_usage(qtbot) -> None:
    dialog = TraceDialog(
        (TraceEvent(0, "model_response", 10, {"usage": None}),)
    )
    qtbot.addWidget(dialog)

    assert "供应商未提供" in dialog.viewer.toPlainText()


def test_trace_explains_each_missing_cache_usage_field(qtbot) -> None:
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

    assert dialog.viewer.toPlainText().count("供应商未提供") == 2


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
