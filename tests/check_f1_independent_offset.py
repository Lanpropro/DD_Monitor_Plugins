"""Check the stock independent-playback button with an IPTV reference in F1."""
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QAbstractButton


def check_independent_offset(match):
    main, peer = match.rows.values()
    assert match.main.currentData() == main.room_id
    module = type(match).__module__.rsplit('.', 1)[0]
    refresh = import_module(module + '.presentation')._sync_delay_controls
    history = SimpleNamespace(bounds=lambda: (90., 105.))
    # The actual button, manual offset spinbox and stock render-time feedback
    # run normally. No stream or audio device is required for this timeline.
    with (patch.object(main, 'platform', SimpleNamespace(kind='m3u')),
          patch.object(peer, 'decoder', SimpleNamespace(history=history)),
          patch.object(match, 'render'), patch.object(match, 'analyse'), patch.object(match, 'show_comparison'),
          patch.object(match.audio, 'clock', return_value=100.),
          patch.object(match, 'live_clock', return_value=100.),
          patch.object(match.native_picture, 'scene_time', return_value=100.)):
        match._native_controls(main)
        with patch.object(match, 'running', True):
            peer.delay.setValue(1.5)
            peer.independent.click()
            assert peer.room_id in match.independent_playback and peer.independent.isChecked()
            peer.delay.setValue(2.5)
            peer.independent.click()
            assert peer.room_id not in match.independent_playback and not peer.independent.isChecked()
            assert peer.room_id not in match.independent_shifts
            # On stock 2.1 leaving independent activates auto alignment. Each
            # render then adds the buffer reserve to its own previous offset.
            for _ in range(15):
                refresh(match, match.target_shifts())
            assert peer.delay.value() == peer.previous_delay == 2.5, peer.delay.value()
            assert not match.alignment.automatic and not match.automatic.isChecked()
            peer.delay.setValue(-1.)
            refresh(match, match.target_shifts())
            assert peer.delay.value() == peer.previous_delay == -1.
    match._native_controls(None)
    with patch.object(match, 'retry_alignment') as retry:
        match.independent_playback[peer.room_id] = (0., 90.)
        peer.independent.click()
        retry.assert_called_once_with(peer.room_id)
        assert peer.room_id not in match.independent_playback


def check_reference_change(match):
    main, peer = match.rows.values()
    assert match.add_room('103')
    third = match.rows['103']
    # Use the real selector, shift calculation and delay widgets. Only stream
    # acquisition and display are suspended while exercising the live switch.
    with (patch.object(main, 'platform', SimpleNamespace(kind='m3u')),
          patch.object(match, '_start_row'), patch.object(match, '_stop_row'),
          patch.object(match, 'render'), patch.object(match, 'show_comparison'),
          patch.object(match, 'running', True)):
        peer.main_button.click()
        main.main_button.click()
        match.alignment.manual_locked = True
        peer.delay.setValue(1.)
        third.delay.setValue(-2.5)
        for row, expected in ((peer, [-1., 0., -3.5]), (third, [2.5, 3.5, 0.]),
                              (main, [0., 1., -2.5]), (peer, [-1., 0., -3.5]), (main, [0., 1., -2.5])):
            row.main_button.click()
            assert match.alignment.reference == row.room_id
            offsets = [r.delay.value() for r in (main, peer, third)]
            assert offsets == expected, (row.room_id, offsets, expected)
            assert [r.previous_delay for r in (main, peer, third)] == expected

    check_native_reference_change(match)


def check_native_reference_change(match):
    main, peer, third = match.rows.values()
    assert match.add_room('104')
    independent = match.rows['104']
    rows = list(match.rows.values())
    native = match.native_picture
    platform = Mock(kind='m3u', **{'play_url.return_value': ('fixture', 250, 'm3u_live', {}),
                                  'room_quality_options.return_value': []})
    source = import_module(type(match).__module__.rsplit('.', 1)[0] + '.source_control')

    def player(*_args, **_kwargs):
        return Mock(paused=False, state='playing', **{'playback_timing.return_value': (100., None),
                                                     'cached_seek_ranges.return_value': [(0., 200.)],
                                                     'seek_cached.return_value': True})

    def ordinary(_match, row):
        row.decoder = Mock(seed={'highest_quality': False}, fps=25,
                           **{'history.bounds.return_value': (90., 110.)})

    def offsets():
        return [row.delay.value() for row in rows]

    def select(row, expected):
        previous = native.player
        row.main_button.click()
        assert native.row is row and match.alignment.reference == row.room_id
        assert offsets() == expected, (row.room_id, offsets(), expected)
        assert [r.previous_delay for r in rows] == expected
        assert row.decoder is None and row.chat is None
        if previous is not None:
            previous.release.assert_called_once()

    with (patch.object(main, 'platform', platform), patch.object(peer, 'platform', platform),
          patch.object(third, 'platform', platform), patch.object(independent, 'platform', platform),
          patch.object(match.context, 'create_workspace_player', side_effect=player),
          patch.object(match.context, 'notify') as notify,
          patch.object(source, '_start_row', side_effect=ordinary),
          patch.object(match, '_apply_crop_quality'), patch.object(match, 'render'),
          patch.object(match, 'show_comparison'), patch.object(match, 'running', True)):
        try:
            main.main_button.click()
            ordinary(match, independent)
            for row, trim in zip(rows, (2., -.5, 1.25, -3.25)):
                row.delay.setValue(trim)
            assert native.delay == 2.
            match.alignment.manual_locked = True
            independent.independent.click()
            anchor = match.independent_playback[independent.room_id]

            select(peer, [2.5, 0., 1.75, -2.75])
            shifts = match.target_shifts()
            assert abs(shifts[peer.room_id] - shifts[main.room_id] - 8.5) < .001
            assert abs(shifts[peer.room_id] - shifts[third.room_id] - 7.75) < .001
            assert match.independent_playback == {independent.room_id: anchor}
            select(main, [0., -2.5, -.75, -5.25])
            assert match.independent_playback == {independent.room_id: anchor}
            select(independent, [5.25, 2.75, 4.5, 0.])
            assert not match.independent_playback and independent.room_id not in match.independent_shifts

            # Report only rows whose new relative trim exceeds a stock limit.
            # A row exactly at +/-60 is representable and needs no warning.
            notify.assert_not_called()
            main.delay.setValue(55.)
            third.delay.setValue(-55.)
            select(main, [0., -52.25, -60., -55.])
            notify.assert_called_once_with('切换主画面后的手动偏移：' + third.label() + '已到下限 -60 秒')
            assert native.f1_replay.restore_delay is None
            native.player.seek_cached.assert_not_called()
            assert all(abs(lag) < .001 for lag in match.alignment.lags.values())
            notify.reset_mock()
            select(third, [60., 7.75, 0., 5.])
            notify.assert_not_called()
            main.delay.setValue(55.)
            peer.delay.setValue(-55.)
            select(peer, [60., 0., 55., 60.])
            notify.assert_called_once_with('切换主画面后的手动偏移：' + main.label() + '已到上限 +60 秒')
            select(independent, [0., -60., -5., 0.])

            match.alignment.manual_locked = False
            main.delay.setValue(10.)
            select(main, [0., -60., -5., 0.])
            assert native.f1_replay.restore_delay is None

            lock = match.findChild(QAbstractButton, 'F1OffsetLock')
            for row, trim in zip(rows, (2., -.5, 1.25, -3.25)):
                row.delay.setValue(trim)
            lock.click()
            assert lock.isChecked() and not match.automatic.isEnabled()
            independent.independent.click()
            anchor = match.independent_playback[independent.room_id]
            select(peer, [2.5, 0., 1.75, -2.75])
            select(main, [0., -2.5, -.75, -5.25])
            assert match.independent_playback == {independent.room_id: anchor}
            independent.independent.click()
            lock.click()
            assert not lock.isChecked() and not match.alignment.manual_locked
            assert match.automatic.isEnabled() and not match.automatic.isChecked()
            select(peer, [0., 0., -.75, -5.25])

            # A separate timer-dialog Apply is kept when the explicit lock is released.
            main.delay.setValue(1.)
            lock.click()
            match.alignment.manual_locked = True
            lock.click()
            select(main, [0., -1., -1.75, -6.25])
            assert match.alignment.manual_locked
        finally:
            native.release()
            for row in rows:
                match._stop_row(row)


if __name__ == '__main__':
    from check_f1_monitor import main
    main()
