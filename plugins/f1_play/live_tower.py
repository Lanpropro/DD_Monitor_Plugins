"""F1's docked commentary crop, driven by the selected secondary playback clock."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from PySide6.QtCore import QRect, QRectF, QTimer, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from .tower_controls import TelemetryButton, TelemetryCropDialog, TelemetrySource
from .tower_image import prepare_image


class ImageScroll(QScrollArea):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.label = QLabel()
        self.setWidget(self.label)
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.label.setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumHeight(80)

    def display(self, image):
        self.image = image
        self.fit()

    def fit(self):
        if self.image.isNull():
            self.label.clear()
            self.label.resize(0, 0)
            return
        # Fit to physical pixels to keep small timing text sharp on scaled displays.
        scale = self.devicePixelRatioF()
        width = max(1, round(self.viewport().width() * scale))
        pixmap = QPixmap.fromImage(self.image.scaledToWidth(width, Qt.SmoothTransformation))
        pixmap.setDevicePixelRatio(scale)
        self.label.setPixmap(pixmap)
        self.label.resize(pixmap.deviceIndependentSize().toSize())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class LiveTower(QWidget):
    def __init__(self, match, playback):
        super().__init__()
        self.match = match
        self.playback = playback
        self.playback_epoch = playback.epoch
        self.clock = QTimer(self, interval=250)
        self.clock.timeout.connect(self.tick)
        self.pool = ThreadPoolExecutor(1, 'f1-telemetry')
        self.destroyed.connect(lambda _=None, pool=self.pool: pool.shutdown(wait=False, cancel_futures=True))
        self.pending = None
        self.generation = 0
        self.owner = None
        self.current = self.stamp = self.manual = self.cached = None
        self.inspect_at = self.updated_at = 0.
        self.scan_index = 0
        self.zoom_view = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(QLabel('副路遥测'))
        self.source = TelemetrySource()
        self.source.activated.connect(self.reset)
        bar.addWidget(self.source, 1)
        layout.addLayout(bar)
        self.view = ImageScroll()
        layout.addWidget(self.view, 1)
        self.status = QLabel('等待副路画面')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        actions = QHBoxLayout()
        actions.setSpacing(3)
        actions.addWidget(self.status, 1)
        self.pick = TelemetryButton('crop', '框选')
        self.pick.clicked.connect(self.choose_crop)
        self.zoom = TelemetryButton('zoom', '放大')
        self.zoom.clicked.connect(self.open_zoom)
        self.enhance = TelemetryButton('enhance', '轻度增强')
        self.enhance.setCheckable(True)
        self.enhance.toggled.connect(self.refresh_mode)
        self.auto = TelemetryButton('reset', '恢复自动识别')
        self.auto.clicked.connect(self.restore_automatic)
        for control in (self.pick, self.zoom, self.enhance, self.auto):
            actions.addWidget(control)
        layout.addLayout(actions)
        self.reset()

    def refresh_mode(self):
        self.generation += 1
        self.stamp = None

    def display(self, image):
        self.view.display(image)
        self.zoom.setEnabled(not image.isNull())
        self.enhance.setEnabled(not image.isNull())
        if self.zoom_view is not None:
            self.zoom_view.display(image)

    def reset(self):
        self.refresh_mode()
        self.current = self.cached = self.manual = self.owner = None
        self.inspect_at = self.updated_at = 0.
        self.playback.select(None)
        self.playback_epoch = self.playback.epoch
        self.pick.setEnabled(False)
        self.auto.setEnabled(False)
        self.display(QImage())
        self.status.setText('等待副路画面')

    def restore_automatic(self):
        self.manual = None
        self.auto.setEnabled(False)
        self.refresh_mode()

    def open_zoom(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('副路遥测')
        dialog.resize(850, 700)
        layout = QVBoxLayout(dialog)
        self.zoom_view = ImageScroll()
        layout.addWidget(self.zoom_view)
        self.zoom_view.display(self.view.image)
        dialog.exec()
        self.zoom_view = None
        dialog.deleteLater()

    def choose_crop(self):
        if self.current is None:
            return
        owner = self.owner
        canvas = self.playback.create_selector()
        canvas.set_frame(self.current)
        selection = self.manual
        image = self.current[1]
        if selection is None and self.cached and self.cached[2] == image.size():
            bounds = QRect()
            for row in self.cached[1]:
                bounds = bounds.united(row)
            bounds = bounds.intersected(image.rect())
            if not bounds.isEmpty():
                selection = QRectF(bounds.x() / image.width(), bounds.y() / image.height(),
                                   bounds.width() / image.width(), bounds.height() / image.height())
        if selection is not None:
            canvas.crop = QRectF(selection)
            canvas.selection_ready = True
        dialog = TelemetryCropDialog(self, canvas)
        # Pin the displayed source while the viewer selects a frozen frame.
        self.pick.setDown(True)
        if dialog.exec() and self.owner == owner:
            self.manual = QRectF(canvas.crop)
            self.auto.setEnabled(True)
            self.refresh_mode()
        self.pick.setDown(False)
        dialog.deleteLater()

    def sources(self):
        peers = {k: row for k, row in self.match.rows.items() if k != self.match.main.currentData()}
        self.source.set_sources(peers)
        return peers

    def tick(self):
        if not self.isVisible() or self.pick.isDown():
            return
        peers = self.sources()
        choice = self.source.currentData()
        available = [key for key, row in peers.items() if self.match.running and row.decoder is not None]
        if available and (choice is None or choice in available):
            key = choice or available[self.scan_index % len(available)]
            owner = (key, peers[key].decoder)
        else:
            if self.owner is not None:
                self.reset()
            return
        now = monotonic()
        if owner != self.owner:
            self.reset()
            self.owner = owner
            self.updated_at = now
        self.playback.select(owner)
        if self.playback_epoch != self.playback.epoch:
            self.playback_epoch = self.playback.epoch
            self.refresh_mode()
            self.current = None
            self.inspect_at = 0.
            self.updated_at = now
            self.pick.setEnabled(False)
            self.display(QImage())
        frame = self.playback.sample
        if self.pending is not None:
            if not self.pending.done():
                return
            job, self.pending = self.pending, None
            if self.job_generation == self.generation:
                try:
                    self.cached, output, status = job.result()
                except Exception as error:
                    self.cached, output, status = None, QImage(), f'自动识别失败，可手动框选（{type(error).__name__}）'
                self.display(output)
                label = peers[owner[0]].label()
                self.status.setText(f'{label} · {status}')
                if output.isNull() and self.manual is None and choice is None and len(available) > 1:
                    self.scan_index += 1
                    return
        if not frame or frame[0] == self.stamp:
            if not peers[owner[0]].paused and now-self.updated_at > 3:
                self.display(QImage())
                self.current = None
                self.pick.setEnabled(False)
                self.status.setText('等待副路新画面')
                if choice is None and self.manual is None and len(available) > 1:
                    self.scan_index += 1
            return
        self.current = frame
        self.updated_at = now
        self.pick.setEnabled(True)
        inspect = now >= self.inspect_at
        if not inspect and self.cached is None and self.manual is None:
            return
        if inspect:
            self.inspect_at = now + (2 if self.cached else 4)
        self.stamp = frame[0]
        self.job_generation = self.generation
        self.pending = self.pool.submit(prepare_image, frame[1], self.manual, self.cached, inspect,
                                        self.enhance.isChecked(),
                                        self.playback.ocr_script)

    def showEvent(self, event):
        super().showEvent(event)
        self.clock.start()

    def hideEvent(self, event):
        self.clock.stop()
        self.reset()
        super().hideEvent(event)
