"""Use the stock clock lanes and OCR with an interval-timed native reference."""
from collections import deque
from threading import Thread
from time import monotonic

from PySide6.QtCore import Qt, QTimer


def create_clock_dialog(owner):
    class NativeClockDialog(NativeClockControls, owner.clock.ClockDialog):
        pass
    return NativeClockDialog(owner)


class NativeClockControls:
    def __init__(self, owner):
        self.owner = owner
        self.buffer = deque(maxlen=210)
        self.full_frame = self.capture_region = self.sample_bounds = None
        self.source = owner.live_source()
        self.sample_revision = 0
        self.paused = False
        super().__init__(owner.match)
        # The native row has no Match Sync decoder. Add its lane locally to
        # this dialog without substituting a decoder on the live workspace.
        body = self.scroll.widget()
        for key in tuple(self.lanes):
            if key not in owner.peers():
                self.lanes.pop(key).deleteLater()
        lane = owner.clock.ClockLane(self, self.reference, self.source[0], body)
        body.layout().insertWidget(0, lane)
        self.lanes = {self.reference: lane, **self.lanes}
        self.viewer.automatic.toggled.connect(self.timer_control_changed)
        for key in self.lanes:
            if key != self.reference:
                self.viewer.rows[key].delay.valueChanged.connect(self.timer_control_changed)
        self.mode_changed()

    def current_preview(self, key):
        return self.full_frame if key == self.reference else super().current_preview(key)

    def add_frame(self, low, high, image):
        region = self.lanes[self.reference].region
        identity = region, self.mode.currentData()
        if self.capture_region != identity:
            self.buffer.clear()
            self.capture_region = identity
        stamp = (low + high) / 2
        if self.buffer:
            last = self.buffer[-1]
            if stamp < last[0] or (not self.is_event_mode() and stamp - last[0] > .25):
                self.buffer.clear()
            elif stamp - last[0] < (.12 if self.is_event_mode() else .05):
                return
        preview = image.scaled(960, 540, Qt.KeepAspectRatio, Qt.FastTransformation)
        self.full_frame = stamp, preview
        if region:
            x, y, w, h = region
            width, height = preview.width(), preview.height()
            preview = preview.copy(round(x * width), round(y * height), max(1, round(w * width)), max(1, round(h * height)))
        thumb = preview.scaled(320, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.buffer.append((stamp, low, high, thumb))
        while self.buffer and stamp - self.buffer[0][0] > (26 if self.is_event_mode() else 2.5):
            self.buffer.popleft()

    def timer_control_changed(self, *_args):
        # NativeAlignment blocks spinbox signals for automatic corrections.
        # A user edit or a change of alignment mode still retires the timer sample.
        if not self.is_event_mode():
            self.sample_revision += 1

    def token(self):
        source = self.owner.source_identity()
        peers = self.owner.peers()
        if (source != self.source or self.viewer.replay.active or self.source[0].paused
                or any(key not in peers for key in self.lanes if key != self.reference)):
            raise ValueError('主副路、回看或独立播放状态已变化，请重新打开对时窗口')
        peer_keys = tuple(key for key in self.lanes if key != self.reference)
        auto_timer = not self.is_event_mode() and self.owner.auto_row is self.source[0]
        trims = None if auto_timer else tuple(self.viewer.rows[key].delay.value() for key in peer_keys)
        return (source, self.sample_revision, self.viewer.generation, self.viewer.native_picture.delay,
                self.mode.currentData(), trims, tuple((key, peers[key]) for key in peer_keys))

    def validate_token(self, token):
        if token != self.token():
            raise ValueError('来源、对齐模式或手动偏移已变化，请重新采样')

    def validate_sample(self):
        if self.sample_token is None:
            raise ValueError(getattr(self, 'sample_error', '') or '请先采样赛事画面')
        self.validate_token(self.sample_token)

    def check_session(self):
        if self.owner.source_identity() != self.source:
            self.reject()
            return
        paused = self.viewer.replay.active or any(self.viewer.rows[key].paused for key in self.lanes if key in self.viewer.rows)
        if paused and not self.paused:
            self.sample_revision += 1
            self.buffer.clear()
            self.full_frame = None
            self.clear_bands()
            self.status.setText('暂停或回看期间不能核对赛事时间，返回直播后请重新采样')
        self.paused = paused
        super().check_session()

    def start_job(self, *, preview, sample_event=False):
        if self.busy or self.cancelled.is_set():
            return
        self.invalidate()
        try:
            token = self.token()
            if not preview and not self.is_event_mode() and any(not lane.region for lane in self.lanes.values()):
                raise ValueError('请先分别框选各路游戏计时器')
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.set_busy(True)
        event = self.is_event_mode() and not preview
        self.status.setText('正在采集事件后的画面，点击前可用范围取决于本次开窗已积累的画面。' if event
                            else '正在采集已播放画面及其媒体时间范围…')
        deadline = monotonic() + (10 if event else 3)

        def collect():
            if self.cancelled.is_set():
                return
            try:
                self.validate_token(token)
                if self.owner.live_source() is None:
                    if monotonic() >= deadline:
                        raise ValueError('主画面仍在缓冲或停顿，恢复后可在本窗口重新采样')
                    QTimer.singleShot(100, self, collect)
                    return
                anchor = self.event_anchors.get(self.reference) if event else None
                if event and anchor is None:
                    raise ValueError('请先获取画面并标记事件')
                ready = (self.full_frame is not None if preview else
                         bool(self.buffer and self.buffer[-1][0] >= anchor + 10) if event else
                         len(self.buffer) >= 12 and self.buffer[-1][0] - self.buffer[0][0] >= 1.45)
                if not ready and monotonic() < deadline:
                    QTimer.singleShot(80, self, collect)
                    return
                if not self.buffer:
                    raise ValueError('未取得时间范围可靠的 IPTV 画面，请在稳定播放时重试')
                middle = anchor if event else self.buffer[-1][0]
                selected = [item for item in self.buffer if (middle - (15 if event else 1.5) <= item[0]
                                                              <= middle + (10 if event else 0))]
                frames = ([self.full_frame] if preview else self.owner.capture.checked_frames(
                    [(item[0], item[3]) for item in selected], event))
                self.sample_bounds = {item[0]: (item[1], item[2]) for item in selected}
                self.read_peers(token, frames, middle, preview, event, sample_event)
            except ValueError as error:
                self.set_busy(False)
                self.status.setText(str(error))

        collect()

    def read_peers(self, token, frames, anchor, preview, event, sample_event):
        clock = self.owner.clock
        shifts = dict(self.viewer.shifts())
        anchors = {key: self.event_anchors[key] if event else anchor + shifts[key] - shifts[self.reference]
                   for key in self.lanes}
        queries = [(key, history, anchors[key], self.lanes[key].region or (0, 0, 1, 1), self.current_preview(key))
                   for key, history in self.owner.peers().items() if key in self.lanes]
        cancelled = self.cancelled
        bridge = self.bridge = clock.ClockResult()
        reference = self.reference

        def work():
            bands = {reference: frames}
            try:
                for key, history, stamp, region, shown in queries:
                    if cancelled.is_set():
                        return
                    if event:
                        bands[key] = clock.capture_event_band(history, stamp, region, cancelled, deadline=monotonic())
                    elif preview and shown is not None:
                        bands[key] = [shown]
                    else:
                        bands[key] = clock.capture_band(history, stamp, region, cancelled, preview=preview)
                readings, note = ({}, '') if preview or event else clock.recognize_bands(bands, cancelled)
                result = bands, readings, note
            except Exception as error:
                result = None, {}, str(error) if isinstance(error, ValueError) else '取帧或识别失败，请重新采样'
            if not cancelled.is_set():
                bridge.finished.emit(result)

        def ready(result):
            if cancelled.is_set():
                return
            self.set_busy(False)
            bands, readings, note = result
            try:
                self.validate_token(token)
                if bands is None:
                    raise ValueError(note)
                if preview:
                    for key, items in bands.items():
                        self.lanes[key].set_preview(items[-1])
                    self.status.setText('已获取画面。请选择两路相同的比赛计时器或赛事变化。')
                    if sample_event and self.is_event_mode():
                        self.pin_event()
                        self.start_job(preview=False)
                else:
                    self.sample_token, self.sample_keys = token, self.selected_keys()
                    self.sample_shifts, self.anchors = shifts, anchors
                    for key, items in bands.items():
                        self.lanes[key].set_band(items, readings.get(key, []), self.mode.currentData())
                    self.jump.setEnabled(event)
                    self.status.setText(note or '核对同一赛事变化或计时器翻秒后，再计算偏移。')
            except ValueError as error:
                self.status.setText(str(error))

        bridge.finished.connect(ready)
        Thread(target=work, name='f1-clock-sample', daemon=True).start()

    def calculate_proposal(self):
        self.invalidate()
        try:
            self.validate_sample()
            clock = self.owner.clock
            readings = {}
            for key, lane in self.lanes.items():
                times = [stamp for stamp, _image in lane.frames]
                index = lane.strip.currentRow()
                if not 0 < index < len(times):
                    raise ValueError('请分别选择同一赛事变化或首次翻秒后的画面')
                if key == self.reference:
                    # The last old frame could be as early as its lower bound;
                    # the first new frame as late as its upper bound.
                    times[index-1] = self.sample_bounds[times[index-1]][0]
                    times[index] = self.sample_bounds[times[index]][1]
                if self.is_event_mode():
                    readings[key] = times[index-1], times[index]
                else:
                    value = clock.parse_clock(lane.first.text())
                    if value is None:
                        raise ValueError('请填写各路第一帧的计时器读数')
                    readings[key] = clock.ClockReading(value, tuple(times), index, self.anchors[key])
            if self.is_event_mode():
                shifts, errors = clock.calculate_event_offsets(readings, self.sample_shifts, self.reference)
            else:
                shifts, errors = clock.calculate_offsets(readings, self.sample_shifts, self.reference, self.mode.currentData())
            # Preserve the measured relative offsets as the main clock advances.
            # Applying the proposal adjusts peers without seeking the native player.
            values = {key: self.owner.delay_for(shifts[key] - shifts[self.reference]) for key in readings if key != self.reference}
            for key, value in values.items():
                box = self.viewer.rows[key].delay
                if not box.minimum() <= value <= box.maximum():
                    raise ValueError('建议偏移超出当前范围，请确认各路为同一赛事')
                self.lanes[key].status.setText(f'建议副路偏移 {value:+.2f}s，采样边界误差约 ±{errors[key]:.2f}s')
            self.proposal = values
            self.reviewed_readings = readings
            self.status.setText('请核对各路建议和误差，再确认应用。')
            self.apply.setEnabled(True)
        except ValueError as error:
            self.status.setText(str(error))

    def apply_proposal(self):
        try:
            self.validate_sample()
        except ValueError as error:
            self.invalidate()
            self.status.setText(str(error))
            return
        if self.proposal:
            self.viewer.automatic.setChecked(False)
            for key, value in self.proposal.items():
                row = self.viewer.rows[key]
                row.delay.setValue(value)
                row.user_confirmed = True
                row.match_text = '赛事偏移已核对，手动锁定'
                row.refresh_status()
            self.viewer.alignment.manual_locked = True
            if self.is_event_mode():
                self.owner.recovery.cancel()
            else:
                self.owner.recovery.arm(self.reviewed_readings,
                                        {key: lane.region for key, lane in self.lanes.items()}, self.mode.currentData())
            self.viewer.compare.setChecked(True)
            self.viewer.show_comparison(next(iter(self.proposal)))
            self.viewer.changed()
            self.accept()
