"""The Mind Spark desktop workspace window (Warm Obsidian & Antique Bronze v2.10)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from html import escape
import logging
from typing import Any

from shiboken6 import isValid
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QInputMethodEvent,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsBlurEffect,
    QGraphicsDropShadowEffect,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mind_spark.llm.settings import failure_needs_settings
from mind_spark.paths import AppPaths, resolve_app_paths
from mind_spark.thought_systems import (
    AuthorInfo,
    DEFAULT_SUBJECT_ID,
    ThoughtSystem,
    get_thought_system,
    list_thought_systems,
)
from mind_spark.ui.conversation_scroll import ConversationScrollArea
from mind_spark.ui.evidence import EvidenceWorkspace, format_location, format_people
from mind_spark.ui.icons import (
    load_silhouette_pixmap,
    rotated_icon,
    ui_icon,
)
from mind_spark.ui.messages import (
    CITATION_MARKER,
    AssistantMessage,
    ContextCompressedMessage,
    ReasoningPanel,
    RunProgressCard,
    RunStateMessage,
    TraceDialog,
    UserMessage,
)
from mind_spark.ui.model_settings_page import ModelSettingsPage
from mind_spark.ui.style import (
    ElidingLabel,
    HaloDot,
    LayoutButton,
    OrbActionButton,
    animations_enabled,
    clear_layout,
    format_context_window,
    mono_font,
    repolish,
    ui_font,
)


def _chat_item_icon() -> QIcon:
    normal = ui_icon("chat", "#6E665C")
    selected = ui_icon("chat", "#3C3630")
    icon = QIcon()
    for size in (16, 24, 32):
        dim = QSize(size, size)
        icon.addPixmap(normal.pixmap(dim), QIcon.Mode.Normal, QIcon.State.Off)
        icon.addPixmap(selected.pixmap(dim), QIcon.Mode.Selected, QIcon.State.Off)
        icon.addPixmap(selected.pixmap(dim), QIcon.Mode.Active, QIcon.State.Off)
    return icon


def _blur_widget_snapshot(target: QWidget, blur_radius: float = 10.0) -> QPixmap:
    """Capture a Gaussian-blurred + warm-scrimmed snapshot of target widget for modal overlays."""
    raw = target.grab()
    if raw.isNull():
        return raw
    dpr = raw.devicePixelRatio() or 1.0
    logical = target.size()
    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(raw)
    blur = QGraphicsBlurEffect()
    blur.setBlurRadius(blur_radius)
    blur.setBlurHints(QGraphicsBlurEffect.BlurHint.PerformanceHint)
    item.setGraphicsEffect(blur)
    scene.addItem(item)

    image = QImage(raw.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(QColor("#F0EDE6"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    rect_f = QRectF(0.0, 0.0, float(logical.width()), float(logical.height()))
    scene.render(painter, rect_f, rect_f)
    painter.fillRect(rect_f, QColor(24, 21, 18, 72))
    painter.end()
    return QPixmap.fromImage(image)


class _BlurredModalDialog(QDialog):
    """Frameless in-window modal card over a Gaussian-blurred main-window backdrop."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        card_width: int = 420,
        dismiss_on_backdrop: bool = False,
    ) -> None:
        host = parent.window() if parent is not None else None
        super().__init__(host, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self._host_window = host
        self._dismiss_on_backdrop = dismiss_on_backdrop
        self._backdrop_pixmap: QPixmap | None = None
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(20, 20, 20, 20)
        wrap.setSpacing(0)
        self._card = QFrame(self)
        self._card.setObjectName("dialogCard")
        self._card.setFixedWidth(card_width)
        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(24, 20, 16, 48))
        self._card.setGraphicsEffect(shadow)
        wrap.addWidget(self._card, 0, Qt.AlignmentFlag.AlignCenter)

    def showEvent(self, event) -> None:  # noqa: N802
        host = self._host_window
        target = (
            (host.centralWidget() if isinstance(host, QMainWindow) and host.centralWidget() is not None else host)
            if host is not None and host.isVisible()
            else None
        )
        if target is not None and target.width() > 40 and target.height() > 40:
            self._backdrop_pixmap = _blur_widget_snapshot(target)
            top_left = target.mapToGlobal(QPoint(0, 0))
            self.setGeometry(QRect(top_left, target.size()))
        else:
            self._backdrop_pixmap = None
            self.adjustSize()
        super().showEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._backdrop_pixmap is not None and not self._backdrop_pixmap.isNull():
            painter.drawPixmap(0, 0, self._backdrop_pixmap)
        elif self.width() > self._card.width() + 44:
            painter.fillRect(self.rect(), QColor(24, 21, 18, 72))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._dismiss_on_backdrop
            and event.button() == Qt.MouseButton.LeftButton
            and not self._card.geometry().contains(event.position().toPoint())
        ):
            event.accept()
            self.reject()
            return
        super().mousePressEvent(event)


class WorkspaceDialog(_BlurredModalDialog):
    """Frameless modal card for rename, delete confirmation, notices, and Thought-System details."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        description: str,
        confirm_label: str,
        *,
        initial_text: str | None = None,
        danger: bool = False,
        only_confirm: bool = False,
        authors: Sequence[AuthorInfo] = (),
    ) -> None:
        is_scope_modal = bool(authors)
        super().__init__(
            parent,
            card_width=452 if is_scope_modal else 396,
            dismiss_on_backdrop=is_scope_modal or only_confirm,
        )
        self.setWindowTitle(title)

        outer = QVBoxLayout(self._card)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(0)

        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(9)
        if is_scope_modal:
            mark = QLabel(self._card)
            mark.setPixmap(load_silhouette_pixmap(21))
            mark.setFixedSize(21, 21)
            head_row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = QLabel(title, self._card)
        self.title_label.setObjectName("dialogHeading")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        head_row.addWidget(self.title_label, 1)

        self.close_icon_button = QPushButton(ui_icon("close", "#6B6359"), "", self._card)
        self.close_icon_button.setObjectName("iconButton")
        self.close_icon_button.setAccessibleName("关闭")
        self.close_icon_button.setToolTip("关闭 (Esc)")
        self.close_icon_button.setIconSize(QSize(15, 15))
        self.close_icon_button.setFixedSize(28, 28)
        self.close_icon_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_icon_button.clicked.connect(self.accept if only_confirm else self.reject)
        self.close_icon_button.setVisible(is_scope_modal)
        head_row.addWidget(self.close_icon_button, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(head_row)

        if is_scope_modal:
            outer.addSpacing(14)
            grid_widget = QWidget(self._card)
            grid_widget.setObjectName("authorGrid")
            grid = QGridLayout(grid_widget)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(8)
            for idx, author in enumerate(authors):
                tile = QFrame(grid_widget)
                tile.setObjectName("authorTile")
                t_col = QVBoxLayout(tile)
                t_col.setContentsMargins(8, 10, 8, 10)
                t_col.setSpacing(4)
                mono = QLabel(author.monogram, tile)
                mono.setObjectName("authorMonogram")
                mono.setFixedSize(24, 24)
                mono.setAlignment(Qt.AlignmentFlag.AlignCenter)
                t_col.addWidget(mono, 0, Qt.AlignmentFlag.AlignHCenter)
                a_name = QLabel(author.name, tile)
                a_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
                a_name.setStyleSheet(
                    "font-size: 13px; font-weight: 650; color: #221E1A; background: transparent;"
                )
                t_col.addWidget(a_name)
                a_works = QLabel(author.works, tile)
                a_works.setAlignment(Qt.AlignmentFlag.AlignCenter)
                a_works.setWordWrap(True)
                a_works.setObjectName("metaLabel")
                t_col.addWidget(a_works)
                grid.addWidget(tile, idx // 3, idx % 3)
            outer.addWidget(grid_widget)
            outer.addSpacing(14)
        else:
            outer.addSpacing(8)

        escaped_desc = escape(description)
        self.description_label = QLabel(
            f'<div style="line-height: 165%;">{escaped_desc}</div>',
            self._card,
        )
        self.description_label.setObjectName("subtleLabel")
        self.description_label.setTextFormat(Qt.TextFormat.RichText)
        self.description_label.setWordWrap(True)
        outer.addWidget(self.description_label)

        self.input_edit: QLineEdit | None = None
        if initial_text is not None:
            outer.addSpacing(12)
            self.input_edit = QLineEdit(initial_text, self._card)
            self.input_edit.setAccessibleName("对话名称")
            self.input_edit.setFixedHeight(36)
            outer.addWidget(self.input_edit)

        auto_def = self.input_edit is None and not is_scope_modal
        self.cancel_button = QPushButton("取消", self._card)
        self.cancel_button.setAutoDefault(auto_def)
        self.cancel_button.clicked.connect(self.reject)

        self.confirm_button = QPushButton(confirm_label, self._card)
        self.confirm_button.setObjectName("dangerSolidButton" if danger else "primaryButton")
        self.confirm_button.setFixedHeight(34)
        self.confirm_button.setDefault(not danger and not is_scope_modal)
        self.confirm_button.setAutoDefault(auto_def)
        self.confirm_button.clicked.connect(self._confirm)

        if is_scope_modal:
            # Prototype #scopeDialog only has the top-right '×' close icon button (no bottom button row)
            self.cancel_button.hide()
            self.confirm_button.hide()
            self.close_icon_button.setFocus()
        else:
            outer.addSpacing(18)
            actions = QHBoxLayout()
            actions.setContentsMargins(0, 0, 0, 0)
            actions.setSpacing(8)
            actions.addStretch(1)
            if only_confirm:
                self.cancel_button.hide()
            actions.addWidget(self.cancel_button)
            actions.addWidget(self.confirm_button)
            outer.addLayout(actions)

            if self.input_edit is not None:
                self.confirm_button.setEnabled(bool(initial_text.strip()))
                self.input_edit.textChanged.connect(
                    lambda value: self.confirm_button.setEnabled(bool(value.strip()))
                )
                self.input_edit.returnPressed.connect(self._confirm)
                self.input_edit.setFocus()
                self.input_edit.selectAll()
            elif danger and not only_confirm:
                self.cancel_button.setFocus()
            else:
                self.confirm_button.setFocus()

    def _confirm(self) -> None:
        if self.input_edit is not None and not self.input_edit.text().strip():
            self.input_edit.setFocus()
            return
        self.accept()

    def text_value(self) -> str:
        return self.input_edit.text() if self.input_edit is not None else ""


class UnsavedChangesDialog(_BlurredModalDialog):
    """3-action exit guard modal matching prototype_v2.html #unsavedExitDialog."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, card_width=428, dismiss_on_backdrop=False)
        self.setWindowTitle("设置更改尚未保存")
        self.choice = "stay"

        outer = QVBoxLayout(self._card)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        badge = QLabel(self._card)
        badge.setObjectName("unsavedAlertBadge")
        badge.setFixedSize(34, 34)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(ui_icon("alert", "#8E5311").pixmap(QSize(18, 18)))
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(6)
        self.title_label = QLabel("设置更改尚未保存", self._card)
        self.title_label.setObjectName("dialogHeading")
        text_col.addWidget(self.title_label)
        desc = QLabel(
            '<div style="line-height: 162%;">你修改了模型或连接设置但尚未保存。'
            "现在离开将丢失本次修改，是否先保存设置？</div>",
            self._card,
        )
        desc.setObjectName("subtleLabel")
        desc.setTextFormat(Qt.TextFormat.RichText)
        desc.setWordWrap(True)
        text_col.addWidget(desc)
        top.addLayout(text_col, 1)
        outer.addLayout(top)

        outer.addSpacing(18)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)

        self.stay_button = QPushButton("留在此页", self._card)
        self.stay_button.setFixedHeight(34)
        self.stay_button.setAutoDefault(True)
        self.stay_button.clicked.connect(self._choose_stay)
        actions.addWidget(self.stay_button)

        self.discard_button = QPushButton("放弃更改", self._card)
        self.discard_button.setObjectName("dangerGhostButton")
        self.discard_button.setFixedHeight(34)
        self.discard_button.setAutoDefault(True)
        self.discard_button.clicked.connect(self._choose_discard)
        actions.addWidget(self.discard_button)

        self.save_button = QPushButton("保存并离开", self._card)
        self.save_button.setObjectName("primaryButton")
        self.save_button.setFixedHeight(34)
        self.save_button.setDefault(True)
        self.save_button.setAutoDefault(True)
        self.save_button.clicked.connect(self._choose_save)
        actions.addWidget(self.save_button)
        outer.addLayout(actions)
        self.save_button.setFocus()

    def _choose_stay(self) -> None:
        self.choice = "stay"
        self.reject()

    def _choose_discard(self) -> None:
        self.choice = "discard"
        self.accept()

    def _choose_save(self) -> None:
        self.choice = "save"
        self.accept()


class ModelCascadePopup(QFrame):
    """Two-column cascading Model + Reasoning Effort popover (392px wide)."""

    selection_changed = Signal(str, str)
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._card = QFrame(self)
        self._card.setObjectName("cascadePopover")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 10)
        outer.addWidget(self._card)

        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(24, 20, 16, 38))
        self._card.setGraphicsEffect(shadow)

        self._card.setFixedWidth(392)
        cols = QHBoxLayout(self._card)
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(0)

        # Left Column: Models
        left_col = QWidget(self._card)
        left_col.setFixedWidth(212)
        left_col.setStyleSheet("background: transparent;")
        left_v = QVBoxLayout(left_col)
        left_v.setContentsMargins(0, 0, 0, 0)
        left_v.setSpacing(0)
        left_head = QFrame(left_col)
        left_head.setObjectName("cascadeColHead")
        left_head.setFixedHeight(30)
        lh_row = QHBoxLayout(left_head)
        lh_row.setContentsMargins(12, 0, 10, 0)
        lh_title = QLabel("模型", left_head)
        lh_title.setStyleSheet("font-size: 11px; font-weight: 600; color: #6B6359; background: transparent;")
        lh_row.addWidget(lh_title)
        lh_row.addStretch(1)
        left_v.addWidget(left_head)

        self._model_scroll = QScrollArea(left_col)
        self._model_scroll.setWidgetResizable(True)
        self._model_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._model_scroll.setMaximumHeight(220)
        self._model_scroll.setStyleSheet("background: transparent; border: none;")
        model_body = QWidget()
        model_body.setStyleSheet("background: transparent;")
        self._model_list_layout = QVBoxLayout(model_body)
        self._model_list_layout.setContentsMargins(5, 5, 5, 5)
        self._model_list_layout.setSpacing(2)
        self._model_scroll.setWidget(model_body)
        left_v.addWidget(self._model_scroll)
        cols.addWidget(left_col)

        # Right Column: Reasoning Efforts
        right_col = QWidget(self._card)
        right_col.setObjectName("cascadeRightCol")
        right_v = QVBoxLayout(right_col)
        right_v.setContentsMargins(0, 0, 0, 0)
        right_v.setSpacing(0)
        right_head = QFrame(right_col)
        right_head.setObjectName("cascadeColHead")
        right_head.setFixedHeight(30)
        rh_row = QHBoxLayout(right_head)
        rh_row.setContentsMargins(12, 0, 10, 0)
        rh_title = QLabel("推理强度", right_head)
        rh_title.setStyleSheet("font-size: 11px; font-weight: 600; color: #6B6359; background: transparent;")
        self._tier_count_label = QLabel("", right_head)
        self._tier_count_label.setFont(mono_font(10))
        self._tier_count_label.setStyleSheet("color: #6B6359; background: transparent;")
        rh_row.addWidget(rh_title)
        rh_row.addStretch(1)
        rh_row.addWidget(self._tier_count_label)
        right_v.addWidget(right_head)

        self._effort_scroll = QScrollArea(right_col)
        self._effort_scroll.setWidgetResizable(True)
        self._effort_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._effort_scroll.setMaximumHeight(220)
        self._effort_scroll.setStyleSheet("background: transparent; border: none;")
        effort_body = QWidget()
        effort_body.setStyleSheet("background: transparent;")
        self._effort_list_layout = QVBoxLayout(effort_body)
        self._effort_list_layout.setContentsMargins(5, 5, 5, 5)
        self._effort_list_layout.setSpacing(2)
        self._effort_scroll.setWidget(effort_body)
        right_v.addWidget(self._effort_scroll)
        cols.addWidget(right_col, 1)

        self._entries: dict[str, dict[str, Any]] = {}
        self._active_model_id = ""
        self._effort_resolver: Callable[[str], str] | None = None

    def open_at(
        self,
        anchor: QWidget,
        entries: Mapping[str, dict[str, Any]],
        active_model_id: str,
        effort_resolver: Callable[[str], str],
    ) -> None:
        self._entries = dict(entries)
        self._active_model_id = active_model_id
        self._effort_resolver = effort_resolver
        self._rebuild_columns()
        self.adjustSize()

        global_top_left = anchor.mapToGlobal(QPoint(-6, -self.sizeHint().height() - 6))
        if global_top_left.y() < 12:
            global_top_left = anchor.mapToGlobal(QPoint(-6, anchor.height() + 6))
        self.move(global_top_left)
        if animations_enabled():
            self.setWindowOpacity(0.0)
            self.show()
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(150)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.start()
            self._fade_anim = anim
        else:
            self.setWindowOpacity(1.0)
            self.show()

    def _levels_for(self, model_id: str) -> tuple[list[str], str | None]:
        entry = self._entries.get(model_id) or {}
        raw = entry.get("effort_levels") or ()
        levels = [str(x) for x in raw if isinstance(x, str) and x]
        default_eff = entry.get("default_effort")
        if not levels:
            levels = ["none", "low", "high", "max"]
        return levels, (str(default_eff) if isinstance(default_eff, str) else None)

    def _rebuild_columns(self) -> None:
        clear_layout(self._model_list_layout)
        clear_layout(self._effort_list_layout)

        for m_id, entry in self._entries.items():
            active = m_id == self._active_model_id
            btn = LayoutButton()
            btn.setObjectName("cascadeModelItem")
            btn.setProperty("active", active)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row = QHBoxLayout(btn)
            row.setContentsMargins(9, 7, 8, 7)
            row.setSpacing(6)
            text_col = QVBoxLayout()
            text_col.setContentsMargins(0, 0, 0, 0)
            text_col.setSpacing(1)
            name_lbl = ElidingLabel(str(entry.get("name") or m_id), btn)
            name_lbl.setStyleSheet(
                f"font-size: 12.5px; font-weight: 600; color: {'#3C3630' if active else '#221E1A'}; background: transparent;"
            )
            ctx = format_context_window(entry.get("context_window"))
            sub_lbl = ElidingLabel(f"{m_id}" + (f" · {ctx}" if ctx else ""), btn)
            sub_lbl.setFont(mono_font(10))
            sub_lbl.setStyleSheet("color: #6B6359; background: transparent;")
            text_col.addWidget(name_lbl)
            text_col.addWidget(sub_lbl)
            row.addLayout(text_col, 1)
            chev = QLabel(btn)
            chev.setPixmap(
                ui_icon("chevron-right", "#3C3630" if active else "#8A8176").pixmap(QSize(13, 13))
            )
            row.addWidget(chev)
            for child in btn.findChildren(QLabel):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            btn.clicked.connect(lambda _c=False, mid=m_id: self._pick_model(mid))
            self._model_list_layout.addWidget(btn)
        self._model_list_layout.addStretch(1)

        levels, _default_eff = self._levels_for(self._active_model_id)
        body_h = min(236, max(182, len(self._entries) * 58 + 14, len(levels) * 34 + 14))
        self._model_scroll.setFixedHeight(body_h)
        self._effort_scroll.setFixedHeight(body_h)
        current_eff = (
            self._effort_resolver(self._active_model_id)
            if self._effort_resolver is not None
            else levels[0]
        )
        if levels == ["none"]:
            self._tier_count_label.setText("")
            hint = QLabel("当前模型不支持调节推理强度")
            hint.setWordWrap(True)
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hint.setStyleSheet(
                "color: #8C8378; font-size: 12px; padding: 24px 8px; background: transparent;"
            )
            self._effort_list_layout.addWidget(hint)
            self._effort_list_layout.addStretch(1)
            return

        self._tier_count_label.setText(f"{len(levels)} 档")
        for lv in levels:
            active_lv = lv == current_eff
            ebtn = LayoutButton()
            ebtn.setObjectName("cascadeEffortItem")
            ebtn.setProperty("active", active_lv)
            ebtn.setFixedHeight(32)
            ebtn.setCursor(Qt.CursorShape.PointingHandCursor)
            erow = QHBoxLayout(ebtn)
            erow.setContentsMargins(10, 0, 10, 0)
            erow.setSpacing(6)
            lv_lbl = QLabel(lv, ebtn)
            lv_lbl.setFont(mono_font(12))
            lv_lbl.setStyleSheet(
                f"color: {'#3C3630' if active_lv else '#5C554C'}; "
                f"font-weight: {'650' if active_lv else '500'}; background: transparent;"
            )
            erow.addWidget(lv_lbl)
            erow.addStretch(1)
            if active_lv:
                chk = QLabel(ebtn)
                chk.setPixmap(ui_icon("check", "#3C3630").pixmap(QSize(13, 13)))
                erow.addWidget(chk)
            for child in ebtn.findChildren(QLabel):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            ebtn.clicked.connect(lambda _c=False, val=lv: self._pick_effort(val))
            self._effort_list_layout.addWidget(ebtn)
        self._effort_list_layout.addStretch(1)

    def _pick_model(self, model_id: str) -> None:
        self._active_model_id = model_id
        eff = (
            self._effort_resolver(model_id)
            if self._effort_resolver is not None
            else "high"
        )
        self.selection_changed.emit(model_id, eff)
        self._rebuild_columns()

    def _pick_effort(self, effort: str) -> None:
        self.selection_changed.emit(self._active_model_id, effort)
        self.close()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.closed.emit()
        super().hideEvent(event)


class CitationHoverCard(QFrame):
    """Dark floating source preview card shown when hovering inline [n] citations."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("citationHoverCard")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMaximumWidth(280)
        col = QVBoxLayout(self)
        col.setContentsMargins(11, 8, 11, 8)
        col.setSpacing(2)
        self._work_label = QLabel("", self)
        self._work_label.setWordWrap(True)
        self._work_label.setStyleSheet(
            "color: #F7F6F2; font-size: 12px; font-weight: 600; background: transparent;"
        )
        self._sub_label = QLabel("", self)
        self._sub_label.setWordWrap(True)
        self._sub_label.setStyleSheet("color: #B9BDB6; font-size: 11px; background: transparent;")
        col.addWidget(self._work_label)
        col.addWidget(self._sub_label)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(20, 18, 15, 64))
        self.setGraphicsEffect(shadow)
        self.hide()

    def show_for(self, fragment: Mapping[str, Any], local_pos: QPoint, host_size: QSize) -> None:
        title = str(fragment.get("title") or "未命名材料")
        work = title if title.startswith("《") else f"《{title}》"
        sub = " · ".join(filter(None, (format_people(fragment), format_location(fragment))))
        self._work_label.setText(work)
        self._sub_label.setText(sub)
        self._sub_label.setVisible(bool(sub))
        self.adjustSize()
        x = max(10, min(host_size.width() - self.width() - 10, local_pos.x() - 18))
        y = max(10, local_pos.y() - self.height() - 14)
        self.move(x, y)
        self.raise_()
        self.show()


class _RadioCircle(QWidget):
    """20x20 selection indicator circle on Thought-System cards matching prototype .sys-radio."""

    def __init__(self, selected: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected = selected
        self.setFixedSize(20, 20)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._check_pix = ui_icon("check", "#FFFFFF", stroke_width=2.2).pixmap(QSize(12, 12))

    def set_selected(self, selected: bool) -> None:
        if self._selected != selected:
            self._selected = selected
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, 18.0, 18.0)
        if self._selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#3C3630"))
            painter.drawEllipse(rect)
            painter.drawPixmap(4, 4, self._check_pix)
        else:
            painter.setPen(QPen(QColor(34, 30, 26, 56), 1.5))
            painter.setBrush(QColor("#FAF8F4"))
            painter.drawEllipse(rect)


class _SubjectCard(QFrame):
    """Full-width vertical Thought-System card separating body selection from [ⓘ 134 篇] detail button."""

    selected_clicked = Signal(str)
    detail_clicked = Signal(str)

    def __init__(self, subject: ThoughtSystem, *, selected: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.subject_id = subject.id
        self.setObjectName("subjectCardFrame")
        self.setProperty("selected", selected)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{subject.name}，{'已选中' if selected else '未选中'}")

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 14, 15, 14)
        row.setSpacing(13)

        self._radio = _RadioCircle(selected, self)
        row.addWidget(self._radio, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        name_lbl = QLabel(subject.name, self)
        name_lbl.setObjectName("subjectName")
        name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        title_row.addWidget(name_lbl)
        if subject.authors:
            authors_text = " · ".join(a.name for a in subject.authors)
            authors_pill = QLabel(authors_text, self)
            authors_pill.setStyleSheet(
                "font-size: 11px; font-weight: 500; color: #544D44; background: #EAE5DB; "
                "border-radius: 5px; padding: 1px 7px;"
            )
            authors_pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            title_row.addWidget(authors_pill)
        title_row.addStretch(1)
        info_col.addLayout(title_row)

        desc_text = subject.description or subject.materials_note
        desc_lbl = QLabel(desc_text, self)
        desc_lbl.setObjectName("subjectDescription")
        desc_lbl.setWordWrap(True)
        desc_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        info_col.addWidget(desc_lbl)
        row.addLayout(info_col, 1)

        self.detail_button = QPushButton(ui_icon("info", "#665E54"), subject.badge_text, self)
        self.detail_button.setObjectName("subjectDetailPill")
        self.detail_button.setIconSize(QSize(13, 13))
        self.detail_button.setAccessibleName(f"查看{subject.name}材料详情")
        self.detail_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.detail_button.clicked.connect(lambda: self.detail_clicked.emit(self.subject_id))
        row.addWidget(self.detail_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self._radio.set_selected(selected)
        repolish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.detail_button.geometry().contains(event.position().toPoint()):
                event.accept()
                self.selected_clicked.emit(self.subject_id)
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            event.accept()
            self.selected_clicked.emit(self.subject_id)
            return
        super().keyPressEvent(event)


class ComposerTextEdit(QTextEdit):
    """A multiline composer where Enter sends and Shift+Enter adds a line."""

    send_requested = Signal()
    _composing = False

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document().setDefaultFont(ui_font(14))

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:  # noqa: N802
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            and not self._composing
        ):
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class _HistoryLoadingBox(QFrame):
    """Left-sidebar loading state with subtle rotating icon and warm skeleton rows."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("historyLoadingBox")
        self.setAccessibleName("正在加载历史对话")
        col = QVBoxLayout(self)
        col.setContentsMargins(10, 8, 10, 6)
        col.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(7)
        self._spinner = QLabel(self)
        self._spinner.setFixedSize(14, 14)
        self._angle = 0.0
        self._spinner.setPixmap(ui_icon("refresh", "#6B6359").pixmap(QSize(14, 14)))
        head.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignVCenter)

        self.label = QLabel("正在加载历史对话…", self)
        self.label.setObjectName("historyLoadingText")
        head.addWidget(self.label, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        col.addLayout(head)

        bars = QVBoxLayout()
        bars.setContentsMargins(0, 2, 0, 0)
        bars.setSpacing(6)
        for pct in (78, 90, 65):
            bar_row = QHBoxLayout()
            bar_row.setContentsMargins(0, 0, 0, 0)
            bar_row.setSpacing(0)
            bar = QFrame(self)
            bar.setObjectName("historySkeletonBar")
            bar.setFixedHeight(26)
            bar_row.addWidget(bar, pct)
            bar_row.addStretch(100 - pct)
            bars.addLayout(bar_row)
        col.addLayout(bars)

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(55)
        self._spin_timer.timeout.connect(self._tick_spin)

    def _tick_spin(self) -> None:
        self._angle = (self._angle + 15.0) % 360.0
        self._spinner.setPixmap(
            rotated_icon("refresh", self._angle, "#6B6359", size=14).pixmap(QSize(14, 14))
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if animations_enabled():
            self._spin_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._spin_timer.stop()
        super().hideEvent(event)


class ConversationTree(QTreeWidget):
    """Coding-Agent-style collapsible Thought-System groups + indented speech-bubble threads."""

    quick_new_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._more_icon = ui_icon("more", "#6B6359")
        self._more_hover_icon = ui_icon("more", "#221E1A")
        self._down_icon = ui_icon("down", "#6B6359")
        self._right_icon = ui_icon("chevron-right", "#6B6359")
        self._plus_icon = ui_icon("plus", "#544F48")
        self._hover_item: QTreeWidgetItem | None = None
        self._hover_more = False
        self._hover_quick_add = False
        self._menu_item_id: str | None = None

    def _more_rect(self, item: QTreeWidgetItem) -> QRect:
        row = self.visualItemRect(item)
        return QRect(row.right() - 29, row.center().y() - 12, 24, 24)

    def _quick_add_rect(self, item: QTreeWidgetItem) -> QRect:
        row = self.visualItemRect(item)
        return QRect(row.right() - 44, row.center().y() - 10, 20, 20)

    def set_menu_item_id(self, conversation_id: str | None) -> None:
        self._menu_item_id = conversation_id
        self.viewport().update()

    def drawRow(self, painter: QPainter, options, index) -> None:  # noqa: N802
        item = self.itemFromIndex(index)
        if item is not None and item.data(0, Qt.ItemDataRole.UserRole + 1) is not None:
            row = self.visualItemRect(item)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if item is self._hover_item:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(34, 30, 26, 12))
                painter.drawRoundedRect(row.adjusted(2, 1, -2, -1), 6.0, 6.0)
            chevron = self._down_icon if item.isExpanded() else self._right_icon
            chevron.paint(painter, QRect(row.left() + 6, row.center().y() - 6, 13, 13))

            painter.setFont(ui_font(12, weight=QFont.Weight.DemiBold))
            painter.setPen(QColor("#221E1A" if item is self._hover_item else "#544F48"))
            text_rect = QRect(row.left() + 23, row.top(), max(20, row.width() - 70), row.height())
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                item.text(0),
            )

            # Group count pill on the right
            painter.setFont(mono_font(11))
            painter.setPen(QColor("#6E665C"))
            count_rect = QRect(row.right() - 22, row.top(), 18, row.height())
            painter.drawText(
                count_rect,
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                str(item.childCount()),
            )

            # Hover quick '+' to start a new chat in this Thought System
            if self.isEnabled() and item is self._hover_item:
                qrect = self._quick_add_rect(item)
                if self._hover_quick_add:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(34, 30, 26, 18))
                    painter.drawRoundedRect(qrect, 5.0, 5.0)
                self._plus_icon.paint(
                    painter, QRect(qrect.center().x() - 6, qrect.center().y() - 6, 12, 12)
                )
            painter.restore()
            return

        super().drawRow(painter, options, index)
        if item is None:
            return
        conversation_id = item.data(0, Qt.ItemDataRole.UserRole)
        if not conversation_id:
            return
        row = self.visualItemRect(item)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Subtle left vertical tree guide line matching prototype .tree-children-list
        painter.setPen(QPen(QColor(34, 30, 26, 20), 1.0))
        painter.drawLine(row.left() + 12, row.top(), row.left() + 12, row.bottom())

        show_more = self.isEnabled() and (
            item is self._hover_item
            or (self.hasFocus() and item is self.currentItem())
            or str(conversation_id) == self._menu_item_id
        )
        if show_more:
            more_box = self._more_rect(item)
            hovered_more = item is self._hover_item and self._hover_more
            if hovered_more or str(conversation_id) == self._menu_item_id:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(34, 30, 26, 18))
                painter.drawRoundedRect(more_box, 5.0, 5.0)
            icon = self._more_hover_icon if hovered_more else self._more_icon
            icon_rect = QRect(more_box.center().x() - 7, more_box.center().y() - 7, 14, 14)
            icon.paint(painter, icon_rect)
        painter.restore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        position = event.position().toPoint()
        item = self.itemAt(position)
        hover_more = bool(
            item is not None
            and item.data(0, Qt.ItemDataRole.UserRole)
            and self._more_rect(item).contains(position)
        )
        hover_quick = bool(
            item is not None
            and item.data(0, Qt.ItemDataRole.UserRole + 1)
            and self._quick_add_rect(item).contains(position)
        )
        if (
            item is not self._hover_item
            or hover_more != self._hover_more
            or hover_quick != self._hover_quick_add
        ):
            self._hover_item = item
            self._hover_more = hover_more
            self._hover_quick_add = hover_quick
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_item is not None or self._hover_more or self._hover_quick_add:
            self._hover_item = None
            self._hover_more = False
            self._hover_quick_add = False
            self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        position = event.position().toPoint()
        item = self.itemAt(position)
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            subj = item.data(0, Qt.ItemDataRole.UserRole + 1)
            if subj and self._quick_add_rect(item).contains(position):
                event.accept()
                self.quick_new_requested.emit(str(subj))
                return
            if item.data(0, Qt.ItemDataRole.UserRole) and self._more_rect(item).contains(position):
                event.accept()
                self.customContextMenuRequested.emit(position)
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        position = event.position().toPoint()
        item = self.itemAt(position)
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            if (
                item.data(0, Qt.ItemDataRole.UserRole + 1)
                and self._quick_add_rect(item).contains(position)
            ) or (
                item.data(0, Qt.ItemDataRole.UserRole)
                and self._more_rect(item).contains(position)
            ):
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        item = self.currentItem()
        if item is not None and (
            event.key() == Qt.Key.Key_Menu
            or (
                event.key() == Qt.Key.Key_F10
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            )
        ):
            self.customContextMenuRequested.emit(self.visualItemRect(item).center())
            event.accept()
            return
        super().keyPressEvent(event)


def _turn_divider(parent: QWidget) -> QWidget:
    wrapper = QWidget(parent)
    wrapper.setObjectName("turnDivider")
    wrapper.setFixedHeight(16)
    return wrapper


class MainWindow(QMainWindow):
    """Top-level workspace shell for welcome, conversation, evidence, settings, and trace."""

    status_action_requested = Signal(str)

    def __init__(
        self,
        paths: AppPaths | None = None,
        store: Any = None,
        *,
        history_loading: bool = False,
    ) -> None:
        super().__init__()
        self.paths = paths or resolve_app_paths()
        self.store = store
        self._history_loading = history_loading
        self._history_load_failed = False
        self.current_conversation_id: str | None = None
        self._new_subject_id = DEFAULT_SUBJECT_ID
        self._drafts: dict[str, str] = {}
        self._collapsed_subjects: set[str] = set()
        self._live_progress: RunProgressCard | None = None
        self._live_reasoning: ReasoningPanel | None = None
        self.active_run_id: str | None = None
        self.active_conversation_id: str | None = None
        self.developer_mode = False
        self._store_closed = False
        self._rendered_conversation_id: str | None = None
        self._rendered_developer_mode = False
        self._message_widgets: dict[tuple[str, str], QWidget] = {}
        self._visible_message_keys: set[tuple[str, str]] = set()

        self._model_entries: dict[str, dict[str, Any]] = {}
        self._model_choices: dict[str, str] = {}
        self._effort_choices: dict[tuple[str, str], str] = {}
        self._default_model: str | None = None
        self._default_effort: str = "high"
        self._model_unavailable_reason = "还没有可用模型。请先发现并保存模型。"

        self._conversation_positions: dict[str, Any] = {}
        self._conversation_sources: dict[str, tuple[str, Any]] = {}
        self._workspace_page: QWidget | None = None
        self._workspace_title = ""
        self._workspace_subtitle = ""
        self._return_to_draft = False
        self._status_action_target: str | None = None
        self._chat_icon = _chat_item_icon()
        self._subject_cards: dict[str, _SubjectCard] = {}

        self.setWindowTitle("Mind Spark")
        self.setMinimumSize(900, 600)
        self.resize(1280, 820)
        self._build_interface()
        self.status_action_requested.connect(self._handle_default_status_action)
        if self.store is not None:
            self.reload_conversations()

    def _is_busy(self) -> bool:
        return self.active_run_id is not None

    def _build_interface(self) -> None:
        root = QWidget(self)
        root.setObjectName("appRoot")
        self._root_layout = QHBoxLayout(root)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)
        self.setCentralWidget(root)

        # -------- 1. Left Sidebar (246px) --------
        self.sidebar = QFrame(root)
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(246)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(10, 12, 10, 10)
        sidebar_layout.setSpacing(0)

        self.new_conversation_button = LayoutButton(self.sidebar)
        self.new_conversation_button.setObjectName("newConversationButton")
        self.new_conversation_button.setAccessibleName("新建对话")
        self.new_conversation_button.setCursor(Qt.CursorShape.PointingHandCursor)
        nc_row = QHBoxLayout(self.new_conversation_button)
        nc_row.setContentsMargins(11, 8, 10, 8)
        nc_row.setSpacing(9)
        plus_badge = QLabel(self.new_conversation_button)
        plus_badge.setObjectName("newChatPlusBadge")
        plus_badge.setFixedSize(22, 22)
        plus_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        plus_badge.setPixmap(ui_icon("plus", "#FFFFFF", stroke_width=2.0).pixmap(QSize(13, 13)))
        nc_row.addWidget(plus_badge)
        nc_lbl = QLabel("新建对话", self.new_conversation_button)
        nc_lbl.setObjectName("newChatLabel")
        nc_row.addWidget(nc_lbl, 1)
        nc_kbd = QLabel("Ctrl+N", self.new_conversation_button)
        nc_kbd.setObjectName("newChatShortcut")
        nc_row.addWidget(nc_kbd)
        for child in self.new_conversation_button.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.new_conversation_button.clicked.connect(self.create_conversation)
        sidebar_layout.addWidget(self.new_conversation_button)

        self.new_conversation_shortcut = QShortcut(QKeySequence.StandardKey.New, self)
        self.new_conversation_shortcut.activated.connect(self.create_conversation)
        sidebar_layout.addSpacing(10)

        self._loading_history = _HistoryLoadingBox(self.sidebar)
        self._loading_history.hide()
        sidebar_layout.addWidget(self._loading_history)

        self._empty_history = QLabel("还没有会话", self.sidebar)
        self._empty_history.setObjectName("metaLabel")
        self._empty_history.setContentsMargins(10, 8, 10, 6)
        sidebar_layout.addWidget(self._empty_history)

        self.conversation_tree = ConversationTree(self.sidebar)
        self.conversation_tree.setObjectName("conversationTree")
        self.conversation_tree.setAccessibleName("历史对话")
        self.conversation_tree.setHeaderHidden(True)
        self.conversation_tree.setIndentation(0)
        self.conversation_tree.setRootIsDecorated(False)
        self.conversation_tree.setIconSize(QSize(14, 14))
        self.conversation_tree.setUniformRowHeights(False)
        self.conversation_tree.setExpandsOnDoubleClick(False)
        self.conversation_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.conversation_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.conversation_tree.customContextMenuRequested.connect(self._show_conversation_menu)
        self.conversation_tree.currentItemChanged.connect(self._select_item)
        self.conversation_tree.itemClicked.connect(self._toggle_subject)
        self.conversation_tree.quick_new_requested.connect(self._quick_new_in_subject)
        self.conversation_tree.itemCollapsed.connect(
            lambda item: self._remember_group(item, collapsed=True)
        )
        self.conversation_tree.itemExpanded.connect(
            lambda item: self._remember_group(item, collapsed=False)
        )
        sidebar_layout.addWidget(self.conversation_tree, 1)

        self._sidebar_spacer = QWidget(self.sidebar)
        self._sidebar_spacer.setStyleSheet("background: transparent;")
        self._sidebar_spacer.hide()
        sidebar_layout.addWidget(self._sidebar_spacer, 1)

        sidebar_layout.addSpacing(6)
        rail_bottom = QFrame(self.sidebar)
        rail_bottom.setObjectName("railBottomBar")
        rb_row = QHBoxLayout(rail_bottom)
        rb_row.setContentsMargins(0, 8, 0, 0)
        rb_row.setSpacing(4)

        self.conn_pill_button = LayoutButton(rail_bottom)
        self.conn_pill_button.setObjectName("connPillButton")
        self.conn_pill_button.setAccessibleName("当前模型与运行状态")
        self.conn_pill_button.setToolTip("模型与运行设置")
        self.conn_pill_button.setCursor(Qt.CursorShape.PointingHandCursor)
        cp_row = QHBoxLayout(self.conn_pill_button)
        cp_row.setContentsMargins(8, 5, 8, 5)
        cp_row.setSpacing(8)
        self._conn_led = HaloDot(
            "#9A8F82",
            QColor(154, 143, 130, 44),
            dot_diameter=7.0,
            size=14,
            parent=self.conn_pill_button,
        )
        self._conn_led.setObjectName("connLed")
        self._conn_led.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        cp_row.addWidget(self._conn_led)
        self._conn_model_label = ElidingLabel("未连接模型", self.conn_pill_button)
        self._conn_model_label.setObjectName("connModelName")
        cp_row.addWidget(self._conn_model_label, 1)
        self._dev_badge = QLabel("DEV", self.conn_pill_button)
        self._dev_badge.setObjectName("devBadge")
        self._dev_badge.hide()
        cp_row.addWidget(self._dev_badge)
        for child in self.conn_pill_button.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.conn_pill_button.clicked.connect(self._open_settings_from_rail)
        rb_row.addWidget(self.conn_pill_button, 1)

        self.settings_button = self._icon_button(
            rail_bottom, "sliders", "模型设置", self._open_settings_from_rail, size=32
        )
        rb_row.addWidget(self.settings_button)
        sidebar_layout.addWidget(rail_bottom)
        self._root_layout.addWidget(self.sidebar)

        # -------- 2. Central Main Stage --------
        self.main_panel = QWidget(root)
        main_layout = QVBoxLayout(self.main_panel)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self._root_layout.addWidget(self.main_panel, 1)

        self._header = QFrame(self.main_panel)
        self._header.setObjectName("workspaceHeader")
        self._header.setFixedHeight(46)
        self._header_layout = QHBoxLayout(self._header)
        self._header_layout.setContentsMargins(14, 6, 14, 6)
        self._header_layout.setSpacing(8)

        # Single visual slot in topbar for collapsing/expanding sidebar
        self._collapse_sidebar = self._icon_button(
            self._header, "panel", "收起对话侧栏", lambda: self._set_sidebar_visible(False), size=30
        )
        self._header_layout.addWidget(self._collapse_sidebar)
        self._expand_sidebar = self._icon_button(
            self._header, "panel", "展开对话侧栏", lambda: self._set_sidebar_visible(True), size=30
        )
        self._expand_sidebar.hide()
        self._header_layout.addWidget(self._expand_sidebar)

        self._back_to_chat = QPushButton(ui_icon("back", "#5C554C"), "返回", self._header)
        self._back_to_chat.setObjectName("backNavButton")
        self._back_to_chat.setIconSize(QSize(14, 14))
        self._back_to_chat.setAccessibleName("返回对话")
        self._back_to_chat.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_to_chat.clicked.connect(self._request_leave_workspace_page)
        self._back_to_chat.hide()
        self._header_layout.addWidget(self._back_to_chat)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(2, 0, 0, 0)
        title_row.setSpacing(8)
        self.identity_label = ElidingLabel("新对话", self._header)
        self.identity_label.setObjectName("identityName")
        self.identity_label.setTextFormat(Qt.TextFormat.PlainText)
        title_row.addWidget(self.identity_label)

        self.header_subtitle = ElidingLabel("", self._header)
        self.header_subtitle.setObjectName("headerSubtitle")
        self.header_subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.header_subtitle.hide()
        title_row.addWidget(self.header_subtitle)

        self.identity_note = QPushButton(ui_icon("info", "#5C554C"), "", self._header)
        self.identity_note.setObjectName("subjectInfo")
        self.identity_note.setIconSize(QSize(12, 12))
        self.identity_note.setFixedHeight(22)
        self.identity_note.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.identity_note.setAccessibleName("了解马克思主义材料范围")
        self.identity_note.setCursor(Qt.CursorShape.PointingHandCursor)
        self.identity_note.clicked.connect(self._show_materials)
        self.identity_note.hide()
        title_row.addWidget(self.identity_note, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        self._header_layout.addLayout(title_row, 1)

        self.top_source_button = QPushButton(ui_icon("quote", "#544D44"), "0", self._header)
        self.top_source_button.setObjectName("topSourceButton")
        self.top_source_button.setIconSize(QSize(13, 13))
        self.top_source_button.setFixedHeight(28)
        self.top_source_button.setAccessibleName("原著依据")
        self.top_source_button.setToolTip("打开/关闭原著依据栏")
        self.top_source_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.top_source_button.clicked.connect(self._toggle_top_sources)
        self.top_source_button.hide()
        self._header_layout.addWidget(self.top_source_button, 0, Qt.AlignmentFlag.AlignVCenter)

        main_layout.addWidget(self._header)

        self._workspace_stack = QStackedWidget(self.main_panel)
        main_layout.addWidget(self._workspace_stack, 1)
        chat = QWidget(self._workspace_stack)
        self._chat_page = chat
        chat_layout = QVBoxLayout(chat)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(0)
        self._workspace_stack.addWidget(chat)

        self.content_stack = QStackedWidget(chat)
        self._starter_rows: list[QHBoxLayout] = []
        self.welcome_page = self._build_welcome_page()
        self.content_stack.addWidget(self.welcome_page)

        self.message_scroll = ConversationScrollArea(chat)
        self.message_container = QWidget(self.message_scroll)
        self.message_container.setMaximumWidth(720)
        self.message_scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.message_layout = QVBoxLayout(self.message_container)
        self.message_layout.setContentsMargins(28, 20, 28, 20)
        self.message_layout.setSpacing(14)
        self.message_layout.addStretch(1)
        self.message_scroll.setWidget(self.message_container)
        self.content_stack.addWidget(self.message_scroll)
        chat_layout.addWidget(self.content_stack, 1)

        # Shared Composer Widget (docked inside Welcome 660px column or Chat 720px bottom bar)
        self._footer = footer = QFrame(chat)
        footer.setObjectName("composerFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(0)
        footer_layout.addStretch(1)
        self._chat_composer_wrap = QWidget(footer)
        self._chat_composer_wrap.setMaximumWidth(720)
        self._chat_composer_slot = QVBoxLayout(self._chat_composer_wrap)
        self._chat_composer_slot.setContentsMargins(28, 6, 28, 16)
        self._chat_composer_slot.setSpacing(0)
        footer_layout.addWidget(self._chat_composer_wrap, 100)
        footer_layout.addStretch(1)
        chat_layout.addWidget(footer)

        self._footer_column_widget = QWidget(chat)
        self._footer_column = QVBoxLayout(self._footer_column_widget)
        self._footer_column.setContentsMargins(0, 0, 0, 0)
        self._footer_column.setSpacing(5)
        self._composer_in_welcome: bool | None = None

        self._compose_frame = QFrame(self._footer_column_widget)
        self._compose_frame.setObjectName("composeFrame")
        self._compose_frame.setMinimumHeight(92)
        composer_shadow = QGraphicsDropShadowEffect(self._compose_frame)
        composer_shadow.setBlurRadius(20)
        composer_shadow.setOffset(0, 4)
        composer_shadow.setColor(QColor(24, 20, 16, 14))
        self._compose_frame.setGraphicsEffect(composer_shadow)
        QApplication.instance().focusChanged.connect(self._update_compose_focus)

        compose_layout = QVBoxLayout(self._compose_frame)
        compose_layout.setContentsMargins(14, 10, 11, 9)
        compose_layout.setSpacing(6)

        self.composer = ComposerTextEdit(self._compose_frame)
        self.composer.setObjectName("composer")
        self.composer.setAccessibleName("输入问题")
        self.composer.setPlaceholderText("向「马克思主义」提问…")
        self.composer.setFixedHeight(44)
        self.composer.document().setDocumentMargin(2)
        self.composer.document().documentLayout().documentSizeChanged.connect(
            self._resize_composer,
        )
        self.composer.send_requested.connect(self.send_message)
        compose_layout.addWidget(self.composer)

        # Keep hidden backing QComboBox `self.model_picker` for internal state & tests
        self.model_picker = QComboBox(self._compose_frame)
        self.model_picker.setObjectName("modelPicker")
        self.model_picker.setAccessibleName("本轮使用的模型")
        self.model_picker.hide()
        self.model_picker.currentIndexChanged.connect(self._remember_model_choice)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)

        # Left: Unified [ ▣ Model | effort ▾ ] button
        self.unified_model_button = LayoutButton(self._compose_frame)
        self.unified_model_button.setObjectName("unifiedModelButton")
        self.unified_model_button.setAccessibleName("选择模型与对应推理强度")
        self.unified_model_button.setToolTip("选择模型与对应推理强度")
        self.unified_model_button.setCursor(Qt.CursorShape.PointingHandCursor)
        um_row = QHBoxLayout(self.unified_model_button)
        um_row.setContentsMargins(8, 4, 8, 4)
        um_row.setSpacing(6)
        self._um_icon = QLabel(self.unified_model_button)
        self._um_icon.setPixmap(ui_icon("model", "#3C3630").pixmap(QSize(14, 14)))
        self._um_icon.setFixedSize(14, 14)
        um_row.addWidget(self._um_icon)
        self._um_name_label = ElidingLabel("配置模型连接 →", self.unified_model_button)
        self._um_name_label.setObjectName("umNameLabel")
        self._um_name_label.setMaximumWidth(210)
        um_row.addWidget(self._um_name_label)
        self._um_sep = QFrame(self.unified_model_button)
        self._um_sep.setObjectName("umSeparator")
        self._um_sep.setFixedSize(1, 12)
        um_row.addWidget(self._um_sep)
        self._um_effort_label = QLabel("high", self.unified_model_button)
        self._um_effort_label.setObjectName("umEffortLabel")
        um_row.addWidget(self._um_effort_label)
        self._um_chev = QLabel(self.unified_model_button)
        self._um_chev.setPixmap(ui_icon("down", "#786F65").pixmap(QSize(12, 12)))
        self._um_chev.setFixedSize(12, 12)
        um_row.addWidget(self._um_chev)
        for child in self.unified_model_button.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.unified_model_button.clicked.connect(self._toggle_cascade_popover)
        actions.addWidget(self.unified_model_button)

        self._cascade_popup = ModelCascadePopup(self)
        self._cascade_popup.selection_changed.connect(self._on_cascade_selection)
        self._cascade_popup.closed.connect(lambda: self._set_model_btn_open(False))

        actions.addStretch(1)
        self.message_scroll.place_bottom_button(self._compose_frame)
        actions.addWidget(self.message_scroll.bottom_button)

        # Right: Pure vector 34x34 Circular Send & Vivid Red Stop Square Orb
        self.cancel_button = OrbActionButton("stop", self._compose_frame)
        self.cancel_button.setObjectName("cancelButton")
        self.cancel_button.setAccessibleName("停止")
        self.cancel_button.setToolTip("停止生成")
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel_active_run)
        actions.addWidget(self.cancel_button)

        self.send_button = OrbActionButton("send", self._compose_frame)
        self.send_button.setObjectName("sendButton")
        self.send_button.setAccessibleName("发送")
        self.send_button.setToolTip("发送")
        self.send_button.clicked.connect(self.send_message)
        self.composer.textChanged.connect(self._update_composer_controls)
        actions.addWidget(self.send_button)

        compose_layout.addLayout(actions)
        self._footer_column.addWidget(self._compose_frame)

        self._status_row = QWidget(self._footer_column_widget)
        status_layout = QHBoxLayout(self._status_row)
        status_layout.setContentsMargins(6, 0, 6, 0)
        status_layout.setSpacing(6)
        self.run_status = QLabel("", self._status_row)
        self.run_status.setObjectName("runStatus")
        self.run_status.setTextFormat(Qt.TextFormat.PlainText)
        status_layout.addWidget(self.run_status)
        self.status_action_button = QPushButton("", self._status_row)
        self.status_action_button.setObjectName("plainButton")
        self.status_action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status_action_button.clicked.connect(self._trigger_status_action)
        self.status_action_button.hide()
        status_layout.addWidget(self.status_action_button)
        status_layout.addStretch(1)
        self._status_row.hide()
        self._footer_column.addWidget(self._status_row)

        # -------- 3. Right Source Inspector & Floating Overlays --------
        self._active_source_message: str | None = None
        self._source_focus: QWidget | None = None
        self._evidence_workspace = EvidenceWorkspace(
            root,
            on_copy=lambda msg: self.show_toast(msg),
        )
        self._evidence_workspace.close_requested.connect(self._close_sources)
        self._evidence_workspace.source_selected.connect(self._on_source_selected)
        self._evidence_scrim = QWidget(root)
        self._evidence_scrim.setObjectName("evidenceScrim")
        self._evidence_scrim.hide()
        self._evidence_workspace.hide()
        self._drawer_anim = QPropertyAnimation(self._evidence_workspace, b"pos", self)
        self._drawer_anim.setDuration(220)
        self._drawer_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._hover_card = CitationHoverCard(self)

        self._bottom_toast = QLabel("", self.main_panel)
        self._bottom_toast.setObjectName("bottomToast")
        self._bottom_toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._bottom_toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setInterval(2000)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._bottom_toast.hide)

        QApplication.instance().installEventFilter(self)
        self._dock_composer(in_welcome=True)
        self._sync_history_visibility()
        self._adjust_workspace_geometry()
        self._sync_unified_model_button()
        self._update_composer_controls()

    def _dock_composer(self, *, in_welcome: bool) -> None:
        if self._composer_in_welcome is in_welcome:
            self._footer.setVisible(not in_welcome)
            return
        if in_welcome:
            self._chat_composer_slot.removeWidget(self._footer_column_widget)
            self._welcome_composer_slot.addWidget(self._footer_column_widget)
            self._footer.hide()
        else:
            self._welcome_composer_slot.removeWidget(self._footer_column_widget)
            self._chat_composer_slot.addWidget(self._footer_column_widget)
            self._footer.show()
        self._footer_column_widget.show()
        self._composer_in_welcome = in_welcome

    @staticmethod
    def _icon_button(
        parent: QWidget,
        icon: str,
        label: str,
        handler,
        *,
        size: int = 32,
    ) -> QPushButton:
        button = QPushButton(ui_icon(icon), "", parent)
        button.setObjectName("iconButton")
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(size, size)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(handler)
        return button

    def _build_welcome_page(self) -> QWidget:
        page = QScrollArea(self.content_stack)
        page.setObjectName("welcomePage")
        page.setWidgetResizable(True)
        page.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        column = QWidget(page)
        column.setMaximumWidth(660)
        page.setWidget(column)
        self._welcome_layout = layout = QVBoxLayout(column)
        layout.setContentsMargins(28, 20, 28, 26)
        layout.setSpacing(0)
        layout.addStretch(2)

        # Hero header: silhouette emblem + title/subtitle on one horizontal row
        hero_row = QHBoxLayout()
        hero_row.setContentsMargins(0, 0, 0, 0)
        hero_row.setSpacing(14)
        emblem_frame = QFrame(column)
        emblem_frame.setObjectName("welcomeEmblem")
        emblem_frame.setFixedSize(46, 46)
        em_layout = QHBoxLayout(emblem_frame)
        em_layout.setContentsMargins(0, 0, 0, 0)
        self._welcome_mark = QLabel(emblem_frame)
        self._welcome_mark.setObjectName("applicationMark")
        self._welcome_mark.setFixedSize(29, 29)
        self._welcome_mark.setPixmap(load_silhouette_pixmap(29))
        em_layout.addWidget(self._welcome_mark, 0, Qt.AlignmentFlag.AlignCenter)
        hero_row.addWidget(emblem_frame, 0, Qt.AlignmentFlag.AlignVCenter)

        welcome_text = QVBoxLayout()
        welcome_text.setContentsMargins(0, 0, 0, 0)
        welcome_text.setSpacing(3)
        self._welcome_title = QLabel("围绕经典原著提问与核对", column)
        self._welcome_title.setObjectName("welcomeTitle")
        welcome_text.addWidget(self._welcome_title)
        subtitle = QLabel("选择思想体系开始提问，回答可随时核对原著出处", column)
        subtitle.setObjectName("welcomeSubtitle")
        subtitle.setWordWrap(True)
        welcome_text.addWidget(subtitle)
        hero_row.addLayout(welcome_text, 1)
        layout.addLayout(hero_row)

        self._subject_top_spacer = QWidget(column)
        self._subject_top_spacer.setFixedHeight(22)
        layout.addWidget(self._subject_top_spacer)

        # Section 1: Thought Systems (Vertical Full-Width Cards)
        label = QLabel("思想体系", column)
        label.setObjectName("sectionLabel")
        layout.addWidget(label)
        layout.addSpacing(8)

        cards_box = QVBoxLayout()
        cards_box.setContentsMargins(0, 0, 0, 0)
        cards_box.setSpacing(8)
        for subject in list_thought_systems():
            card = _SubjectCard(
                subject,
                selected=(subject.id == self._new_subject_id),
                parent=column,
            )
            card.selected_clicked.connect(self._select_welcome_subject)
            card.detail_clicked.connect(self._show_subject_details)
            self._subject_cards[subject.id] = card
            cards_box.addWidget(card)
        layout.addLayout(cards_box)

        self._starter_top_spacer = QWidget(column)
        self._starter_top_spacer.setFixedHeight(20)
        layout.addWidget(self._starter_top_spacer)

        # Section 2: De-Boxed Hairline Starter Questions
        starters_heading = QLabel("示例问题", column)
        starters_heading.setObjectName("starterHeading")
        layout.addWidget(starters_heading)
        layout.addSpacing(4)

        self._starter_container = QWidget(column)
        self._starter_list_layout = QVBoxLayout(self._starter_container)
        self._starter_list_layout.setContentsMargins(0, 0, 0, 0)
        self._starter_list_layout.setSpacing(0)
        self._rebuild_starter_questions()
        layout.addWidget(self._starter_container)

        # Section 3: Cohesive Composer Slot inside the 660px centered column
        self._composer_top_spacer = QWidget(column)
        self._composer_top_spacer.setFixedHeight(18)
        layout.addWidget(self._composer_top_spacer)
        self._welcome_composer_slot = QVBoxLayout()
        self._welcome_composer_slot.setContentsMargins(0, 0, 0, 0)
        self._welcome_composer_slot.setSpacing(0)
        layout.addLayout(self._welcome_composer_slot)

        layout.addStretch(3)
        return page

    def _rebuild_starter_questions(self) -> None:
        clear_layout(self._starter_list_layout)
        self._starter_rows.clear()
        subject = get_thought_system(self._new_subject_id)
        starters = subject.starters
        for idx, starter in enumerate(starters):
            button = LayoutButton(self._starter_container)
            button.setObjectName("starterQuestion")
            if idx == len(starters) - 1:
                button.setProperty("last", True)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            button.setAccessibleName(starter.question)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            row = QHBoxLayout(button)
            row.setContentsMargins(4, 10, 6, 10)
            row.setSpacing(10)

            glyph = QLabel(button)
            glyph.setObjectName("starterGlyph")
            glyph.setFixedSize(22, 22)
            glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
            glyph.setPixmap(ui_icon(starter.icon, "#7D5B38").pixmap(QSize(13, 13)))
            row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)

            text_label = QLabel(starter.question, button)
            text_label.setObjectName("starterText")
            text_label.setWordWrap(True)
            row.addWidget(text_label, 1)

            arrow = QLabel(button)
            arrow.setPixmap(ui_icon("chevron-right", "#786F65").pixmap(QSize(14, 14)))
            row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)

            for child in (glyph, text_label, arrow):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._starter_rows.append(row)
            button.clicked.connect(
                lambda _checked=False, text=starter.question: self._fill_example(text)
            )
            self._starter_list_layout.addWidget(button)

    def _select_welcome_subject(self, subject_id: str) -> None:
        if subject_id != self._new_subject_id:
            self._save_draft()
            self._new_subject_id = subject_id
            for sid, card in self._subject_cards.items():
                card.set_selected(sid == subject_id)
            self._rebuild_starter_questions()
            self._restore_draft()
            self._restore_active_model_state()
            subject = get_thought_system(subject_id)
            self.composer.setPlaceholderText(f"向「{subject.name}」提问…")
        self.composer.setFocus()

    def _quick_new_in_subject(self, subject_id: str) -> None:
        if self._is_busy():
            return
        self._guard_leave_settings(lambda: self._do_quick_new(subject_id))

    def _do_quick_new(self, subject_id: str) -> None:
        self._new_subject_id = subject_id
        for sid, card in self._subject_cards.items():
            card.set_selected(sid == subject_id)
        self._rebuild_starter_questions()
        self.show_welcome()

    # -------- Unsaved Settings Exit Guard --------

    def _guard_leave_settings(self, navigate_fn: Callable[[], None]) -> None:
        page = self._workspace_page
        if isinstance(page, ModelSettingsPage) and page.is_dirty():
            dialog = UnsavedChangesDialog(self)
            dialog.exec()
            choice = dialog.choice
            dialog.deleteLater()
            if choice == "stay":
                return
            if choice == "discard":
                page.revert_changes()
                navigate_fn()
                return
            if choice == "save":
                def after_saved() -> None:
                    navigate_fn()
                    self.show_toast("✓ 设置已保存")

                page.save_and_then(after_saved)
                return
        navigate_fn()

    def _request_leave_workspace_page(self) -> None:
        self._guard_leave_settings(self.close_workspace_page)

    # -------- Status, Toasts & Dialogs --------

    def set_status(
        self,
        text: str,
        *,
        problem: bool = False,
        action_target: str | None = None,
        action_label: str = "",
    ) -> None:
        self._status_action_target = action_target if action_label else None
        self.run_status.setProperty("problem", problem)
        repolish(self.run_status)
        self.run_status.setText(text)
        self.run_status.setVisible(bool(text))
        self.status_action_button.setText(action_label)
        self.status_action_button.setVisible(bool(self._status_action_target))
        self._status_row.setVisible(bool(text or self._status_action_target))

    def _trigger_status_action(self) -> None:
        if self._status_action_target is not None:
            self.status_action_requested.emit(self._status_action_target)

    def _handle_default_status_action(self, target: str) -> None:
        if target == "settings":
            self._return_to_draft = True
            self.open_settings()

    def _show_settings_prompt(self, message: str) -> None:
        self.set_status(
            message,
            problem=True,
            action_target="settings",
            action_label="打开模型设置",
        )

    def show_toast(self, message: str = "已复制") -> None:
        if not message:
            return
        self._bottom_toast.setText(message)
        self._bottom_toast.adjustSize()
        self._position_bottom_toast()
        self._bottom_toast.raise_()
        self._bottom_toast.show()
        self._toast_timer.start()

    def _position_bottom_toast(self) -> None:
        x = max(8, (self.main_panel.width() - self._bottom_toast.width()) // 2)
        y = 54
        self._bottom_toast.move(x, y)

    def _fill_example(self, question: str) -> None:
        self.composer.setPlainText(question)
        self.composer.moveCursor(QTextCursor.MoveOperation.End)
        self._save_draft()
        self.composer.setFocus()

    def _set_sidebar_visible(self, visible: bool) -> None:
        self.message_scroll.begin_reflow()
        self.sidebar.setVisible(visible)
        self._collapse_sidebar.setVisible(visible)
        self._expand_sidebar.setVisible(not visible)
        self._position_sources()
        if visible:
            self._collapse_sidebar.setFocus()
        else:
            self._expand_sidebar.setFocus()

    def _show_subject_details(self, subject_id: str) -> None:
        subject = get_thought_system(subject_id)
        dialog = WorkspaceDialog(
            self,
            f"{subject.name} · 体系详情",
            subject.summary,
            "关闭",
            only_confirm=True,
            authors=subject.authors,
        )
        dialog.exec()
        dialog.deleteLater()

    def _show_materials(self) -> None:
        if self.store is None or self.current_conversation_id is None:
            return
        conversation = self.store.get_conversation(self.current_conversation_id)
        if conversation is None:
            return
        self._show_subject_details(conversation.subject_id)

    # -------- Composer & Cascading Model + Effort Picker --------

    def _update_compose_focus(self, _previous: QWidget | None, current: QWidget | None) -> None:
        frame = self._compose_frame
        focused = current is not None and frame.isAncestorOf(current)
        if bool(frame.property("containsFocus")) == focused:
            return
        frame.setProperty("containsFocus", focused)
        repolish(frame)

    def _resize_composer(self, size) -> None:
        self.composer.setFixedHeight(max(44, min(132, round(size.height() + 4))))

    def _update_composer_controls(self) -> None:
        busy = self._is_busy()
        has_models = self.model_picker.count() > 0 and not self._model_unavailable_reason
        self.model_picker.setEnabled(not busy and has_models)
        self.unified_model_button.setEnabled(not busy)
        self.send_button.setEnabled(
            not busy
            and bool(self.model_choice())
            and not self._model_unavailable_reason
            and bool(self.composer.toPlainText().strip())
        )

    def _resolve_effort_for_model(self, model_id: str | None) -> str:
        if not model_id:
            return self._default_effort or "high"
        entry = self._model_entries.get(model_id) or {}
        raw_levels = entry.get("effort_levels") or ()
        levels = [str(x) for x in raw_levels if isinstance(x, str) and x]
        default_eff = entry.get("default_effort")
        preferred = self._effort_choices.get((self._draft_key(), model_id)) or self._default_effort
        if levels:
            if preferred and preferred in levels:
                return preferred
            if isinstance(default_eff, str) and default_eff in levels:
                return default_eff
            return levels[0]
        return preferred or "high"

    def effort_choice(self) -> str | None:
        model_id = self.model_choice()
        if not model_id:
            return None
        return self._resolve_effort_for_model(model_id)

    def _set_model_btn_open(self, is_open: bool) -> None:
        if bool(self.unified_model_button.property("open")) != is_open:
            self.unified_model_button.setProperty("open", is_open)
            repolish(self.unified_model_button)

    def _toggle_cascade_popover(self) -> None:
        if self._is_busy():
            return
        if not self._model_entries or self._model_unavailable_reason:
            self._open_settings_from_prompt()
            return
        if self._cascade_popup.isVisible():
            self._cascade_popup.close()
            return
        active_id = self.model_choice() or next(iter(self._model_entries))
        self._set_model_btn_open(True)
        self._cascade_popup.open_at(
            self.unified_model_button,
            self._model_entries,
            active_id,
            self._resolve_effort_for_model,
        )

    def _on_cascade_selection(self, model_id: str, effort: str) -> None:
        idx = self.model_picker.findData(model_id)
        if idx >= 0:
            self.model_picker.setCurrentIndex(idx)
        self._model_choices[self._draft_key()] = model_id
        self._effort_choices[(self._draft_key(), model_id)] = effort
        self._sync_unified_model_button()
        self._refresh_rail_status()
        self._update_composer_controls()

    def _sync_unified_model_button(self) -> None:
        model_id = self.model_choice()
        ready = bool(model_id and not self._model_unavailable_reason and model_id in self._model_entries)
        setup_needed = not ready
        if bool(self.unified_model_button.property("setupNeeded")) != setup_needed:
            self.unified_model_button.setProperty("setupNeeded", setup_needed)
            repolish(self.unified_model_button)
        self._um_icon.setPixmap(
            ui_icon("model", "#7D5B38" if setup_needed else "#3C3630").pixmap(QSize(14, 14))
        )
        if ready and model_id:
            entry = self._model_entries[model_id]
            self._um_name_label.setText(str(entry.get("name") or model_id))
            self._um_name_label.setStyleSheet(
                "font-size: 12.5px; font-weight: 600; color: #221E1A; background: transparent;"
            )
            eff = self._resolve_effort_for_model(model_id)
            show_eff = bool(eff and eff != "none")
            self._um_sep.setVisible(show_eff)
            self._um_effort_label.setVisible(show_eff)
            if show_eff:
                self._um_effort_label.setText(eff)
            self._um_chev.show()
        else:
            self._um_name_label.setText("配置模型连接 →")
            self._um_name_label.setStyleSheet(
                "font-size: 12.5px; font-weight: 600; color: #7D5B38; background: transparent;"
            )
            self._um_sep.hide()
            self._um_effort_label.hide()
            self._um_chev.hide()

    def _refresh_rail_status(self) -> None:
        model_id = self.model_choice()
        ready = bool(model_id and not self._model_unavailable_reason and model_id in self._model_entries)
        if ready and model_id:
            self._conn_led.set_colors("#227D53", QColor(34, 125, 83, 56))
            self._conn_model_label.setText(str(self._model_entries[model_id].get("name") or model_id))
        else:
            self._conn_led.set_colors("#9A8F82", QColor(154, 143, 130, 44))
            self._conn_model_label.setText("未连接模型")
        self._dev_badge.setVisible(self.developer_mode)

    def set_available_models(
        self,
        models: Sequence[Any],
        *,
        default_model: str | None = None,
        default_effort: str | None = None,
        unavailable_reason: str = "",
    ) -> None:
        entries: dict[str, dict[str, Any]] = {}
        for model in models:
            if isinstance(model, Mapping):
                if not model.get("supported", True) or not model.get("id"):
                    continue
                identifier = str(model["id"])
                entries.setdefault(
                    identifier,
                    {
                        "id": identifier,
                        "name": str(model.get("name") or identifier),
                        "context_window": model.get("context_window"),
                        "effort_levels": tuple(model.get("effort_levels") or ()),
                        "default_effort": model.get("default_effort"),
                    },
                )
            elif isinstance(model, str) and model:
                entries.setdefault(
                    model,
                    {
                        "id": model,
                        "name": model,
                        "context_window": None,
                        "effort_levels": (),
                        "default_effort": None,
                    },
                )
        self._model_entries = entries
        self._default_model = default_model
        if isinstance(default_effort, str) and default_effort:
            self._default_effort = default_effort

        # Prune stale per-session model/effort selections if catalog changed
        for key in list(self._model_choices):
            if self._model_choices[key] not in entries:
                self._model_choices.pop(key, None)
        for (dkey, mid), eff in list(self._effort_choices.items()):
            entry = entries.get(mid)
            if entry is None:
                self._effort_choices.pop((dkey, mid), None)
            else:
                lv = entry.get("effort_levels") or ()
                if lv and eff not in lv:
                    self._effort_choices.pop((dkey, mid), None)

        self._model_unavailable_reason = unavailable_reason or (
            "" if entries else "还没有可用模型。请先发现并保存模型。"
        )
        blocked = self.model_picker.blockSignals(True)
        self.model_picker.clear()
        picker_model = self.model_picker.model()
        for identifier, entry in entries.items():
            name = str(entry["name"])
            self.model_picker.addItem(name, identifier)
            row = self.model_picker.count() - 1
            if name != identifier and hasattr(picker_model, "item"):
                item = picker_model.item(row)
                if item is not None:
                    item.setToolTip(identifier)
        self._restore_model_choice()
        self.model_picker.blockSignals(blocked)
        if not self._is_busy():
            if self._model_unavailable_reason:
                self._show_settings_prompt(self._model_unavailable_reason)
            elif self._status_action_target == "settings":
                self.set_status("")
        self._sync_unified_model_button()
        self._refresh_rail_status()
        self._update_composer_controls()

    def model_choice(self) -> str | None:
        return self.model_picker.currentData()

    def _remember_model_choice(self) -> None:
        selected = self.model_choice()
        if selected:
            self._model_choices[self._draft_key()] = selected
        self._sync_unified_model_button()
        self._refresh_rail_status()
        self._update_composer_controls()

    def _restore_model_choice(self) -> None:
        preferred = self._model_choices.get(self._draft_key())
        index = self.model_picker.findData(preferred) if preferred else -1
        if index < 0 and self._default_model:
            index = self.model_picker.findData(self._default_model)
        blocked = self.model_picker.blockSignals(True)
        self.model_picker.setCurrentIndex(max(0, index) if self.model_picker.count() else -1)
        self.model_picker.blockSignals(blocked)
        self._sync_unified_model_button()
        self._refresh_rail_status()
        self._update_composer_controls()

    # -------- Workspace Pages & Header --------

    def _set_settings_button_active(self, active: bool) -> None:
        for btn in (self.settings_button, self.conn_pill_button):
            if bool(btn.property("active")) != active:
                btn.setProperty("active", active)
                repolish(btn)

    def show_workspace_page(self, widget: QWidget, title: str, *, subtitle: str = "") -> None:
        self._hover_card.hide()
        if self._workspace_page is None:
            self._save_draft()
            self._remember_conversation_reading()
        if self._workspace_page is not widget:
            if self._workspace_page is not None:
                old = self._workspace_page
                self._workspace_page = None
                self._workspace_stack.removeWidget(old)
                old.deleteLater()
            if self._evidence_workspace.isVisible() and self.width() >= 1120:
                self.message_scroll.begin_reflow()
            self._evidence_workspace.hide()
            self._evidence_scrim.hide()
            self._workspace_stack.addWidget(widget)
            self._workspace_page = widget
        self._workspace_title = title
        self._workspace_subtitle = subtitle
        self._workspace_stack.setCurrentWidget(widget)
        self._set_settings_button_active(isinstance(widget, ModelSettingsPage))
        self._refresh_header()
        self._back_to_chat.show()

    def close_workspace_page(self) -> None:
        page = self._workspace_page
        if page is None:
            return
        focus_draft = self._return_to_draft
        self._return_to_draft = False
        self._workspace_page = None
        self._workspace_title = ""
        self._workspace_subtitle = ""
        self._set_settings_button_active(False)
        self._workspace_stack.setCurrentWidget(self._chat_page)
        self._workspace_stack.removeWidget(page)
        page.deleteLater()
        self._back_to_chat.hide()
        self._refresh_header()
        self._restore_conversation_reading()
        self._position_sources()
        if not (self._evidence_workspace.isVisible() and self.width() < 1120):
            if self.current_conversation_id is None or focus_draft:
                self.composer.setFocus()
            else:
                self.message_scroll.setFocus()

    def _latest_source_message_and_count(self) -> tuple[str | None, int, AssistantMessage | None]:
        if self._active_source_message is not None:
            msg = self._message_widgets.get((self._active_source_message, "answer"))
            if isinstance(msg, AssistantMessage) and msg.evidence_panel.fragments:
                return (
                    self._active_source_message,
                    len(msg.evidence_panel.fragments),
                    msg,
                )
        found_id: str | None = None
        found_msg: AssistantMessage | None = None
        for (mid, kind), widget in self._message_widgets.items():
            if kind == "answer" and isinstance(widget, AssistantMessage) and widget.evidence_panel.fragments:
                found_id = mid
                found_msg = widget
        if found_msg is not None and found_id is not None:
            return found_id, len(found_msg.evidence_panel.fragments), found_msg
        return None, 0, None

    def _toggle_top_sources(self) -> None:
        if self._evidence_workspace.isVisible():
            self._close_sources()
            return
        mid, _cnt, msg = self._latest_source_message_and_count()
        if mid is not None and msg is not None and msg.evidence_panel.toggle_button is not None:
            ordinal = 1
            for idx, ((k_id, k_type), _w) in enumerate(
                [(k, w) for k, w in self._message_widgets.items() if k[1] == "answer"],
                start=1,
            ):
                if k_id == mid:
                    ordinal = idx
                    break
            self._show_sources(mid, ordinal, 1, self.top_source_button)

    def _refresh_header(self) -> None:
        is_welcome = self._workspace_page is None and self.current_conversation_id is None
        if bool(self._header.property("welcome")) != is_welcome:
            self._header.setProperty("welcome", is_welcome)
            repolish(self._header)

        if self._workspace_page is not None:
            self.identity_label.setText(self._workspace_title)
            self.identity_label.setToolTip(self._workspace_title)
            self.identity_label.show()
            self.header_subtitle.setText(self._workspace_subtitle)
            self.header_subtitle.setToolTip(self._workspace_subtitle)
            self.header_subtitle.setVisible(bool(self._workspace_subtitle))
            self.identity_note.hide()
            self.top_source_button.hide()
            return

        self.header_subtitle.clear()
        self.header_subtitle.hide()
        conversation = (
            self.store.get_conversation(self.current_conversation_id)
            if self.store is not None and self.current_conversation_id is not None
            else None
        )
        if conversation is None:
            self.identity_label.setText("")
            self.identity_label.setToolTip("")
            self.identity_note.hide()
            self.top_source_button.hide()
            return

        self.identity_label.setText(conversation.title)
        self.identity_label.setToolTip(conversation.title)
        self.identity_note.show()
        subject = get_thought_system(conversation.subject_id)
        self.identity_note.setText(subject.name)

        _mid, src_count, _msg = self._latest_source_message_and_count()
        show_top_src = src_count > 0 and not self._is_busy()
        self.top_source_button.setVisible(show_top_src)
        if show_top_src:
            self.top_source_button.setText(str(src_count))
            active = self._evidence_workspace.isVisible()
            self.top_source_button.setIcon(ui_icon("quote", "#7D5B38" if active else "#544D44"))
            if bool(self.top_source_button.property("active")) != active:
                self.top_source_button.setProperty("active", active)
                repolish(self.top_source_button)

    # -------- Navigation, Drafts & Conversation Tree --------

    def _draft_key(self) -> str:
        return self.current_conversation_id or f"new:{self._new_subject_id}"

    def _save_draft(self) -> None:
        self._drafts[self._draft_key()] = self.composer.toPlainText()

    def _restore_draft(self) -> None:
        self.composer.setPlainText(self._drafts.get(self._draft_key(), ""))

    def create_conversation(self) -> None:
        if self._is_busy():
            return
        self._guard_leave_settings(self.show_welcome)

    def show_welcome(self, *, remember_current: bool = True) -> None:
        if self._is_busy():
            return
        self._hover_card.hide()
        if remember_current:
            self._save_draft()
            self._remember_conversation_reading()
        else:
            self._close_sources(restore_focus=False)
        self.close_workspace_page()
        self.current_conversation_id = None
        self.conversation_tree.blockSignals(True)
        self.conversation_tree.setCurrentItem(None)
        self.conversation_tree.clearSelection()
        self.conversation_tree.blockSignals(False)
        self._restore_draft()
        self._restore_active_model_state()
        self.render_conversation()
        self.composer.setFocus()

    def set_history_loading(self, loading: bool, *, failed: bool = False) -> None:
        self._history_loading = loading
        self._history_load_failed = failed and not loading
        self._sync_history_visibility()

    def _sync_history_visibility(self) -> None:
        has_conversations = self.conversation_tree.topLevelItemCount() > 0
        if self._history_loading and not has_conversations:
            self._loading_history.show()
            self._empty_history.hide()
            self.conversation_tree.hide()
            self._sidebar_spacer.show()
            return
        self._loading_history.hide()
        self._empty_history.setText(
            "暂无法读取历史对话"
            if (self._history_load_failed and not has_conversations)
            else "还没有会话"
        )
        self._empty_history.setVisible(not has_conversations)
        self.conversation_tree.setVisible(has_conversations)
        self._sidebar_spacer.setVisible(not has_conversations)

    def reload_conversations(
        self,
        *,
        select_id: str | None = None,
        refresh_content: bool = True,
    ) -> None:
        if self.store is None:
            return
        if self._workspace_page is None:
            self._save_draft()
        target_id = select_id if select_id is not None else self.current_conversation_id
        self.conversation_tree.blockSignals(True)
        self.conversation_tree.clear()
        target_item: QTreeWidgetItem | None = None
        groups: dict[str, QTreeWidgetItem] = {}
        conversations = self.store.list_conversations()
        for conversation in conversations:
            if conversation.subject_id not in groups:
                subject = get_thought_system(conversation.subject_id)
                group = QTreeWidgetItem([subject.name])
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setData(0, Qt.ItemDataRole.UserRole + 1, subject.id)
                group.setSizeHint(0, QSize(0, 28))
                self.conversation_tree.addTopLevelItem(group)
                groups[subject.id] = group
            item = QTreeWidgetItem(groups[conversation.subject_id], [conversation.title])
            item.setData(0, Qt.ItemDataRole.UserRole, conversation.id)
            item.setToolTip(0, conversation.title)
            item.setSizeHint(0, QSize(0, 34))
            item.setIcon(0, self._chat_icon)
            if conversation.id == target_id:
                target_item = item
        if target_item is not None:
            if select_id is not None and select_id != self.current_conversation_id and target_item.parent() is not None:
                subj_id = target_item.parent().data(0, Qt.ItemDataRole.UserRole + 1)
                if subj_id is not None:
                    self._collapsed_subjects.discard(str(subj_id))
            self.conversation_tree.setCurrentItem(target_item)
        for subject_id, group in groups.items():
            group.setExpanded(subject_id not in self._collapsed_subjects)
        self.conversation_tree.blockSignals(False)
        self._sync_history_visibility()

        next_id = target_id if target_item is not None else None
        conversation_changed = next_id != self.current_conversation_id
        if conversation_changed:
            self._remember_conversation_reading()
        self.current_conversation_id = next_id
        if conversation_changed:
            self._restore_draft()
            self._restore_active_model_state()
        if refresh_content:
            self.render_conversation()
        else:
            self._refresh_header()

    def _select_item(
        self,
        current: QTreeWidgetItem | None,
        previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None or self._is_busy():
            return
        conversation_id = current.data(0, Qt.ItemDataRole.UserRole)
        if not conversation_id:
            return
        if conversation_id == self.current_conversation_id and self._workspace_page is None:
            return

        if isinstance(self._workspace_page, ModelSettingsPage) and self._workspace_page.is_dirty():
            # Revert tree visual selection until user confirms leaving Settings
            self.conversation_tree.blockSignals(True)
            self.conversation_tree.setCurrentItem(previous)
            self.conversation_tree.blockSignals(False)

            def proceed() -> None:
                self.conversation_tree.blockSignals(True)
                self.conversation_tree.setCurrentItem(current)
                self.conversation_tree.blockSignals(False)
                self._activate_conversation_id(str(conversation_id))

            self._guard_leave_settings(proceed)
            return

        self._activate_conversation_id(str(conversation_id))

    def _activate_conversation_id(self, conversation_id: str) -> None:
        self._hover_card.hide()
        if self._workspace_page is None:
            self._save_draft()
            self._remember_conversation_reading()
        self.close_workspace_page()
        self.current_conversation_id = conversation_id
        self._restore_draft()
        self._restore_active_model_state()
        self.render_conversation()

    def _restore_active_model_state(self) -> None:
        self._restore_model_choice()
        if not self._is_busy():
            if self._model_unavailable_reason:
                self._show_settings_prompt(self._model_unavailable_reason)
            elif self._status_action_target == "settings":
                self.set_status("")

    def _remember_conversation_reading(self) -> None:
        if self.current_conversation_id is None:
            return
        if self._rendered_conversation_id != self.current_conversation_id:
            return
        self._conversation_positions[self.current_conversation_id] = (
            self.message_scroll.reading_position()
        )
        if self._active_source_message is not None:
            self._conversation_sources[self.current_conversation_id] = (
                self._active_source_message,
                self._evidence_workspace.reading_state(),
            )
            self._close_sources(restore_focus=False)

    def _restore_conversation_reading(self) -> None:
        conversation_id = self.current_conversation_id
        if conversation_id is None:
            return
        previous_sources = self._conversation_sources.pop(conversation_id, None)
        if previous_sources is not None:
            message_id, state = previous_sources
            message = self._message_widgets.get((message_id, "answer"))
            if isinstance(message, AssistantMessage) and message.evidence_panel.toggle_button is not None:
                self._show_sources(
                    message_id,
                    state[0],
                    state[1],
                    message.evidence_panel.toggle_button,
                )
                self._evidence_workspace.restore_reading_state(state)
        previous_position = self._conversation_positions.pop(conversation_id, None)
        if previous_position is not None:
            self.message_scroll.restore_reading_position(previous_position)

    def _toggle_subject(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, Qt.ItemDataRole.UserRole + 1) is not None:
            item.setExpanded(not item.isExpanded())
            self.conversation_tree.viewport().update()

    def _remember_group(self, item: QTreeWidgetItem, *, collapsed: bool) -> None:
        subject_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if subject_id is not None:
            if collapsed:
                self._collapsed_subjects.add(str(subject_id))
            else:
                self._collapsed_subjects.discard(str(subject_id))
            self.conversation_tree.viewport().update()

    # -------- Conversation Rendering --------

    def _clear_messages(self) -> None:
        clear_layout(self.message_layout)
        self._message_widgets.clear()
        self._visible_message_keys.clear()
        self._live_progress = None
        self._live_reasoning = None

    def _reuse_message(
        self,
        key: tuple[str, str],
        create: Callable[[], QWidget],
        *,
        alignment: Qt.AlignmentFlag | None = None,
    ) -> QWidget:
        widget = self._message_widgets.get(key)
        if widget is None:
            widget = create()
            self._message_widgets[key] = widget
        self._visible_message_keys.add(key)
        if alignment is not None:
            self.message_layout.addWidget(widget, 0, alignment)
        else:
            self.message_layout.addWidget(widget)
        return widget

    @staticmethod
    def _evidence_for_display(claims) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "claim_text": claim.claim_text,
                "kind": claim.kind,
                "fragments": tuple(fragment.snapshot for fragment in claim.fragments),
            }
            for claim in claims
        )

    def set_message_actions_enabled(self, enabled: bool) -> None:
        for widget in self._message_widgets.values():
            if isinstance(widget, (AssistantMessage, RunStateMessage)):
                widget.set_actions_enabled(enabled)

    def _handle_citation_hover(
        self,
        number: int,
        fragment: Mapping[str, Any] | None,
        global_pos: QPoint,
    ) -> None:
        if number <= 0 or fragment is None:
            self._hover_card.hide()
            return
        local_pos = self.mapFromGlobal(global_pos)
        self._hover_card.show_for(fragment, local_pos, self.size())

    def render_conversation(self) -> None:
        if not hasattr(self, "message_layout") or self.store is None:
            return
        conversation_id = self.current_conversation_id
        if conversation_id is None:
            # Keep loaded QWebEngineView surfaces alive when hopping to Welcome
            self._dock_composer(in_welcome=True)
            self.content_stack.setCurrentWidget(self.welcome_page)
            self._refresh_header()
            subject = get_thought_system(self._new_subject_id)
            self.composer.setPlaceholderText(f"向「{subject.name}」提问…")
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            self.show_welcome(remember_current=False)
            return
        self._dock_composer(in_welcome=False)
        self.content_stack.setCurrentWidget(self.message_scroll)
        self.composer.setPlaceholderText("继续追问…")
        changed = conversation_id != self._rendered_conversation_id
        self.message_scroll.begin_update(reset=changed)
        if changed or self.developer_mode != self._rendered_developer_mode:
            self._message_widgets.clear()
        previous_widgets = []
        while self.message_layout.count():
            item = self.message_layout.takeAt(0)
            if item.widget() is not None:
                previous_widgets.append(item.widget())
        self._visible_message_keys.clear()
        self._live_progress = None
        self._live_reasoning = None
        self._rendered_conversation_id = conversation_id
        self._rendered_developer_mode = self.developer_mode

        messages = self.store.load_messages(conversation_id)
        by_id = {message.id: message for message in messages}
        runs = self.store.list_runs(conversation_id)
        latest_attempt = {run.user_message_id: run.id for run in runs}
        compressed_user_messages = self.store.compressed_user_message_ids(conversation_id)

        answer_number = 0
        turn_index = 0
        for run in runs:
            if latest_attempt[run.user_message_id] != run.id:
                continue
            if turn_index > 0:
                self._reuse_message(
                    (run.user_message_id, "divider"),
                    lambda: _turn_divider(self.message_container),
                )
            turn_index += 1
            user_message = by_id.get(run.user_message_id)
            if run.user_message_id in compressed_user_messages:
                self._reuse_message(
                    (run.user_message_id, "compressed"),
                    lambda: ContextCompressedMessage(self.message_container),
                )
            if user_message is not None and user_message.display_text is not None:
                self._reuse_message(
                    (user_message.id, "user"),
                    lambda text=user_message.display_text: UserMessage(
                        text, self.message_container
                    ),
                )

            if run.id == self.active_run_id and run.status in {"queued", "running", "cancelling"}:
                progress = self._reuse_message(
                    (run.id, "progress"),
                    lambda: RunProgressCard(parent=self.message_container),
                    alignment=Qt.AlignmentFlag.AlignLeft,
                )
                if isinstance(progress, RunProgressCard):
                    self._live_progress = progress
                reasoning = self._reuse_message(
                    (run.id, "live_reasoning"),
                    lambda: ReasoningPanel(parent=self.message_container),
                )
                if isinstance(reasoning, ReasoningPanel):
                    self._live_reasoning = reasoning
                continue

            limit_notice = self.store.load_execution_limit_notice(
                run.id, completed=run.status == "completed"
            )
            if run.status == "completed" and run.final_message_id:
                final_message = by_id.get(run.final_message_id)
                if final_message is not None and final_message.display_text is not None:
                    answer_number += 1
                    claims = self.store.load_evidence(final_message.id)
                    answer = final_message.display_text
                    raw_content = final_message.api_message.get("content")
                    if (
                        isinstance(raw_content, str)
                        and not raw_content.lstrip().startswith("{")
                        and CITATION_MARKER.search(raw_content)
                    ):
                        answer = raw_content
                    self._reuse_message(
                        (final_message.id, "answer"),
                        lambda text=answer, ev=self._evidence_for_display(claims), msg_id=final_message.id, ordinal=answer_number, r_id=run.id, dur=run.duration_seconds, note=limit_notice: AssistantMessage(
                            text,
                            ev,
                            on_open_sources=(
                                lambda number, trigger, mid=msg_id, ord_no=ordinal: self._show_sources(
                                    mid, ord_no, number, trigger
                                )
                            ),
                            on_open_trace=(
                                (lambda _checked=False, value=r_id: self.open_trace(value))
                                if self.developer_mode
                                else None
                            ),
                            on_copy=lambda _copied: self.show_toast("已复制回答"),
                            on_hover_citation=self._handle_citation_hover,
                            duration_seconds=dur,
                            notice=note,
                            reasoning=self.store.load_reasoning(r_id),
                            parent=self.message_container,
                        ),
                    )
            elif run.status in {"failed", "cancelled", "interrupted"}:
                status = {
                    "failed": "回答失败",
                    "cancelled": "已停止回答",
                    "interrupted": "回答已中断",
                }[run.status]
                if run.status == "cancelled":
                    detail = "可以重新生成这一条回答。"
                elif run.status == "interrupted":
                    detail = run.error or "上次运行未完成，可以重试。"
                else:
                    detail = run.error or "回答没有完成，可以重试。"
                detail = "\n".join(filter(None, (limit_notice, detail)))
                retry_text = user_message.display_text if user_message else ""
                needs_settings = failure_needs_settings(run.failure_code, run.failure_details)
                self._reuse_message(
                    (run.id, "state"),
                    lambda st=status, dt=detail, r_id=run.id, can_retry=bool(retry_text), show_settings=needs_settings, is_stopped=(run.status == "cancelled"): RunStateMessage(
                        st,
                        dt,
                        on_retry=(
                            (lambda _checked=False, value=r_id: self.retry_run(value))
                            if can_retry
                            else None
                        ),
                        on_open_trace=(
                            (lambda _checked=False, value=r_id: self.open_trace(value))
                            if self.developer_mode
                            else None
                        ),
                        on_open_settings=(
                            self._open_settings_from_prompt if show_settings else None
                        ),
                        stopped=is_stopped,
                        parent=self.message_container,
                    ),
                    alignment=Qt.AlignmentFlag.AlignLeft,
                )

        retained = {self._message_widgets[key] for key in self._visible_message_keys}
        for widget in previous_widgets:
            if widget not in retained:
                widget.hide()
                widget.deleteLater()
        self._message_widgets = {
            key: widget
            for key, widget in self._message_widgets.items()
            if key in self._visible_message_keys
        }
        self.set_message_actions_enabled(not self._is_busy())
        self.message_layout.addStretch(1)
        if self._active_source_message is not None:
            active_answer = self._message_widgets.get((self._active_source_message, "answer"))
            if isinstance(active_answer, AssistantMessage):
                active_answer.set_selected_citation(self._evidence_workspace._selected)
                active_answer.set_sources_active(self._evidence_workspace.isVisible())
            else:
                self._close_sources(restore_focus=False)
        self._refresh_header()
        self._restore_conversation_reading()
        self.message_scroll.end_update()

    def set_live_phase(self, phase: str) -> None:
        if self._live_progress is not None:
            self._live_progress.set_phase(phase)

    def _on_reasoning_delta(self, text: str) -> None:
        if self._live_reasoning is not None and text:
            self._live_reasoning.append_text(text)

    def _on_reasoning_reset(self, length: int) -> None:
        if self._live_reasoning is not None:
            self._live_reasoning.reset_to(length)

    def send_message(self, text: str | None = None) -> None:
        """Overridden by DesktopWindow to submit a turn to the local backend."""

    def retry_run(self, run_id: str) -> None:
        """Overridden by DesktopWindow to retry a failed/stopped turn."""

    def cancel_active_run(self) -> None:
        """Overridden by DesktopWindow to request run cancellation."""

    def _open_settings_from_rail(self) -> None:
        self._return_to_draft = False
        self.open_settings()

    def _open_settings_from_prompt(self) -> None:
        self._return_to_draft = True
        self.open_settings()

    def open_settings(self):
        """Overridden by DesktopWindow to open the ModelSettingsPage."""
        return None

    def open_trace(self, run_id: str) -> TraceDialog | None:
        if self._is_busy() or self.store is None or not hasattr(self.store, "load_trace"):
            return None
        return self.open_trace_events(self.store.load_trace(run_id))

    def open_trace_events(
        self,
        events: Sequence[Any],
        *,
        context_text: str = "",
        conversation_title: str = "",
    ) -> TraceDialog:
        dialog = TraceDialog(
            events,
            self._workspace_stack,
            context_text=context_text,
            on_copy=lambda _copied: self.show_toast("已复制 JSON"),
        )
        subtitle = conversation_title
        if not subtitle and self.store is not None and self.current_conversation_id is not None:
            current = self.store.get_conversation(self.current_conversation_id)
            subtitle = current.title if current is not None else ""
        self.show_workspace_page(dialog, "开发者", subtitle=subtitle or "本次运行")
        return dialog

    # -------- Conversation Context Menu & Modals --------

    def _show_conversation_menu(self, position: QPoint) -> None:
        if self._is_busy():
            return
        item = self.conversation_tree.itemAt(position)
        conversation_id = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if conversation_id is None:
            return
        self.conversation_tree.set_menu_item_id(str(conversation_id))
        menu = QMenu(self)
        menu.setObjectName("conversationMenu")
        rename_action = menu.addAction("重命名")
        delete_action = menu.addAction("删除对话")
        selected = menu.exec(self.conversation_tree.viewport().mapToGlobal(position))
        menu.deleteLater()
        self.conversation_tree.set_menu_item_id(None)
        if selected is rename_action:
            self.rename_conversation(str(conversation_id))
        elif selected is delete_action:
            self.delete_conversation(str(conversation_id))

    def rename_conversation(self, conversation_id: str) -> None:
        if self._is_busy() or self.store is None:
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            return
        dialog = WorkspaceDialog(
            self,
            "重命名对话",
            "修改侧栏中显示的名称。",
            "保存",
            initial_text=conversation.title,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        title = dialog.text_value().strip()
        dialog.deleteLater()
        if not accepted or not title or self._is_busy():
            return
        self._rename_confirmed(conversation_id, title)

    def _rename_confirmed(self, conversation_id: str, title: str) -> None:
        if self.store is None:
            return
        try:
            self.store.rename_conversation(conversation_id, title)
        except Exception:
            logging.getLogger("mind_spark").exception("conversation rename failed")
            notice = WorkspaceDialog(
                self, "未能重命名", "名称未保存，请重试。", "关闭", only_confirm=True
            )
            notice.exec()
            notice.deleteLater()
            return
        self.reload_conversations(refresh_content=False)

    def delete_conversation(self, conversation_id: str) -> None:
        if self._is_busy() or self.store is None:
            return
        conversation = self.store.get_conversation(conversation_id)
        if conversation is None:
            return
        dialog = WorkspaceDialog(
            self,
            "删除这条对话？",
            f"「{conversation.title}」及其中的回答、依据和运行记录会一起删除。",
            "删除对话",
            danger=True,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not accepted or self._is_busy():
            return
        self._delete_confirmed(conversation_id)

    def _delete_confirmed(self, conversation_id: str) -> None:
        if self.store is None:
            return
        try:
            self.store.delete_conversation(conversation_id)
        except Exception:
            logging.getLogger("mind_spark").exception("conversation deletion failed")
            notice = WorkspaceDialog(
                self, "未能删除", "删除失败，请重试。", "关闭", only_confirm=True
            )
            notice.exec()
            notice.deleteLater()
            return
        self._purge_conversation_state(conversation_id)
        if conversation_id == self.current_conversation_id:
            self.show_welcome(remember_current=False)
            self.reload_conversations()
        else:
            self.reload_conversations(refresh_content=False)

    def _purge_conversation_state(self, conversation_id: str) -> None:
        self._drafts.pop(conversation_id, None)
        self._model_choices.pop(conversation_id, None)
        for key in [k for k in self._effort_choices if k[0] == conversation_id]:
            self._effort_choices.pop(key, None)
        self._conversation_positions.pop(conversation_id, None)
        self._conversation_sources.pop(conversation_id, None)
        if conversation_id == self._rendered_conversation_id:
            self._clear_messages()
            self._rendered_conversation_id = None

    # -------- Right Source Inspector & Animated Compact Drawer --------

    def _sync_source_pill_states(self) -> None:
        pane_open = self._evidence_workspace.isVisible()
        for (mid, kind), widget in self._message_widgets.items():
            if kind == "answer" and isinstance(widget, AssistantMessage):
                widget.set_sources_active(pane_open and mid == self._active_source_message)
        self._refresh_header()

    def _on_source_selected(self, number: int) -> None:
        if self._active_source_message is None:
            return
        answer = self._message_widgets.get((self._active_source_message, "answer"))
        if isinstance(answer, AssistantMessage):
            answer.set_selected_citation(number if number > 0 else None)

    def _show_sources(
        self,
        message_id: str,
        ordinal: int,
        number: int | None,
        trigger: QWidget,
    ) -> None:
        self._hover_card.hide()
        pane = self._evidence_workspace
        answer = self._message_widgets.get((message_id, "answer"))
        if not isinstance(answer, AssistantMessage) or not answer.evidence_panel.fragments:
            return
        if (
            number is None
            and pane.isVisible()
            and self._active_source_message == message_id
            and pane.is_showing_list()
        ):
            self._close_sources()
            return
        if self._active_source_message and self._active_source_message != message_id:
            previous_answer = self._message_widgets.get((self._active_source_message, "answer"))
            if isinstance(previous_answer, AssistantMessage):
                previous_answer.set_selected_citation(None)
                previous_answer.set_sources_active(False)
        was_hidden = not pane.isVisible()
        if self._active_source_message != message_id:
            pane.set_sources(ordinal, answer.evidence_panel.fragments)
        else:
            pane.show_list(restore_focus=False)
        self._active_source_message = message_id
        self._source_focus = trigger
        self._position_sources(animate_open=was_hidden)
        target_number = number if number is not None else (pane._selected or 1)
        pane.select_source(target_number)
        self._sync_source_pill_states()
        if self.width() < 1120:
            pane.close_button.setFocus()

    def _close_sources(self, *, restore_focus: bool = True) -> None:
        self._drawer_anim.stop()
        if self._active_source_message is not None:
            answer = self._message_widgets.get((self._active_source_message, "answer"))
            if isinstance(answer, AssistantMessage):
                answer.set_selected_citation(None)
                answer.set_sources_active(False)
        self._active_source_message = None
        self._position_sources()
        self._sync_source_pill_states()
        trigger = self._source_focus
        self._source_focus = None
        if restore_focus and trigger is not None and isValid(trigger):
            trigger.setFocus()

    def _position_sources(self, *, animate_open: bool = False) -> None:
        pane = self._evidence_workspace
        visible = self._active_source_message is not None and self._workspace_page is None
        docked = self.width() >= 1120
        laid_out = self._root_layout.indexOf(pane) != -1
        if visible and docked != laid_out:
            self.message_scroll.begin_reflow()
            if docked:
                self._drawer_anim.stop()
                pane.setGraphicsEffect(None)
                pane.setFixedWidth(376)
                self._root_layout.addWidget(pane)
            else:
                self._root_layout.removeWidget(pane)
        elif not visible and laid_out and not pane.isHidden():
            self.message_scroll.begin_reflow()
        self._evidence_scrim.setVisible(visible and not docked)
        pane.setVisible(visible)
        if visible and not docked:
            if pane.graphicsEffect() is None:
                shadow = QGraphicsDropShadowEffect(pane)
                shadow.setBlurRadius(32)
                shadow.setOffset(-12, 0)
                shadow.setColor(QColor(20, 22, 19, 38))
                pane.setGraphicsEffect(shadow)
            root = self.centralWidget()
            drawer_width = min(388, max(248, round(root.width() * 0.85)))
            self._evidence_scrim.setGeometry(root.rect())
            self._evidence_scrim.raise_()
            pane.setFixedWidth(drawer_width)
            target_x = root.width() - drawer_width
            pane.resize(drawer_width, root.height())
            pane.raise_()
            if animate_open and animations_enabled():
                self._drawer_anim.stop()
                pane.move(root.width(), 0)
                self._drawer_anim.setStartValue(QPoint(root.width(), 0))
                self._drawer_anim.setEndValue(QPoint(target_x, 0))
                self._drawer_anim.start()
            else:
                pane.setGeometry(target_x, 0, drawer_width, root.height())
            focused = QApplication.focusWidget()
            if focused is None or not pane.isAncestorOf(focused):
                pane.close_button.setFocus()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not isinstance(watched, QWidget) or watched.window() is not self:
            return super().eventFilter(watched, event)
        pane = self._evidence_workspace
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            if self._cascade_popup.isVisible():
                self._cascade_popup.close()
                return True
            if pane.isVisible():
                self._close_sources()
                return True
            if self._workspace_page is not None:
                if not (
                    isinstance(self._workspace_page, TraceDialog)
                    and self._workspace_page.dismiss_search()
                ):
                    self._request_leave_workspace_page()
                return True
        if pane.isVisible() and self.width() < 1120:
            if event.type() == QEvent.Type.FocusIn and not pane.isAncestorOf(watched):
                pane.close_button.setFocus()
                return True
            if event.type() == QEvent.Type.MouseButtonPress and watched is self._evidence_scrim:
                self._close_sources()
                return True
        return super().eventFilter(watched, event)

    def _adjust_workspace_geometry(self) -> None:
        width = self.width()
        compact = width < 1120
        ultra_compact = width < 720
        self.sidebar.setFixedWidth(172 if ultra_compact else (212 if compact else 246))
        header_edge = 10 if ultra_compact else 14
        self._header_layout.setContentsMargins(header_edge, 6, header_edge, 6)
        edge = 22 if compact else 28
        self._chat_composer_slot.setContentsMargins(edge, 6, edge, 16)
        self.message_layout.setContentsMargins(edge, 20, edge, 20)
        self._welcome_layout.setContentsMargins(edge, 14 if compact else 20, edge, 20 if compact else 26)
        self._subject_top_spacer.setFixedHeight(14 if compact else 22)
        self._starter_top_spacer.setFixedHeight(14 if compact else 20)
        self._composer_top_spacer.setFixedHeight(12 if compact else 18)

        if bool(self._welcome_title.property("compact")) != compact:
            self._welcome_title.setProperty("compact", compact)
            repolish(self._welcome_title)

        starter_pad = 8 if compact else 10
        for row in self._starter_rows:
            row.setContentsMargins(4, starter_pad, 6, starter_pad)

        self._position_sources()
        if self._bottom_toast.isVisible():
            self._position_bottom_toast()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._hover_card.hide()
        if event.oldSize().width() != event.size().width():
            self.message_scroll.begin_reflow()
        super().resizeEvent(event)
        self._adjust_workspace_geometry()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.store is not None and not self._store_closed and hasattr(self.store, "close"):
            self.store.close()
            self._store_closed = True
        super().closeEvent(event)
