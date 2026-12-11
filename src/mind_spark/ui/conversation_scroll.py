"""Conversation scrolling that follows the bottom until the reader moves away."""

from __future__ import annotations

from bisect import bisect_right

from shiboken6 import isValid
from PySide6.QtCore import QPoint, QSize, QTimer, Qt
from PySide6.QtWidgets import QScrollArea, QToolButton

from mind_spark.ui.icons import ui_icon


class ConversationScrollArea(QScrollArea):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("messageScroll")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._following = True
        self._read_position = 0
        self._layout_pending = False
        self._sync_queued = False
        self._adjusting = False
        self._reflow_anchor = None
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setInterval(220)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout.connect(self._finish_reflow)
        bar = self.verticalScrollBar()
        bar.setObjectName("conversationScrollBar")
        bar.rangeChanged.connect(self._range_changed)
        bar.valueChanged.connect(self._value_changed)
        bar.actionTriggered.connect(self._user_scrolled)
        bar.sliderMoved.connect(self._user_scrolled)
        self.bottom_button = QToolButton(self)
        self.bottom_button.setObjectName("composerScrollToBottom")
        self.bottom_button.setIcon(ui_icon("down", "#5C554C"))
        self.bottom_button.setIconSize(QSize(14, 14))
        self.bottom_button.setText("回到最新")
        self.bottom_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.bottom_button.setFixedHeight(26)
        self.bottom_button.setToolTip("回到最新消息")
        self.bottom_button.setAccessibleName("回到最新消息")
        self.bottom_button.clicked.connect(self.scroll_to_bottom)
        self.bottom_button.hide()

    def place_bottom_button(self, parent) -> QToolButton:
        self.bottom_button.setParent(parent)
        return self.bottom_button

    def reading_position(self) -> tuple[bool, int, object]:
        return (self._following, self._read_position, self._capture_anchor())

    def restore_reading_position(self, state) -> None:
        following, position, anchor = state
        self._following = following
        self._read_position = position
        self._reflow_anchor = anchor if not following else None
        self._queue_sync()

    def begin_update(self, *, reset: bool = False) -> None:
        if reset:
            self._following = True
            self._read_position = 0
            self._reflow_anchor = None
            self._reflow_timer.stop()
        self._layout_pending = True

    def end_update(self) -> None:
        self._queue_sync()

    def begin_reflow(self) -> None:
        if self._following:
            self._reflow_anchor = None
            return
        if self._reflow_anchor is None:
            self._reflow_anchor = self._capture_anchor()
        self._reflow_timer.start()

    def answer_reflowed(self) -> None:
        if self._reflow_anchor is not None:
            self._reflow_timer.start()
        self._queue_sync()

    def _capture_anchor(self):
        container = self.widget()
        layout = container.layout() if container is not None else None
        if layout is None or self.verticalScrollBar().value() <= 2:
            return None
        viewport_top = self.verticalScrollBar().value()
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is None or not widget.isVisible():
                continue
            top = widget.y()
            if top + widget.height() <= viewport_top + 1:
                continue
            answer = getattr(widget, "answer_label", None)
            offsets = getattr(answer, "block_offsets", ()) if answer is not None else ()
            if offsets and answer is not None and answer.isVisible():
                answer_top = answer.mapTo(container, QPoint(0, 0)).y()
                local = viewport_top - answer_top
                if local >= offsets[0]:
                    block = max(0, bisect_right(offsets, local) - 1)
                    return ("block", widget, answer, block, offsets[block] - local)
            return ("widget", widget, top - viewport_top)
        return None

    def _anchored_position(self) -> int:
        anchor = self._reflow_anchor
        container = self.widget()
        if anchor is None or container is None:
            return self._read_position
        kind = anchor[0]
        widget = anchor[1]
        if not isValid(widget) or not widget.isVisible():
            return self._read_position
        if kind == "block":
            _, _, answer, block, delta = anchor
            offsets = getattr(answer, "block_offsets", ()) if isValid(answer) else ()
            if offsets:
                answer_top = answer.mapTo(container, QPoint(0, 0)).y()
                target = offsets[min(block, len(offsets) - 1)]
                return max(0, answer_top + target - delta)
            return max(0, widget.y())
        _, _, delta = anchor
        return max(0, widget.y() - delta)

    def _finish_reflow(self) -> None:
        if not self._following:
            self._read_position = self.verticalScrollBar().value()
        self._reflow_anchor = None

    def scroll_to_bottom(self) -> None:
        self._following = True
        self._reflow_anchor = None
        self._reflow_timer.stop()
        self._adjusting = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._read_position = bar.value()
        self._adjusting = False
        self._update_button()

    def wheelEvent(self, event) -> None:  # noqa: N802
        self._reflow_anchor = None
        self._reflow_timer.stop()
        super().wheelEvent(event)
        self._user_scrolled()

    def _user_scrolled(self, *_args) -> None:
        if self._adjusting or self._layout_pending:
            return
        self._reflow_anchor = None
        self._reflow_timer.stop()
        bar = self.verticalScrollBar()
        self._read_position = bar.value()
        self._following = bar.maximum() - bar.value() <= 2
        self._update_button()

    def _range_changed(self, _minimum: int, _maximum: int) -> None:
        self._queue_sync()

    def _value_changed(self, value: int) -> None:
        if not self._adjusting and not self._layout_pending and self._reflow_anchor is None:
            bar = self.verticalScrollBar()
            self._read_position = value
            self._following = bar.maximum() - value <= 2
        self._update_button()

    def _queue_sync(self) -> None:
        if not self._sync_queued:
            self._sync_queued = True
            QTimer.singleShot(0, self, self._sync_scroll)

    def _sync_scroll(self) -> None:
        self._sync_queued = False
        if not self.isVisible():
            self._layout_pending = False
            self._update_button()
            return
        self._adjusting = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum() if self._following else self._anchored_position())
        self._adjusting = False
        self._layout_pending = False
        self._update_button()
        maximum = bar.maximum()
        QTimer.singleShot(0, self, lambda: self._confirm_scroll(maximum))

    def _confirm_scroll(self, maximum: int) -> None:
        if not self.isVisible():
            return
        bar = self.verticalScrollBar()
        if self._layout_pending or self._sync_queued or self._reflow_anchor is not None or bar.maximum() != maximum:
            return
        self._read_position = bar.value()
        self._following = bar.maximum() - bar.value() <= 2
        self._update_button()

    def _update_button(self) -> None:
        bar = self.verticalScrollBar()
        self.bottom_button.setVisible(self.isVisible() and bar.maximum() - bar.value() > 24)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.begin_update()
        super().resizeEvent(event)
        self._queue_sync()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._queue_sync()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.bottom_button.hide()
