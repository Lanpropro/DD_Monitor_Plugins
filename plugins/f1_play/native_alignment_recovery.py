"""Recheck a human-reviewed native timer lock against new media after a reconnect."""
from collections import deque
from importlib import import_module
from threading import Event
from time import monotonic

from PySide6.QtCore import QTimer, Qt


class NativeTimerRecovery:
    def __init__(self, owner, package):
        self.owner = owner
        self.stock = import_module(f'{package}.clock_recovery')
        self.timer = QTimer(owner, interval=500)
        self.timer.timeout.connect(self.tick)
        self.frames = deque(maxlen=32)
        self.cancelled = Event()
        self.phase = 'idle'
        self.job = self.first = self.reference_row = None

    def cancel(self):
        self.timer.stop()
        self.cancelled.set()
        if self.job is not None:
            self.job.cancel()
        self.job = self.first = self.reference_row = self.identity = None
        self.rows = self.readings = self.regions = None
        self.frames.clear()
        self.phase = 'idle'

    def arm(self, readings, regions, direction):
        self.cancel()
        m = self.owner.match
        self.reference_row = m.native_main
        self.reference = self.reference_row.room_id
        self.rows = {key: m.rows[key] for key in readings}
        self.delays = {key: row.delay.value() for key, row in self.rows.items()}
        self.direction, self.readings, self.regions = direction, dict(readings), dict(regions)
        self.identity = self.sources()
        self.phase = 'armed'
        self.timer.start()

    def sources(self):
        native = self.owner.match.native_picture
        return (native.player, native.epoch,
                tuple((key, row.decoder.history if row.decoder is not None else None)
                      for key, row in self.rows.items() if key != self.reference))

    def report(self, phase, message):
        self.phase = phase
        for key, row in self.rows.items():
            if key != self.reference:
                row.match_text = message
                row.refresh_status()
        if phase in ('review', 'verified'):
            self.owner.match.context.notify(message)

    def tick(self):
        if self.reference_row is None:
            return
        m = self.owner.match
        if (not m.running or m.native_main is not self.reference_row or not m.alignment.manual_locked
                or self.owner.auto_row is not None or any(m.rows.get(key) is not row or key in m.independent_playback
                    or row.delay.value() != self.delays[key] for key, row in self.rows.items())):
            self.cancel()
            return
        if self.owner.live_source() is None or self.owner.dialog is not None or any(row.paused for row in self.rows.values()):
            return
        identity = self.sources()
        if any(h is None for _, h in identity[2]):
            return
        now = monotonic()
        if self.identity != identity:
            self.cancelled.set()
            self.cancelled = Event()
            if self.job is not None:
                self.job.cancel()
            self.job = self.first = None
            self.frames.clear()
            self.identity = identity
            self.deadline = now + 60
            self.report('sampling', '来源已重连，正在复核锁定的计时器偏移')
        if self.phase != 'sampling':
            return
        if now >= self.deadline:
            self.cancelled.set()
            self.report('review', '重连后没有足够的连续计时器读数，请重新确认；已保留手动偏移')
            return
        if self.job is not None:
            if not self.job.done():
                return
            job, self.job = self.job, None
            try:
                self.verify(job.result())
            except ValueError as error:
                self.report('review', f'{error}；已保留手动偏移')
            return
        if len(self.frames) < 12 or self.frames[-1][0] - self.frames[0][0] < 1.45:
            return
        anchor = self.frames[-1][0]
        if self.first and self.frames[0][0] <= self.first[self.reference].times[-1]:
            return
        shifts = m.shifts()
        anchors = {key: anchor + shifts[key] - shifts[self.reference] for key in self.rows}
        queries = []
        for key, history in identity[2]:
            stamp = anchors[key]
            if history.segment_at(stamp) is not history or history.segment_at(stamp - 1.5) is not history:
                return
            queries.append((key, history, stamp, self.regions[key]))
        self.job = self.owner.pool.submit(self.read, self.reference, tuple(self.frames), queries, anchors,
                                          self.direction, self.cancelled)
        self.frames.clear()

    def add_frame(self, low, high, image):
        if self.phase != 'sampling' or self.job is not None or self.owner.dialog is not None:
            return
        stamp = (low + high) / 2
        if self.frames and (stamp <= self.frames[-1][0] or stamp - self.frames[-1][0] > .25):
            self.frames.clear()
        x, y, w, h = self.regions[self.reference]
        width, height = image.width(), image.height()
        part = image.copy(round(x * width), round(y * height), max(1, round(w * width)), max(1, round(h * height)))
        self.frames.append((stamp, low, high, part.scaled(320, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
        while self.frames and stamp - self.frames[0][0] > 1.55:
            self.frames.popleft()

    def read(self, reference, frames, queries, anchors, direction, cancelled):
        clock = self.owner.clock
        try:
            bands = {reference: [(stamp, image) for stamp, _, _, image in frames]}
            for key, history, anchor, region in queries:
                bands[key] = clock.capture_band(history, anchor, region, cancelled)
            values, note = clock.recognize_bands(bands, cancelled)
            if note or cancelled.is_set():
                return None
            readings = self.stock.read_clocks(bands, values, anchors, direction)
            native = readings[reference]
            index = native.transition
            times = list(native.times)
            times[index-1], times[index] = frames[index-1][1], frames[index][2]
            readings[reference] = clock.ClockReading(native.first_second, tuple(times), index, native.anchor)
            return readings
        except (OSError, RuntimeError, ValueError):
            return None

    def verify(self, readings):
        if not readings:
            self.first = None
            return
        self.stock.verify_progress(self.readings, readings, self.direction)
        if self.first is None:
            self.first = readings
            return
        shifts = self.owner.match.shifts()
        self.stock.verify_repeat(self.first, readings, self.direction, shifts, self.reference)
        desired, errors = self.owner.clock.calculate_offsets(readings, shifts, self.reference, self.direction)
        if any(abs((desired[key] - desired[self.reference]) - (shifts[key] - shifts[self.reference])) > errors[key]
               for key in readings if key != self.reference):
            raise ValueError('重连后的比赛时间与锁定偏移不符，请重新确认')
        self.readings = readings
        self.frames.clear()
        self.report('verified', '重连后两次计时器读数与已锁偏移相符，已保留原值')
