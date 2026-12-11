"""Visual style and animated controls for the Warm Obsidian & Antique Bronze (暖曜鎏金) desktop interface."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
import sys

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from mind_spark.ui.icons import ASSET_DIRECTORY


DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

UI_FONT_FAMILIES = [
    "Segoe UI Variable Text",
    "Segoe UI",
    "Microsoft YaHei UI",
    "Microsoft YaHei",
]
MONO_FONT_FAMILIES = [
    "Cascadia Mono",
    "Consolas",
    "Courier New",
]

# 5-Color Mineral Ink system for native TraceKind badges & timeline dots
TRACE_KIND_COLORS: dict[str, tuple[str, str, str]] = {
    "model_request": ("#365B7D", "rgba(54, 91, 125, 0.11)", "rgba(54, 91, 125, 0.25)"),
    "model_response": ("#2B6650", "rgba(43, 102, 80, 0.11)", "rgba(43, 102, 80, 0.25)"),
    "tool_result": ("#7D5B38", "rgba(125, 91, 56, 0.10)", "rgba(125, 91, 56, 0.28)"),
    "context_compressed": ("#6B5268", "rgba(107, 82, 104, 0.11)", "rgba(107, 82, 104, 0.25)"),
    "error": ("#B53B2E", "rgba(181, 59, 46, 0.11)", "rgba(181, 59, 46, 0.28)"),
}


def ui_font(pixel_size: int = 14, *, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(UI_FONT_FAMILIES)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def repolish(widget: QWidget) -> None:
    """Refresh Qt stylesheet evaluation on `widget` after dynamic property updates."""

    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def clear_layout(layout: QLayout) -> None:
    """Remove and schedule deletion for every widget inside `layout`."""

    while item := layout.takeAt(0):
        if widget := item.widget():
            widget.hide()
            widget.deleteLater()


def format_context_window(cw: object) -> str:
    """Format an integer model context-window token count as a compact badge string."""

    if type(cw) is not int or cw <= 0:
        return ""
    if cw >= 1_000_000:
        val = cw / 1_048_576 if cw % 1_048_576 == 0 else cw / 1_000_000
        return f"{val:g}M ctx"
    if cw >= 1024:
        return f"{round(cw / 1024)}K ctx"
    return f"{cw} ctx"


class ElidingLabel(QLabel):
    """Single-line label that keeps full `.text()` while painting an ellipsis on overflow."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(min(hint.width(), 320), hint.height())

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        elided = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(0, rect.width())
        )
        painter.drawText(
            rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided
        )


def mono_font(pixel_size: int = 12, *, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(MONO_FONT_FAMILIES)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setFixedPitch(True)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def animations_enabled() -> bool:
    """Respect Windows client-area animation preferences."""

    if sys.platform != "win32":
        return True
    animated = ctypes.c_int()
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(animated), 0)
    except (AttributeError, OSError):
        return False
    return bool(animated.value)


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
    """Apply Warm Obsidian & Antique Bronze frame colors to native Windows titlebars."""

    if (platform or sys.platform) != "win32":
        return {}
    apply_color = setter or _set_dwm_color
    try:
        hwnd = int(window.winId())
    except (OSError, RuntimeError, TypeError, ValueError):
        return {}

    results: dict[int, bool] = {}
    for attribute, color in (
        (DWMWA_CAPTION_COLOR, colorref("#f0ede6")),
        (DWMWA_TEXT_COLOR, colorref("#221e1a")),
        (DWMWA_BORDER_COLOR, colorref("#ddd7cc")),
    ):
        try:
            results[attribute] = bool(apply_color(hwnd, attribute, color))
        except (AttributeError, OSError, RuntimeError):
            results[attribute] = False
    return results


class LayoutButton(QPushButton):
    """QPushButton whose size hints and wrapped height follow its child QLayout."""

    def sizeHint(self) -> QSize:  # noqa: N802
        layout = self.layout()
        if layout is None:
            return super().sizeHint()
        hint = layout.sizeHint()
        return QSize(hint.width() + 2, hint.height() + 2)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        layout = self.layout()
        if layout is None:
            return super().minimumSizeHint()
        hint = layout.minimumSize()
        return QSize(hint.width() + 2, hint.height() + 2)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        layout = self.layout()
        return layout.hasHeightForWidth() if layout is not None else super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        layout = self.layout()
        if layout is None:
            return super().heightForWidth(width)
        if layout.hasHeightForWidth():
            return layout.heightForWidth(max(1, width - 2)) + 2
        return layout.sizeHint().height() + 2


class IosSwitch(QAbstractButton):
    """Smooth iOS-style pill toggle switch matching prototype_v2.html."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("iosSwitch")
        self.setCheckable(True)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if text:
            self.setAccessibleName(text)
            self.setToolTip(text)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"thumbOffset", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate_to)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = value
        self.update()

    thumbOffset = Property(float, _get_offset, _set_offset)  # noqa: N815

    def _animate_to(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        if self.isVisible() and animations_enabled():
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_offset(target)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(38, 22)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        off_color = QColor(34, 30, 26, 46)
        on_color = QColor("#3C3630")
        t = max(0.0, min(1.0, self._offset))
        r = round(off_color.red() + (on_color.red() - off_color.red()) * t)
        g = round(off_color.green() + (on_color.green() - off_color.green()) * t)
        b = round(off_color.blue() + (on_color.blue() - off_color.blue()) * t)
        a = round(off_color.alpha() + (on_color.alpha() - off_color.alpha()) * t)
        track_color = QColor(r, g, b, a)
        if not self.isEnabled():
            track_color.setAlpha(round(track_color.alpha() * 0.48))

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(rect, 11.0, 11.0)

        if self.hasFocus():
            pen = QPen(QColor(60, 54, 48, 120), 1.4)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 10.5, 10.5)

        thumb_x = 3.0 + 16.0 * t
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 28))
        painter.drawEllipse(QRectF(thumb_x, 3.8, 16.0, 16.0))
        painter.setBrush(QColor("#FFFFFF" if self.isEnabled() else "#F6F4EE"))
        painter.drawEllipse(QRectF(thumb_x, 3.0, 16.0, 16.0))


class HaloDot(QWidget):
    """Antialiased status dot with soft outer halo shadow (immune to parent QSS cascade)."""

    def __init__(
        self,
        dot_color: QColor | str = "#26604A",
        halo_color: QColor | str | None = None,
        *,
        dot_diameter: float = 7.0,
        size: int = 14,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._dot_color = QColor(dot_color)
        self._halo_color = QColor(halo_color) if halo_color is not None else QColor(38, 96, 74, 48)
        self._dot_diameter = dot_diameter
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_colors(self, dot_color: QColor | str, halo_color: QColor | str) -> None:
        new_dot = QColor(dot_color)
        new_halo = QColor(halo_color)
        if new_dot != self._dot_color or new_halo != self._halo_color:
            self._dot_color = new_dot
            self._halo_color = new_halo
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        halo_r = min(cx, cy) - 0.5
        if self._halo_color.alpha() > 0 and halo_r > self._dot_diameter / 2.0:
            painter.setBrush(self._halo_color)
            painter.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2.0, halo_r * 2.0))
        dot_r = self._dot_diameter / 2.0
        painter.setBrush(self._dot_color)
        painter.drawEllipse(QRectF(cx - dot_r, cy - dot_r, self._dot_diameter, self._dot_diameter))


class OrbActionButton(QPushButton):
    """Pure vector 34x34 circular Send / Crimson-Square Stop button without QSS border-arc seams."""

    def __init__(self, mode: str = "send", parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._mode = mode
        self._hovered = False
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        enabled = self.isEnabled()

        if self._mode == "stop":
            circle = QRectF(1.25, 1.25, self.width() - 2.5, self.height() - 2.5)
            if not enabled:
                fill = QColor("#EAE5DB")
                ring = QColor(34, 30, 26, 36)
                sq = QColor("#9C9388")
            elif self._hovered or self.isDown():
                fill = QColor("#FCE6E3")
                ring = QColor(207, 53, 40, 150)
                sq = QColor("#BF2B1F")
            else:
                fill = QColor("#FDF2F0")
                ring = QColor(207, 53, 40, 108)
                sq = QColor("#CF3528")
            painter.setPen(QPen(ring, 1.25))
            painter.setBrush(fill)
            painter.drawEllipse(circle)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sq)
            painter.drawRoundedRect(QRectF(12.0, 12.0, 10.0, 10.0), 2.2, 2.2)
            return

        circle = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        painter.setPen(Qt.PenStyle.NoPen)
        if not enabled:
            painter.setBrush(QColor("#E6E0D5"))
            arrow_color = QColor("#9A9185")
        elif self._hovered or self.isDown():
            painter.setBrush(QColor("#2F2A25"))
            arrow_color = QColor("#FFFFFF")
        else:
            painter.setBrush(QColor("#3C3630"))
            arrow_color = QColor("#FFFFFF")
        painter.drawEllipse(circle)

        pen = QPen(arrow_color, 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx = self.width() / 2.0
        painter.drawLine(QPointF(cx, 22.4), QPointF(cx, 11.4))
        head = QPainterPath()
        head.moveTo(cx - 4.4, 15.8)
        head.lineTo(cx, 11.2)
        head.lineTo(cx + 4.4, 15.8)
        painter.drawPath(head)


class InlineNoticePill(QFrame):
    """Zero-layout-shift inline pill notice (ok / warn / err) with smooth auto fade-out."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inlineNotice")
        self.setProperty("level", "ok")
        self.setFixedHeight(24)
        self.setMaximumWidth(384)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(4)
        self.label = QLabel("", self)
        self.label.setObjectName("inlineNoticeText")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.label)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity)

        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setDuration(240)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self._on_fade_finished)
        self._fading_out = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._start_fade_out)
        self.hide()

    def text(self) -> str:
        return self.label.text()

    def level(self) -> str:
        return str(self.property("level") or "ok")

    def show_notice(
        self,
        text: str,
        level: str = "ok",
        *,
        dwell_ms: int | None = None,
    ) -> None:
        self._timer.stop()
        self._fade.stop()
        self._fading_out = False
        if not text:
            self.clear_notice()
            return
        normalized = level if level in ("ok", "warn", "err") else "ok"
        self.setProperty("level", normalized)
        repolish(self)
        repolish(self.label)

        elided = self.label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 360)
        self.label.setText(elided)
        self.setToolTip(text)
        self.show()

        if animations_enabled() and self.isVisible():
            self._opacity.setOpacity(0.0)
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.start()
        else:
            self._opacity.setOpacity(1.0)

        timeout = dwell_ms if dwell_ms is not None else (3200 if normalized == "ok" else 6000)
        if timeout > 0:
            self._timer.start(timeout)

    def clear_notice(self) -> None:
        self._timer.stop()
        self._fade.stop()
        self._fading_out = False
        self._opacity.setOpacity(1.0)
        self.label.clear()
        self.hide()

    def _start_fade_out(self) -> None:
        if not self.isVisible():
            return
        if animations_enabled():
            self._fading_out = True
            self._fade.stop()
            self._fade.setStartValue(self._opacity.opacity())
            self._fade.setEndValue(0.0)
            self._fade.start()
        else:
            self.hide()

    def _on_fade_finished(self) -> None:
        if self._fading_out:
            self._fading_out = False
            self.hide()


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
            and not bool(watched.windowFlags() & Qt.WindowType.FramelessWindowHint)
            and watched.windowType() != Qt.WindowType.Popup
        ):
            self._apply(watched)
        return False


APP_STYLE = (
    """
QMainWindow, QWidget#appRoot, QDialog, QMessageBox {
    background: #FAF8F4;
    color: #221E1A;
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei";
}
QWidget {
    color: #221E1A;
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei";
    font-size: 14px;
    selection-background-color: rgba(125, 91, 56, 0.22);
    selection-color: #221E1A;
}
QFrame#sidebar {
    background: #F0EDE6;
    border-right: 1px solid rgba(34, 30, 26, 0.12);
}
QFrame#horizontalRule {
    background: rgba(34, 30, 26, 0.11);
    border: none;
}
QLabel#identityName { font-size: 13.5px; font-weight: 600; color: #221E1A; }
QLabel#headerSubtitle, QLabel#metaLabel { color: #6B6359; font-size: 11.5px; }
QLabel#monoMetaLabel {
    color: #665E54;
    font-family: "Cascadia Mono", "Segoe UI Variable Text", "Microsoft YaHei UI", Consolas, monospace;
    font-size: 12px;
    font-weight: 500;
}
QLabel#subtleLabel { color: #544D44; font-size: 13px; }
QLabel#runStatus { color: #5C554C; font-size: 12px; padding: 2px 0; }
QLabel#runStatus[problem="true"] { color: #B53B2E; }
QLabel#applicationMark { background: transparent; }
QFrame#welcomeEmblem {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFFFFF, stop:1 #F0EDE6);
    border: 1px solid rgba(34, 30, 26, 0.15);
    border-radius: 13px;
}
QFrame#workspaceHeader {
    border: 0;
    border-bottom: 1px solid rgba(34, 30, 26, 0.10);
    background: #FAF8F4;
}
QFrame#workspaceHeader[welcome="true"] {
    border-bottom: 1px solid transparent;
}
QFrame#evidenceHeader {
    border: 0;
    border-bottom: 1px solid rgba(34, 30, 26, 0.12);
    background: #F4F1EA;
}

/* Sidebar: Prominent New Chat Card + Grouped Conversation Tree + Bottom Connection Pill */
QPushButton#newConversationButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #4B443C, stop:1 #3C3630);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    padding: 0;
    min-height: 40px;
}
QPushButton#newConversationButton:hover {
    background: #2F2A25;
}
QPushButton#newConversationButton:disabled {
    background: rgba(60, 54, 48, 0.45);
    color: rgba(255, 255, 255, 0.72);
    border-color: transparent;
}
QLabel#newChatPlusBadge {
    background: rgba(255, 255, 255, 0.15);
    border-radius: 6px;
}
QLabel#newChatLabel {
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}
QLabel#newChatShortcut {
    color: #DDD8D0;
    background: rgba(255, 255, 255, 0.12);
    border-radius: 5px;
    padding: 1px 6px;
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 10.5px;
}

QTreeWidget#conversationTree {
    background: transparent;
    border: none;
    outline: none;
    font-size: 13px;
}
QTreeWidget#conversationTree::item {
    background: transparent;
    padding: 5px 30px 5px 24px;
    border: 1px solid transparent;
    border-radius: 8px;
    margin: 1px 0;
    color: #5C554C;
}
QTreeWidget#conversationTree::item:hover {
    background: rgba(34, 30, 26, 0.045);
    color: #221E1A;
}
QTreeWidget#conversationTree::item:selected {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.12);
    color: #221E1A;
}
QTreeWidget#conversationTree::item:focus {
    border-color: rgba(60, 54, 48, 0.45);
}
QTreeWidget#conversationTree::branch {
    image: none;
    background: transparent;
}

QFrame#historyLoadingBox {
    background: transparent;
    border: none;
}
QLabel#historyLoadingText {
    color: #6B6359;
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}
QFrame#historySkeletonBar {
    background: rgba(34, 30, 26, 0.055);
    border: none;
    border-radius: 7px;
}

QFrame#railBottomBar {
    border-top: 1px solid rgba(34, 30, 26, 0.11);
    background: transparent;
}
QPushButton#connPillButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0 8px;
    min-height: 34px;
    text-align: left;
}
QPushButton#connPillButton:hover, QPushButton#connPillButton[active="true"] {
    background: rgba(34, 30, 26, 0.065);
}
QLabel#connModelName {
    color: #3C3630;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}
QLabel#devBadge {
    color: #3C3630;
    background: rgba(60, 54, 48, 0.11);
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 9.5px;
    font-weight: 700;
}

/* Welcome Page: Unified 660px Vertical Axis */
QLabel#welcomeTitle { font-size: 21px; font-weight: 650; color: #221E1A; }
QLabel#welcomeTitle[compact="true"] { font-size: 19px; }
QLabel#welcomeSubtitle { color: #6B6359; font-size: 13px; }
QLabel#sectionLabel, QLabel#starterHeading {
    font-size: 12px;
    font-weight: 600;
    color: #6B6359;
}
QFrame#subjectCardFrame {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 12px;
    padding: 0;
}
QFrame#subjectCardFrame[selected="true"] {
    border: 1.5px solid #3C3630;
    background: #FFFFFF;
}
QFrame#subjectCardFrame:hover {
    border-color: rgba(34, 30, 26, 0.28);
}
QFrame#subjectCardFrame[selected="true"]:hover {
    border-color: #3C3630;
}
QLabel#subjectName { font-weight: 650; font-size: 14.5px; color: #221E1A; background: transparent; }
QLabel#subjectDescription { color: #544D44; font-size: 12.5px; background: transparent; }
QPushButton#subjectDetailPill {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.13);
    border-radius: 12px;
    padding: 0 9px;
    min-height: 22px;
    max-height: 22px;
    font-size: 11px;
    font-weight: 500;
    color: #6B6359;
}
QPushButton#subjectDetailPill:hover {
    background: rgba(60, 54, 48, 0.09);
    border-color: rgba(60, 54, 48, 0.26);
    color: #221E1A;
}

QPushButton#starterQuestion {
    background: transparent;
    border: 0;
    border-bottom: 1px solid rgba(34, 30, 26, 0.11);
    border-radius: 0;
    text-align: left;
    padding: 0;
}
QPushButton#starterQuestion[last="true"] {
    border-bottom: 0;
}
QPushButton#starterQuestion:hover {
    background: rgba(34, 30, 26, 0.04);
    border-radius: 8px;
}
QLabel#starterGlyph {
    background: transparent;
}
QLabel#starterText { font-size: 13.5px; color: #4A443C; background: transparent; }
QPushButton#starterQuestion:hover QLabel#starterText { color: #221E1A; }

/* Shared Buttons, Menus & Popovers */
QPushButton {
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 8px;
    padding: 6px 12px;
    background: #FFFFFF;
    color: #221E1A;
    font-size: 13px;
}
QPushButton:hover { background: #EAE5DB; border-color: rgba(34, 30, 26, 0.24); }
QPushButton:disabled { color: #8C8378; background: rgba(34, 30, 26, 0.05); border-color: rgba(34, 30, 26, 0.08); }
QPushButton:focus, QToolButton:focus { border-color: #3C3630; }

QPushButton#iconButton, QToolButton#iconButton {
    padding: 0;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    color: #5C554C;
}
QPushButton#iconButton:hover, QToolButton#iconButton:hover,
QPushButton#iconButton[active="true"], QToolButton#iconButton[active="true"] {
    background: rgba(34, 30, 26, 0.06);
    color: #221E1A;
}
QPushButton#backNavButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 0 9px;
    min-height: 28px;
    color: #5C554C;
    font-size: 12.5px;
    font-weight: 500;
}
QPushButton#backNavButton:hover {
    background: #EAE5DB;
    color: #221E1A;
}

QPushButton#subjectInfo {
    background: #EAE5DB;
    border: 1px solid transparent;
    border-radius: 11px;
    padding: 0 9px;
    min-height: 20px;
    max-height: 20px;
    color: #5C554C;
    font-size: 11.5px;
    font-weight: 500;
}
QPushButton#subjectInfo:hover {
    background: rgba(60, 54, 48, 0.10);
    color: #3C3630;
}

QMenu#conversationMenu {
    background: #FFFFFF;
    color: #221E1A;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 10px;
    padding: 4px;
    font-size: 12.5px;
}
QMenu#conversationMenu::item { padding: 6px 14px; border-radius: 6px; }
QMenu#conversationMenu::item:selected { background: #EAE5DB; color: #221E1A; }

QPushButton#primaryButton {
    background: #3C3630;
    color: #FFFFFF;
    border: 1px solid #3C3630;
    border-radius: 8px;
    padding: 0 18px;
    min-height: 36px;
    font-size: 13.5px;
    font-weight: 600;
}
QPushButton#primaryButton:hover { background: #2F2A25; border-color: #2F2A25; }
QPushButton#primaryButton:disabled {
    color: rgba(255, 255, 255, 0.72);
    background: #9E968C;
    border-color: #9E968C;
}
QPushButton#dangerSolidButton {
    background: #B53B2E;
    color: #FFFFFF;
    border: 1px solid #B53B2E;
    border-radius: 8px;
    font-weight: 600;
}
QPushButton#dangerSolidButton:hover { background: #9B3025; border-color: #9B3025; }
QPushButton#dangerGhostButton {
    background: transparent;
    color: #B53B2E;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0 12px;
    min-height: 34px;
    font-size: 13px;
    font-weight: 500;
}
QPushButton#dangerGhostButton:hover { background: rgba(181, 59, 46, 0.09); }

/* Composer: Unified Model+Effort Picker & Circular Send / Red Stop Orb */
QFrame#composerFooter {
    border: 0;
    background: #FAF8F4;
}
QFrame#composeFrame {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.13);
    border-radius: 16px;
}
QFrame#composeFrame[containsFocus="true"] {
    border: 1.5px solid rgba(60, 54, 48, 0.44);
}
QTextEdit#composer {
    background: transparent;
    border: none;
    font-size: 14.5px;
    color: #221E1A;
    selection-background-color: rgba(125, 91, 56, 0.22);
    selection-color: #221E1A;
}

QPushButton#unifiedModelButton {
    background: #F4F1EA;
    border: 1px solid rgba(34, 30, 26, 0.09);
    border-radius: 8px;
    padding: 0 9px;
    min-height: 30px;
}
QPushButton#unifiedModelButton:hover, QPushButton#unifiedModelButton[open="true"] {
    background: #EAE5DB;
    border-color: rgba(34, 30, 26, 0.16);
}
QPushButton#unifiedModelButton[setupNeeded="true"] {
    background: rgba(125, 91, 56, 0.10);
    border-color: rgba(125, 91, 56, 0.26);
}
QLabel#umNameLabel { font-size: 12.5px; font-weight: 600; color: #221E1A; background: transparent; }
QFrame#umSeparator { background: rgba(34, 30, 26, 0.18); border: none; }
QLabel#umEffortLabel {
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 11.5px;
    font-weight: 600;
    color: #6B6359;
    background: transparent;
}

/* Cascading Model + Effort Popover */
QFrame#cascadePopover {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.15);
    border-radius: 12px;
}
QWidget#cascadeRightCol {
    background: #F6F4EE;
    border-left: 1px solid rgba(34, 30, 26, 0.11);
    border-top-right-radius: 11px;
    border-bottom-right-radius: 11px;
}
QFrame#cascadeColHead {
    border-bottom: 1px solid rgba(34, 30, 26, 0.11);
    background: transparent;
}
QPushButton#cascadeModelItem, QPushButton#cascadeEffortItem {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    text-align: left;
    padding: 0;
}
QPushButton#cascadeModelItem:hover { background: #EAE5DB; }
QPushButton#cascadeModelItem[active="true"] {
    background: rgba(60, 54, 48, 0.10);
}
QPushButton#cascadeEffortItem:hover { background: rgba(34, 30, 26, 0.06); }
QPushButton#cascadeEffortItem[active="true"] {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.12);
}

/* Circular 34x34 Send & Crimson-Square Stop Orb (Vector QPainter) */
QPushButton#sendButton, QPushButton#cancelButton {
    background: transparent;
    border: none;
    padding: 0;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
}

/* Champagne-Gilt Citation & Source Pills */
QPushButton#evidenceToggle {
    background: rgba(125, 91, 56, 0.10);
    border: 1px solid rgba(125, 91, 56, 0.18);
    border-radius: 8px;
    padding: 0 10px;
    min-height: 26px;
    max-height: 26px;
    color: #7D5B38;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#evidenceToggle:hover {
    background: rgba(125, 91, 56, 0.15);
    border-color: rgba(125, 91, 56, 0.30);
}
QPushButton#evidenceToggle[active="true"] {
    background: rgba(125, 91, 56, 0.17);
    border-color: rgba(125, 91, 56, 0.40);
    color: #7D5B38;
}
QPushButton#topSourceButton {
    background: #EAE5DB;
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 0 10px;
    min-height: 26px;
    max-height: 26px;
    color: #544D44;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#topSourceButton:hover {
    background: rgba(125, 91, 56, 0.12);
    color: #7D5B38;
}
QPushButton#topSourceButton[active="true"] {
    background: rgba(125, 91, 56, 0.16);
    border: 1px solid rgba(125, 91, 56, 0.36);
    color: #7D5B38;
}

QPushButton#plainButton, QPushButton#traceButton, QToolButton#composerScrollToBottom {
    border: 1px solid transparent;
    background: transparent;
    color: #5C554C;
    border-radius: 7px;
    padding: 4px 8px;
    font-size: 12.5px;
}
QPushButton#plainButton:hover, QPushButton#traceButton:hover, QToolButton#composerScrollToBottom:hover {
    background: rgba(34, 30, 26, 0.06);
    color: #221E1A;
}
QToolButton#composerScrollToBottom {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.12);
    border-radius: 13px;
    padding: 0 10px;
    min-height: 24px;
    max-height: 24px;
    font-size: 12px;
}

/* Inputs, Combos & Settings Cards (280px Aligned Controls, Right-18px Trailing Axis) */
QLineEdit, QComboBox, QSpinBox {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 8px;
    padding: 0 11px;
    min-height: 36px;
    font-size: 13px;
    color: #221E1A;
    selection-background-color: rgba(125, 91, 56, 0.22);
    selection-color: #221E1A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    background: #FFFFFF;
    border: 1.5px solid #3C3630;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    color: #8C8378;
    background: #EAE5DB;
    border-color: rgba(34, 30, 26, 0.08);
}
QComboBox { padding-right: 36px; }
QComboBox::drop-down { border: none; width: 36px; }
QComboBox::down-arrow { image: url("__COMBO_ARROW__"); width: 16px; height: 16px; }
QComboBox QAbstractItemView {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 8px;
    padding: 4px;
    selection-background-color: rgba(60, 54, 48, 0.10);
    selection-color: #221E1A;
    outline: none;
}
QSpinBox::up-button, QSpinBox::down-button { width: 0px; height: 0px; border: none; }
QSpinBox QLineEdit { border: none; padding: 0; background: transparent; }

QToolButton#trailingEyeButton {
    padding: 0;
    background: transparent;
    border: none;
    border-radius: 6px;
}
QToolButton#trailingEyeButton:hover {
    background: #EAE5DB;
}
QToolButton#trailingEyeButton[shown="true"] {
    background: rgba(60, 54, 48, 0.10);
}

QFrame#settingsGroupCard {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 12px;
}
QFrame#settingsRow {
    background: transparent;
    border: 0;
    border-bottom: 1px solid rgba(34, 30, 26, 0.11);
}
QFrame#settingsRow[last="true"] { border-bottom: 0; }
QLabel#modelSectionTitle {
    color: #665E54;
    font-size: 12px;
    font-weight: 600;
}
QLabel#fieldLabel { color: #221E1A; font-size: 13.5px; font-weight: 500; }

QPushButton#ghostActionButton {
    background: rgba(60, 54, 48, 0.08);
    color: #3C3630;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0 10px;
    min-height: 26px;
    max-height: 26px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#ghostActionButton:hover {
    background: rgba(60, 54, 48, 0.14);
}
QPushButton#ghostActionButton:disabled {
    background: rgba(34, 30, 26, 0.06);
    border: 1px solid rgba(34, 30, 26, 0.08);
    color: #8C8378;
}

/* 3-Tier Zero-Layout-Shift Inline Notice Pill */
QFrame#inlineNotice {
    background: rgba(43, 102, 80, 0.11);
    border: 1px solid rgba(43, 102, 80, 0.24);
    border-radius: 12px;
}
QFrame#inlineNotice[level="warn"] {
    background: rgba(154, 91, 19, 0.11);
    border-color: rgba(154, 91, 19, 0.26);
}
QFrame#inlineNotice[level="err"] {
    background: rgba(181, 59, 46, 0.11);
    border-color: rgba(181, 59, 46, 0.26);
}
QLabel#inlineNoticeText {
    color: #26604A;
    font-size: 11.5px;
    font-weight: 600;
    background: transparent;
}
QFrame#inlineNotice[level="warn"] QLabel#inlineNoticeText { color: #8E5311; }
QFrame#inlineNotice[level="err"] QLabel#inlineNoticeText { color: #B53B2E; }

QFrame#stepperBox {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 8px;
}
QPushButton#stepBtn {
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 0;
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    color: #5C554C;
    font-size: 15px;
}
QPushButton#stepBtn:hover { background: #EAE5DB; color: #221E1A; }
QLabel#stepValueLabel {
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 13px;
    font-weight: 600;
    color: #221E1A;
    background: transparent;
}

QFrame#modelFooter {
    border-top: 1px solid rgba(34, 30, 26, 0.12);
    background: #FFFFFF;
}
QLabel#cleanSaveLabel { color: #6B6359; font-size: 13px; }
QLabel#dirtyNoticeText { color: #8E5311; font-size: 13px; font-weight: 600; }
QLabel#settingsResult { color: #26604A; font-size: 12.5px; }
QLabel#settingsResult[problem="true"] { color: #B53B2E; }

QFrame#modelSavedToast {
    background: #3C3630;
    border: none;
    border-radius: 16px;
}
QLabel#modelSavedToastText { color: #FFFFFF; font-size: 12.5px; font-weight: 600; background: transparent; }
QLabel#bottomToast {
    background: #3C3630;
    color: #FFFFFF;
    border-radius: 15px;
    padding: 0 15px;
    min-height: 30px;
    max-height: 30px;
    font-size: 12.5px;
    font-weight: 600;
}

/* Scrollbars */
QTextBrowser#answerFallback { background: #FAF8F4; border: 0; padding: 0; }
QScrollArea, QScrollArea > QWidget > QWidget { border: none; background: #FAF8F4; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px 1px; border: none; }
QScrollBar::handle:vertical { background: rgba(34, 30, 26, 0.18); min-height: 28px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: rgba(34, 30, 26, 0.32); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }

/* Right Source Inspector (Accordion Sheets) */
QFrame#evidenceWorkspace, QWidget#evidenceScrollBody, QScrollArea#evidenceScroll { background: #F4F1EA; }
QFrame#evidenceWorkspace { border-left: 1px solid rgba(34, 30, 26, 0.18); }
QWidget#evidenceScrim { background: rgba(20, 22, 19, 46); }
QLabel#evidenceCountPill {
    background: rgba(125, 91, 56, 0.13);
    border: none;
    color: #7D5B38;
    border-radius: 9px;
    padding: 0 6px;
    min-width: 6px;
    min-height: 18px;
    max-height: 18px;
    font-size: 11px;
    font-weight: 700;
}
QFrame#evidenceCard {
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(34, 30, 26, 0.12);
    border-radius: 12px;
}
QFrame#evidenceCard[selected="true"] {
    background: #FFFFFF;
    border: 1px solid rgba(125, 91, 56, 0.36);
}
QPushButton#sourceSelect {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0;
    text-align: left;
}
QLabel#evidenceNumber {
    background: #E5DFD3;
    color: #4A433B;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 700;
}
QFrame#evidenceCard[selected="true"] QLabel#evidenceNumber {
    background: #7D5B38;
    color: #FFFFFF;
}
QLabel#evidenceHeading { color: #221E1A; font-size: 13px; font-weight: 600; background: transparent; }
QLabel#sourceExcerpt {
    background: transparent;
    color: #6B6359;
    font-size: 12.5px;
    padding: 0 2px 2px 30px;
}
QFrame#sheetExpandedArea {
    border-top: 1px solid rgba(34, 30, 26, 0.16);
    background: transparent;
}
QFrame#sheetFooterRow {
    border-top: 1px solid rgba(34, 30, 26, 0.10);
    background: transparent;
}
QLabel#claimKindPill {
    background: rgba(125, 91, 56, 0.13);
    color: #7D5B38;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 600;
}
QLabel#claimSummaryLabel {
    color: #544D44;
    font-size: 12px;
    background: transparent;
}
QFrame#readerExcerpt {
    background: transparent;
    border: 0;
    border-left: 2.5px solid #7D5B38;
}
QLabel#readerExcerptText, QTextBrowser#readerTableBrowser {
    background: transparent;
    border: 0;
    color: #221E1A;
    font-size: 13.5px;
}
QFrame#noticeCard {
    background: #EAE5DB;
    border: 1px solid rgba(34, 30, 26, 0.11);
    border-radius: 12px;
}

/* Conversation Thread Bubbles & Reasoning Drawer */
QFrame#userMessage {
    background: #EFECE4;
    border: 1px solid rgba(34, 30, 26, 0.08);
    border-top-left-radius: 16px;
    border-top-right-radius: 16px;
    border-bottom-right-radius: 4px;
    border-bottom-left-radius: 16px;
}
QFrame#runStateMessage {
    background: #FDF2F0;
    border: 1px solid rgba(181, 59, 46, 0.24);
    border-radius: 12px;
}
QFrame#runStateMessage[stopped="true"], QFrame#runProgressCard {
    background: #F4F1EA;
    border: 1px solid rgba(34, 30, 26, 0.12);
    border-radius: 12px;
}
QLabel#runStateTitle { color: #B53B2E; font-size: 13.5px; font-weight: 650; }
QFrame#runStateMessage[stopped="true"] QLabel#runStateTitle, QLabel#runProgressTitle {
    color: #221E1A;
    font-size: 13.5px;
    font-weight: 600;
}
QToolButton#reasoningToggle {
    border: 1px solid transparent;
    border-radius: 6px;
    background: transparent;
    color: #6B6359;
    padding: 3px 4px;
    font-size: 12.5px;
}
QToolButton#reasoningToggle:hover { color: #221E1A; }
QLabel#reasoningText {
    color: #6B6359;
    background: transparent;
    border: 0;
    border-left: 1.5px solid rgba(34, 30, 26, 0.18);
    padding: 4px 10px 4px 13px;
    margin-left: 6px;
    font-size: 13px;
}

/* Floating Citation Hover Preview Card */
QFrame#citationHoverCard {
    background: #20231F;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
}

/* Native 5-Color Developer Trace View */
QLabel#teleChip {
    background: #EAE5DB;
    border: 1px solid rgba(34, 30, 26, 0.08);
    border-radius: 13px;
    padding: 0 10px;
    min-height: 26px;
    color: #3C3630;
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 11.5px;
    font-weight: 500;
}
QPushButton#traceKindFilter {
    background: rgba(255, 255, 255, 0.68);
    border: 1px solid rgba(34, 30, 26, 0.16);
    border-radius: 6px;
    padding: 0 9px;
    min-height: 26px;
    font-family: "Cascadia Mono", "Segoe UI Variable Text", "Microsoft YaHei UI", monospace;
    font-size: 11.5px;
    font-weight: 500;
    color: #4A433B;
}
QPushButton#traceKindFilter:hover {
    background: #FFFFFF;
    color: #221E1A;
    border-color: rgba(34, 30, 26, 0.28);
}
QPushButton#traceKindFilter[active="true"] {
    background: #FFFFFF;
    color: #221E1A;
    border: 1.25px solid #3C3630;
    font-weight: 650;
}

QListWidget#traceStepList {
    background: transparent;
    border: 0;
    padding: 2px;
    outline: none;
    font-size: 12.5px;
}
QListWidget#traceStepList::item {
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 0;
    margin: 2px 0;
    background: transparent;
}
QListWidget#traceStepList::item:hover {
    background: #EAE5DB;
}
QListWidget#traceStepList::item:selected {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.16);
}

QFrame#traceJsonCard {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.13);
    border-radius: 12px;
}
QFrame#traceDataHeader {
    background: #FFFFFF;
    border: 0;
    border-bottom: 1px solid rgba(34, 30, 26, 0.12);
    border-top-left-radius: 11px;
    border-top-right-radius: 11px;
}
QFrame#traceSearchBar {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.14);
    border-radius: 6px;
}
QFrame#traceSearchBar[containsFocus="true"] {
    background: #FFFFFF;
    border: 1.5px solid #3C3630;
}
QLineEdit#traceSearch {
    background: transparent;
    border: none;
    padding: 2px 4px;
    min-height: 24px;
    font-size: 12px;
}
QPlainTextEdit#traceViewer {
    background: #FFFFFF;
    border: 0;
    border-bottom-left-radius: 11px;
    border-bottom-right-radius: 11px;
    padding: 12px 14px;
    font-family: "Cascadia Mono", Consolas, "Courier New", monospace;
    font-size: 12.5px;
    selection-background-color: #FBE285;
    selection-color: #221E1A;
}

/* Frameless Blurred-Backdrop Modal Cards */
QFrame#dialogCard {
    background: #FFFFFF;
    border: 1px solid rgba(34, 30, 26, 0.15);
    border-radius: 15px;
}
QLabel#dialogHeading { font-size: 15px; font-weight: 650; color: #221E1A; background: transparent; }
QWidget#authorGrid { background: transparent; }
QFrame#authorTile {
    background: #FAF8F4;
    border: 1px solid rgba(34, 30, 26, 0.11);
    border-radius: 10px;
}
QLabel#authorMonogram {
    background: rgba(60, 54, 48, 0.11);
    color: #3C3630;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#unsavedAlertBadge {
    background: rgba(142, 83, 17, 0.14);
    border-radius: 9px;
}
"""
    .replace("__COMBO_ARROW__", (ASSET_DIRECTORY / "chevron-down.svg").as_posix())
)
