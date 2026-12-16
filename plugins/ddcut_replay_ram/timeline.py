"""The replay slider with a GIF drawn at its native handle position."""
from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QMovie, QPainter
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider
from shiboken6 import isValid

from ddm import motion


class ReplayTimeline(QSlider):
    HANDLE_SIZE = 26

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self._opacity_window = None
        self._keyboard_focus = False
        self._movie = QMovie(str(Path(__file__).with_name('replay_handle.gif')), parent=self)
        self._movie.setScaledSize(QSize(self.HANDLE_SIZE * 2, self.HANDLE_SIZE * 2))
        self._movie.setCacheMode(QMovie.CacheAll)
        if self._movie.jumpToFrame(0):
            # The transparent native handle is still the actual drag target.
            self.setStyleSheet("""
                QSlider::handle:horizontal, QSlider::handle:horizontal:pressed {
                    width: 26px; margin: -11px 0; border: none; background: transparent;
                }
            """)
            self.setMinimumHeight(self.HANDLE_SIZE)
            self._movie.frameChanged.connect(self._refresh_handle)

    def _handle_rect(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        native = self.style().subControlRect(
            QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        image = QRect(0, 0, self.HANDLE_SIZE, self.HANDLE_SIZE)
        image.moveCenter(native.center())
        return image

    def _refresh_handle(self, _frame):
        self.update(self._handle_rect())

    def _watch_opacity(self):
        window = self.window().windowHandle()
        if window is not self._opacity_window:
            previous = self._opacity_window
            if previous is not None and isValid(previous):
                previous.opacityChanged.disconnect(self._sync_motion)
            self._opacity_window = window
            if window is not None:
                window.opacityChanged.connect(self._sync_motion)
        self._sync_motion()

    def _sync_motion(self, *_args):
        if self._movie.currentPixmap().isNull():
            return
        window = self._opacity_window
        exposed = window is None or not isValid(window) or window.opacity() > 0
        active = self.isVisible() and self.isEnabled() and exposed and motion.enabled()
        state = self._movie.state()
        if active:
            if state == QMovie.Paused:
                self._movie.setPaused(False)
            elif state == QMovie.NotRunning:
                self._movie.start()
        elif state == QMovie.Running:
            self._movie.setPaused(True)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self._watch_opacity)

    def hideEvent(self, event):
        if self._movie.state() == QMovie.Running:
            self._movie.setPaused(True)
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._sync_motion()

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                                   Qt.ShortcutFocusReason)
        super().focusInEvent(event)
        self.update(self._handle_rect())

    def mousePressEvent(self, event):
        self._keyboard_focus = False
        super().mousePressEvent(event)
        self.update(self._handle_rect())

    def keyPressEvent(self, event):
        self._keyboard_focus = True
        super().keyPressEvent(event)
        self.update(self._handle_rect())

    def paintEvent(self, event):
        super().paintEvent(event)
        frame = self._movie.currentPixmap()
        if frame.isNull():
            return
        handle = self._handle_rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.isEnabled():
            painter.setOpacity(.55)
        painter.drawPixmap(handle, frame)
        if self._keyboard_focus and self.hasFocus():
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(self.palette().highlight().color())
            painter.drawRoundedRect(handle.adjusted(0, 0, -1, -1), 4, 4)
