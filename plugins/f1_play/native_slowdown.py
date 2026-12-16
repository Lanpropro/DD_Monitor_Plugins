"""Build headroom for a verified late commentary feed using the IPTV player's clock."""
from time import monotonic


class NativeSlowdown:
    def __init__(self, alignment):
        self.alignment = alignment
        self.match = alignment.match
        self.stock_clock = self.match._recover_clock
        self.match._recover_clock = self.recover_clock
        self.source = self.buffer = None
        self.active = False
        self.next_check = 0.

    def reset(self):
        if self.active:
            self.source[1].set_sync_slowdown(False)
            self.match.playback_rate = 1.
        self.source = self.buffer = None
        self.active = False
        self.next_check = 0.

    def close(self):
        self.reset()
        del self.match._recover_clock

    def recover_clock(self, clock, shifts):
        owner, match = self.alignment, self.match
        native = match.native_picture
        now = monotonic()
        source = owner.source_identity()
        room = getattr(match, 'watch_room', None)
        if (source is None or source != owner.source or owner.auto_row is not native.row
                or match.replay is not native.f1_replay or match.replay.active
                or match.replay.pending is not None or not native.advancing(now)
                or room and room.link and room.link.online
                or not callable(getattr(native.player, 'set_sync_slowdown', None))):
            self.reset()
            return self.stock_clock(clock, shifts)
        recovered = self.stock_clock(clock, shifts)
        if source != self.source or self.buffer.reserve_seconds != match.reserve_seconds:
            self.reset()
            self.source = source
            self.buffer = owner.engine.LateBuffer(match.reserve_seconds)
        if now >= self.next_check:
            self.next_check = now + .25
            scene = native.scene_time(now)
            ahead = max(0., now - scene - native.delay)
            ranges = match.replay.read_cache(now)
            capacity = next((ahead + native.position - start for start, end in ranges
                             if start <= native.position <= end), 0.)
            deficits = {}
            for key, history in owner.peers().items():
                sample = owner.previous.get(key)
                if (sample is None or sample[0] is not history or
                        owner.results.get(key, {}).get('phase') not in ('applied', 'out_of_cache')):
                    continue
                row = match.rows[key]
                if (now - row.decoder.last_frame_received > 3 or
                        not row.delay.minimum() <= owner.delay_for(sample[2]) <= row.delay.maximum()):
                    continue
                target = scene + sample[2]
                latest = history.bounds()
                if not latest:
                    continue
                bounds = latest if target >= latest[1] else history.bounds_at(target)
                if bounds and target >= bounds[0] and target > bounds[1] - match.reserve_seconds:
                    deficits[key] = target - bounds[1]
                    capacity = min(capacity, ahead + deficits[key] + bounds[1] - bounds[0])
            requested = self.buffer.update(now, ahead, capacity, deficits if capacity > 0 else {})
            applied = native.player.set_sync_slowdown(requested)
            self.active = requested and applied
        match.playback_rate = .98 if self.active else 1.
        return recovered
