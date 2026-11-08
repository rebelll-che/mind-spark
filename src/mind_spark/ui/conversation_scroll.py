"""Conversation scrolling that follows the bottom until the reader moves away."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QScrollArea, QToolButton


class ConversationScrollArea(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("messageScroll")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._following = True
        self._read_position = 0
        self._layout_pending = False
        self._sync_queued = False
        self._adjusting = False
        bar = self.verticalScrollBar()
        bar.setObjectName("conversationScrollBar")
        bar.rangeChanged.connect(self._range_changed)
        bar.valueChanged.connect(self._value_changed)
        bar.actionTriggered.connect(self._user_scrolled)
        bar.sliderMoved.connect(self._user_scrolled)
        self.bottom_button = QToolButton(self.viewport())
        self.bottom_button.setObjectName("scrollToBottomButton")
        self.bottom_button.setText("↓")
        self.bottom_button.setFixedSize(36, 36)
        self.bottom_button.setToolTip("回到最新消息")
        self.bottom_button.setAccessibleName("回到最新消息")
        self.bottom_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bottom_button.clicked.connect(self.scroll_to_bottom)
        self.bottom_button.hide()

    def begin_update(self, *, reset=False):
        if not self._layout_pending:
            self._read_position = self.verticalScrollBar().value()
        if reset:
            self._following = True
        self._layout_pending = True

    def end_update(self):
        self._queue_sync()

    def scroll_to_bottom(self):
        self._following = True
        self._adjusting = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._read_position = bar.value()
        self._adjusting = False
        self._update_button()
        self._queue_sync()

    def scroll_to_position(self, position):
        # An explicit citation jump takes priority over a queued layout sync.
        bar = self.verticalScrollBar()
        self._read_position = max(0, min(position, bar.maximum()))
        self._following = bar.maximum() - self._read_position <= 2
        self._adjusting = True
        bar.setValue(self._read_position)
        self._adjusting = False
        self._update_button()
        self._queue_sync()

    def _range_changed(self, _minimum, _maximum):
        # Qt may clamp value while laying out: that is not the reader scrolling.
        self._layout_pending = True
        self._queue_sync()

    def _value_changed(self, value):
        if not self._adjusting and not self._layout_pending:
            self._read_position = value
            self._following = self.verticalScrollBar().maximum() - value <= 2
        self._update_button()

    def _user_scrolled(self, _value):
        # actionTriggered precedes valueChanged; sliderPosition is already new.
        self._layout_pending = False
        bar = self.verticalScrollBar()
        self._read_position = bar.sliderPosition()
        self._following = bar.maximum() - self._read_position <= 2

    def _queue_sync(self):
        if not self._sync_queued:
            self._sync_queued = True
            QTimer.singleShot(0, self, self._sync_scroll)

    def _sync_scroll(self):
        self._sync_queued = False
        self._adjusting = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum() if self._following else self._read_position)
        self._adjusting = False
        self._layout_pending = False
        self._update_button()
        maximum = bar.maximum()
        QTimer.singleShot(0, self, lambda: self._confirm_scroll(maximum))

    def _confirm_scroll(self, maximum):
        bar = self.verticalScrollBar()
        if self._layout_pending or self._sync_queued or bar.maximum() != maximum:
            return
        # A stable contraction can place the reader at the new bottom.
        self._read_position = bar.value()
        self._following = bar.maximum() - bar.value() <= 2
        self._update_button()

    def _update_button(self):
        bar = self.verticalScrollBar()
        self.bottom_button.move(
            (self.viewport().width() - self.bottom_button.width()) // 2,
            max(0, self.viewport().height() - self.bottom_button.height() - 12),
        )
        self.bottom_button.setVisible(self.isVisible() and bar.maximum() - bar.value() > 2)
        self.bottom_button.raise_()

    def resizeEvent(self, event):  # noqa: N802
        self.begin_update()
        super().resizeEvent(event)
        self._queue_sync()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._queue_sync()
