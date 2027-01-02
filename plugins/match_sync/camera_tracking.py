"""Per-floating-window camera tracking. Only the GUI thread touches widgets."""
from __future__ import annotations

from queue import Empty, SimpleQueue
import threading
import time

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from . import autocrop


def _thumbnail(image):
    if image is None or image.isNull():
        return None
    small = image.scaled(960, 540, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    gray = small.convertToFormat(QImage.Format_Grayscale8)
    return np.frombuffer(gray.constBits(), np.uint8).reshape(gray.height(), gray.bytesPerLine())[:, :gray.width()].copy()


def _detect(results, frames, reference, inset_only, anchor):
    # An abandoned job retains only its samples and private reply queue.
    try:
        if not autocrop.available():
            results.put((None, 0., '缺少人脸模型，请手动框选'))
            return
        rect, confidence = autocrop.detect(frames, reference=reference,
                                           inset_only=inset_only, anchor=anchor)
        results.put((rect, confidence, ''))
    except Exception as error:
        results.put((None, 0., f'识别异常（{type(error).__name__}），正在重试'))


class CameraTracker:
    """One outstanding batch per enabled crop, polled from the existing render loop."""

    def __init__(self, room_id):
        self.inset_only = room_id in {'douyu:6657', 'douyu:6979222'}
        self.reset()

    def reset(self):
        self.source = self.last = self.job = None
        self.frames = []
        self.current = autocrop.FULL
        self.pending = self.anchor = None
        self.next_check = self.anchor_until = 0.
        self.misses = 0
        self.hint = '正在识别摄像头…'

    def sample(self, decoder, frame, reference):
        now = time.monotonic()
        timestamp, image = frame
        if self.source is not decoder or (self.last is not None and timestamp < self.last):
            self.reset()
            self.source = decoder
        if self.job is not None:
            try:
                rect, confidence, error = self.job.get_nowait()
            except Empty:
                return None
            self.job = None
            probe = self.frames[-1]
            self.frames = []
            return self._confirm(now, probe, rect, confidence, error)
        if now < self.next_check or timestamp == self.last or image.isNull():
            return None
        self.last = timestamp
        self.frames.append(_thumbnail(image))
        self.next_check = now + .14
        if len(self.frames) == 3:
            if now >= self.anchor_until:
                self.anchor = None
            self.job = SimpleQueue()
            threading.Thread(target=_detect, name='match-camera', daemon=True,
                             args=(self.job, self.frames, _thumbnail(reference),
                                   self.inset_only, self.anchor)).start()
        return None

    def _confirm(self, now, probe, rect, confidence, error):
        confirmed, self.pending = autocrop.stable_change(self.current, self.pending, rect, confidence)
        if self.pending is not None:
            self.hint = '正在确认新位置…'
            self.anchor = None
            self.next_check = now + .35
            return None
        if rect is None or confidence < 2 / 3:
            self.misses += 1
            self.next_check = now + 1.
            # A confirmed background already bridges brief face occlusions.
            # If even that check fails, the old window may now show the game.
            if self.inset_only or self.misses >= 2 or self.hint:
                self.hint = error or '未找到摄像头，正在重试'
                self.anchor = None
            return None
        if confirmed is not None:
            self.current = confirmed
        self.misses = 0
        self.hint = ''
        self.next_check = now + 6.
        if self.inset_only and (confirmed is not None or self.anchor is None):
            self.anchor = self.current, autocrop.inset_background(probe, self.current)
            self.anchor_until = now + 20.
        return confirmed
