"""F1 countdown validation and shared headroom for ordinary playback."""
from time import monotonic

from PySide6.QtCore import Qt


def open_countdown(owner):
    viewer = owner.match
    if not viewer.running or sum(row.decoder is not None for row in viewer.rows.values()) < 2:
        return owner.stock_clock()
    dialog = getattr(viewer, 'clock_dialog', None)
    if dialog is not None and dialog.isVisible():
        dialog.raise_()
        return

    class ClockDialog(CountdownControls, owner.clock.ClockDialog):
        session_token = staticmethod(owner.clock.session_token)

    dialog = ClockDialog(viewer)
    owner.restore_clock_mode(dialog)
    viewer.clock_dialog = dialog
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.finished.connect(lambda: setattr(viewer, 'clock_dialog', None))
    dialog.show()


class CountdownControls:
    def controls(self, keys):
        viewer = self.viewer
        automatic = viewer.alignment.automatic
        routing = tuple(key for key in keys if key in viewer.independent_shifts)
        delays = () if automatic else tuple(viewer.rows[key].delay.value() for key in keys)
        return automatic, routing, delays

    def start_job(self, *, preview, sample_event=False):
        keys = self.selected_keys()
        snapshot = self.controls(keys) if not self.busy and not preview and not self.is_event_mode() else None
        if snapshot is not None:
            self.sample_token = None
            self.sample_error = ''
            self.sample_controls = snapshot
        super().start_job(preview=preview, sample_event=sample_event)

    def validate_sample(self):
        if self.is_event_mode() or self.sample_token is None:
            return super().validate_sample()
        if self.session_token(self.viewer, self.sample_keys) != self.sample_token:
            raise ValueError('直播间、主画面或来源已变化，请重新采样')
        if self.selected_keys() != self.sample_keys:
            raise ValueError('参与对齐的直播间已变化，请重新采样')
        automatic, routing, delays = self.controls(self.sample_keys)
        old_automatic, old_routing, old_delays = self.sample_controls
        if (automatic, routing) != (old_automatic, old_routing):
            raise ValueError('播放对齐模式已变化，请重新采样')
        if delays != old_delays:
            raise ValueError('播放偏移已变化，请重新采样')

    def apply_proposal(self):
        proposal = self.proposal
        if proposal is None or self.is_event_mode():
            return super().apply_proposal()
        # Transplant the measured relative offset to the current main clock.
        reference_shift = self.viewer.shifts().get(self.reference)
        if reference_shift is None:
            return super().apply_proposal()
        adjustment = reference_shift - proposal[self.reference]
        self.proposal = {key: value + adjustment for key, value in proposal.items()}
        generation = self.viewer.generation
        try:
            super().apply_proposal()
            if self.viewer.generation != generation and self.result() == self.DialogCode.Accepted:
                settle_countdown(self.viewer, self.reviewed_readings)
        finally:
            self.proposal = proposal


def settle_countdown(viewer, keys):
    # Only move backwards after an explicit confirmation, and only when the
    # agreed offset can be played from a shared, continuous cached interval.
    room = getattr(viewer, 'watch_room', None)
    if room and room.link and room.link.online:
        return
    clock = viewer.live_clock()
    shifts = viewer.shifts()
    now = monotonic()
    ranges = {}
    for key in keys:
        row = viewer.rows[key]
        decoder = row.decoder
        if decoder is None or row.paused or now - decoder.last_frame_received > 3:
            return
        target = clock + shifts[key]
        history = decoder.history
        latest = history.bounds()
        if latest is None:
            return
        bounds = history.bounds_at(min(target, latest[1]))
        if bounds is None:
            return
        ranges[key] = (bounds[0] - shifts[key], bounds[1] - shifts[key])
    end = min(upper for _, upper in ranges.values())
    if clock <= end + .05:
        return
    start = max(lower for lower, _ in ranges.values())
    if end - start < .5:
        return
    target = max(start + .1, end - viewer.reserve_seconds)
    viewer.audio.correction += target - clock
    viewer.audio.flush(target)
    viewer.offset_repositioning = False
    viewer.locked_clock = target
    viewer.render()


def update_countdown_buffer(viewer, now, clock, shifts, ahead, capacity):
    profile = viewer.clock_recovery.profile
    if viewer.native_main is not None or viewer.alignment.automatic or viewer.replay.active or profile is None:
        return False
    reference, _, _, _, _, identities = profile
    if reference != viewer.alignment.reference:
        return False
    room = getattr(viewer, 'watch_room', None)
    if room and room.link and room.link.online:
        return False
    deficits = {}
    if not viewer.sync_waiting and ahead >= .05:
        for key, decoder, history in identities:
            row = viewer.rows.get(key)
            if (key == reference or key not in shifts or row is None
                    or row.decoder is not decoder or decoder.history is not history or row.paused
                    or row.reset_pending or row.awaiting_confirmation or key in viewer.independent_shifts
                    or now - decoder.last_frame_received > 3):
                continue
            target = clock + shifts[key]
            latest = history.bounds()
            bounds = latest if latest and target > latest[1] else history.bounds_at(target)
            if bounds is not None and target >= bounds[0]:
                deficits[key] = target - bounds[1]
                capacity = min(capacity, ahead + deficits[key] + bounds[1] - bounds[0] - .5)
    if not deficits:
        return False
    buffer = viewer.late_buffer
    buffer.update(now, ahead, capacity, deficits)
    active = buffer.rooms | buffer.blocked
    notice = viewer.late_notice
    notice.setVisible(bool(active))
    if active:
        names = '、'.join(viewer.rows[key].label() for key in viewer.rows if key in active)
        if buffer.blocked:
            # A deficit beyond gentle recovery should not grow because the
            # main source's own buffer would otherwise accelerate playback.
            buffer.floor = max(buffer.floor, min(ahead, capacity))
            text = f'{names}缺少同步缓存，可将晚到的一路切为主画面'
        else:
            available = min(-deficits[key] for key in active)
            detail = f'缺少 {abs(available):.1f} 秒' if available < 0 else f'可播放 {available:.1f} 秒'
            text = f'{names}正在积累共同缓冲 · {detail}'
        if notice.text() != text:
            notice.setText(text)
            notice.setToolTip('平滑降低主路播放速度以积累缓存，同时保留已确认的计时器偏移。')
    return True
