"""Capture and history playback for one live tile."""
import time

from .adaptive_buffer import AdaptiveBuffer
from .capture import Capture
from .controls import ReplayControls


class RoomReplay:
    def __init__(self, plugin, room_id, tile):
        self.plugin = plugin
        self.room_id = room_id
        self.tile = tile
        self.capture = Capture(plugin.duration)
        self.lease = None
        self.view = None
        self.rate = 0
        self._pending = None
        self._window = None
        self._history_url = ''
        self._next_seek = 0
        self._pending_since = 0
        self._review_position = None
        self._retry_at = 0
        self._capturing = False
        self._adaptive = None

    @property
    def active(self):
        return self.lease is not None and self.lease.active

    def bind(self):
        context = self.plugin.context
        if not context.ffmpeg_executable():
            raise RuntimeError('找不到 FFmpeg')
        self.lease = context.begin_live_replay(self.tile, self._detached)
        if self.room_id in self.plugin.expanded:
            self._open_timeline()
            if self._review_position is not None:
                position, paused = self._review_position
                self._schedule(position, True, paused=paused)

    def update_budget(self, streams):
        self.capture.buffer.set_duration(self.plugin.duration, streams)

    def retarget(self, tile):
        if tile is not self.tile:
            if self.lease is not None:
                self.lease.close()
            self.tile = tile
            self._retry_at = 0

    def disable_adaptive_buffer(self):
        if self._adaptive is not None:
            self._adaptive.close()
            self._adaptive = None

    def close(self):
        try:
            if self.lease is not None:
                self.lease.close()
        finally:
            self.capture.close()
            self.plugin.discard(self)

    def _detached(self):
        self.disable_adaptive_buffer()
        self.capture.stop_input()
        self.capture.clear_history()
        self._pending = self._window = None
        self._history_url = ''
        self.lease = self.view = None
        self._capturing = False
        self._retry_at = 0

    def _recover_capture(self, now):
        if self.lease is not None and not self.active:
            self.lease.close()
        if now < self._retry_at or str(self.tile.room.get('room_id') or '') != self.room_id:
            return
        if not self.active and not (self.tile.room.get('live')
                                    and self.plugin.context.can_begin_tile_replay(self.tile)):
            return
        try:
            if not self.active:
                self.bind()
            self.capture.stop_input()
            self.lease.record(self.capture.start_from_player(self.plugin.context.start_ffmpeg))
            self._capturing = True
        except (OSError, RuntimeError, ValueError) as error:
            self._capturing = False
            self.capture.stop_input()
            if self._retry_at == 0 and self.lease is None:
                self.plugin.context.notify(f'无法开启内存回放：{error}', rooms=(self.tile.room,), kind='warning')
        self._retry_at = now + 2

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

    def _schedule(self, seconds, exact, *, refresh=False, paused=False):
        self._pending = (seconds, exact, refresh, paused)
        self._pending_since = time.monotonic()
        if exact:
            self._next_seek = 0

    def go_live(self):
        was_in_history = self._window is not None
        self._pending = self._window = None
        self._history_url = ''
        self._review_position = None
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
        target, exact, refresh, paused = self._pending
        start, end = parts[0][1], parts[-1][2]
        if exact and target >= end - .002:
            self.go_live()
            return
        target = min(max(target, start), end - .10)
        if (refresh or self._window is None or not (self._window[0] <= target < self._window[1] - .05)
                or self.capture.history_missed(self._history_url)):
            self._pending = (target, exact, False, paused)
            self._load_history(parts)
        relative = max(0, min(target - self._window[0], self._window[1] - self._window[0] - .10))
        if self.lease.seek(relative, exact=exact):
            self.lease.pause(paused or not exact)
            self._pending = None
            self._next_seek = now + .10
        elif now - self._pending_since > 8:
            self.go_live()

    def tick(self):
        now = time.monotonic()
        if not self.active or not self._capturing or self.capture.ended:
            self._recover_capture(now)
        if not self.active:
            return
        if self.plugin.adaptive_buffer:
            if self._adaptive is None:
                player = self.plugin.context.window.players.get(self.tile)
                if player is not None:
                    self._adaptive = AdaptiveBuffer(player)
            if self._adaptive is not None:
                self._adaptive.tick(now)
        if self.view is None:
            self.rate = self.capture.buffer.bitrate()
            return
        parts, self.rate, _ = self.capture.buffer.history()
        if not parts:
            return
        try:
            self._apply_seek(parts, now)
            window = self._window
            end = parts[-1][2]
            position = end
            if window is not None:
                timing = self.lease.position()
                elapsed = timing[0] if timing else None
                position = window[0] + (elapsed or 0)
                if elapsed is not None:
                    self._review_position = position, self.lease.paused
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
                self.lease.notice('回放播放中断，已返回直播。缓存仍可回看')
            self.go_live()
