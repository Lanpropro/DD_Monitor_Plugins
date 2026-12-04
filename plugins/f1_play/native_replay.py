"""Drive the store replay controls from the selected IPTV player's retained media."""
from bisect import bisect_right
from time import monotonic

from .native_replay_preview import NativeReplayPreview


class NativeReplay:
    """Use stock presentation history for the group and libmpv for the native picture."""

    def __init__(self, match):
        self.match = match
        self.native = match.native_picture
        self.preview = NativeReplayPreview(self)
        self.native.f1_replay = self
        self.release_player = self.native.release
        self.native.release = self.release
        self.native_controls = match._native_controls
        match._native_controls = self.refresh_controls
        self.timeline = self.owner = None
        self.playhead = self.pending = self.anchor = None
        self.restore_delay = self.recorded_origin = None
        self.chat_replay = False
        self.stock_rebuild_chat = match._rebuild_replay_chat
        match._rebuild_replay_chat = self.rebuild_chat
        self.seek_revision = 0
        self.cache = ()
        self.cache_read = float('-inf')
        self.update_audio = match.audio.update_snapshot
        match.audio.timer.timeout.disconnect(self.update_audio)
        match.audio.update_snapshot = self.update_snapshot
        match.audio.timer.timeout.connect(self.update_snapshot)

    def close(self):
        self.detach()
        self.preview.close()
        self.restore_delay = None
        del self.native.f1_replay
        self.native.release = self.release_player
        self.match._native_controls = self.native_controls
        del self.match._rebuild_replay_chat
        audio = self.match.audio
        audio.timer.timeout.disconnect(self.update_snapshot)
        del audio.update_snapshot
        audio.timer.timeout.connect(self.update_audio)

    def release(self):
        self.detach()
        self.restore_delay = None
        self.release_player()

    def refresh_controls(self, row):
        if not self.active or row is not self.native.row:
            return self.native_controls(row)
        # Stock 2.1 exits ordinary replay when an IPTV reference is selected.
        # Its periodic refresh of the same selector should keep native replay.
        self.match.replay = self.timeline
        try:
            self.native_controls(row)
        finally:
            self.match.replay = self

    def detach(self):
        if self.timeline is not None:
            self.preview.reset()
            self.timeline.live()
            self.timeline.states.clear()
            if self.match.replay is self:
                self.match.replay = self.timeline
        self.timeline = self.owner = None
        self.playhead = self.pending = self.anchor = None
        self.recorded_origin = None
        self.chat_replay = False
        self.cache = ()
        self.cache_read = float('-inf')

    @property
    def active(self):
        return self.playhead is not None and self.following_player

    @property
    def delay(self):
        if not self.active:
            return 0.
        target = self.pending[3] if self.pending is not None else self.playhead
        return max(.001, monotonic() - target)

    @property
    def seconds(self):
        return self.timeline.seconds

    @property
    def following_player(self):
        native = self.native
        return (self.anchor is not None and native.origin is not None and native.position is not None
                and self.owner == (native.player, native.epoch))

    def record_message(self, stamp, event):
        self.timeline.record_message(stamp, event)

    def messages_between(self, start, end):
        return self.timeline.messages_between(start, end)

    def rebuild_chat(self, stamp, live=False):
        if not live and self.active and self.pending is not None:
            # Store 2.1 seeks synchronously. mpv may still show the previous
            # frame or replace this request before it ever presents the target.
            return
        self.stock_rebuild_chat(stamp, live=live)

    def sample(self, clock):
        """Called just after the store samples actual PTS, before its live clock calibration."""
        native = self.native
        owner = native.player, native.epoch
        if self.owner != owner or self.match.replay is not self:
            self.detach()
            if native.player is None or native.row is not self.match.native_main or not self.match.running:
                return False
            self.owner, self.timeline = owner, self.match.replay
            self.timeline.states.clear()
            self.match.replay = self
            self.key = native.row.room_id
        if self.restore_delay is not None and native.position is not None and clock.confirmed:
            player, requested = self.restore_delay
            if native.player is not player or native.delay:
                self.restore_delay = None
            elif any(a <= native.position - requested <= b for a, b in self.read_cache(monotonic())):
                self.restore_delay = None
                native.row.delay.setValue(requested)
        if not self.following_player or native.position is None:
            return False
        now = monotonic()
        if self.pending is not None:
            target, old, issued, destination = self.pending
            elapsed = max(0., native.sampled_at - issued)
            error = native.position - target
            if (native.sampled_at <= issued or not -.35 <= error <= .35 + elapsed
                    or (abs(target - old) > .35 and abs(error) > abs(native.position - old))):
                if now - issued > 4. and native.player.state == 'playing':
                    if self.active:
                        self.match.return_live()
                    else:
                        self.reconnect()
                return True
            self.pending = None
            if destination is not None:
                shown = max(destination, self.stamp_at(native.origin + native.position + native.delay))
                moved = abs(shown - self.playhead) > .001
                self.playhead = self.cursor = shown
                if not self.chat_replay or moved:
                    self.stock_rebuild_chat(shown)
                    self.chat_replay = True
            if not self.active:
                clock.previous = native.position + native.delay, native.sampled_at, native.delay
                clock.last_linked_time = native.origin + clock.previous[0]
                clock.seek_distance = 0.
                self.anchor = None
                return True
        return self.active

    def live_scene(self, now):
        media, started = self.anchor
        return self.native.origin + media + max(0., now - started) - self.native.delay

    def observe(self, now, live_clock, shifts):
        native = self.native
        if native.origin is None or self.key not in shifts or (self.pending is not None and not self.active):
            return
        if self.recorded_origin is not None and abs(native.origin - self.recorded_origin) > 1.:
            self.timeline.states.clear()
            self.preview.reset()
        self.recorded_origin = native.origin
        # Store the compensated main coordinate. A main-only trim must not move
        # the historical commentary, and remains set across group seeks.
        compensated = dict(shifts)
        # The stock observation includes synchronized sound inputs only. Keep
        # targets for linked pictures which already have a displayed frame.
        for key, shift in self.match.rendered_shifts.items():
            row = self.match.rows.get(key)
            if row is not None and row.actual_position is not None and key not in self.match.independent_playback:
                compensated.setdefault(key, shift)
        compensated[self.key] += native.delay
        for key in self.match.independent_playback:
            row = self.match.rows[key]
            compensated[key] = compensated[self.key] - self.match.alignment.buffer_seconds - row.delay.value()
        self.timeline.observe(now, live_clock, compensated)

    def shifts_at(self, stamp):
        shifts = dict(self.timeline.shifts_at(stamp))
        if self.key in shifts:
            shifts[self.key] -= self.native.delay
        return shifts

    def read_cache(self, now):
        if self.native.player is None or self.owner != (self.native.player, self.native.epoch):
            return ()
        if now - self.cache_read >= .5:
            self.cache = self.native.player.cached_seek_ranges()
            self.cache_read = now
        return self.cache

    def media_at(self, stamp):
        return stamp + self.shifts_at(stamp)[self.key] - self.native.origin

    def stamp_at(self, scene):
        # Invert the same sampled, compensated scene clock. Historical pauses
        # may repeat a scene timestamp for multiple samples.
        states = self.timeline.states
        def coordinate(state):
            return state[0] + state[1][self.key]
        index = bisect_right(states, scene, key=coordinate)
        if not index:
            return states[0][0]
        before = states[index - 1]
        if index == len(states):
            return before[0] + scene - coordinate(before)
        after = states[index]
        fraction = (scene - coordinate(before)) / (coordinate(after) - coordinate(before))
        return before[0] + (after[0] - before[0]) * fraction

    def peer_histories(self):
        return {key: row.decoder.history for key, row in self.match.rows.items()
                if row.decoder is not None and not row.paused
                and (row.sync_state == '已同步' or row.actual_position is not None)
                and key not in self.match.independent_playback}

    def segment(self, stamp, shifts, cache, peers, bounds_cache=None):
        if self.key not in shifts or self.native.origin is None:
            return None
        media = stamp + shifts[self.key] - self.native.origin
        interval = next((index for index, (a, b) in enumerate(cache) if a <= media <= b), None)
        if interval is None:
            return None
        other = self.timeline._playable_segments(stamp, shifts, peers, bounds_cache) if peers else ()
        return None if other is None else (interval, *other)

    def retained_states(self, now, cache):
        oldest = now - self.seconds
        delay, origin, minimum = self.native.delay, self.native.origin, cache[0][0]
        for state in reversed(self.timeline.states):
            stamp, shifts = state
            if stamp < oldest or stamp + (shifts[self.key] - delay) - origin < minimum:
                break
            yield state

    def stored_segment(self, state, cache, peers, bounds_cache):
        stamp, shifts = state
        if self.native.delay:
            shifts = {**shifts, self.key: shifts[self.key] - self.native.delay}
        return self.segment(stamp, shifts, cache, peers, bounds_cache)

    def ranges(self, now):
        cache, peers = self.read_cache(now), self.peer_histories()
        if not cache or self.native.origin is None:
            return []
        intervals, bounds_cache = [], {}
        previous = None
        for state in self.retained_states(now, cache):
            stamp = state[0]
            segment = self.stored_segment(state, cache, peers, bounds_cache)
            if segment is not None:
                if previous != segment:
                    intervals.append([stamp, stamp])
                else:
                    intervals[-1][0] = stamp
            previous = segment
        return intervals

    def available(self, now, histories):
        cache, peers = self.read_cache(now), self.peer_histories()
        if not cache or self.native.origin is None:
            return None
        if any(getattr(h, 'previous', None) is not None or getattr(h, 'retained', ()) for h in peers.values()):
            # Some reconnections have overlapping timestamps. Preserve stock's
            # reverse scan and segment precedence when the same PTS occurs twice.
            ranges = self.ranges(now)
            return (ranges[-1][0], ranges[0][1]) if ranges else None
        # The bar needs the outer bounds only. Preserve the full scan's cutoff:
        # main offsets and sampled media time can jump inside the wall-time window.
        states = list(self.retained_states(now, cache))
        newer = {}
        for index, state in enumerate(states):
            if self.stored_segment(state, cache, peers, newer) is not None:
                older = {}
                for last in range(len(states) - 1, index, -1):
                    if self.stored_segment(states[last], cache, peers, older) is not None:
                        return states[last][0], state[0]
                return state[0], state[0]
        return None

    def valid(self, stamp, shifts, histories):
        if self.pending is not None:
            return True
        return self.segment(stamp, shifts, self.read_cache(monotonic()), self.peer_histories()) is not None

    def seek_target(self, stamp, now, histories):
        ranges = self.ranges(now)
        for lower, upper in reversed(ranges):
            if stamp <= upper:
                return max(lower, stamp)
        return ranges[0][1] if ranges else None

    def request_seek(self, target, now, destination=None):
        native = self.native
        if native.position is None or not native.player.seek_cached(target):
            self.cache_read = float('-inf')
            return False
        self.pending = target, native.position, now, destination
        self.seek_revision += 1
        return True

    def seek(self, stamp, now, histories):
        target = self.seek_target(stamp, now, histories)
        if target is None or not self.request_seek(self.media_at(target), now, target):
            return False
        if self.anchor is None:
            self.anchor = self.native.position + self.native.delay, now
        if not self.active:
            self.cursor = self.playhead = self.stamp_at(self.native.origin + self.native.position + self.native.delay)
        return True

    def advance_gap(self, stamp, now, histories):
        for lower, _ in reversed(self.ranges(now)):
            if lower > stamp and self.seek(lower, now, histories):
                return self.playhead
        return None

    def reconnect(self):
        # mpv can evict the old live position while playing its retained range.
        # Reopen only the selected native player to get a genuine live stream.
        paused, requested = self.native.row.paused, self.native.delay
        self.detach()
        self.match._reload_picture()
        if requested and self.native.player is not None:
            self.restore_delay = self.native.player, requested
        if paused and self.native.row is not None:
            self.native.row.paused = True
            self.match.sync_picture()

    def live(self):
        if not self.active:
            return
        now = monotonic()
        target = self.live_scene(now) - self.native.origin
        self.playhead = self.cursor = None
        self.chat_replay = False
        if not self.request_seek(target, now):
            self.reconnect()

    def presentation(self, live_clock, shifts, now=None):
        if not self.active:
            return live_clock, shifts
        native = self.native
        if self.pending is None:
            now = monotonic() if now is None else now
            elapsed = min(.1, max(0., now - native.sampled_at)) if native.advancing(now) else 0.
            scene = native.origin + native.position + native.delay + elapsed
            self.playhead = max(self.playhead, self.stamp_at(scene))
        shown = self.shifts_at(self.playhead)
        for key in self.match.independent_playback:
            if key in shifts:
                shown[key] = live_clock + shifts[key] - self.playhead
        return self.playhead, shown

    def update_snapshot(self):
        audio = self.match.audio
        if not self.following_player:
            return self.update_audio()
        # The stock replay branch replaces every input with historical PCM.
        # Keep independent streams on the same anchor used in normal playback,
        # including when the native reference is paused or waiting for a seek.
        now, clock = monotonic(), audio.clock()
        held = self.pending is not None or not self.native.advancing(now)
        if not held:
            shown, offsets = self.presentation(clock, self.match.shifts(), now)
            audio.replay_offset = shown - clock
            following = self.shifts_at(shown + .05)
        inputs = []
        for key, row in self.match.rows.items():
            audible, channel, volume = row.audio_controls
            if row.decoder is None or not audible or row.paused:
                continue
            if key in self.match.independent_playback:
                position, rate = self.match.independent_playback[key], 1.
            elif not held and key in offsets:
                position = offsets[key] + audio.replay_offset
                change = following.get(key, offsets[key]) - offsets[key]
                rate = 1. + change / .05 if abs(change) < .1 else 1.
            else:
                continue
            inputs.append((row.decoder.history, position, rate, channel, volume))
        audio.snapshot = 1., tuple(inputs)

    def state(self):
        native = self.native
        now = monotonic()
        attached = (self.match.replay is self and native.player is not None
                    and self.owner == (native.player, native.epoch))
        ranges = self.ranges(now) if attached else []
        return dict(available=any(end - start >= .5 for start, end in ranges),
                    active=self.active and attached, paused=bool(native.row and native.row.paused),
                    seek_pending=self.pending is not None and attached,
                    restoring_delay=self.restore_delay[1] if self.restore_delay is not None else None,
                    cache_ranges=self.cache if attached else (), ranges=ranges, position=native.position,
                    preview=self.preview.state(),
                    cursor=self.playhead if attached else None,
                    live_target=self.live_scene(now) - native.origin if attached and self.anchor else None)
