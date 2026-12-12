"""One silent-by-default player shared by the overview's recent recordings."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ddm import theme
from ddm.ui import SettingsSlider, continuous_path
from .chat import ChatReader, align_events
from .chat_scene import ChatScene
from .hls import preview_options
from .home_review import ReviewToolButton
from .preview_runtime import retain_qt_ui_library
from .project_video import render_image
from .timeline import timecode


def preview_chat_path(entry):
    return Path(entry.get('danmaku_path') or Path(entry['path']).with_suffix('.danmaku.json'))


def read_preview_chat(entry, size, duration):
    """Prepare a bounded histogram for short clips as well as long archives."""
    reader = ChatReader()
    records = reader.read(preview_chat_path(entry))
    events = align_events(records, entry.get('segments', []))
    offset = entry.get('danmaku_offset', 0)
    counts = [0] * min(96, size[0] // 4)
    for event in events:
        stamp = event['time'] + offset
        if 0 <= stamp < duration:
            counts[int(stamp * len(counts) / duration)] += 1
    scene = None
    if events and not reader.video_burned and not entry.get('chat_burned'):
        scene = ChatScene(events, *size, opacity=entry.get('chat_opacity', 80),
                          speed=entry.get('chat_speed', 1), area=.5)
    peak = max(counts)
    return scene, [value / peak for value in counts] if peak else []


class HoverPlayback:
    """Keep decoder startup, seeking, frame copies and teardown off the UI thread."""
    def __init__(self, volume):
        self.stopped = Event()
        self.core = self.image = self.target = None
        self.duration = self.position = 0.
        self.muted = True
        self.volume = volume
        self.has_chat = False

    def run(self, entry, url, size):
        if self.stopped.is_set():
            return
        from ddm.player import EMBEDDED_OPTIONS
        import mpv
        path = entry['path']
        self.has_chat = preview_chat_path(entry).is_file()
        volume = self.volume
        core = self.core = mpv.MPV(vo='libmpv', hwdec='auto-copy', volume=volume, mute=True,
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
                if self.volume != volume:
                    volume = self.volume
                    core.command_async('set', 'volume', str(volume))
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
            if self.orientation() == Qt.Vertical:
                fraction = (self.height() - 7 - event.position().y()) / max(1, self.height() - 14)
            else:
                fraction = (event.position().x() - 7) / max(1, self.width() - 14)
            self.setSliderPosition(round(self.maximum() * fraction))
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


class HoverProgress(HoverSlider):
    def __init__(self, preview):
        super().__init__(fixed_width=False)
        self.preview = preview

    def paintEvent(self, event):
        density = self.preview.density
        if density and self.preview.heat.isChecked():
            painter = QPainter(self)
            width = (self.width() - 14) / len(density)
            for i, value in enumerate(density):
                if value:
                    height = 2 + 9 * value
                    painter.fillRect(QRectF(7 + i * width, self.height()/2 - 2 - height, width - .5, height),
                                     QColor(43, 194, 241, 190))
            painter.end()
        super().paintEvent(event)


class RecentPreview(QWidget):
    def __init__(self, home, source_url):
        grid = home.assets
        super().__init__(grid.viewport())
        self.hide()
        self.setObjectName('replayRecentPreview')
        self.home, self.grid, self.source_url = home, grid, source_url
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ddcut-hover')
        self.path = self.session = self.job = None
        self.chat_job = self.scene = None
        self.density = []
        self.delay = QTimer(self, interval=260, singleShot=True)
        self.delay.timeout.connect(self.start)
        self.refresh = QTimer(self, interval=33)
        self.refresh.timeout.connect(self.tick)
        # In list view the controls sit at the end of the row, outside its tiny cover.
        self.controls = QFrame(grid.viewport(), objectName='replayHoverControls')
        self.controls.hide()
        self.controls.setStyleSheet('''
            #replayHoverControls {background:rgba(10,13,19,208); border-radius:7px;}
            #replayHoverControls QLabel {color:white; font-size:12px; background:transparent;}
            #replayHoverControls QPushButton {padding:0; border:0; border-radius:5px; background:transparent;}
            #replayHoverControls QPushButton:hover {background:rgba(255,255,255,35);}
            #replayHoverControls QPushButton:checked {background:rgba(0,158,209,180);}
        ''')
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(7, 2, 3, 2)
        row.setSpacing(3)
        self.elapsed = QLabel('00:00:00')
        row.addWidget(self.elapsed)
        self.slider = HoverProgress(self)
        self.slider.setRange(0, 1000)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setAccessibleName('悬停预览进度')
        self.slider.setFixedHeight(26)
        self.slider.sliderMoved.connect(self.seek)
        self.slider.releasedAt.connect(self.release)
        row.addWidget(self.slider, 1)
        self.chat = ReviewToolButton('悬停预览弹幕', 'chat')
        self.heat = ReviewToolButton('悬停预览弹幕热度', 'monitor')
        self.mute = ReviewToolButton('开启预览声音', 'speaker_muted')
        for button in (self.chat, self.heat, self.mute):
            button.setProperty('homeTransport', True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setFixedSize(26, 26)
            row.addWidget(button)
        for button in (self.chat, self.heat):
            button.setCheckable(True)
            button.toggled.connect(self.request_chat)
        self.mute.clicked.connect(self.toggle_sound)
        self.volume_panel = QFrame(grid.viewport(), objectName='replayHoverVolume')
        self.volume_panel.hide()
        self.volume_panel.setStyleSheet('''
            #replayHoverVolume {background:transparent; border:none;}
            #replayHoverVolume QLabel {color:white; font-size:12px; font-weight:600; background:transparent;}
        ''')
        column = QVBoxLayout(self.volume_panel)
        column.setContentsMargins(0, 5, 0, 7)
        column.setSpacing(4)
        self.volume_label = QLabel()
        self.volume_label.setAlignment(Qt.AlignCenter)
        shadow = QGraphicsDropShadowEffect(self.volume_label)
        shadow.setOffset(0, 1)
        shadow.setBlurRadius(3)
        shadow.setColor(Qt.black)
        self.volume_label.setGraphicsEffect(shadow)
        column.addWidget(self.volume_label)
        self.volume = HoverSlider(orientation=Qt.Vertical)
        self.volume.setAccessibleName('悬停预览音量')
        self.volume.setRange(0, 100)
        self.volume.setValue(50)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.valueChanged.connect(self.set_volume)
        self.volume.releasedAt.connect(self.release)
        self.volume.setFixedWidth(self.mute.width())
        column.addWidget(self.volume, 1, Qt.AlignHCenter)
        self.hide_volume = QTimer(self, interval=140, singleShot=True)
        self.hide_volume.timeout.connect(self.volume_panel.hide)
        self.mute.installEventFilter(self)
        self.volume_panel.installEventFilter(self)
        self.setMouseTracking(True)
        grid.setMouseTracking(True)
        grid.viewport().installEventFilter(self)
        self.outer = home.viewport()
        self.outer.installEventFilter(self)
        grid.verticalScrollBar().valueChanged.connect(self.follow_scroll)
        home.verticalScrollBar().valueChanged.connect(self.follow_scroll)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Wheel:
            # The grid can hand off scrolling to the overview at either edge.
            self.pointer = event.globalPosition().toPoint()
            return False
        if watched is self.outer:
            return False
        if watched is self.mute or watched is self.volume_panel:
            if kind == QEvent.Enter:
                self.hide_volume.stop()
                if watched is self.mute and self.session:
                    self.show_volume()
            elif kind == QEvent.Leave and not self.volume.isSliderDown():
                self.hide_volume.start()
            return False
        if kind == QEvent.MouseMove and not event.buttons():
            self.pointer = event.globalPosition().toPoint()
            point = event.position().toPoint()
            if self.volume_panel.isVisible() and self.volume_panel.geometry().contains(point):
                return False
            item = self.grid.itemAt(point)
            path = item.data(Qt.UserRole) if item else None
            if path != self.path:
                self.stop()
                if path:
                    self.path = path
                    self.delay.start()
        elif kind == QEvent.ToolTip and self.isVisible() and self.geometry().contains(event.pos()):
            return True
        elif kind in (QEvent.Hide, QEvent.Resize, QEvent.WindowDeactivate):
            self.stop()
        elif kind == QEvent.Leave and not (self.slider.isSliderDown() or self.volume.isSliderDown()):
            self.stop()
        return False

    def place(self, item):
        card = self.grid.itemWidget(item)
        cover = card.image
        rect = QRect(cover.mapTo(self.grid.viewport(), QPoint()), cover.size())
        self.setGeometry(rect)
        # Clip the controls with the cover instead of docking them to the viewport.
        if self.grid.list_mode:
            self.controls.setGeometry(card.geometry().right() - card.list_controls_width - 5,
                                      rect.center().y() - 15, card.list_controls_width, 30)
        else:
            self.controls.setGeometry(rect.left() + 4, rect.bottom() - 33, rect.width() - 8, 30)
        return rect

    def follow_scroll(self):
        if not self.session:
            self.stop()
            return
        viewport = self.grid.viewport()
        point = viewport.mapFromGlobal(self.pointer)
        item = self.grid.itemAt(point)
        if (not item or item.data(Qt.UserRole) != self.path
                or not viewport.visibleRegion().contains(point)):
            self.stop()
            return
        rect = self.place(item)
        if not rect.contains(point) and not self.controls.geometry().contains(point):
            self.stop()

    def start(self):
        viewport = self.grid.viewport()
        item = next((self.grid.item(i) for i in range(self.grid.count())
                     if self.grid.item(i).data(Qt.UserRole) == self.path), None)
        if not item or item.isHidden() or not viewport.isVisible():
            self.stop()
            return
        rect = self.place(item)
        if not viewport.visibleRegion().intersects(rect):
            self.stop()
            return
        self.elapsed.setVisible(self.controls.width() >= 270)
        self.slider.setValue(0)
        self.entry = self.home.assets_by_path[self.path]
        self.session = HoverPlayback(self.volume.value())
        self.update_sound()
        retain_qt_ui_library()
        width = min(480, round(rect.width() * self.devicePixelRatioF()))
        size = width, round(width * rect.height() / rect.width())
        self.job = self.pool.submit(self.session.run, self.entry, self.source_url(self.path), size)
        self.refresh.start()

    def stop(self):
        self.delay.stop()
        self.refresh.stop()
        if self.session:
            self.session.stopped.set()
        if self.chat_job:
            self.chat_job.cancel()
        self.chat_job = self.scene = None
        self.density = []
        self.path = self.session = self.job = None
        self.slider.setSliderDown(False)
        self.volume.setSliderDown(False)
        self.hide_volume.stop()
        self.volume_panel.hide()
        self.controls.hide()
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
            self.controls.show()
            self.controls.raise_()
            self.enable_chat(session.has_chat and not self.entry.get('chat_burned'), session.has_chat)
            self.request_chat()
        if self.chat_job and self.chat_job.done():
            try:
                self.scene, self.density = self.chat_job.result()
            except (OSError, KeyError, TypeError, ValueError):
                self.scene, self.density = None, []
            self.chat_job = None
            self.enable_chat(self.scene is not None, bool(self.density))
            self.slider.update()
        self.slider.setEnabled(session.duration > 0)
        if session.duration and not self.slider.isSliderDown():
            self.slider.setValue(round(self.slider.maximum() * session.position / session.duration))
        stamp = (session.duration * self.slider.value() / self.slider.maximum()
                 if self.slider.isSliderDown() else session.position)
        self.elapsed.setText(timecode(stamp))
        self.update()

    def enable_chat(self, chat, heat):
        for button, enabled, reason in ((self.chat, chat, '无独立弹幕或已压入画面'),
                                        (self.heat, heat, '无弹幕热度数据')):
            button.setEnabled(enabled)
            button.setToolTip(button.accessibleName() if enabled else reason)

    def request_chat(self):
        if (self.session and not self.chat_job and not self.scene and not self.density
                and any(b.isEnabled() and b.isChecked() for b in (self.chat, self.heat))):
            self.chat_job = self.home.view.hub.pool.submit(
                read_preview_chat, self.entry, (self.width(), self.height()),
                self.session.duration or self.entry.get('duration') or 0)
        self.slider.update()
        self.update()

    def show_volume(self):
        viewport = self.grid.viewport()
        bounds = viewport.visibleRegion().boundingRect()
        left = self.mute.mapTo(viewport, QPoint()).x()
        top, bottom = self.controls.y(), self.controls.geometry().bottom() + 1
        above, below = top - bounds.top(), bounds.bottom() + 1 - bottom
        height = min(120, max(above, below))
        self.volume_panel.setGeometry(left, top - height if above >= height else bottom, self.mute.width(), height)
        self.volume_panel.show()
        self.volume_panel.raise_()

    def toggle_sound(self):
        if self.volume.value() == 0:
            self.volume.setValue(50)
            return
        self.session.muted = not self.session.muted
        self.update_sound()

    def set_volume(self, value):
        self.session.volume = value
        self.session.muted = value == 0
        self.update_sound()

    def update_sound(self):
        self.volume_label.setNum(self.volume.value())
        muted = self.session.muted
        label = '开启预览声音' if muted else '预览静音'
        self.mute.setAccessibleName(label)
        self.mute.setToolTip('')
        self.mute.kind = 'speaker_muted' if muted else 'speaker'
        self.mute.update()

    def seek(self, value):
        stamp = self.session.duration * value / self.slider.maximum()
        self.session.target = stamp, self.slider.isSliderDown()
        self.update()

    def release(self, point):
        viewport = self.grid.viewport()
        slider = self.sender()
        pos = slider.mapTo(viewport, point)
        if slider is self.volume and self.volume_panel.geometry().contains(pos):
            self.set_volume(slider.value())
            return
        item = self.grid.itemAt(pos)
        if not item or item.data(Qt.UserRole) != self.path or not viewport.visibleRegion().contains(pos):
            self.stop()
        elif slider is self.volume:
            self.hide_volume.start()
        elif self.session:
            self.seek(self.slider.value())

    def paintEvent(self, event):
        if not self.session or self.session.image is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setClipPath(continuous_path(QRectF(self.rect()), theme.RADIUS_MD))
        painter.drawImage(self.rect(), self.session.image)
        if self.scene and self.chat.isChecked():
            stamp = self.session.position - self.entry.get('danmaku_offset', 0)
            for layer, x, y in self.scene.layers_at(stamp):
                painter.drawImage(x, y, layer)
        shadow = QLinearGradient(0, self.height() - 68, 0, self.height())
        shadow.setColorAt(0, Qt.transparent)
        shadow.setColorAt(1, QColor(0, 0, 0, 230))
        painter.fillRect(0, self.height() - 68, self.width(), 68, shadow)
