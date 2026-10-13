from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from persona_atlas.ui import style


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
