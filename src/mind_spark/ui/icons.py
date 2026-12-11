"""Application icon resources shared by desktop windows."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton


ASSET_DIRECTORY = Path(__file__).resolve().parents[1] / "assets"
APPLICATION_ICON_PNG = ASSET_DIRECTORY / "app-icon.png"
LOGO_INK = "#3C3630"


def load_silhouette_pixmap(size: int = 44, color: str = LOGO_INK) -> QPixmap:
    """Load and tint the Mind Spark silhouette emblem at sharp device resolution."""

    raw = QPixmap(str(APPLICATION_ICON_PNG))
    if raw.isNull():
        raise RuntimeError(f"application icon could not be loaded: {APPLICATION_ICON_PNG}")
    scaled = raw.scaled(
        QSize(size * 2, size * 2),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    with QPainter(scaled) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(scaled.rect(), QColor(color))
    scaled.setDevicePixelRatio(2.0)
    return scaled


def load_application_icon() -> QIcon:
    """Load the checked-in application icon tinted in warm antique bronze-espresso."""

    silhouette = QPixmap(str(APPLICATION_ICON_PNG))
    if silhouette.isNull():
        raise RuntimeError(f"application icon could not be loaded: {APPLICATION_ICON_PNG}")
    with QPainter(silhouette) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(silhouette.rect(), QColor(LOGO_INK))
    return QIcon(silhouette)


_UI_ICON_BODIES: dict[str, str] = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "spark": '<path d="M12 3 13.9 8.9 19.8 10.8 13.9 12.7 12 18.6 10.1 12.7 4.2 10.8 10.1 8.9Z" fill="{color}" stroke="none"/>',
    "model": '<rect x="4" y="4" width="16" height="16" rx="4"/><circle cx="12" cy="12" r="2.6" fill="{color}" stroke="none"/>',
    "close": '<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/>',
    "panel": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.8"/><path d="M9.2 4.5v15"/>',
    "down": '<path d="m6.8 9.2 5.2 5.2 5.2-5.2"/>',
    "up": '<path d="m6.8 14.8 5.2-5.2 5.2 5.2"/>',
    "chevron-right": '<path d="m9 6.5 5.5 5.5L9 17.5"/>',
    "chat": '<path d="M5.5 5h13a2.2 2.2 0 0 1 2.2 2.2v7.4a2.2 2.2 0 0 1-2.2 2.2H10.5l-4.2 3.1v-3.1H5.5a2.2 2.2 0 0 1-2.2-2.2V7.2A2.2 2.2 0 0 1 5.5 5z"/>',
    "more": (
        '<circle cx="6" cy="12" r="1.35" fill="{color}" stroke="none"/>'
        '<circle cx="12" cy="12" r="1.35" fill="{color}" stroke="none"/>'
        '<circle cx="18" cy="12" r="1.35" fill="{color}" stroke="none"/>'
    ),
    "sliders": (
        '<path d="M3.8 7.5h16.4M3.8 16.5h16.4"/>'
        '<circle cx="8.5" cy="7.5" r="2.5" fill="#F0EDE6"/>'
        '<circle cx="15.5" cy="16.5" r="2.5" fill="#F0EDE6"/>'
    ),
    "pulse": '<path d="M3 12h3.8l2.5-6.2 4.9 12.4 2.8-6.2H21"/>',
    "quote": '<path d="M6 5.4h12a1.8 1.8 0 0 1 1.8 1.8v11.2a1.2 1.2 0 0 1-1.9 1l-3.5-2.5H6a1.8 1.8 0 0 1-1.8-1.8V7.2A1.8 1.8 0 0 1 6 5.4z"/><path d="M8.4 9.8h7.2M8.4 13.2h4.8"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
    "alert": '<path d="M12 3.8 21 19.4H3L12 3.8z"/><path d="M12 9.8v4.4M12 17h.01"/>',
    "refresh": '<path d="M19.4 12a7.4 7.4 0 1 1-1.9-5M19.4 4.8v3.4H16"/>',
    "clock": '<circle cx="12" cy="12" r="8.4"/><path d="M12 7.4V12l3.1 2.1"/>',
    "layers": '<path d="m12 4.2 8.4 4.2L12 12.6 3.6 8.4 12 4.2zM3.6 12.6 12 16.8l8.4-4.2M3.6 16.8 12 21l8.4-4.2"/>',
    "compare": '<circle cx="9" cy="12" r="5.7"/><circle cx="15" cy="12" r="5.7"/>',
    "back": '<path d="M18.6 12H5.4m5.6-5.6L5.4 12l5.6 5.6"/>',
    "stop": '<rect x="6.6" y="6.6" width="10.8" height="10.8" rx="2.2" fill="{color}" stroke="none"/>',
    "copy": (
        '<rect x="8.6" y="8.6" width="11.2" height="11.2" rx="2.4"/>'
        '<path d="M5.8 15.4H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h8.4a2 2 0 0 1 2 2v.8"/>'
    ),
    "find": '<circle cx="10.8" cy="10.8" r="6.4"/><path d="m15.8 15.8 4.4 4.4"/>',
    "check": '<path d="m5.2 12.5 4.2 4.3 9.2-9.4"/>',
    "warning": (
        '<circle cx="12" cy="12" r="8.4"/><path d="M12 8v4.2"/>'
        '<circle cx="12" cy="16.2" r="1" fill="{color}" stroke="none"/>'
    ),
    "eye": '<path d="M2.6 12s3.5-6.4 9.4-6.4 9.4 6.4 9.4 6.4-3.5 6.4-9.4 6.4S2.6 12 2.6 12Z"/><circle cx="12" cy="12" r="2.7"/>',
    "eye-off": (
        '<path d="M3.6 3.6 20.4 20.4M10.2 6A9.8 9.8 0 0 1 12 5.8c5.9 0 9.4 6.2 9.4 6.2a17 17 0 0 1-2.8 3.6'
        'M6.8 7.2A15.8 15.8 0 0 0 2.6 12s3.5 6.4 9.4 6.4c1.9 0 3.6-.6 5-1.5"/>'
    ),
}


def ui_icon(name: str, color: str = "#5C554C", *, stroke_width: float = 1.75) -> QIcon:
    body = _UI_ICON_BODIES[name].format(color=color)
    renderer = QSvgRenderer(
        QByteArray(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{stroke_width}" stroke-linecap="round" stroke-linejoin="round">'
            f"{body}</svg>".encode("utf-8")
        )
    )
    icon = QIcon()
    for size in (16, 24, 32, 36):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            renderer.render(painter, QRectF(0, 0, size, size))
        icon.addPixmap(pixmap)
    return icon


def rotated_icon(name: str, angle_degrees: float, color: str = "#5C554C", *, size: int = 16) -> QIcon:
    """Render a smoothly rotated vector icon frame for in-flight spinners."""

    base = ui_icon(name, color).pixmap(QSize(size * 2, size * 2))
    out = QPixmap(size * 2, size * 2)
    out.fill(Qt.GlobalColor.transparent)
    with QPainter(out) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(size, size)
        painter.rotate(angle_degrees)
        painter.translate(-size, -size)
        painter.drawPixmap(0, 0, base)
    out.setDevicePixelRatio(2.0)
    return QIcon(out)


def flash_copy_button(button: QPushButton, default_color: str = "#5C554C") -> None:
    """Briefly replace a copy button's icon with a checkmark for 1.4 seconds."""

    button.setIcon(ui_icon("check", "#3C3630"))
    QTimer.singleShot(
        1400,
        button,
        lambda: button.setIcon(ui_icon("copy", default_color)),
    )
