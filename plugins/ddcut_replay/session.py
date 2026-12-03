"""Capture and history playback for one live tile."""
import time

from .capture import Capture
from .controls import ReplayControls


class RoomReplay:
    def __init__(self, plugin, room_id, tile):
        self.plugin = plugin
        self.room_id = room_id
        self.tile = tile
        self.capture = None
        self.lease = None
        self.view = None
        self.rate = 0
        self._pending = None
        self._window = None
        self._history_url = ''
        self._next_seek = 0
        self._pending_since = 0

    @property
    def active(self):
        return self.lease is not None and self.lease.active

    def start(self, streams):
        context = self.plugin.context
        if not context.ffmpeg_executable():
            raise RuntimeError('找不到 FFmpeg')
        self.lease = context.begin_live_replay(self.tile, self._detached)
        self.capture = Capture(self.plugin.duration)
        self.update_budget(streams)
        self.lease.record(self.capture.start_from_player(context.start_ffmpeg))
        if self.room_id in self.plugin.expanded:
            self._open_timeline()

    def update_budget(self, streams):
        if self.capture is not None:
            self.capture.buffer.set_duration(self.plugin.duration, streams)

    def close(self):
        if self.lease is not None:
            self.lease.close()
        else:
            self._detached()

    def _detached(self):
        capture, self.capture = self.capture, None
        self.lease = self.view = None
        if capture is not None:
            capture.close()
        self.plugin.discard(self)

    def toggle_review(self):
        if self.view is not None:
            self.plugin.expanded.discard(self.room_id)
            self.go_live()
            self.view = None
            self.lease.detach_controls()
        else:
            self.plugin.expanded.add(self.room_id)
            self._open_timeline()
            self.tick()

    def _open_timeline(self):
        self.view = ReplayControls(self)
        self.lease.attach_controls(self.view)

    def save_replay(self):
        self.plugin.save_replay(self)

    def drag(self, milliseconds):
        self._schedule(milliseconds / 1000, False)

    def seek(self, milliseconds):
        self._schedule(milliseconds / 1000, True)

    def _schedule(self, seconds, exact, *, refresh=False):
        self._pending = (seconds, exact, refresh)
        self._pending_since = time.monotonic()
        if exact:
            self._next_seek = 0

    def go_live(self):
        was_in_history = self._window is not None
        self._pending = self._window = None
        self._history_url = ''
        if was_in_history and self.active and self.capture is not None:
            self.lease.return_live()
            self.capture.clear_history()

    def _load_history(self, parts):
        url, duration = self.capture.snapshot(parts)
        self._window = (parts[0][1], parts[0][1] + duration)
        self._history_url = url
        self.lease.play(url)
        self.lease.pause(True)

    def _apply_seek(self, parts, now):
        if self._pending is None or now < self._next_seek:
            return
        target, exact, refresh = self._pending
        start, end = parts[0][1], parts[-1][2]
        if exact and target >= end - .002:
            self.go_live()
            return
        target = min(max(target, start), end - .10)
        if (refresh or self._window is None or not (self._window[0] <= target < self._window[1] - .05)
                or self.capture.history_missed(self._history_url)):
            self._pending = (target, exact, False)
            self._load_history(parts)
        relative = max(0, min(target - self._window[0], self._window[1] - self._window[0] - .10))
        if self.lease.seek(relative, exact=exact):
            self.lease.pause(not exact)
            self._pending = None
            self._next_seek = now + .10
        elif now - self._pending_since > 8:
            self.go_live()

    def tick(self):
        if not self.active:
            self.close()
            return
        if self.capture.ended:
            self.lease.notice('内存回放采集已结束，正在恢复直播')
            self.close()
            return
        if self.view is None:
            self.rate = self.capture.buffer.bitrate()
            return
        parts, self.rate, _ = self.capture.buffer.history()
        if not parts:
            return
        now = time.monotonic()
        try:
            self._apply_seek(parts, now)
            window = self._window
            end = parts[-1][2]
            position = end
            if window is not None:
                timing = self.lease.position()
                elapsed = timing[0] if timing else None
                position = window[0] + (elapsed or 0)
                if self._pending is None and not self.view.timeline.isSliderDown() and not self.lease.paused:
                    if self.capture.history_missed(self._history_url):
                        self._schedule(max(position, parts[0][1]), True, refresh=True)
                    elif elapsed is not None and position >= window[1] - .25:
                        if end - window[1] > 3:
                            self._schedule(position, True, refresh=True)
                        else:
                            self.go_live()
            self.view.update_window(round(parts[0][1] * 1000), round(end * 1000),
                                    round(position * 1000), self._window is not None, saving=self.plugin.saving)
        except (OSError, RuntimeError, ValueError):
            if self.lease is not None:
                self.lease.notice('内存回放连接已中断，正在恢复直播')
            self.close()
