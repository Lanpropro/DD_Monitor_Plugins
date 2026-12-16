"""Grow the live player's refill target when its demuxer stops receiving media."""
from contextlib import ExitStack
import math

from .portable_playback import replace_instance


class AdaptiveBuffer:
    MAX_EXTRA = 4
    STABLE_SECONDS = 45

    def __init__(self, player):
        self.player = player
        self.core = player.player
        self._base = None
        self._extra = 0
        self._end = None
        self._idle_since = None
        self._last_stall = None
        self._played = False
        self._unavailable = False
        self._catchup = ExitStack()

    def tick(self, now):
        player = self.player
        if self._unavailable or player.player is not self.core or player._released:
            return
        if player.paused or any(player._prop(flag, False) for flag in
                                ('seeking', 'eof-reached', 'idle-active')):
            self._idle_since = self._end = None
            return
        buffering = player._prop('paused-for-cache', False)
        if not buffering and player.state == 'playing':
            self._played = True
        if not self._played:
            return
        state = player._prop('demuxer-cache-state') or {}
        end = state.get('cache-end')
        if not isinstance(end, (int, float)) or not math.isfinite(end):
            self._idle_since = self._end = None
            return
        if buffering:
            self._last_stall = now
            if self._idle_since is None or end != self._end:
                self._idle_since = now
            idle = now - self._idle_since
            if idle >= .5:
                extra = min(self.MAX_EXTRA, math.floor(idle * 2) / 2)
                if extra > self._extra:
                    self._increase(extra)
        else:
            self._idle_since = None
            if self._extra and now - self._last_stall >= self.STABLE_SECONDS:
                self.close()
        self._end = end

    def _increase(self, extra):
        try:
            if self._base is None:
                self._base = (self.core._get_property('options/cache-pause-wait'),
                              self.core._get_property('options/demuxer-max-bytes'))
                self.core.command('set', 'options/demuxer-max-bytes', max(self._base[1], 64 * 1024**2))
                # A running catch-up timer would otherwise consume the reserve as soon as it fills.
                set_speed = getattr(self.player, '_set_catchup_speed', None)
                if set_speed is not None:
                    replace_instance(self._catchup, self.player, '_set_catchup_speed',
                                     lambda speed: set_speed(min(speed, 1.0)))
                    set_speed(1.0)
            self.core.command('set', 'options/cache-pause-wait', self._base[0] + extra)
            self._extra = extra
        except (AttributeError, OSError, RuntimeError, SystemError, TypeError, ValueError):
            self.close()
            self._unavailable = True

    def close(self):
        base, self._base = self._base, None
        self._extra = 0
        self._catchup.close()
        if base is not None and not self.player._released and self.player.player is self.core:
            for name, value in zip(('cache-pause-wait', 'demuxer-max-bytes'), base):
                try:
                    self.core.command('set', 'options/' + name, value)
                except (AttributeError, OSError, RuntimeError, SystemError, TypeError, ValueError):
                    pass
