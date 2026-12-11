"""Aligned model & runtime settings page in the Warm Obsidian & Antique Bronze (暖曜鎏金) theme."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mind_spark.ui.icons import rotated_icon, ui_icon
from mind_spark.ui.style import (
    HaloDot,
    InlineNoticePill,
    IosSwitch,
    animations_enabled,
    format_context_window,
    mono_font,
    repolish,
)


_PATH = "/settings/models"
_MASK = "••••••••"
_CTRL_WIDTH = 280


def _plain(text: str = "", *, object_name: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if object_name:
        label.setObjectName(object_name)
    return label


class _KeyEntry(QLineEdit):
    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        if self.text() == _MASK:
            self.selectAll()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        if self.text() == _MASK:
            self.selectAll()


class ModelSettingsPage(QWidget):
    saved = Signal()
    back_requested = Signal()

    def __init__(
        self,
        api,
        parent: QWidget | None = None,
        *,
        on_commit: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._api = api
        self._on_commit = on_commit
        self._after_save_callback: Callable[[], None] | None = None
        self._saved: dict = {}
        self._models: list[dict] = []
        self._model_map: dict[str, dict] = {}
        self._catalog_token: str | None = None
        self._has_key = False
        self._key_action = "keep"
        self._visible_key = False
        self._resolved_address: str | None = None
        self._page_generation = 0
        self._address_generation = 0
        self._connection_generation = 0
        self._pending: set[str] = set()
        self._loading = True
        self._updating = False
        self._focus_requested = False
        self._spin_angle = 0.0
        self._aligned_controls: list[QWidget] = []
        self._build()

        self._credential_timer = QTimer(self)
        self._credential_timer.setInterval(250)
        self._credential_timer.setSingleShot(True)
        self._credential_timer.timeout.connect(self._request_credential_status)

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(50)
        self._spin_timer.timeout.connect(self._tick_busy_spinner)

        self._toast_timer = QTimer(self)
        self._toast_timer.setInterval(2400)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)
        self._toast_animation = QPropertyAnimation(self._toast, b"pos", self)
        self._toast_animation.setDuration(180)
        self._toast_animation.finished.connect(self._finish_toast_move)
        self._toast_exiting = False

        self.address.textEdited.connect(self._address_changed)
        self.key.textEdited.connect(self._key_changed)
        self.eye.clicked.connect(self._toggle_key)
        self.test_button.clicked.connect(lambda: self._diagnose("test-connection"))
        self.discover_button.clicked.connect(lambda: self._diagnose("discover"))
        self.reset_button.clicked.connect(self.revert_changes)
        self.save_button.clicked.connect(self._save)
        self.model.currentIndexChanged.connect(self._on_model_changed)
        self.reasoning.currentIndexChanged.connect(self._on_reasoning_changed)
        self.iterations.valueChanged.connect(self._on_iterations_changed)
        for signal in (
            self.enabled.toggled,
            self.auto_discover.toggled,
            self.developer.toggled,
        ):
            signal.connect(self._on_toggle_changed)

        shortcut = QShortcut(QKeySequence("Esc"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.back_requested)
        self._update_controls()

    @staticmethod
    def _setting_row(
        card: QWidget,
        left: QWidget,
        right: QWidget,
        *,
        last: bool = False,
    ) -> QFrame:
        row_frame = QFrame(card)
        row_frame.setObjectName("settingsRow")
        if last:
            row_frame.setProperty("last", True)
        row_frame.setMinimumHeight(52)
        row = QHBoxLayout(row_frame)
        row.setContentsMargins(16, 9, 16, 9)
        row.setSpacing(16)
        row.addWidget(left, 1)
        row.addWidget(right, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return row_frame

    @staticmethod
    def _label_stack(
        title: str,
        target: QWidget,
        *,
        sub_label: QLabel | None = None,
    ) -> QWidget:
        box = QWidget()
        box.setStyleSheet("background: transparent;")
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        lbl = QLabel(title, box)
        lbl.setObjectName("fieldLabel")
        lbl.setBuddy(target)
        target.setAccessibleName(title)
        col.addWidget(lbl)
        if sub_label is not None:
            sub_label.setParent(box)
            col.addWidget(sub_label)
        return box

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self._scroll, 1)

        fields = QWidget()
        self._scroll.setWidget(fields)
        self._fields_columns = QHBoxLayout(fields)
        self._fields_columns.setContentsMargins(24, 18, 24, 28)
        self._fields_columns.addStretch(1)
        self._form = QWidget()
        self._form.setMaximumWidth(640)
        self._fields_columns.addWidget(self._form, 100)
        self._fields_columns.addStretch(1)
        form = QVBoxLayout(self._form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(18)

        # -------- Group 1: 连接与凭据 --------
        conn_section = QVBoxLayout()
        conn_section.setContentsMargins(0, 0, 0, 0)
        conn_section.setSpacing(6)
        conn_head = QHBoxLayout()
        conn_head.setContentsMargins(4, 0, 2, 0)
        conn_head.setSpacing(8)
        conn_head.addWidget(_plain("连接与凭据", object_name="modelSectionTitle"))
        conn_head.addStretch(1)
        self.connection_status = InlineNoticePill()
        conn_head.addWidget(self.connection_status)
        self.test_button = QPushButton("测试连接")
        self.test_button.setObjectName("ghostActionButton")
        self.test_button.setIconSize(QSize(13, 13))
        self.test_button.setAutoDefault(False)
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        conn_head.addWidget(self.test_button)
        conn_section.addLayout(conn_head)

        conn_card = QFrame()
        conn_card.setObjectName("settingsGroupCard")
        conn_rows = QVBoxLayout(conn_card)
        conn_rows.setContentsMargins(0, 0, 0, 0)
        conn_rows.setSpacing(0)

        self.enabled = IosSwitch("启用在线模型")
        conn_rows.addWidget(
            self._setting_row(
                conn_card,
                self._label_stack("启用在线模型", self.enabled),
                self.enabled,
            )
        )

        self.address = QLineEdit()
        self.address.setPlaceholderText("https://...")
        self.address.setFixedSize(_CTRL_WIDTH, 36)
        self._aligned_controls.append(self.address)
        conn_rows.addWidget(
            self._setting_row(
                conn_card,
                self._label_stack("API URL", self.address),
                self.address,
            )
        )

        self.key = _KeyEntry()
        self.key.setFont(mono_font(12))
        self.key.setPlaceholderText("sk-...")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setTextMargins(0, 0, 34, 0)
        self.key.setFixedHeight(36)

        key_wrap = QWidget()
        key_wrap.setStyleSheet("background: transparent;")
        key_wrap.setFixedSize(_CTRL_WIDTH, 36)
        self._aligned_controls.append(key_wrap)
        key_grid = QGridLayout(key_wrap)
        key_grid.setContentsMargins(0, 0, 0, 0)
        key_grid.addWidget(self.key, 0, 0)
        eye_slot = QWidget(key_wrap)
        eye_slot.setStyleSheet("background: transparent;")
        eye_layout = QHBoxLayout(eye_slot)
        # 4px right margin + 28px button => icon center strictly at right=18px (matching QComboBox 36px drop-down!)
        eye_layout.setContentsMargins(0, 0, 4, 0)
        self.eye = QToolButton(eye_slot)
        self.eye.setObjectName("trailingEyeButton")
        self.eye.setIconSize(QSize(16, 16))
        self.eye.setFixedSize(28, 28)
        self.eye.setCursor(Qt.CursorShape.PointingHandCursor)
        self._eye_icons = (ui_icon("eye", "#6B6359"), ui_icon("eye-off", "#3C3630"))
        self._set_eye(False)
        eye_layout.addWidget(self.eye)
        key_grid.addWidget(eye_slot, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.key_hint = _plain("保存后将清除当前地址的 Key。", object_name="metaLabel")
        self.key_hint.hide()
        conn_rows.addWidget(
            self._setting_row(
                conn_card,
                self._label_stack("API Key", self.key, sub_label=self.key_hint),
                key_wrap,
                last=True,
            )
        )
        conn_section.addWidget(conn_card)
        form.addLayout(conn_section)

        # -------- Group 2: 默认模型与推理强度 --------
        model_section = QVBoxLayout()
        model_section.setContentsMargins(0, 0, 0, 0)
        model_section.setSpacing(6)
        model_head = QHBoxLayout()
        model_head.setContentsMargins(4, 0, 2, 0)
        model_head.setSpacing(8)
        model_head.addWidget(_plain("默认模型与推理强度", object_name="modelSectionTitle"))
        model_head.addStretch(1)
        self.discovery_status = InlineNoticePill()
        model_head.addWidget(self.discovery_status)
        self.discover_button = QPushButton(ui_icon("refresh", "#3C3630"), "发现模型")
        self.discover_button.setObjectName("ghostActionButton")
        self.discover_button.setIconSize(QSize(13, 13))
        self.discover_button.setAutoDefault(False)
        self.discover_button.setCursor(Qt.CursorShape.PointingHandCursor)
        model_head.addWidget(self.discover_button)
        model_section.addLayout(model_head)

        model_card = QFrame()
        model_card.setObjectName("settingsGroupCard")
        model_rows = QVBoxLayout(model_card)
        model_rows.setContentsMargins(0, 0, 0, 0)
        model_rows.setSpacing(0)

        self.model = QComboBox()
        self.model.setPlaceholderText("暂无可用模型")
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setFixedSize(_CTRL_WIDTH, 36)
        self._aligned_controls.append(self.model)
        self.model_sub = _plain("", object_name="monoMetaLabel")
        self.model_sub.hide()
        model_rows.addWidget(
            self._setting_row(
                model_card,
                self._label_stack("默认模型", self.model, sub_label=self.model_sub),
                self.model,
            )
        )

        self.reasoning = QComboBox()
        self.reasoning.setPlaceholderText("暂无可选档位")
        self.reasoning.setFixedSize(_CTRL_WIDTH, 36)
        self._aligned_controls.append(self.reasoning)
        self.reasoning_sub = _plain("", object_name="monoMetaLabel")
        self.reasoning_sub.hide()
        model_rows.addWidget(
            self._setting_row(
                model_card,
                self._label_stack("推理强度", self.reasoning, sub_label=self.reasoning_sub),
                self.reasoning,
            )
        )

        self.auto_discover = IosSwitch("启动时自动同步模型目录")
        model_rows.addWidget(
            self._setting_row(
                model_card,
                self._label_stack("启动时自动同步模型目录", self.auto_discover),
                self.auto_discover,
                last=True,
            )
        )
        model_section.addWidget(model_card)
        form.addLayout(model_section)

        # -------- Group 3: 运行与诊断 --------
        diag_section = QVBoxLayout()
        diag_section.setContentsMargins(0, 0, 0, 0)
        diag_section.setSpacing(6)
        diag_head = QHBoxLayout()
        diag_head.setContentsMargins(4, 0, 2, 0)
        diag_head.addWidget(_plain("运行与诊断", object_name="modelSectionTitle"))
        diag_head.addStretch(1)
        diag_section.addLayout(diag_head)

        diag_card = QFrame()
        diag_card.setObjectName("settingsGroupCard")
        diag_rows = QVBoxLayout(diag_card)
        diag_rows.setContentsMargins(0, 0, 0, 0)
        diag_rows.setSpacing(0)

        # Keep hidden QSpinBox `self.iterations` for clean API/test compatibility while rendering the crisp Stepper
        self.iterations = QSpinBox(diag_card)
        self.iterations.setRange(1, 2147483647)
        self.iterations.setValue(10)
        self.iterations.hide()

        stepper_box = QFrame(diag_card)
        stepper_box.setObjectName("stepperBox")
        stepper_box.setFixedHeight(34)
        stepper_row = QHBoxLayout(stepper_box)
        stepper_row.setContentsMargins(0, 0, 0, 0)
        stepper_row.setSpacing(0)
        self._iter_minus = QPushButton("−", stepper_box)
        self._iter_minus.setObjectName("stepBtn")
        self._iter_minus.setAutoDefault(False)
        self._iter_minus.setCursor(Qt.CursorShape.PointingHandCursor)
        self._iter_minus.clicked.connect(lambda: self.iterations.setValue(max(1, self.iterations.value() - 1)))
        self._iter_value_label = QLabel("10", stepper_box)
        self._iter_value_label.setObjectName("stepValueLabel")
        self._iter_value_label.setMinimumWidth(42)
        self._iter_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._iter_plus = QPushButton("+", stepper_box)
        self._iter_plus.setObjectName("stepBtn")
        self._iter_plus.setAutoDefault(False)
        self._iter_plus.setCursor(Qt.CursorShape.PointingHandCursor)
        self._iter_plus.clicked.connect(lambda: self.iterations.setValue(min(999, self.iterations.value() + 1)))
        stepper_row.addWidget(self._iter_minus)
        stepper_row.addWidget(self._iter_value_label)
        stepper_row.addWidget(self._iter_plus)

        diag_rows.addWidget(
            self._setting_row(
                diag_card,
                self._label_stack("单轮迭代上限", self._iter_plus),
                stepper_box,
            )
        )

        self.developer = IosSwitch("开发者运行诊断（Trace）")
        diag_rows.addWidget(
            self._setting_row(
                diag_card,
                self._label_stack("开发者运行诊断（Trace）", self.developer),
                self.developer,
                last=True,
            )
        )
        diag_section.addWidget(diag_card)
        form.addLayout(diag_section)
        form.addStretch(1)

        # -------- Sticky Save Footer Bar --------
        footer = QFrame(self)
        footer.setObjectName("modelFooter")
        self._footer_columns = QHBoxLayout(footer)
        self._footer_columns.setContentsMargins(24, 12, 24, 12)
        self._footer_columns.addStretch(1)
        footer_content = QWidget()
        footer_content.setMaximumWidth(640)
        self._footer_columns.addWidget(footer_content, 100)
        self._footer_columns.addStretch(1)

        footer_layout = QHBoxLayout(footer_content)
        footer_layout.setContentsMargins(4, 0, 4, 0)
        footer_layout.setSpacing(12)

        status_box = QHBoxLayout()
        status_box.setContentsMargins(0, 0, 0, 0)
        status_box.setSpacing(8)
        self._clean_save_label = QLabel("✓ 当前配置已保存", footer_content)
        self._clean_save_label.setObjectName("cleanSaveLabel")
        status_box.addWidget(self._clean_save_label)

        self.pending_label = QWidget(footer_content)
        self.pending_label.setStyleSheet("background: transparent;")
        dirty_row = QHBoxLayout(self.pending_label)
        dirty_row.setContentsMargins(0, 0, 0, 0)
        dirty_row.setSpacing(7)
        self.dirty_dot = HaloDot(
            "#B86B19",
            QColor(184, 107, 25, 56),
            dot_diameter=7.5,
            size=15,
            parent=self.pending_label,
        )
        dirty_text = QLabel("有未保存的更改", self.pending_label)
        dirty_text.setObjectName("dirtyNoticeText")
        dirty_row.addWidget(self.dirty_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        dirty_row.addWidget(dirty_text)
        self.pending_label.hide()
        status_box.addWidget(self.pending_label)

        self.save_status = _plain(object_name="settingsResult")
        self.save_status.hide()
        status_box.addWidget(self.save_status)
        footer_layout.addLayout(status_box)
        footer_layout.addStretch(1)

        self.reset_button = QPushButton("还原修改", footer_content)
        self.reset_button.setAutoDefault(False)
        self.reset_button.setFixedHeight(36)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        footer_layout.addWidget(self.reset_button)

        self.save_button = QPushButton(ui_icon("check", "#FFFFFF"), "保存设置", footer_content)
        self.save_button.setObjectName("primaryButton")
        self.save_button.setIconSize(QSize(15, 15))
        self.save_button.setAutoDefault(False)
        self.save_button.setFixedHeight(36)
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        footer_layout.addWidget(self.save_button)
        layout.addWidget(footer)

        # Top slide-in pill toast
        self._toast = QFrame(self)
        self._toast.setObjectName("modelSavedToast")
        self._toast.setAccessibleName("模型设置保存成功")
        self._toast.setFixedHeight(32)
        self._toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        toast_row = QHBoxLayout(self._toast)
        toast_row.setContentsMargins(14, 7, 14, 7)
        toast_row.setSpacing(6)
        toast_icon = QLabel(self._toast)
        toast_icon.setPixmap(ui_icon("check", "#FFFFFF").pixmap(QSize(14, 14)))
        toast_row.addWidget(toast_icon)
        toast_text = QLabel("设置已保存", self._toast)
        toast_text.setObjectName("modelSavedToastText")
        toast_row.addWidget(toast_text)
        shadow = QGraphicsDropShadowEffect(self._toast)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(34, 30, 26, 44))
        self._toast.setGraphicsEffect(shadow)
        self._toast.hide()

    def _clear_transient_save_error(self) -> None:
        if self._updating or self._loading:
            return
        issue = str(self._saved.get("issue") or "")
        if self.save_status.isVisible() and self.save_status.text() != issue:
            self._message(self.save_status, issue, error=bool(issue))

    def _on_toggle_changed(self) -> None:
        self._clear_transient_save_error()
        self._update_controls()

    def _on_iterations_changed(self, value: int) -> None:
        self._iter_value_label.setText(str(value))
        self._clear_transient_save_error()
        self._update_controls()

    def _on_reasoning_changed(self) -> None:
        self._clear_transient_save_error()
        self._update_controls()

    def _tick_busy_spinner(self) -> None:
        self._spin_angle = (self._spin_angle + 18.0) % 360.0
        spin_icon = rotated_icon("refresh", self._spin_angle, "#8C8378", size=13)
        if "test-connection" in self._pending:
            self.test_button.setIcon(spin_icon)
        if "discover" in self._pending:
            self.discover_button.setIcon(spin_icon)

    def is_dirty(self) -> bool:
        return self._dirty()

    def revert_changes(self) -> None:
        if not self._saved:
            return
        self.connection_status.clear_notice()
        self.discovery_status.clear_notice()
        self._apply_saved(self._saved)

    def save_and_then(self, callback: Callable[[], None]) -> None:
        self._after_save_callback = callback
        self._save()

    def reload(self) -> None:
        self.discard()
        generation = self._page_generation
        self._loading = True
        self._update_controls()
        self._message(self.save_status, "正在读取模型设置…")

        def result(data: dict) -> None:
            if generation == self._page_generation:
                self._apply_saved(data)

        def failed(message: str) -> None:
            if generation == self._page_generation:
                self._loading = False
                self._message(self.save_status, message, error=True)
                self._update_controls()

        self._api.request("GET", _PATH, on_success=result, on_error=failed)

    def refresh(self) -> None:
        if not self._dirty() and "save" not in self._pending:
            self.reload()

    def focus_connection(self) -> None:
        if self._loading:
            self._focus_requested = True
        else:
            self._apply_smart_focus()

    def _apply_smart_focus(self) -> None:
        if not self.address.text().strip():
            self.address.setFocus()
        elif not self._has_key and not self.key.text().strip():
            self.key.setFocus()
        elif not self._models:
            self.discover_button.setFocus()
        else:
            self.address.setFocus()

    def discard(self) -> None:
        self._page_generation += 1
        self._address_generation += 1
        self._connection_generation += 1
        self._credential_timer.stop()
        self._spin_timer.stop()
        self._pending.clear()
        self._after_save_callback = None
        self._saved = {}
        self._catalog_token = None
        self._has_key = False
        self._key_action = "keep"
        self._resolved_address = None
        self.key.clear()
        self._set_eye(False)
        self._focus_requested = False
        self.connection_status.clear_notice()
        self.discovery_status.clear_notice()
        self._toast_timer.stop()
        self._toast_animation.stop()
        self._toast.hide()

    def hideEvent(self, event) -> None:  # noqa: N802
        if not event.spontaneous():
            self.discard()
        super().hideEvent(event)

    def _apply_saved(self, data: dict) -> None:
        self._updating = True
        self._loading = False
        self._saved = data
        self._catalog_token = None
        self._has_key = bool(data["has_key"])
        self._resolved_address = data["base_url"]
        self._key_action = "keep"
        self.address.setText(data["base_url"])
        self.key.setText(_MASK if self._has_key else "")
        self._set_eye(False)
        self.enabled.setChecked(bool(data["enabled"]))
        self.auto_discover.setChecked(bool(data["auto_discover"]))
        self._set_models(
            data["models"],
            data["default_model"],
            preferred_effort=data["reasoning_effort"],
        )
        self.iterations.setValue(int(data["max_agent_iterations"]))
        self._iter_value_label.setText(str(int(data["max_agent_iterations"])))
        self.developer.setChecked(bool(data["developer_mode"]))
        self._updating = False
        self.connection_status.clear_notice()
        self.discovery_status.clear_notice()
        self._message(self.save_status, data.get("issue") or "", error=bool(data.get("issue")))
        self._update_controls()
        if self._focus_requested:
            self._focus_requested = False
            self._apply_smart_focus()

    def _on_model_changed(self) -> None:
        if not self._updating:
            self._sync_reasoning_options()
            self._clear_transient_save_error()
        self._update_model_subtitles()
        self._update_controls()

    def _update_model_subtitles(self) -> None:
        model_id = self.model.currentData()
        entry = self._model_map.get(str(model_id)) if model_id else None
        if entry is not None:
            label = str(entry.get("name") or model_id)
            ctx = format_context_window(entry.get("context_window"))
            parts = [part for part in (str(model_id) if label != str(model_id) else "", ctx) if part]
            model_sub_text = " · ".join(parts)
            self.model_sub.setText(model_sub_text)
            self.model_sub.setVisible(bool(model_sub_text))
        else:
            self.model_sub.setText("")
            self.model_sub.hide()

        raw_levels = entry.get("effort_levels") if entry else None
        explicit_levels = (
            [str(item) for item in raw_levels if isinstance(item, str) and item]
            if isinstance(raw_levels, (list, tuple))
            else []
        )
        if explicit_levels == ["none"]:
            self.reasoning_sub.setText("当前模型不支持调节")
            self.reasoning_sub.show()
        elif explicit_levels:
            def_eff = entry.get("default_effort") or explicit_levels[0]
            self.reasoning_sub.setText(f"默认 {def_eff}")
            self.reasoning_sub.show()
        else:
            self.reasoning_sub.setText("")
            self.reasoning_sub.hide()

    def _sync_reasoning_options(self, preferred: str | None = None) -> None:
        wanted = preferred if preferred is not None else (
            self.reasoning.currentData() or self._saved.get("reasoning_effort")
        )
        model_id = self.model.currentData()
        entry = self._model_map.get(str(model_id)) if model_id else None
        if entry is None:
            blocked = self.reasoning.blockSignals(True)
            self.reasoning.clear()
            self.reasoning.setCurrentIndex(-1)
            self.reasoning.blockSignals(blocked)
            self._update_model_subtitles()
            return
        raw_levels = entry.get("effort_levels")
        levels = (
            [str(item) for item in raw_levels if isinstance(item, str) and item]
            if isinstance(raw_levels, (list, tuple))
            else []
        )
        default_effort = entry.get("default_effort")
        if not levels:
            levels = ["none", "low", "high", "max"]
            if isinstance(wanted, str) and wanted and wanted not in levels:
                levels.append(wanted)
        blocked = self.reasoning.blockSignals(True)
        self.reasoning.clear()
        for level in levels:
            self.reasoning.addItem(level, level)
        target = (
            wanted
            if isinstance(wanted, str) and wanted in levels
            else (
                default_effort
                if isinstance(default_effort, str) and default_effort in levels
                else levels[0]
            )
        )
        self.reasoning.setCurrentIndex(max(0, self.reasoning.findData(target)))
        self.reasoning.blockSignals(blocked)
        self._update_model_subtitles()

    def _set_models(
        self,
        models: list[dict],
        selected: str | None,
        *,
        preferred_effort: str | None = None,
    ) -> None:
        entries = [
            dict(model)
            for model in models
            if isinstance(model, dict) and model.get("id") and model.get("supported", True)
        ]
        self._models = entries
        self._model_map = {str(model["id"]): model for model in entries}
        blocked = self.model.blockSignals(True)
        self.model.clear()
        item_model = self.model.model()
        for model in entries:
            model_id = str(model["id"])
            label = str(model.get("name") or model_id)
            self.model.addItem(label, model_id)
            row = self.model.count() - 1
            if label != model_id and hasattr(item_model, "item"):
                item = item_model.item(row)
                if item is not None:
                    item.setToolTip(model_id)
        index = self.model.findData(selected) if selected else -1
        if index < 0 and self._models:
            index = self.model.findData(str(self._models[0]["id"]))
        self.model.setCurrentIndex(index if self._models else -1)
        self.model.blockSignals(blocked)
        self._sync_reasoning_options(preferred_effort)

    def _set_eye(self, visible: bool) -> None:
        self._visible_key = visible
        self.key.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        label = "隐藏 API Key" if visible else "显示 API Key"
        self.eye.setIcon(self._eye_icons[int(visible)])
        self.eye.setProperty("shown", visible)
        repolish(self.eye)
        self.eye.setAccessibleName(label)
        self.eye.setToolTip(label)

    def _dirty(self) -> bool:
        if not self._saved:
            return False
        current_effort = self.reasoning.currentData() or ""
        saved_effort = self._saved.get("reasoning_effort") or ""
        return (
            self._key_action != "keep"
            or self._catalog_token is not None
            or self.address.text().strip() != self._saved["base_url"]
            or self.enabled.isChecked() != bool(self._saved["enabled"])
            or self.auto_discover.isChecked() != bool(self._saved["auto_discover"])
            or self.model.currentData() != self._saved["default_model"]
            or (bool(self._models) and current_effort != saved_effort)
            or self.iterations.value() != int(self._saved["max_agent_iterations"])
            or self.developer.isChecked() != bool(self._saved["developer_mode"])
        )

    def _update_controls(self) -> None:
        if self._updating:
            return
        can_edit = not self._loading and not self._pending
        for widget in (
            self.address,
            self.key,
            self.enabled,
            self.auto_discover,
            self.iterations,
            self._iter_minus,
            self._iter_plus,
            self.developer,
            self.test_button,
            self.discover_button,
        ):
            widget.setEnabled(can_edit)
        locked_none = self.reasoning.count() == 1 and self.reasoning.itemData(0) == "none"
        self.reasoning.setEnabled(can_edit and bool(self._models) and not locked_none)

        testing_conn = "test-connection" in self._pending
        discovering = "discover" in self._pending
        self.test_button.setText("验证中…" if testing_conn else "测试连接")
        if not testing_conn:
            self.test_button.setIcon(QIcon())
        self.discover_button.setText("同步中…" if discovering else "发现模型")
        if not discovering:
            self.discover_button.setIcon(ui_icon("refresh", "#3C3630" if can_edit else "#8C8378"))

        if (testing_conn or discovering) and animations_enabled():
            if not self._spin_timer.isActive():
                self._spin_angle = 0.0
                self._tick_busy_spinner()
                self._spin_timer.start()
        else:
            self._spin_timer.stop()

        self.model.setEnabled(can_edit and bool(self._models))
        self.eye.setEnabled(can_edit and bool(self.key.text()))
        self.key_hint.setVisible(self._key_action == "clear" and self._has_key)
        dirty = self._dirty()
        has_save_msg = self.save_status.isVisible()
        self.pending_label.setVisible(dirty and not has_save_msg)
        self._clean_save_label.setVisible(not dirty and not has_save_msg)
        self.reset_button.setEnabled(can_edit and dirty)
        self.save_button.setEnabled(can_edit)

    @staticmethod
    def _message(label: QLabel, text: str, *, error: bool = False) -> None:
        label.setProperty("problem", error)
        repolish(label)
        label.setText(text)
        label.setVisible(bool(text))

    def _connection_changed(self) -> None:
        self._connection_generation += 1
        self._catalog_token = None
        self.connection_status.clear_notice()
        self.discovery_status.clear_notice()
        self._message(self.save_status, "")
        same_saved = (
            bool(self._saved)
            and self.address.text().strip() == self._saved["base_url"]
            and self._key_action == "keep"
        )
        if same_saved:
            self._set_models(
                self._saved["models"],
                self._saved["default_model"],
                preferred_effort=self._saved["reasoning_effort"],
            )
        else:
            self._set_models([], None)

    def _address_changed(self) -> None:
        self._address_generation += 1
        self._resolved_address = None
        self._has_key = False
        self._key_action = "keep"
        self.key.clear()
        self._set_eye(False)
        self._connection_changed()
        self._credential_timer.start()
        self._update_controls()

    def _request_credential_status(self) -> None:
        raw = self.address.text().strip()
        if not raw:
            return
        generation = self._address_generation

        def result(data: dict) -> None:
            if generation != self._address_generation:
                return
            self._resolved_address = data["base_url"]
            self._has_key = bool(data["has_key"])
            self._key_action = "keep"
            self.key.setText(_MASK if self._has_key else "")
            self._set_eye(False)
            same_saved = bool(self._saved) and data["base_url"] == self._saved["base_url"]
            if same_saved and not data.get("issue"):
                self._set_models(
                    self._saved["models"],
                    self._saved["default_model"],
                    preferred_effort=self._saved["reasoning_effort"],
                )
            if data.get("issue"):
                self.connection_status.show_notice(f"✕ {data['issue']}", "err")
            self._update_controls()

        def failed(_message: str) -> None:
            if generation == self._address_generation:
                self._update_controls()

        self._api.request(
            "POST",
            f"{_PATH}/credential-status",
            {"base_url": raw},
            on_success=result,
            on_error=failed,
        )

    def _key_changed(self, text: str) -> None:
        if text:
            self._key_action = "replace"
        else:
            self._key_action = "clear" if self._has_key else "keep"
        self._connection_changed()
        self._update_controls()

    def _toggle_key(self) -> None:
        if self._visible_key:
            if self._key_action == "keep" and self._has_key:
                self.key.setText(_MASK)
            self._set_eye(False)
            return
        if self._key_action != "keep":
            self._set_eye(True)
            return
        address = self._resolved_address or self.address.text().strip()
        generation = self._address_generation
        self._pending.add("reveal")
        self._update_controls()

        def result(data: dict) -> None:
            if generation == self._address_generation:
                self._pending.discard("reveal")
                value = data.get("api_key")
                if value:
                    self.key.setText(value)
                    self._set_eye(True)
                self._update_controls()

        def failed(message: str) -> None:
            if generation == self._address_generation:
                self._pending.discard("reveal")
                self.connection_status.show_notice(f"✕ {message}", "err")
                self._update_controls()

        self._api.request(
            "POST",
            f"{_PATH}/reveal-key",
            {"base_url": address},
            on_success=result,
            on_error=failed,
        )

    def _body(self) -> dict:
        body: dict = {
            "base_url": self.address.text().strip(),
            "enabled": self.enabled.isChecked(),
            "auto_discover": self.auto_discover.isChecked(),
            "default_model": self.model.currentData(),
            "max_agent_iterations": self.iterations.value(),
            "developer_mode": self.developer.isChecked(),
            "key_action": self._key_action,
        }
        effort = self.reasoning.currentData()
        if effort:
            body["reasoning_effort"] = effort
        if self._key_action == "replace":
            body["api_key"] = self.key.text().strip()
        if self._catalog_token is not None:
            body["catalog_token"] = self._catalog_token
        return body

    def _diagnose(self, endpoint: str) -> None:
        if self._pending:
            return
        notice_pill = self.discovery_status if endpoint == "discover" else self.connection_status
        notice_pill.clear_notice()
        self._pending.add(endpoint)
        self._update_controls()
        generation = self._connection_generation

        def result(data: dict) -> None:
            if generation != self._connection_generation:
                return
            self._pending.discard(endpoint)
            msg = str(data.get("message") or "")
            if endpoint == "discover":
                found = data.get("models") or []
                if found:
                    self._catalog_token = data["catalog_token"]
                    self._set_models(found, data["default_model"])
                    notice_pill.show_notice(f"✓ {msg}", "ok")
                else:
                    # Preserve already-cached models on empty directory response!
                    notice_pill.show_notice(f"⚠ {msg or '服务没有返回模型。'}", "warn")
            else:
                if data.get("verified") is False:
                    notice_pill.show_notice(f"⚠ {msg}", "warn")
                else:
                    notice_pill.show_notice(f"✓ {msg}", "ok")
            self._update_controls()

        def failed(message: str) -> None:
            if generation == self._connection_generation:
                self._pending.discard(endpoint)
                # Preserve self._models untouched on probe error!
                notice_pill.show_notice(f"✕ {message}", "err")
                self._update_controls()

        self._api.request("POST", f"{_PATH}/{endpoint}", self._body(), on_success=result, on_error=failed)

    def _save(self) -> None:
        if self._pending:
            return
        self._pending.add("save")
        self._message(self.save_status, "")
        self._update_controls()
        generation = self._page_generation

        def result(data: dict) -> None:
            if generation != self._page_generation:
                return
            self._pending.discard("save")
            self._apply_saved(data)
            self._show_toast()
            self.saved.emit()
            if self._on_commit is not None:
                self._on_commit()
            cb = self._after_save_callback
            self._after_save_callback = None
            if cb is not None:
                cb()

        def failed(message: str) -> None:
            if generation == self._page_generation:
                self._pending.discard("save")
                self._after_save_callback = None
                self._message(self.save_status, message, error=True)
                self._update_controls()

        self._api.request("PUT", _PATH, self._body(), on_success=result, on_error=failed)

    def _toast_position(self, visible: bool) -> QPoint:
        x = (self.width() - self._toast.width()) // 2
        return QPoint(x, 10 if visible else -self._toast.height() - 16)

    def _show_toast(self) -> None:
        self._toast_animation.stop()
        self._toast_exiting = False
        self._toast.adjustSize()
        self._toast.raise_()
        self._toast.show()
        start = self._toast_position(False)
        end = self._toast_position(True)
        if animations_enabled():
            self._toast_animation.setStartValue(start)
            self._toast_animation.setEndValue(end)
            self._toast_animation.start()
        else:
            self._toast.move(end)
        self._toast_timer.start()

    def _hide_toast(self) -> None:
        self._toast_exiting = True
        self._toast_animation.stop()
        if animations_enabled():
            self._toast_animation.setStartValue(self._toast.pos())
            self._toast_animation.setEndValue(self._toast_position(False))
            self._toast_animation.start()
        else:
            self._toast.hide()

    def _finish_toast_move(self) -> None:
        if self._toast_exiting:
            self._toast.hide()
        else:
            self._toast.move(self._toast_position(True))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        width = event.size().width()
        gutter = max(20, min(36, round(width * 0.03)))
        self._fields_columns.setContentsMargins(gutter, 18, gutter, 28)
        self._footer_columns.setContentsMargins(gutter, 12, gutter, 12)
        ctrl_w = 210 if width < 580 else _CTRL_WIDTH
        for ctrl in self._aligned_controls:
            if ctrl.width() != ctrl_w:
                ctrl.setFixedWidth(ctrl_w)
        if self._toast.isVisible():
            self._toast.move(self._toast_position(not self._toast_exiting))
