"""Measure the native reference using the same screenshots as its floating crops."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib import import_module
from inspect import signature
from math import isfinite
from time import monotonic

from PySide6.QtCore import QObject, QSignalBlocker, Qt

from .native_alignment_dialog import create_clock_dialog
from .native_alignment_recovery import NativeTimerRecovery
from .native_slowdown import NativeSlowdown
from .ordinary_alignment import open_countdown, update_countdown_buffer
from .match_presentation import allow_verified_offset


class NativeAlignment(QObject):
    def __init__(self, context, match, crops):
        super().__init__(match)
        self.context, self.match, self.crops = context, match, crops
        package = type(match).__module__.rsplit('.', 1)[0]
        self.media = import_module(f'{package}.media')
        self.engine = import_module(f'{package}.engine')
        self.clock = import_module(f'{package}.clock_dialog')
        self.capture = import_module(f'{package}.clock_capture')
        self.dialog = None
        self.auto_row = self.source = self.job = None
        self.wide_search = 'max_lag' in signature(self.engine.match_scenes).parameters
        self.samples = deque()
        self.previous = {}
        self.results = {}
        self.cursor = 0
        self.next_sample = self.next_search = 0.
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='f1-picture-match')
        self.recovery = NativeTimerRecovery(self, package)
        self.slowdown = NativeSlowdown(self)
        self.stock_controls = match._native_controls
        self.stock_clock = match.comparison_panel.open_clock
        self.stock_late_buffer = match._update_late_buffer
        match._update_late_buffer = self.update_late_buffer
        self.stock_auto = match._automatic_changed
        self.stock_confirm = match.confirm_alignment
        mode_toggle = import_module(f'{package}.panels').ConsoleModeToggle
        self.offset_lock = mode_toggle('锁定时间', 'offset_lock')
        self.offset_lock.setObjectName('F1OffsetLock')
        self.offset_lock.setSizePolicy(match.automatic.sizePolicy())
        self.offset_lock.toggled.connect(self.set_offset_lock)
        controls = match.automatic.parentWidget().layout()
        controls.insertWidget(controls.indexOf(match.automatic) + 1, self.offset_lock, 0, Qt.AlignVCenter)
        match._native_controls = self.update_controls
        match.comparison_panel.open_clock = self.open_clock
        match.confirm_alignment = self.confirm_alignment
        match.automatic.toggled.disconnect(self.stock_auto)
        match.automatic.toggled.connect(self.toggle)
        crops.alignment = self
        if match.native_main is not None:
            self.update_controls(match.native_main)
        else:
            self.sync_lock_controls()

    def close(self):
        self.slowdown.close()
        self.recovery.cancel()
        if self.dialog is not None:
            self.dialog.reject()
        self.crops.alignment = None
        self.match.automatic.toggled.disconnect(self.toggle)
        self.match.automatic.toggled.connect(self.stock_auto)
        self.match._native_controls = self.stock_controls
        self.match.comparison_panel.open_clock = self.stock_clock
        del self.match._update_late_buffer
        self.match.confirm_alignment = self.stock_confirm
        self.pool.shutdown(wait=False, cancel_futures=True)

    def clear_samples(self):
        self.samples.clear()
        self.previous.clear()
        self.results.clear()
        self.next_sample = self.next_search = 0.
        if self.job is not None:
            self.job[-1].cancel()
            self.job = None

    def update_controls(self, row):
        if self.source is not None and self.source[0] is not row:
            self.source = None
            self.clear_samples()
        if self.auto_row is not None:
            with QSignalBlocker(self.match.automatic):
                self.match.automatic.setChecked(False)
            if self.auto_row is not row:
                self.auto_row = None
                self.clear_samples()
        self.stock_controls(row)
        if row is not None:
            with QSignalBlocker(self.match.automatic):
                self.match.automatic.setChecked(row is self.auto_row)
            self.match.automatic.setEnabled(True)
            self.match.automatic.setToolTip('连续核对共同比赛画面并调整副路偏移。副路持续稍慢时，主路可降至 0.98 倍速积累缓冲')
            for participant in self.match.rows.values():
                participant.clock_button.setEnabled(True)
        self.sync_lock_controls()

    def toggle(self, enabled):
        if not enabled:
            self.slowdown.reset()
        if enabled and self.offset_lock.isChecked():
            with QSignalBlocker(self.match.automatic):
                self.match.automatic.setChecked(False)
        elif self.match.native_main is None or (not enabled and self.auto_row is None):
            self.stock_auto(enabled)
        else:
            self.auto_row = self.match.native_main if enabled else None
            self.clear_samples()
        self.sync_lock_controls()

    def sync_lock_controls(self):
        locked = self.offset_lock.isChecked()
        self.match.automatic.setEnabled(not locked)
        # Locking stops automatic alignment. Keep the checked box visible for unlocking.
        self.offset_lock.setVisible(locked or self.match.automatic.isChecked())
        self.offset_lock.setToolTip('取消勾选可解除锁定' if locked else '锁定当前主副路的时间偏移')

    def set_offset_lock(self, locked):
        match = self.match
        if locked and len(match.rows) < 2:
            with QSignalBlocker(self.offset_lock):
                self.offset_lock.setChecked(False)
            match.context.notify('请先添加主路和副路，再锁定偏移')
            return
        if locked:
            # The stock transition saves the offsets currently being played,
            # including any partially applied correction. Native uses the spinboxes.
            match.automatic.setChecked(False)
            if match.native_main is None and not match.alignment.manual_locked:
                match._save_delay_offsets(match.shifts())
            self.recovery.cancel()
            match.clock_recovery.cancel()
            for row in match.rows.values():
                row.awaiting_confirmation = False
                row.review_alignment = False
                row.join.hide()
                row.refresh_status()
            match.changed()
        self.sync_lock_controls()

    def confirm_alignment(self, room_id):
        if not self.offset_lock.isChecked():
            return self.stock_confirm(room_id)

    def source_identity(self):
        match, native = self.match, self.match.native_picture
        if not match.running or native.row is None or native.row is not match.native_main or native.player is None:
            return None
        return native.row, native.player, native.epoch

    def live_source(self):
        match, native = self.match, self.match.native_picture
        source = self.source_identity()
        if (source is None or not match.isVisible() or match.replay.active or native.row.paused
                or native.player.state != 'playing' or native.origin is None):
            return None
        return source

    def peers(self):
        match = self.match
        return {key: row.decoder.history for key, row in match.rows.items()
                if row is not match.native_main and row.decoder is not None and not row.paused
                and key not in match.independent_playback}

    def update_late_buffer(self, now, clock, shifts, ahead, capacity):
        if not update_countdown_buffer(self.match, now, clock, shifts, ahead, capacity):
            self.stock_late_buffer(now, clock, shifts, ahead, capacity)

    def open_clock(self):
        if self.match.native_main is None:
            return open_countdown(self)
        if self.dialog is not None:
            self.dialog.raise_()
            return
        if self.live_source() is None or not self.peers():
            self.match.context.notify('请先播放 IPTV 主画面和至少一路联动副画面，再使用赛事对时')
            return
        self.dialog = create_clock_dialog(self)
        self.restore_clock_mode(self.dialog)
        self.match.clock_dialog = self.dialog
        self.dialog.finished.connect(self.clock_closed)
        self.dialog.setAttribute(Qt.WA_DeleteOnClose)
        self.dialog.show()

    def restore_clock_mode(self, dialog):
        key = 'clock_alignment_mode'
        saved = self.context.setting(key)
        index = dialog.mode.findData(saved) if type(saved) is int else -1
        if index >= 0:
            dialog.mode.setCurrentIndex(index)

        def save(_result):
            mode = dialog.mode.currentData()
            if mode != self.context.setting(key):
                self.context.set_setting(key, mode)

        dialog.finished.connect(save)

    def clock_closed(self, _result):
        if self.match.clock_dialog is self.dialog:
            self.match.clock_dialog = None
        self.dialog = None

    def diagnostics(self):
        dialog = self.dialog
        return dict(active=self.auto_row is not None, native_slowdown=self.slowdown.active,
                    native_samples=len(self.samples), clock_recovery=self.recovery.phase,
                    peer_results=[self.results.get(key, dict(phase='waiting', cycles=0))
                                  for key in self.match.rows if self.match.rows[key] is not self.match.native_main],
                    clock_open=dialog is not None, clock_busy=bool(dialog and dialog.busy),
                    clock_can_apply=bool(dialog and dialog.apply.isEnabled()),
                    clock_frames=len(dialog.buffer) if dialog else 0, clock_status=dialog.status.text() if dialog else '',
                    clock_lanes=[dict(preview=lane.preview is not None, frames=len(lane.frames))
                                 for lane in dialog.lanes.values()] if dialog else [])

    def wants_frame(self, source, now):
        recovering = self.recovery.phase == 'sampling' and self.recovery.job is None
        if self.dialog is None and self.auto_row is None and not recovering:
            return False
        live = self.live_source()
        if self.source != live:
            self.clear_samples()
            self.source = live
        if live is None or source != live or now < self.next_sample:
            return False
        self.next_sample = now + (1 / 15 if self.dialog is not None or recovering else .5)
        return True

    def push_frame(self, source, low, high, origin, image):
        if (source != self.source or source != self.live_source() or low is None or high is None
                or origin is None or not all(map(isfinite, (low, high, origin))) or not 0 <= high - low <= .1
                or abs(self.match.native_picture.origin - origin) > .02):
            return
        # screenshot-raw carries no PTS. Its frame lies in this observed media
        # interval. Keep both ends for the clock/event transition calculation.
        lower = min(origin, self.match.native_picture.origin) + low
        upper = max(origin, self.match.native_picture.origin) + high
        stamp = (lower + upper) / 2
        if self.dialog is not None:
            self.dialog.add_frame(lower, upper, image)
        self.recovery.add_frame(lower, upper, image)
        if self.auto_row is not source[0]:
            return
        if self.samples:
            gap = stamp - self.samples[-1].time
            if gap < 0 or gap > 2:
                self.clear_samples()
            elif gap < .45:
                return
        small = image.scaled(256, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        signature, texture = self.media.fingerprint(small)
        feature = self.media.scene_feature(small, (0, 0, 1, 1)) if self.engine.np is not None else b''
        self.samples.append(self.engine.Sample(stamp, signature, texture, feature))
        history_seconds = self.match.alignment_search_seconds + 30 if self.wide_search else 60
        while self.samples and self.samples[0].time < stamp - history_seconds:
            self.samples.popleft()
        self.search(stamp)

    def search(self, stamp):
        peers = self.peers()
        if self.job is not None:
            source, key, history, future = self.job
            if not future.done():
                return
            self.job = None
            if source == self.source and peers.get(key) is history:
                self.result(key, history, future.result())
        if not peers or stamp < self.next_search or len(self.samples) < 16:
            return
        key = tuple(peers)[self.cursor % len(peers)]
        self.cursor += 1
        self.next_search = stamp + 2
        history = peers[key]
        # Fresh non-overlapping reference windows must agree before applying a
        # change. Search the peer's wider history to allow different feeds.
        previous = self.previous.get(key)
        if previous is not None and previous[0] is history and self.samples[-16].time <= previous[1]:
            return
        self.search_end = self.samples[-1].time
        if self.wide_search:
            future = self.pool.submit(self.match_history, list(self.samples), history.snapshots(),
                                      self.match.alignment_search_seconds)
        else:
            other = [sample for sample in history.snapshots() if abs(sample.time - stamp) <= 68]
            future = self.pool.submit(self.engine.match_scenes, list(self.samples)[-16:], other)
        self.job = self.source, key, history, future

    def match_history(self, reference, other, seconds):
        result = self.engine.match_scenes(reference, other, max_lag=seconds)
        if result.lag is not None:
            # Both timelines must supply new evidence even when the slower feed stalls.
            end = min(reference[-1].time, other[-1].time - result.lag)
            return replace(result, evidence_end=end)
        return result

    def result(self, key, history, result):
        match = self.match
        row = match.rows[key]
        phase = 'unmatched'
        if result.lag is None or result.confidence < .65:
            self.previous.pop(key, None)
            if result.reason == '正在收集比赛画面':
                phase = 'waiting'
            row.match_text = result.reason
        else:
            previous = self.previous.get(key)
            evidence = getattr(result, 'evidence_end', None)
            if (evidence is not None and previous is not None and previous[0] is history
                    and abs(previous[2] - result.lag) <= .3 and evidence < previous[1] + 8):
                return
            self.previous[key] = history, self.search_end if evidence is None else evidence, result.lag
            if previous is None or previous[0] is not history or abs(previous[2] - result.lag) > .3:
                phase = 'verifying'
                row.match_text = '发现共同比赛画面，正在用后续画面复核'
            else:
                bounds = history.bounds()
                target = match.native_picture.scene_time(monotonic()) + result.lag
                if bounds is None or not bounds[0] <= target <= bounds[1]:
                    phase = 'out_of_cache'
                    row.match_text = '共同画面超出副路缓存，暂时保留偏移'
                else:
                    value = round(self.delay_for(result.lag), row.delay.decimals())
                    if self.wide_search and abs(result.lag) <= match.alignment_search_seconds:
                        allow_verified_offset(row, match.native_main.room_id, value)
                    if row.delay.minimum() <= value <= row.delay.maximum():
                        phase = 'applied'
                        with QSignalBlocker(row.delay):
                            row.delay.setValue(value)
                        row.previous_delay = row.delay.value()
                        if getattr(row, 'verified_delay_bound', None):
                            match.changed()
                        row.match_text = '共同比赛画面已复核，副路偏移已更新（每半秒取样）'
                    else:
                        phase = 'out_of_range'
                        row.match_text = '共同画面偏移超出控件范围，暂时保留偏移'
        count = self.results.get(key, {}).get('cycles', 0)
        self.results[key] = dict(phase=phase, cycles=count + 1)
        row.refresh_status()

    def delay_for(self, relative_shift):
        # 2.1's native secondary target is main + native.delay - buffer - row.delay.
        return self.match.native_picture.delay - self.match.alignment.buffer_seconds - relative_shift
