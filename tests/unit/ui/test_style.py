from PySide6.QtCore import QEvent
from PySide6.QtGui import QFontDatabase, QFontInfo
from PySide6.QtWidgets import QFrame, QPushButton, QWidget

from persona_atlas.agent.runner import TraceEvent
from persona_atlas.ui import style
from persona_atlas.ui.evidence import EvidencePanel
from persona_atlas.ui.messages import TraceDialog


class FakeWindow:
    def __init__(self) -> None:
        self.win_id_requests = 0

    def winId(self) -> int:  # noqa: N802
        self.win_id_requests += 1
        return 4321


def test_native_window_colors_set_each_windows_attribute() -> None:
    window = FakeWindow()
    calls: list[tuple[int, int, int]] = []

    results = style.apply_native_window_colors(
        window,
        platform="win32",
        setter=lambda hwnd, attribute, color: calls.append(
            (hwnd, attribute, color)
        )
        or True,
    )

    assert calls == [
        (4321, style.DWMWA_CAPTION_COLOR, style.colorref("#ebe6dc")),
        (4321, style.DWMWA_TEXT_COLOR, style.colorref("#273b35")),
        (4321, style.DWMWA_BORDER_COLOR, style.colorref("#cfc6b8")),
    ]
    assert all(results.values())


def test_native_window_color_failure_does_not_block_other_attributes() -> None:
    calls: list[int] = []

    def setter(_hwnd: int, attribute: int, _color: int) -> bool:
        calls.append(attribute)
        if attribute == style.DWMWA_TEXT_COLOR:
            raise OSError("unsupported attribute")
        return True

    results = style.apply_native_window_colors(
        FakeWindow(),
        platform="win32",
        setter=setter,
    )

    assert calls == [
        style.DWMWA_CAPTION_COLOR,
        style.DWMWA_TEXT_COLOR,
        style.DWMWA_BORDER_COLOR,
    ]
    assert results[style.DWMWA_CAPTION_COLOR]
    assert not results[style.DWMWA_TEXT_COLOR]
    assert results[style.DWMWA_BORDER_COLOR]


def test_non_windows_platform_does_not_create_a_native_window_handle() -> None:
    window = FakeWindow()

    assert style.apply_native_window_colors(window, platform="linux") == {}
    assert window.win_id_requests == 0


def test_window_chrome_filter_only_handles_top_level_show_events(qtbot) -> None:
    applied: list[QWidget] = []
    chrome_filter = style.WindowChromeEventFilter(apply=applied.append)
    top_level = QWidget()
    child = QWidget(top_level)
    qtbot.addWidget(top_level)

    chrome_filter.eventFilter(child, QEvent(QEvent.Type.Show))
    chrome_filter.eventFilter(top_level, QEvent(QEvent.Type.Show))

    assert applied == [top_level]


def test_named_action_buttons_visibly_change_when_disabled(qapp, qtbot) -> None:
    qapp.setStyleSheet(style.APP_STYLE)

    for object_name in ("primaryButton", "secondaryButton", "dangerButton"):
        button = QPushButton("按钮")
        button.setObjectName(object_name)
        button.resize(140, 40)
        qtbot.addWidget(button)
        button.show()
        qapp.processEvents()

        enabled_image = button.grab().toImage()
        device_ratio = button.devicePixelRatioF()
        sample_x = round(15 * device_ratio)
        sample_y = enabled_image.height() // 2
        enabled_background = enabled_image.pixelColor(sample_x, sample_y)

        button.setDisabled(True)
        qapp.processEvents()
        disabled_image = button.grab().toImage()
        disabled_background = disabled_image.pixelColor(sample_x, sample_y)

        assert disabled_background.name() == "#eee9e0"
        assert disabled_background != enabled_background


def test_trace_reader_and_evidence_regions_use_distinct_warm_surfaces(
    qapp,
    qtbot,
) -> None:
    previous_style = qapp.styleSheet()
    qapp.setStyleSheet(style.APP_STYLE)
    try:
        dialog = TraceDialog(
            (TraceEvent(0, "model_response", 10, {"content": "回答"}),)
        )
        qtbot.addWidget(dialog)
        dialog.resize(860, 660)
        dialog.show()
        fixed_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        assert dialog.viewer.font().family() == fixed_font.family()
        if QFontInfo(fixed_font).family():
            assert QFontInfo(dialog.viewer.font()).fixedPitch()

        panel = EvidencePanel(
            (
                {
                    "claim_text": "回答中的判断",
                    "fragments": (
                        {
                            "title": "测试材料",
                            "edition": "测试版",
                            "heading_path": ["第一章"],
                            "paragraph_start": 1,
                            "text": "作为依据的材料摘录",
                        },
                    ),
                },
            )
        )
        qtbot.addWidget(panel)
        panel.resize(620, 360)
        panel.show()
        panel.toggle_button.click()
        qapp.processEvents()

        trace_image = dialog.viewer.viewport().grab().toImage()
        trace_color = trace_image.pixelColor(
            trace_image.width() - 8,
            trace_image.height() - 8,
        ).name()
        claim_block = panel.findChild(QFrame, "evidenceClaimBlock")
        source_block = panel.findChild(QFrame, "evidenceSourceBlock")
        claim_image = claim_block.grab().toImage()
        source_image = source_block.grab().toImage()
        claim_color = claim_image.pixelColor(
            claim_image.width() - 12,
            claim_image.height() // 2,
        ).name()
        source_color = source_image.pixelColor(
            source_image.width() - 12,
            source_image.height() // 2,
        ).name()

        assert trace_color == "#f0ece4"
        assert claim_color == "#eee8de"
        assert source_color == "#f7f3eb"
        assert claim_color != source_color
    finally:
        qapp.setStyleSheet(previous_style)
