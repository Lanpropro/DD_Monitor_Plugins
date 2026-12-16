"""Play a shared moment in a silent window, without moving the viewer's replay cursor."""
from time import monotonic

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QPushButton, QWidget

from .replay_preview import paint_preview, preview_geometry
from .video import PictureReader


class WatchClip(QWidget):
    def __init__(self, viewer):
        super().__init__(viewer.picture.video)
        self.viewer = viewer
        self.reader = self.segment = None
        self.image = QImage()
        self.title = ''
        self.setAccessibleName('好友分享的精彩片段')
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.dismiss = QPushButton('×', self)
        self.dismiss.setFixedSize(24, 24)
        self.dismiss.setAutoDefault(False)
        self.dismiss.setAccessibleName('关闭精彩片段')
        self.dismiss.setToolTip('关闭精彩片段')
        self.dismiss.setCursor(Qt.PointingHandCursor)
        self.dismiss.setStyleSheet('QPushButton {border: none; border-radius: 12px; padding: 0;'
                                   'color: white; background: rgba(0,0,0,160); font-size: 18px;}'
                                   'QPushButton:hover {background: rgba(0,0,0,215);}')
        self.dismiss.clicked.connect(self.close)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.advance)
        self.parentWidget().installEventFilter(self)
        viewer.replay_bar.preview.installEventFilter(self)
        if viewer.quick_danmaku is not None:
            viewer.quick_danmaku.watch_crop(self)
        self.hide()

    def play(self, stamp, title):
        viewer = self.viewer
        replay = viewer.replay
        now = monotonic()
        if not viewer.running or not replay.states or not max(now - replay.seconds, replay.states[0][0]) <= stamp <= now:
            return False
        key = viewer.alignment.reference or viewer.main.currentData()
        history = viewer.replay_histories().get(key)
        shift = replay.shifts_at(stamp).get(key)
        if history is None or shift is None:
            return False
        # Anchor once in the local media clock. Do not seek across a reconnect or
        # clamp an expired moment to a different play.
        anchor = stamp + shift
        segment, bounds = history.replay_bounds_at(anchor)
        if not bounds or not bounds[0] <= anchor <= bounds[1]:
            return False
        start, end = max(bounds[0], anchor - 5), min(bounds[1], anchor + 5)
        if start >= end or segment.origin is None or segment.packet_range(None, start - segment.origin + .000001) is None:
            return False
        self.close()
        self.key, self.segment = key, segment
        self.title, self.start, self.end = title, start, end
        self.requested, self.started = now, None
        self.reposition()
        self.reader = PictureReader(width=min(640, max(240, self.width() - 24)))
        self.reader.configure(16 * 1024 * 1024, 60, lead=.12)
        self.show()
        self.raise_()
        self.timer.start()
        self.advance()
        return True

    def advance(self):
        now = monotonic()
        target = self.start + (now - self.started if self.started is not None else 0)
        history = self.viewer.replay_histories().get(self.key)
        if (not self.viewer.running or target >= self.end or history is None
                or history.segment_at(target) is not self.segment):
            self.close()
            return
        frame = self.segment.frame_at(target)
        if frame is None:
            self.close()
            return
        result = self.reader.get(self.segment, frame)
        if result is not None:
            self.image = result[1]
            if self.started is None:
                self.started = now
            self.update()
        elif now - self.requested > 3 and self.started is None:
            self.close()
            self.viewer.notice.setText('无法读取分享片段的缓存画面')

    def closeEvent(self, event):
        self.timer.stop()
        if self.reader is not None:
            self.reader.stop()
        self.reader = self.segment = None
        self.image = QImage()
        super().closeEvent(event)

    def reposition(self):
        parent = self.parentWidget()
        rect = preview_geometry(parent.width(), parent.height(), self.viewer.replay_preview_ratio)
        if self.viewer.replay_bar.preview.isVisible():
            rect.moveTop(8)
            rect.moveRight(parent.width() - 8)
        self.setGeometry(rect)
        self.dismiss.move(self.width() - 42, 14)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Hide:
            self.close()
        elif self.reader is not None and event.type() in (QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.reposition()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        caption = painter.fontMetrics().elidedText(self.title, Qt.ElideRight, max(1, self.width() - 36))
        paint_preview(painter, self.rect(), self.image, caption, placeholder='正在读取精彩片段…')
