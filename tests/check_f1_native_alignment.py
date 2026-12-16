"""Verify native sampling, match decisions and the installed Match Sync clock dialog."""
import argparse
from dataclasses import replace
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile


def check():
    import av
    import numpy as np
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QWidget
    from f1_play.native_alignment import NativeAlignment
    from match_sync.clock_sync import format_clock

    class Match(QWidget):
        __module__ = 'match_sync.test_adapter'

        def _recover_clock(self, clock, shifts):
            return clock - .125

        def _update_late_buffer(self, now, clock, shifts, ahead, capacity):
            pass

        def render_floating_crops(self, clock, shifts):
            pass

        def _native_controls(self, row):
            self.automatic.setEnabled(row is None)
            self.rows['main'].clock_button.setEnabled(row is None)

        def _automatic_changed(self, enabled):
            self.alignment.automatic = enabled

        def shifts(self):
            base = self.reference_shift
            return {'main': base, 'peer': base + self.native_picture.delay - self.alignment.buffer_seconds - peer.delay.value()}

    def wait_for(predicate, desc):
        until = monotonic() + 4
        while not predicate() and monotonic() < until:
            QTest.qWait(10)
        assert predicate(), desc

    app = QApplication.instance() or QApplication([])
    match = Match()
    def make_row(name):
        delay = QDoubleSpinBox()
        delay.setRange(-60, 60)
        return SimpleNamespace(room_id=name, decoder=None, delay=delay, paused=False, clock_button=QPushButton(),
                               label=lambda: name, avatar=QLabel(), join=QPushButton(), refresh_status=lambda: None)

    main, peer = make_row('main'), make_row('peer')
    match.rows = {'main': main, 'peer': peer}
    history = SimpleNamespace(bounds=lambda: (0., 400.), snapshots=lambda: list(other_frames))
    peer.decoder = SimpleNamespace(history=history)
    match.automatic = QCheckBox(match)
    QHBoxLayout(match).addWidget(match.automatic)
    match.automatic.toggled.connect(match._automatic_changed)
    match.compare = QCheckBox()
    match.comparison_panel = SimpleNamespace(open_clock=Mock(), cards={})
    match.native_main = main
    match.native_picture = SimpleNamespace(player=SimpleNamespace(state='playing'), epoch=1, row=main, origin=100.,
                                          delay=1., scene_time=lambda _now: 130.)
    match.alignment = SimpleNamespace(buffer_seconds=6., reference='main', automatic=False, manual_locked=False)
    match.context = SimpleNamespace(setting=lambda _key, default: default, notify=Mock())
    match.independent_playback = {}
    match.floating_crops = {}
    match.race_event_alignment = match.running = True
    match.alignment_search_seconds = 300
    match.replay = SimpleNamespace(active=False)
    match.canvas = SimpleNamespace(frame=None)
    match.live_clock = lambda: 130.
    match.reference_shift = 0.
    match.changed = match.show_comparison = Mock()
    match.confirm_alignment = Mock()
    match.clock_recovery = Mock()
    match.generation = 1
    match.show()
    parent = SimpleNamespace(alignment=None)
    f1_settings = {}
    f1_context = SimpleNamespace(setting=f1_settings.get, set_setting=f1_settings.__setitem__)
    adapter = NativeAlignment(f1_context, match, parent)
    source = adapter.live_source()
    other_frames = []
    try:
        check_slowdown(adapter)
        assert not adapter.wants_frame(source, 0)
        match.automatic.click()
        assert adapter.wants_frame(source, 0) and not adapter.wants_frame(source, .1)
        image = QImage(128, 72, QImage.Format_RGB32)
        image.fill(0xffffffff)
        adapter.push_frame(source, 0., .18, 100., image)
        assert not adapter.samples, 'a wide timing interval entered the matcher'
        # A static feed supplies no common dynamic events. The actual stock
        # matcher must decline, and the user's manual setting must survive.
        peer.delay.setValue(1.25)
        for index in range(16):
            adapter.push_frame(source, index * .5, index * .5 + .04, 100., image)
            other_frames.append(adapter.samples[-1])
        adapter.job[-1].result(4)
        adapter.search(108)
        assert adapter.diagnostics()['peer_results'][0]['phase'] == 'unmatched'
        assert peer.delay.value() == 1.25

        match.automatic.click()
        match.automatic.click()
        other_frames.clear()
        # Feed the same changing pictures on two absolute timelines 2.4 s
        # apart. Both windows are independent and use the stock signatures.
        rng = np.random.default_rng(83)
        for index in range(34):
            pixels = np.repeat(np.repeat(rng.integers(0, 255, (12, 20), dtype=np.uint8), 6, axis=0), 6, axis=1)
            image = QImage(pixels, pixels.shape[1], pixels.shape[0], pixels.strides[0], QImage.Format_Grayscale8)
            pos = 10 + index * .5
            adapter.push_frame(source, pos, pos + .04, 100., image)
            sample = adapter.samples[-1]
            video = av.VideoFrame.from_ndarray(pixels, format='gray')
            other_frames.append(adapter.media.frame_sample(video, sample.time + 2.4, (0, 0, 1, 1), (256, 144)))
            if adapter.job is not None:
                adapter.job[-1].result(4)
        adapter.search(127)
        assert adapter.diagnostics()['peer_results'][0]['phase'] == 'applied', adapter.diagnostics()
        assert abs(peer.delay.value() - (1 - 6 - 2.4)) < .011
        if adapter.wide_search:
            reference = list(adapter.samples)
            for lag in (-300., 300.):
                shifted = [replace(sample, time=sample.time + lag) for sample in reference]
                result = adapter.match_history(reference, shifted, 300)
                assert result.lag is not None and abs(result.lag - lag) < .001, result
                assert abs(result.evidence_end - reference[-1].time) < .001, result
            # Repeated reads of the same broad-window candidate cannot confirm it.
            repeated = replace(result, lag=2.4, evidence_end=adapter.previous['peer'][1])
            before = peer.delay.value()
            peer.delay.setValue(before + .5)
            adapter.result('peer', history, repeated)
            assert abs(peer.delay.value() - (before + .5)) < .011
            peer.delay.setValue(before)
            # A candidate outside the normal -60 control needs two fresh windows.
            for number in (1, 2):
                adapter.result('peer', history, replace(result, lag=70.004, evidence_end=160.+number*10))
                if number == 1:
                    assert peer.delay.minimum() == -60
            assert peer.delay.value() == -75. and peer.delay.minimum() == -75.
            assert peer.verified_delay_bound == ['main', -75.]
            adapter.result('peer', history, replace(result, lag=300., evidence_end=200.))
            adapter.result('peer', history, replace(result, lag=300., evidence_end=212.))
            assert adapter.results['peer']['phase'] == 'out_of_cache'
            assert peer.delay.minimum() == -75.
            peer.delay.setValue(before)
        applied = match.shifts()
        assert adapter.offset_lock.isVisible()
        adapter.offset_lock.click()
        assert adapter.offset_lock.isChecked() and adapter.offset_lock.isVisible() and not match.automatic.isEnabled()
        assert adapter.auto_row is None and not adapter.wants_frame(source, 0)
        assert not adapter.samples and adapter.job is None and match.shifts() == applied
        match.automatic.setChecked(True)
        assert not match.automatic.isChecked() and adapter.auto_row is None
        adapter.offset_lock.click()
        assert match.automatic.isEnabled() and not match.automatic.isChecked()
        assert adapter.offset_lock.isHidden()
        assert match.shifts() == applied
        match.automatic.click()
        assert adapter.auto_row is main and adapter.wants_frame(source, 0)
        assert adapter.offset_lock.isVisible()
        match.automatic.click()
        assert adapter.offset_lock.isHidden()

        # Open from the original row button. The ordinary lane remains backed
        # by stock history. Stand in for cached peer images/OCR in this fixture.
        match.automatic.click()
        main.clock_button.clicked.connect(lambda: match.comparison_panel.open_clock())
        main.clock_button.click()
        dialog = adapter.dialog
        assert dialog is match.clock_dialog and tuple(dialog.lanes) == ('main', 'peer')
        assert dialog.is_event_mode()
        dialog.mode.setCurrentIndex(dialog.mode.findData(1))
        for lane in dialog.lanes.values():
            lane.region = (0., 0., .8, .8)

        def peer_band(_history, stamp, _region, _cancelled, *, preview):
            return [(stamp - (20-i) * .075, image) for i in range(21)]

        with patch.object(adapter.clock, 'capture_band', peer_band), patch.object(
                adapter.clock, 'recognize_bands', return_value=({}, '')):
            for index in range(25):
                pos = 30 + index * .075
                adapter.push_frame(source, pos, pos + .04, 100., image)
            wait_for(lambda: all(lane.preview for lane in dialog.lanes.values()), 'opening previews')
            dialog.sample.click()
            wait_for(lambda: dialog.sample_token is not None, dialog.status.text())
        before = peer.delay.value()
        # The real automatic result writer advances the linked peer after the
        # timer frames have been captured. The acquisition times remain fixed.
        result = adapter.engine.Match(2.65, .9, 'verified')
        adapter.result('peer', history, result)
        adapter.result('peer', history, result)
        assert abs(peer.delay.value() - (before - .25)) < .001
        dialog.check_session()
        assert dialog.sample_token is not None, dialog.status.text()
        for lane in dialog.lanes.values():
            lane.first.setText(format_clock(100))
            lane.strip.setCurrentRow(6)
        dialog.calculate.click()
        assert dialog.apply.isEnabled() and abs(dialog.proposal['peer'] - before) < .1, dialog.status.text()
        # A wider actual native capture interval makes the transition ambiguous.
        native_frames = dialog.lanes['main'].frames
        stamp = native_frames[6][0]
        original = dialog.sample_bounds[stamp]
        dialog.sample_bounds[stamp] = original[0], original[1] + .3
        dialog.calculate.click()
        assert not dialog.apply.isEnabled() and abs(peer.delay.value() - (before - .25)) < .001
        dialog.sample_bounds[stamp] = original
        dialog.calculate.click()
        expected = dialog.proposal['peer']
        match.reference_shift = .75
        dialog.apply.click()
        assert adapter.dialog is None and match.alignment.manual_locked and peer.user_confirmed
        assert match.shifts()['main'] == .75 and match.native_picture.delay == 1.
        assert abs(peer.delay.value() - expected) < .006 and adapter.auto_row is None
        match.reference_shift = 0.
        assert not adapter.wants_frame(source, 200)
        check_recovery(adapter, history, image)
        source = adapter.live_source()

        main.clock_button.click()
        dialog = adapter.dialog
        assert dialog.mode.currentData() == 1
        dialog.mode.setCurrentIndex(dialog.mode.findData(0))
        native_pos = 35.
        with patch.object(adapter.clock, 'capture_band', peer_band), patch.object(
                adapter.clock, 'capture_event_band', side_effect=lambda history, stamp, region, cancel, **kwargs:
                peer_band(history, stamp + .75, region, cancel, preview=False)), patch.object(
                adapter.clock, 'recognize_bands', return_value=({}, '')):
            for index in range(12):
                pos = native_pos + index * .13
                adapter.push_frame(source, pos, pos + .04, 100., image)
            wait_for(lambda: all(lane.preview for lane in dialog.lanes.values()), 'both event previews')
            for state in ('buffering', 'frozen'):
                match.native_picture.player.state = state
                dialog.check_session()
                assert adapter.dialog is dialog and dialog.isVisible()
                assert not adapter.wants_frame(source, 250)
            match.native_picture.player.state = 'playing'
            assert adapter.wants_frame(source, 251)
            for index in range(12, 95):
                pos = native_pos + index * .13
                adapter.push_frame(source, pos, pos + .04, 100., image)
            wait_for(lambda: dialog.sample_token is not None, 'both event filmstrips')
            assert all(lane['preview'] and lane['frames'] >= 2 for lane in adapter.diagnostics()['clock_lanes'])
            for lane in dialog.lanes.values():
                lane.strip.setCurrentRow(lane.click_frame_index)
            dialog.calculate.click()
            assert dialog.apply.isEnabled(), dialog.status.text()
            match.replay.active = True
            dialog.check_session()
            assert adapter.dialog is dialog and not dialog.apply.isEnabled() and not dialog.buffer
            match.replay.active = False
            dialog.check_session()
            dialog.mode.setCurrentIndex(dialog.mode.findData(-1))
            for lane in dialog.lanes.values():
                lane.region = (0., 0., .8, .8)
            for index in range(26):
                pos = 48 + index * .075
                adapter.push_frame(source, pos, pos + .04, 100., image)
            def sample_countdown():
                dialog.sample.click()
                wait_for(lambda: not dialog.busy and dialog.sample_token is not None, 'countdown sampling')
                for lane in dialog.lanes.values():
                    lane.first.setText('0130')
                    lane.strip.setCurrentRow(5)
                dialog.calculate.click()
                assert dialog.apply.isEnabled(), dialog.status.text()

            sample_countdown()
            peer.delay.setValue(peer.delay.value() + .25)
            dialog.check_session()
            assert dialog.sample_token is None and not dialog.apply.isEnabled()
            sample_countdown()
            match.automatic.click()
            dialog.check_session()
            assert dialog.sample_token is None and not dialog.apply.isEnabled()
            sample_countdown()
            # Manual edits also emit while the native matcher is enabled.
            peer.delay.setValue(peer.delay.value() + .1)
            dialog.check_session()
            assert dialog.sample_token is None and not dialog.apply.isEnabled()
            sample_countdown()
            # An independent peer has a different target and cannot inherit
            # a proposal captured while following the native reference.
            match.independent_playback['peer'] = 0.
            dialog.apply.click()
            assert not dialog.apply.isEnabled() and adapter.dialog is dialog
            match.independent_playback.clear()
        match.native_picture.epoch += 1
        dialog.check_session()
        assert adapter.dialog is None
        assert f1_settings['clock_alignment_mode'] == -1
        match.replay.active = True
        assert not adapter.wants_frame(source, 201)
        match.replay.active = False
        match.native_main = None
        adapter.update_controls(None)
        match.automatic.click()
        assert match.alignment.automatic, 'ordinary checkbox no longer reached its stock handler'
        check_ordinary_countdown(adapter, image, wait_for)
        check_reopen_clock_mode(adapter, main)
    finally:
        adapter.close()
        match.close()
        app.processEvents()


def check_ordinary_countdown(adapter, image, wait_for):
    from PySide6.QtWidgets import QLabel
    from match_sync.clock_dialog import ClockDialog as StockDialog
    from match_sync.engine import LateBuffer

    match = adapter.match
    main, peer = match.rows.values()
    main.decoder = SimpleNamespace(history=object())
    peer.decoder = SimpleNamespace(history=object())
    match.independent_shifts = {}
    match.automatic.setChecked(False)
    adapter.open_clock()
    dialog = match.clock_dialog
    assert isinstance(dialog, StockDialog) and type(dialog).__name__ == 'ClockDialog'
    assert dialog.mode.currentData() == -1  # Restored from the closed IPTV dialog.
    for lane in dialog.lanes.values():
        lane.region = (0., 0., .8, .8)

    def sample():
        dialog.sample.click()
        wait_for(lambda: not dialog.busy and dialog.sample_token is not None, 'ordinary countdown sampling')
        for lane in dialog.lanes.values():
            lane.first.setText('0130')
            lane.strip.setCurrentRow(3)
        dialog.calculate.click()
        assert dialog.apply.isEnabled(), dialog.status.text()

    def capture(_history, anchor, _region, _cancelled, preview=False):
        return [(anchor - 1 + .08 * i, image) for i in range(18)]

    with patch.object(adapter.clock, 'capture_band', capture), patch.object(
            adapter.clock, 'recognize_bands', return_value=({}, '')):
        match.independent_shifts['peer'] = .1
        shifts = match.shifts
        with patch.object(match, 'shifts', side_effect=lambda: shifts() | match.independent_shifts):
            sample()
            match.independent_shifts['peer'] += .25
            try:
                StockDialog.validate_sample(dialog)
            except ValueError as error:
                assert '播放偏移已变化' in str(error)
            else:
                raise AssertionError('stock countdown should reproduce the old warning')
            dialog.check_session()
        assert dialog.apply.isEnabled(), dialog.status.text()
        match.independent_shifts.clear()

        sample()
        match.reference_shift += .25
        dialog.check_session()
        assert dialog.apply.isEnabled(), dialog.status.text()
        peer.delay.setValue(peer.delay.value() + .25)
        dialog.check_session()
        assert not dialog.apply.isEnabled() and '播放偏移已变化' in dialog.status.text()

        sample()
        match.independent_shifts['peer'] = 0.
        dialog.check_session()
        assert not dialog.apply.isEnabled() and '模式已变化' in dialog.status.text()
        match.independent_shifts.clear()

        sample()
        main.decoder.history = object()
        dialog.check_session()
        assert not dialog.apply.isEnabled() and '来源已变化' in dialog.status.text()

        sample()
        match.reference_shift += .25
        expected = match.shifts()['main']
        relative = dialog.proposal['peer'] - dialog.proposal['main']
        with patch.object(adapter.clock, 'apply_offsets') as apply:
            dialog.apply.click()
        desired = apply.call_args.args[1]
        assert abs(desired['main'] - expected) < 1e-8
        assert abs(desired['peer'] - desired['main'] - relative) < 1e-8
        assert match.clock_dialog is None

    # Same shape as the real FP1 trace: incoming frames continue but
    # the confirmed secondary's requested timestamp is beyond its tail.
    latest = (80., 108.)
    peer.decoder.history = SimpleNamespace(bounds=lambda: latest, bounds_at=lambda _target: latest)
    peer.reset_pending = peer.awaiting_confirmation = False
    match.sync_waiting = False
    match.late_buffer = LateBuffer(5)
    match.late_notice = QLabel(match)
    match.clock_recovery.profile = ('main', {'peer': None}, {}, -1, {},
                                    (('peer', peer.decoder, peer.decoder.history),))
    shifts = {'main': -6., 'peer': .58}
    for stamp in (100., 106.):
        peer.decoder.last_frame_received = stamp
        adapter.update_late_buffer(stamp, 109.2, shifts, 8., 30.)
    assert match.late_buffer.building and match.late_buffer.floor > 14.
    assert '共同缓冲' in match.late_notice.text()
    assert shifts == {'main': -6., 'peer': .58}
    latest = (80., 116.)
    peer.decoder.last_frame_received = 700.
    adapter.update_late_buffer(700., 109.2, shifts, 16., 30.)
    assert not match.late_buffer.building and match.late_buffer.floor > 14.
    assert not match.late_notice.isVisible()

    match.late_buffer = LateBuffer(5)
    latest = (80., 105.)
    for stamp in (710., 716.):
        peer.decoder.last_frame_received = stamp
        adapter.update_late_buffer(stamp, 109.2, shifts, 8., 30.)
    assert match.late_buffer.blocked == {'peer'} and match.late_buffer.floor == 8.

    from f1_play.ordinary_alignment import settle_countdown

    match.reserve_seconds = 5
    match.audio = SimpleNamespace(correction=0., flush=Mock())
    match.render = Mock()
    match.live_clock = lambda: 110. + match.audio.correction
    main_history = SimpleNamespace(bounds=lambda: (80., 113.), bounds_at=lambda _target: (80., 113.))
    main.decoder.history = main_history
    main.decoder.last_frame_received = peer.decoder.last_frame_received = monotonic()
    with patch.object(match, 'shifts', return_value=shifts):
        # Bili has no frame at the requested target yet. There is room to
        # start both from the same earlier moment with the measured offset.
        settle_countdown(match, ('main', 'peer'))
        recovered = latest[1] - shifts['peer'] - match.reserve_seconds
        assert abs(match.live_clock() - recovered) < 1e-8
        match.audio.flush.assert_called_once_with(recovered)
        assert shifts == {'main': -6., 'peer': .58}
        settle_countdown(match, ('main', 'peer'))
        match.render.assert_called_once()

        # A disconnected peer must leave the current main position alone.
        match.audio.correction = 0.
        peer.decoder.last_frame_received -= 10
        settle_countdown(match, ('main', 'peer'))
        assert match.audio.correction == 0.


def check_reopen_clock_mode(adapter, main):
    match = adapter.match
    key = 'clock_alignment_mode'
    adapter.open_clock()
    dialog = match.clock_dialog
    assert dialog.mode.currentData() == -1  # Confirmation also closes and saves the mode.
    dialog.mode.setCurrentIndex(dialog.mode.findData(1))
    assert adapter.context.setting(key) == -1
    dialog.close()
    assert adapter.context.setting(key) == 1

    adapter.open_clock()
    assert match.clock_dialog.mode.currentData() == 1
    match.clock_dialog.reject()
    main.decoder = None
    match.native_main = main
    adapter.update_controls(main)
    adapter.open_clock()
    assert adapter.dialog.mode.currentData() == 1
    adapter.dialog.mode.setCurrentIndex(adapter.dialog.mode.findData(0))
    adapter.dialog.reject()
    assert adapter.context.setting(key) == 0

    # An obsolete value must leave the dialog on a supported default.
    adapter.context.set_setting(key, 99)
    adapter.open_clock()
    assert adapter.dialog.mode.currentData() == 0
    adapter.dialog.reject()


def check_slowdown(adapter):
    from f1_play.match_provider import MatchTelemetry
    from match_sync.native_picture import NativePicture

    match = adapter.match
    native = match.native_picture
    main, peer = match.rows['main'], match.rows['peer']
    now, gap = 500., .75
    speed = Mock(return_value=True)
    player = SimpleNamespace(state='playing', set_sync_slowdown=speed)
    replay = SimpleNamespace(active=False, delay=0., pending=None, read_cache=lambda _: ((0., 60.),))
    history = SimpleNamespace(bounds=lambda: (now - 60., now - 2. - gap))
    history.bounds_at = lambda _: history.bounds()
    decoder = SimpleNamespace(history=history, last_frame_received=now, picture_at=Mock(return_value=(1, None)))
    watch = SimpleNamespace(link=SimpleNamespace(online=False))

    with (patch('f1_play.native_slowdown.monotonic', side_effect=lambda: now),
          patch('f1_play.match_provider.monotonic', side_effect=lambda: now),
          patch.multiple(match, create=True, replay=replay, reserve_seconds=2., playback_rate=1.,
                         watch_room=watch, main=SimpleNamespace(currentData=lambda: 'main')),
          patch.multiple(native, create=True, player=player, f1_replay=replay, position=30., progress_at=now,
                         advancing=lambda t: NativePicture.advancing(native, t), scene_time=lambda t: t - 2.),
          patch.object(peer, 'decoder', decoder)):
        telemetry = MatchTelemetry(match, Mock())
        telemetry.select(('peer', decoder))
        saved = peer.delay.value()
        peer.delay.setValue(1.75)
        shifts = match.shifts()
        def tick(seconds):
            nonlocal now
            now += seconds
            native.progress_at = decoder.last_frame_received = now
            recovered = match._recover_clock(now, shifts)
            assert recovered == now - .125 and shifts == match.shifts() and peer.delay.value() == 1.75
            telemetry.render(recovered, shifts)
            if not peer.paused:
                decoder.picture_at.assert_called_with(recovered + shifts['peer'], exact=True)
            return match.playback_rate

        def confirm_peer():
            adapter.source = adapter.source_identity()
            adapter.previous['peer'] = history, now, 0.
            adapter.results['peer'] = {'phase': 'applied'}

        try:
            match.automatic.click()
            confirm_peer()
            assert tick(.25) == 1. and tick(4.75) == 1.
            assert tick(.25) == .98 and adapter.diagnostics()['native_slowdown']
            speed.assert_called_with(True)
            gap = -3.
            assert tick(.25) == 1. and not adapter.slowdown.active
            speed.assert_called_with(False)
            gap = 3.
            assert tick(.25) == tick(5.) == 1. and 'peer' in adapter.slowdown.buffer.blocked
            gap = .75

            for target, field, temporary in ((watch.link, 'online', True), (replay, 'active', True),
                                             (replay, 'pending', object()), (main, 'paused', True),
                                             (peer, 'paused', True), (native, 'player', SimpleNamespace(state='playing'))):
                with patch.object(target, field, temporary):
                    confirm_peer()
                    speed.reset_mock()
                    assert tick(.25) == tick(6.) == 1.
                    assert all(call.args != (True,) for call in speed.call_args_list)
            confirm_peer()
            with patch.dict(match.independent_playback, peer=now):
                assert tick(.25) == tick(6.) == 1.
            assert tick(.25) == 1. and tick(5.) == .98
            replacement = Mock(state='playing')
            with patch.object(native, 'player', replacement):
                assert tick(.25) == 1.
                speed.assert_called_with(False)
                replacement.set_sync_slowdown.assert_not_called()

            confirm_peer()
            assert tick(.25) == 1. and tick(5.) == .98
            match.automatic.click()
            speed.assert_called_with(False)
            assert match.playback_rate == 1. and not adapter.slowdown.active
            speed.reset_mock()
            assert tick(.25) == tick(6.) == 1.
            speed.assert_not_called()
        finally:
            if match.automatic.isChecked():
                match.automatic.click()
            peer.delay.setValue(saved)
            telemetry.close()


def check_recovery(adapter, history, image):
    import math

    recovery, match = adapter.recovery, adapter.match
    assert recovery.phase == 'armed'
    original = dict(recovery.readings)
    saved_delay = match.rows['peer'].delay.value()
    history.segment_at = lambda _stamp: history
    wrong_show = 0

    def peer_band(_history, target, region, cancelled):
        assert history is _history and not cancelled.is_set() and region
        return [(target - (20-i)*.075, image) for i in range(21)]

    def ocr(bands, _cancelled):
        values = {}
        for key, band in bands.items():
            old = original[key]
            clock, _error = old.at_anchor(1)
            values[key] = [math.floor(clock + stamp - old.anchor + (wrong_show if key == 'peer' else 0))
                           for stamp, _image in band]
        return values, ''

    def reconnect():
        match.native_picture.epoch += 1
        recovery.tick()
        assert recovery.phase == 'sampling'
        source = adapter.live_source()
        assert adapter.wants_frame(source, 500 + match.native_picture.epoch)
        return source

    def sample(source, position):
        for index in range(23):
            pos = position + index * .075
            adapter.push_frame(source, pos, pos + .035, 100., image)
        recovery.tick()
        assert recovery.job is not None
        recovery.job.result(timeout=3)
        recovery.tick()

    with patch.object(adapter.clock, 'capture_band', peer_band), patch.object(adapter.clock, 'recognize_bands', ocr):
        source = reconnect()
        sample(source, 36.)
        assert recovery.first is not None and recovery.phase == 'sampling'
        sample(source, 40.)
        assert recovery.phase == 'verified' and match.rows['peer'].delay.value() == saved_delay

        # The new program still ticks regularly but its clock disagrees with
        # the reviewed lock. Two agreeing new bands alone cannot authorize it.
        source = reconnect()
        wrong_show = 1
        sample(source, 44.)
        sample(source, 48.)
        assert recovery.phase == 'review' and match.rows['peer'].delay.value() == saved_delay
        source = reconnect()
        match.rows['peer'].delay.setValue(saved_delay + .25)
        recovery.tick()
        assert recovery.phase == 'idle' and not recovery.timer.isActive()
        assert match.rows['peer'].delay.value() == saved_delay + .25


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--match-archive', type=Path, required=True)
    args = parser.parse_args()
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1] / 'plugins')]
    with TemporaryDirectory() as folder:
        with ZipFile(args.match_archive) as archive:
            archive.extractall(folder, members=[name for name in archive.namelist() if name.endswith('.py')])
        sys.path.insert(0, folder)
        check()
    print('PASS: clock mode restore, native bounds, slowdown, telemetry timing, countdown and matching')
