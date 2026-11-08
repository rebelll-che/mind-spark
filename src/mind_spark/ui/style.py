"""Visual style for the quiet-study desktop interface."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
import sys

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

from mind_spark.ui.icons import ASSET_DIRECTORY


DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36


def colorref(hex_color: str) -> int:
    """Convert a web-style RGB color into the COLORREF used by Windows."""

    red = int(hex_color[1:3], 16)
    green = int(hex_color[3:5], 16)
    blue = int(hex_color[5:7], 16)
    return red | (green << 8) | (blue << 16)


def _set_dwm_color(hwnd: int, attribute: int, color: int) -> bool:
    value = ctypes.c_uint(color)
    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd),
        ctypes.c_uint(attribute),
        ctypes.byref(value),
        ctypes.sizeof(value),
    )
    return result == 0


def apply_native_window_colors(
    window,
    *,
    platform: str | None = None,
    setter: Callable[[int, int, int], bool] | None = None,
) -> dict[int, bool]:
    """Apply brand colors without replacing the operating-system window frame."""

    if (platform or sys.platform) != "win32":
        return {}
    apply_color = setter or _set_dwm_color
    try:
        hwnd = int(window.winId())
    except (OSError, RuntimeError, TypeError, ValueError):
        return {}

    results: dict[int, bool] = {}
    for attribute, color in (
        (DWMWA_CAPTION_COLOR, colorref("#ebe6dc")),
        (DWMWA_TEXT_COLOR, colorref("#273b35")),
        (DWMWA_BORDER_COLOR, colorref("#cfc6b8")),
    ):
        try:
            results[attribute] = bool(apply_color(hwnd, attribute, color))
        except (AttributeError, OSError, RuntimeError):
            results[attribute] = False
    return results


class WindowChromeEventFilter(QObject):
    """Color top-level native frames as they become visible."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        apply: Callable[[QWidget], object] = apply_native_window_colors,
    ) -> None:
        super().__init__(parent)
        self._apply = apply

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
        ):
            self._apply(watched)
        return False

APP_STYLE = """
QMainWindow, QWidget#appRoot, QDialog, QMessageBox { background: #f6f2ea; color: #272521; font-family: "Microsoft YaHei UI", "Microsoft YaHei"; }
QWidget { color: #272521; font-size: 14px; }
QFrame#sidebar { background: #eeeae2; border-right: 1px solid #e2dbcf; }
QLabel#brand { font-size: 20px; font-weight: 600; color: #273b35; }
QLabel#sidebarSectionLabel { color: #777168; font-size: 12px; }
QLabel#dialogTitle { font-size: 24px; font-weight: 600; color: #272521; }
QLabel#identityName { font-size: 18px; font-weight: 600; }
QLabel#identityNote, QLabel#subtleLabel, QLabel#evidenceEdition, QLabel#evidenceLocation { color: #706b62; font-size: 12px; }
QLabel#applicationMark { background: transparent; }
QFrame#settingsCard { background: #fffdf8; border: 1px solid #ddd4c6; border-radius: 10px; }
QLabel#readOnlyValue { background: #f0ebe2; border-radius: 6px; padding: 8px 10px; }
QLabel#keyStatus { background: #e2eee8; color: #315a4d; border-radius: 9px; padding: 3px 8px; font-size: 12px; }
QLabel#infoNotice { background: #eee9df; color: #4f4a43; border-radius: 8px; padding: 10px 12px; font-size: 12px; }
QLabel#feedbackLabel { color: #6f2f2c; min-height: 18px; }
QTreeWidget#conversationTree { background: transparent; border: none; outline: none; }
QTreeWidget#conversationTree::item { padding: 5px 10px; border-radius: 7px; }
QTreeWidget#conversationTree::item:hover { background: #e6e0d6; }
QTreeWidget#conversationTree::item:selected { background: #e0dacf; color: #272521; }
QTreeWidget#conversationTree::branch { image: none; background: transparent; }
QLabel#welcomeTitle { font-size: 28px; font-weight: 500; }
QFrame#subjectCard { background: #fffdf8; border: 1px solid #a89b88; border-radius: 9px; }
QLabel#subjectBadge { background: #e2ebe5; color: #214d42; border-radius: 9px; font-size: 19px; }
QLabel#subjectSelected { color: #214d42; font-size: 18px; }
QPushButton#subjectChoice { background: transparent; border: none; text-align: left; padding: 0; font-weight: 600; }
QPushButton#subjectChoice:hover { color: #214d42; }
QPushButton { border: 1px solid #cfc6b8; border-radius: 7px; padding: 7px 11px; background: #f8f4ed; }
QPushButton:hover { background: #f0e9de; }
QPushButton:disabled { color: #9b9489; background: #eee9e0; border-color: #ded6ca; }
QPushButton#newConversationButton, QPushButton#settingsButton { border: none; background: transparent; text-align: left; padding: 7px 10px; }
QPushButton#newConversationButton:hover, QPushButton#settingsButton:hover { background: #e6e0d6; }
QPushButton#newConversationButton:disabled, QPushButton#settingsButton:disabled { color: #9b9489; background: transparent; }
QMenu#conversationMenu { background: #fffdf8; color: #272521; border: 1px solid #cfc6b8; padding: 4px; }
QMenu#conversationMenu::item { padding: 7px 20px; border-radius: 5px; }
QMenu#conversationMenu::item:selected { background: #e0dacf; }
QPushButton#primaryButton { background: #6f2f2c; color: white; border: none; font-weight: 600; padding: 8px 16px; }
QPushButton#primaryButton:hover { background: #7b3834; }
QPushButton#secondaryButton { color: #3f3b35; }
QPushButton#dangerButton { color: #7b302d; border-color: #cfb7b3; background: transparent; }
QPushButton#primaryButton:disabled, QPushButton#secondaryButton:disabled, QPushButton#dangerButton:disabled { color: #9b9489; background: #eee9e0; border: 1px solid #ded6ca; }
QPushButton#sendButton { background: #6f2f2c; color: white; border: none; font-weight: 600; }
QPushButton#evidenceToggle, QPushButton#readerButton { border: none; background: transparent; color: #6f2f2c; padding: 2px 0; }
QLineEdit, QComboBox, QSpinBox { background: #fffdf8; border: 1px solid #cec5b7; border-radius: 7px; padding: 7px 9px; selection-background-color: #d9c4b9; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #6f2f2c; }
QPlainTextEdit#traceViewer { background: #f0ece4; border: 1px solid #cec5b7; border-radius: 7px; padding: 7px 9px 7px 0; selection-background-color: #d0b8aa; }
QPlainTextEdit#traceViewer:focus { border: 1px solid #6f2f2c; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: #91897f; background: #eee9e0; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox { padding-right: 28px; }
QComboBox::down-arrow { image: url("__COMBO_ARROW__"); width: 12px; height: 8px; }
QComboBox QAbstractItemView { background: #fffdf8; border: 1px solid #cfc6b8; selection-background-color: #ded6c8; selection-color: #272521; }
QComboBox QAbstractItemView::item:disabled { color: #9b9489; }
QCheckBox { spacing: 8px; }
QTextEdit#composer { background: #fffdf8; border: 1px solid #cec5b7; border-radius: 10px; padding: 8px; }
QScrollArea, QScrollArea > QWidget > QWidget { border: none; background: #f6f2ea; }
QScrollBar#conversationScrollBar:vertical { background: transparent; width: 10px; margin: 2px 1px; border: none; }
QScrollBar#conversationScrollBar::handle:vertical { background: #a4ada3; min-height: 36px; border-radius: 4px; }
QScrollBar#conversationScrollBar::handle:vertical:hover { background: #71867b; }
QScrollBar#conversationScrollBar::add-line:vertical, QScrollBar#conversationScrollBar::sub-line:vertical { height: 0; border: none; }
QScrollBar#conversationScrollBar::add-page:vertical, QScrollBar#conversationScrollBar::sub-page:vertical { background: transparent; }
QToolButton#scrollToBottomButton { background: #fffdf8; color: #214d42; border: 1px solid #b8c1b7; border-radius: 18px; font-size: 22px; }
QToolButton#scrollToBottomButton:hover { background: #e2ebe5; border-color: #55766c; }
QFrame#evidenceCard { background: #fbf8f1; border: 1px solid #ddd4c6; border-radius: 8px; }
QLabel#evidenceHeading { color: #54312f; font-weight: 600; }
QFrame#evidenceSourceBlock { background: #f7f3eb; border-left: 3px solid #55766c; border-radius: 5px; }
QLabel#evidenceSourceHeading { color: #706b62; font-size: 11px; font-weight: 600; }
QLabel#evidenceExcerpt { color: #2f413b; }
QFrame#userMessage { background: #e9e2d6; border-radius: 10px; padding: 6px; margin-left: 90px; }
QFrame#assistantMessage { padding: 3px; margin-right: 70px; }
QFrame#runStateMessage { background: #f5e7e2; border: 1px solid #dabcb3; border-radius: 8px; }
QFrame#sourceReaderLayer { background: #f6f2ea; border-left: 1px solid #ddd5c8; }
QLabel#runStateTitle { color: #7b302d; font-weight: 600; }
QPushButton#traceButton { border: none; background: transparent; color: #726b61; padding: 2px 0; font-size: 12px; }
QToolButton#reasoningToggle { border: none; background: transparent; color: #726b61; padding: 4px 0; }
QLabel#reasoningText { color: #706b62; background: #eee8de; border-left: 2px solid #c9bdab; padding: 10px; }
""".replace("__COMBO_ARROW__", (ASSET_DIRECTORY / "chevron-down.svg").as_posix())
