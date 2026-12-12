"""One silent-by-default player shared by the overview's recent recordings."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from ddm import theme
from ddm.ui import SettingsSlider, continuous_path
from .hls import preview_options
from .home_review import ReviewToolButton
from .preview_runtime import retain_qt_ui_library
from .project_video import render_image
from .timeline import timecode


class HoverPlayback:
    """Keep decoder startup, seeking, frame copies and teardown off the UI thread."""
    def __init__(self):
        self.stopped = Event()
        self.core = self.image = self.target = None
        self.duration = self.position = 0.
        self.muted = True

    def run(self, path, url, size):
        if self.stopped.is_set():
            return
        from ddm.player import EMBEDDED_OPTIONS
        import mpv
        core = self.core = mpv.MPV(vo='libmpv', hwdec='auto-copy', volume=50, mute=True,
                                   gapless_audio=False, loop_file='inf', **EMBEDDED_OPTIONS, **preview_options(path))
        context = None
        try:
            state = {}
            for key in ('duration', 'time-pos', 'seeking'):
                core.observe_property(key, state.__setitem__)
            context = mpv.MpvRenderContext(core, 'sw')
            context.update_cb = lambda: None
            core.play(url)
            muted, paused, applied = True, False, None
            start = monotonic()
            while not self.stopped.wait(.03):
                if context.update():
                    image = render_image(mpv, context, size)
                    if state.get('time-pos') is not None:
                        self.image = image
                if self.image is None and monotonic() - start > 8:
                    return
                self.duration = float(state.get('duration') or self.duration)
                self.position = float(state.get('time-pos') or 0)
                if self.muted != muted:
                    muted = self.muted
                    core.command_async('set', 'mute', 'yes' if muted else 'no')
                # Sample only the latest pointer position, even during a long seek.
                target = self.target
                if target is not applied and (not target[1] or not state.get('seeking')):
                    stamp, dragging = target
                    if dragging and not paused:
                        core.command_async('set', 'pause', 'yes')
                    if applied is None or stamp != applied[0]:
                        core.command_async('seek', stamp, 'absolute+exact')
                    if not dragging and paused:
                        core.command_async('set', 'pause', 'no')
                    applied, paused = target, dragging
        finally:
            if context is not None:
                context.free()
            core.terminate()
            self.core = None


class HoverSlider(SettingsSlider):
    releasedAt = Signal(QPoint)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.mouseMoveEvent(event)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setSliderPosition(round(self.maximum() * (event.position().x() - 7) / max(1, self.width() - 14)))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.mouseMoveEvent(event)
            self.setSliderDown(False)
            self.releasedAt.emit(event.position().toPoint())
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        event.ignore()


class RecentPreview(QWidget):
    def __init__(self, grid, source_url):
        super().__init__(grid.viewport())
        self.hide()
        self.setObjectName('replayRecentPreview')
        self.grid, self.source_url = grid, source_url
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ddcut-hover')
        self.path = self.session = self.job = None
        self.delay = QTimer(self, interval=260, singleShot=True)
        self.delay.timeout.connect(self.start)
        self.refresh = QTimer(self, interval=33)
        self.refresh.timeout.connect(self.tick)
        self.slider = HoverSlider(self, fixed_width=False)
        self.slider.setRange(0, 1000)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setAccessibleName('悬停预览进度')
        self.slider.sliderMoved.connect(self.seek)
        self.slider.releasedAt.connect(self.release)
        self.mute = ReviewToolButton('开启预览声音', 'speaker_muted', self)
        self.mute.setProperty('homeTransport', True)
        self.mute.setFocusPolicy(Qt.NoFocus)
        self.mute.setFixedSize(28, 28)
        self.mute.clicked.connect(self.toggle_sound)
        self.setMouseTracking(True)
        grid.setMouseTracking(True)
        grid.viewport().installEventFilter(self)
        grid.verticalScrollBar().valueChanged.connect(self.stop)

    def eventFilter(self, viewport, event):
        kind = event.type()
        if kind == QEvent.MouseMove and not event.buttons():
            item = self.grid.itemAt(event.position().toPoint())
            path = item.data(Qt.UserRole) if item else None
            if path != self.path:
                self.stop()
                if path:
                    self.path = path
                    self.delay.start()
        elif kind == QEvent.ToolTip and self.path:
            return True
        elif kind in (QEvent.Hide, QEvent.Resize, QEvent.WindowDeactivate, QEvent.Wheel):
            self.stop()
        elif kind == QEvent.Leave and not self.slider.isSliderDown():
            self.stop()
        return False

    def start(self):
        viewport = self.grid.viewport()
        item = next((self.grid.item(i) for i in range(self.grid.count())
                     if self.grid.item(i).data(Qt.UserRole) == self.path), None)
        if not item or item.isHidden() or not viewport.isVisible():
            self.stop()
            return
        cover = self.grid.itemWidget(item).image
        rect = QRect(cover.mapTo(viewport, cover.rect().topLeft()), cover.size())
        # The overview itself also scrolls on short windows.
        visible = rect.intersected(viewport.visibleRegion().boundingRect())
        if visible.height() < 40 or visible.width() < 80:
            self.stop()
            return
        self.setGeometry(rect)
        self.bottom = visible.bottom() - rect.top()
        self.caption_width = 0 if rect.width() < 216 else self.fontMetrics().horizontalAdvance('00:00:00') + 8
        self.mute.move(rect.width() - 31, self.bottom - 30)
        left = 8 + self.caption_width
        self.slider.setGeometry(left, self.bottom - 28, rect.width() - left - 36, 24)
        self.slider.setValue(0)
        self.session = HoverPlayback()
        self.update_sound()
        retain_qt_ui_library()
        width = min(480, round(rect.width() * self.devicePixelRatioF()))
        size = width, round(width * rect.height() / rect.width())
        self.job = self.pool.submit(self.session.run, self.path, self.source_url(self.path), size)
        self.refresh.start()

    def stop(self):
        self.delay.stop()
        self.refresh.stop()
        if self.session:
            self.session.stopped.set()
        self.path = self.session = self.job = None
        self.slider.setSliderDown(False)
        self.hide()

    def shutdown(self):
        self.stop()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def tick(self):
        session = self.session
        if self.job.done():
            self.stop()
            return
        if session.image is None:
            return
        if not self.isVisible():
            self.show()
            self.raise_()
        self.slider.setEnabled(session.duration > 0)
        if session.duration and not self.slider.isSliderDown():
            self.slider.setValue(round(self.slider.maximum() * session.position / session.duration))
        self.update()

    def toggle_sound(self):
        self.session.muted = not self.session.muted
        self.update_sound()

    def update_sound(self):
        muted = self.session.muted
        label = '开启预览声音' if muted else '预览静音'
        self.mute.setAccessibleName(label)
        self.mute.setToolTip(label)
        self.mute.kind = 'speaker_muted' if muted else 'speaker'
        self.mute.update()

    def seek(self, value):
        stamp = self.session.duration * value / self.slider.maximum()
        self.session.target = stamp, self.slider.isSliderDown()
        self.update()

    def release(self, point):
        viewport = self.grid.viewport()
        pos = self.slider.mapTo(viewport, point)
        item = self.grid.itemAt(pos)
        if not item or item.data(Qt.UserRole) != self.path or not viewport.visibleRegion().contains(pos):
            self.stop()
        elif self.session:
            self.seek(self.slider.value())

    def paintEvent(self, event):
        if not self.session or self.session.image is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setClipPath(continuous_path(QRectF(self.rect()), theme.RADIUS_MD))
        painter.drawImage(self.rect(), self.session.image)
        shadow = QLinearGradient(0, self.bottom - 48, 0, self.bottom)
        shadow.setColorAt(0, Qt.transparent)
        shadow.setColorAt(1, QColor(0, 0, 0, 230))
        painter.fillRect(0, self.bottom - 48, self.width(), 49, shadow)
        if self.caption_width:
            stamp = (self.session.duration * self.slider.value() / self.slider.maximum()
                     if self.slider.isSliderDown() else self.session.position)
            painter.setPen(Qt.white)
            painter.drawText(QRect(8, self.bottom - 28, self.caption_width, 24),
                             Qt.AlignLeft | Qt.AlignVCenter, timecode(stamp))
