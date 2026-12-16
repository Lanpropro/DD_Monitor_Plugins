"""Bind F1 telemetry to the playback position published by the Match Sync 2.1 workspace."""
from importlib import import_module
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel


class MatchTelemetry:
    def __init__(self, match, native_crops):
        self.match = match
        self.native_crops = native_crops
        package = type(match).__module__.rsplit('.', 1)[0]
        canvas = import_module(f'{package}.canvas')
        self.canvas = canvas.Canvas
        self.ocr_script = Path(canvas.__file__).with_name('clock_ocr.ps1')
        self.render_crops = match.render_floating_crops
        self.owner = None
        self.crop_previews = {}
        self.position = None
        self.epoch = 0
        self.clear()
        match.render_floating_crops = self.render

    def close(self):
        del self.match.render_floating_crops
        self.select(None)

    def create_selector(self):
        return self.canvas(selecting=True)

    def clear(self):
        self.sample = self.target = None
        self.next_sample = 0.
        self.epoch += 1

    def select(self, owner):
        if self.owner != owner:
            self.owner = owner
            self.position = None
            self.clear()

    def crop_shifts(self, clock, shifts):
        match = self.match
        adjusted = shifts
        reference = match.alignment.reference
        for key in tuple(self.crop_previews):
            if key not in match.floating_crops:
                del self.crop_previews[key]
        for key, group in match.floating_crops.items():
            row = match.rows.get(key)
            status = ''
            if (key != reference and key in shifts and row is not None and not row.paused
                    and not match.replay.active and not match.sync_waiting):
                last_frame = next((crop.frame_key for crop in group.values() if crop.frame_key is not None), None)
                preview, status = self.crop_preview(key, row.decoder, clock, shifts[key], last_frame)
                if preview is not None:
                    if adjusted is shifts:
                        adjusted = dict(shifts)
                    adjusted[key] = preview
            else:
                self.crop_previews.pop(key, None)
            for crop in group.values():
                badge = getattr(crop, 'f1_cache_badge', None)
                if status and badge is None:
                    badge = crop.f1_cache_badge = QLabel(crop)
                    badge.setAttribute(Qt.WA_TransparentForMouseEvents)
                    badge.setStyleSheet('color: white; background: rgba(12, 14, 18, 210);'
                                        'padding: 2px 6px; border-radius: 5px;')
                    badge.move(8, 8)
                if badge is not None and badge.text() != status:
                    badge.setText(status)
                    badge.adjustSize()
                    badge.setVisible(bool(status))
        return adjusted

    def crop_preview(self, key, decoder, clock, shift, last_frame):
        owner, previous = self.crop_previews.get(key, (None, None))
        if decoder is not None:
            history = decoder.history
            target = clock + shift
            bounds = history.bounds_at(target)
            margin = .25 if owner is history else 0.
            if bounds and bounds[0] <= target <= bounds[1] - margin:
                self.crop_previews.pop(key, None)
                return None, ''
            if owner is history:
                timestamp = clock + previous
                preview = history.bounds_at(timestamp)
                if preview and preview[0] <= timestamp <= preview[1] - .05:
                    return previous, '未同步预览'
            latest = history.bounds()
            tail = history.bounds_at(latest[1]) if latest is not None else None
            if tail and tail[1] - tail[0] >= .3:
                start, end = tail
                # Long HLS segments can arrive in bursts. Use the remainder
                # of the segment already playing before waiting for new data.
                if last_frame is not None and start <= last_frame <= end - .3:
                    preview = last_frame - clock
                    self.crop_previews[key] = history, preview
                    return preview, '未同步预览'
                fresh = monotonic() - decoder.last_frame_received <= 3
                if fresh and (last_frame is None or not start <= last_frame <= end):
                    headroom = min(self.match.safety_buffer.target, end - start - .05)
                    preview = end - headroom - clock
                    self.crop_previews[key] = history, preview
                    return preview, '未同步预览'
        self.crop_previews.pop(key, None)
        return None, '等待副路缓存'

    def render(self, clock, shifts):
        bridge = getattr(self.match, 'monitor_bridge', None)
        if bridge is not None and hasattr(bridge, 'presentation'):
            bridge.presentation = self.match.generation, monotonic(), clock, shifts
        self.render_crops(clock, self.crop_shifts(clock, shifts))
        self.native_crops.render()
        if self.owner is None:
            return
        key, decoder = self.owner
        match = self.match
        row = match.rows.get(key)
        if row is None or row.decoder is not decoder or key == match.main.currentData() or key not in shifts:
            self.select(None)
            return
        native = match.native_picture
        replay_position = getattr(match.replay, 'seek_revision', match.replay.delay)
        position = (match.generation, replay_position, key in match.independent_playback,
                    native.epoch if native.row is not None else None, decoder.history)
        if position != self.position:
            self.position = position
            self.clear()
        if row.paused:
            return
        now = monotonic()
        if now >= self.next_sample:
            self.target = clock + shifts[key]
            self.next_sample = now + .25
        if self.target is not None:
            # Exact requests use the reader's existing short snapshot lease.
            # Its normal byte limit and the workspace visibility budget still apply.
            frame = decoder.picture_at(self.target, exact=True)
            if frame is not None:
                self.sample = frame
                self.target = None
