"""Use Match Sync 2.1 presentation for ordinary sources in the F1 workspace."""
from importlib import import_module
from math import isfinite
from time import monotonic

from PySide6.QtCore import QObject, QSignalBlocker


LONG_SECONDARY_DELAY = 300


def manual_maximum(row, reference):
    platform = getattr(row, 'platform', None)
    extended = getattr(platform, 'kind', None) in ('bili', 'bilibili', 'qie') or (
        platform is None and row.room_id.isdecimal())
    return LONG_SECONDARY_DELAY if extended and row.room_id != reference else 60


def allow_verified_offset(row, reference, value):
    """Let this specific source/reference pair represent a verified playback adjustment."""
    if row.room_id == reference or not isfinite(value):
        return
    control = row.delay
    value = round(value, control.decimals())
    maximum = manual_maximum(row, reference)
    row.verified_delay_bound = [reference, value] if not -60 <= value <= maximum else None
    limits = min(-60, value), max(maximum, value)
    if (control.minimum(), control.maximum()) != limits:
        with QSignalBlocker(control):
            control.setRange(*limits)


class NativePresentationClock:
    """Map presented IPTV media time into the secondary decoders' monotonic time domain."""
    def __init__(self, native):
        self.native = native
        self.read_position = native.observe
        self.presented_time = native.scene_time
        self.owner = self.previous = None
        self.last_linked_time = None
        self.confirmed = False
        self.seek_distance = 0.
        native.observe = self.observe
        native.scene_time = self.scene_time

    def scene_time(self, now):
        native = self.native
        replay = getattr(native, 'f1_replay', None)
        if replay is not None and replay.following_player:
            return replay.live_scene(now) if replay.active else native.origin + native.position
        if self.owner != (id(native.player), native.epoch) or self.previous is None:
            return self.presented_time(now)
        if self.seek_distance:
            # A cached seek can return before libmpv's first frame at the
            # requested position. Do not present the old PTS with the new delay.
            linked = native.origin + self.previous[0]
        else:
            linked = self.presented_time(now) + native.delay
        # The stock clock extrapolates between polls. If libmpv repeats its
        # PTS, polling resets that extrapolation; hold the last published instant
        # until a newer frame catches up. A deliberate main-only seek is still
        # reflected by subtracting its delay after the linked clock is bounded.
        self.last_linked_time = linked if self.last_linked_time is None else max(self.last_linked_time, linked)
        return self.last_linked_time - native.delay

    def observe(self):
        native = self.native
        self.read_position()
        owner = id(native.player), native.epoch
        if owner != self.owner:
            self.owner, self.previous = owner, None
            self.last_linked_time = None
            self.confirmed = False
            self.seek_distance = 0.
        replay = getattr(native, 'f1_replay', None)
        if replay is not None and replay.sample(self):
            return
        if native.player is None or native.position is None:
            return
        stamp = native.sampled_at
        # change_delay moves the main picture alone. The compensated media
        # coordinate should be continuous through that intentional cached seek.
        media = native.position + native.delay
        if self.previous is not None:
            previous, observed, delay = self.previous
            if native.delay != delay:
                self.seek_expected, self.seek_sampled = previous, stamp
                self.seek_distance += native.delay - delay
                self.previous = previous, observed, native.delay
            if self.seek_distance:
                # A pending seek can briefly report the old position. Wait for
                # an actual advancing sample on the new timeline before anchoring.
                if native.advancing(stamp):
                    self.seek_expected += max(0., stamp - self.seek_sampled)
                self.seek_sampled = stamp
                error = media - self.seek_expected
                if (native.progress_at != stamp or abs(error) > abs(error - self.seek_distance)
                        or abs(media-previous) > max(0., stamp-observed) + .5):
                    return
                self.seek_distance = 0.
            if stamp == observed:
                return
        if native.row.paused:
            return
        if not self.confirmed:
            if self.previous is not None and media == previous:
                return
            # HLS can initially report zero, then start at a nonzero playlist
            # PTS. Anchor once libmpv actually advances in the playing state.
            native.origin = stamp - media
            self.confirmed = native.progress_at == stamp and native.advancing(stamp)
        elif self.previous is not None and media < previous - 1.:
            # A backwards source PTS reset within a connection should continue
            # from the last presented instant, retaining any accumulated pause.
            native.origin += previous - media
        # Freshly presented live content cannot be in the future of the local
        # clock. This also bounds forward HLS discontinuities and clock drift.
        native.origin = min(native.origin, stamp - media)
        self.previous = media, stamp, native.delay


class MatchPresentation(QObject):
    def __init__(self, match):
        super().__init__(match)
        self.match = match
        match.allow_verified_offset = lambda row, value: allow_verified_offset(row, match.alignment.reference, value)
        self.offset_lock = None
        self.stock_picture = match.sync_picture
        match.sync_picture = self.sync_picture
        self.native_controls = match.native_picture.sync_controls
        self.applied_controls = None
        self.check_controls_at = 0.
        match.native_picture.sync_controls = self.sync_native_controls
        self.native_clock = NativePresentationClock(match.native_picture)
        package = type(match).__module__.rsplit('.', 1)[0]
        self.presentation = import_module(f'{package}.presentation')
        quick_danmaku = import_module(f'{package}.quick_danmaku')
        d3d11 = import_module(f'{package}.d3d11_picture')
        match.split_presentation = True
        match.quick_danmaku = quick_danmaku.install(match)
        match.d3d11_picture = d3d11.install(match)
        if match.quick_danmaku is not None:
            quick = match.quick_danmaku
            quick.refresh.timeout.disconnect(quick.sync)
            quick.refresh.timeout.connect(self.refresh_quick)

        overlay = match.video_danmaku
        raster = getattr(overlay, 'raster_control', None)
        enable_coalescing = getattr(raster, 'enable_motion_coalescing', None)
        self.flush_overlay = enable_coalescing() if enable_coalescing is not None else None
        self.sync_canvas()

        match.render_timer.timeout.disconnect(match.render)
        match.render_timer.timeout.connect(self.render_tick)
        self.main_changed = match._main_changed
        match.main.currentIndexChanged.disconnect(self.main_changed)
        match._main_changed = self.change_main
        match.main.currentIndexChanged.connect(self.change_main)
        match.match_settings_button.clicked.connect(self.sync_controls)
        self.update_offset_limits(restore_saved=True)

    def sync_native_controls(self):
        native = self.match.native_picture
        player = native.player
        if player is None:
            self.applied_controls = None
            return
        row = native.row
        requested = (player, native.epoch, row.volume.value(), row.audible.isChecked(),
                     row.channel.currentData(), row.paused)
        now = monotonic()
        if requested != self.applied_controls or now >= self.check_controls_at:
            # Stock sync_audio reconciles device-side drift using synchronous
            # mpv reads. Refresh periodically instead of on every video tick.
            self.native_controls()
            self.applied_controls = requested
            self.check_controls_at = now + 1.

    def restore_controls(self):
        del self.match.allow_verified_offset
        del self.match.sync_picture
        del self.match.native_picture.sync_controls
        self.applied_controls = None

    def sync_picture(self, *args, **kwargs):
        tile = self.match.picture
        previous_audio = tile.volume, tile.muted
        result = self.stock_picture(*args, **kwargs)
        if (tile.volume, tile.muted) != previous_audio:
            # Match Sync suppresses tile signals while copying console controls.
            preview = getattr(tile.state_control, 'ad_preview', None)
            if preview is not None:
                preview.sync_audio()
        return result

    def render_tick(self):
        if self.match.split_presentation:
            self.match._picture_tick()
        else:
            self.match.render()

    def refresh_quick(self):
        if self.match.split_presentation:
            self.match.quick_danmaku.sync()

    def update_offset_limits(self, *, before_switch=False, restore_saved=False):
        match = self.match
        main_id = match.main.currentData()
        for key, row in match.rows.items():
            if before_switch and (key == main_id or getattr(row, 'verified_delay_bound', None)):
                continue  # Keep the previous value available to the reference rebase.
            control = row.delay
            maximum = manual_maximum(row, main_id)
            restore = None
            pending = getattr(row, 'saved_delay_bound', None)
            if pending and not before_switch:
                row.saved_delay_bound = None
                marker, value = pending
                if (not match.automatic.isChecked() and key != main_id and isinstance(marker, (list, tuple))
                        and len(marker) == 2 and marker[0] == main_id and type(marker[1]) in (int, float)
                        and isfinite(marker[1]) and type(value) in (int, float) and isfinite(value)
                        and min(-60, marker[1]) <= value <= max(maximum, marker[1])
                        and not -60 <= value <= maximum):
                    row.verified_delay_bound = marker
                    restore = value
            bound = getattr(row, 'verified_delay_bound', None)
            if bound and bound[0] != main_id:
                row.verified_delay_bound = bound = None
            edge = bound[1] if bound else 0
            limits = min(-60, edge), max(maximum, edge)
            if restore is None and (control.minimum(), control.maximum()) == limits:
                continue
            with QSignalBlocker(control):
                control.setRange(*limits)
                if restore is not None:
                    control.setValue(restore)
                elif restore_saved and maximum == LONG_SECONDARY_DELAY and not match.automatic.isChecked():
                    control.setValue(match.saved_rooms.get(key, {}).get('delay', control.value()))
            row.previous_delay = control.value()

    def change_main(self, *args):
        self.update_offset_limits(before_switch=True)
        try:
            return self.switch_main(*args)
        finally:
            self.update_offset_limits()

    def switch_main(self, *args):
        match = self.match
        selected = match.native_main
        replay = getattr(match.native_picture, 'f1_replay', None)
        if replay is not None and selected is not match.native_picture.row:
            replay.detach()
        if (match.running and selected is not None and selected is not match.native_picture.row
                and (selected.decoder is not None or selected.chat is not None)):
            # Stock 2.1 may start native playback from its highest-quality
            # refresh before the hybrid view retires the former secondary.
            match._stop_row(selected)
        split = selected is None
        if split == match.split_presentation:
            if (match.running and selected is not None and match.native_picture.row is not None
                    and selected is not match.native_picture.row):
                if match.alignment.manual_locked or (self.offset_lock is not None and self.offset_lock.isChecked()):
                    return self.change_locked_native(selected, *args)
            return self.main_changed(*args)

        rendering = match.render_timer.isActive()
        self.presentation.stop_rendering(match)
        quick, gpu = match.quick_danmaku, match.d3d11_picture
        if not split and quick is not None:
            quick.set_layer(None)
            if quick.layer is not None:
                quick.layer.window.hide()
        match.split_presentation = split
        self.sync_canvas()
        if not split and match.alignment.manual_locked:
            self.change_locked_reference(*args)
        else:
            self.main_changed(*args)
        if split:
            if quick is not None:
                quick.refresh.start(0)
            elif gpu is not None and gpu.available:
                match.video_danmaku.set_native_video(True, allow_quick=False, per_pixel=True)
        self.sync_controls()
        if rendering and match.running:
            self.presentation.start_rendering(match)

    def change_locked_native(self, selected, *args):
        match = self.match
        native = match.native_picture
        # Stock releases the departing player (and zeros its trim) before it
        # snapshots shifts. Snapshot user trims while both roles are still known.
        trims = {key: row.delay.value() for key, row in match.rows.items()}
        trims[native.row.room_id] = native.delay
        base = trims[selected.room_id]
        keep_playback = {key: anchor for key, anchor in match.independent_playback.items()
                         if key != selected.room_id}
        keep_shifts = {key: shift for key, shift in match.independent_shifts.items() if key in keep_playback}
        stock_save = match._save_delay_offsets
        manual_locked = match.alignment.manual_locked
        clipped = []

        def save(shifts):
            # Use stock's new clock origin, without folding its six-second
            # linked-decoder reserve (or an independent playhead) into a trim.
            origin = shifts[selected.room_id]
            offsets = {}
            for key, trim in trims.items():
                row = match.rows[key]
                control = row.delay
                requested = round(trim - base, control.decimals())
                actual = max(control.minimum(), min(requested, control.maximum()))
                if actual != requested:
                    limit = '上限' if requested > actual else '下限'
                    clipped.append(f'{row.label()}已到{limit} {actual:+g} 秒')
                offsets[key] = origin - actual
            stock_save(offsets)
            match.independent_playback.update(keep_playback)
            match.independent_shifts.update(keep_shifts)

        match._save_delay_offsets = save
        # Stock only snapshots a locked reference. Borrow that path for this
        # swap without turning the F1 lock button into a lasting manual Apply.
        match.alignment.manual_locked = True
        try:
            self.main_changed(*args)
        finally:
            match.alignment.manual_locked = manual_locked
            del match._save_delay_offsets
        if clipped:
            match.context.notify('切换主画面后的手动偏移：' + '；'.join(clipped))

    def change_locked_reference(self, *args):
        match = self.match
        departing = match.alignment.reference
        normal_shifts = match.shifts
        ordinary = import_module(f"{type(match).__module__.rsplit('.', 1)[0]}.alignment_control")

        def shifts():
            # The selector already points at IPTV when stock 2.1 snapshots
            # the departing reference. Rebase using the ordinary source clocks.
            if match.alignment.reference == departing:
                return ordinary.target_shifts(match)
            return normal_shifts()

        match.shifts = shifts
        try:
            self.main_changed(*args)
        finally:
            del match.shifts

    def sync_canvas(self):
        match = self.match
        split = match.split_presentation
        match.canvas.limit_frame_damage = split
        match.canvas.flush_overlay_motion = self.flush_overlay if split else None
        set_interval = getattr(match.video_danmaku, 'set_raster_frame_interval', None)
        if set_interval is not None:
            set_interval(16 if split else None)

    def sync_controls(self):
        match = self.match
        gpu = match.d3d11_picture
        if gpu is not None:
            enabled = match.split_presentation and gpu.available
            gpu.shortcut.setEnabled(enabled)
            if match.match_settings is not None:
                match.match_settings.picture_renderer.setEnabled(enabled)
