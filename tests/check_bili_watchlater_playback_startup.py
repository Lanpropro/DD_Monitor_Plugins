"""Paused startup readiness and bounded, credential-free audio evidence."""
import json
from concurrent.futures import Future
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from check_bili_watchlater import plugin_module, models, streams
from ddm_plugin_bili_watchlater import acceptance_trace as trace


class StartupTests(unittest.TestCase):
    def make_playback(self, *, ready=True, position=30., duration=60.):
        owner = plugin_module.BiliWatchLaterPlugin()
        item = models.WatchLaterItem(bvid='BV1xx411c7mD')
        tile = Mock(room={'watchlater_bvid': item.bvid}, paused=True, _player_active=False,
                    _buffering=False)
        tile.recording_button = None
        binding = plugin_module._VodBinding(item, object(), tile)
        binding.state = 'paused'
        binding.stream = SimpleNamespace(is_dash=True, audio_url='secret-audio-url')
        properties = {'duration': duration, 'time-pos': position, 'vo-configured': ready}
        player = Mock()
        player._prop.side_effect = lambda key, default=None: properties.get(key, default)
        owner._host_player = lambda _: player
        for name in ('_sync_fullscreen_state', '_sync_subtitle_control', '_sync_position_badge'):
            setattr(owner, name, Mock())
        owner.playback.apply_subtitle = Mock()
        owner.playback.maybe_prefetch = Mock()
        return owner, binding, tile, player, properties

    def test_unknown_initial_time_preserves_saved_progress_and_duration(self):
        owner, binding, tile, _, _ = self.make_playback(ready=False, position=None, duration=0.)
        binding.progress, binding.duration = 123., 600.
        widget = Mock()
        owner._bar_progress[id(tile)] = dict(widget=widget, visible=True)
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        widget.set_position.assert_called_once_with(123.)
        widget.set_duration.assert_called_once_with(600.)
        self.assertEqual(binding.progress, 123.)

    def test_restore_seek_keeps_saved_time_until_player_acknowledges_it(self):
        owner, binding, tile, _, props = self.make_playback(ready=False, position=0.)
        binding.progress = binding.pending_seek = 123.
        widget = Mock()
        owner._bar_progress[id(tile)] = dict(widget=widget, visible=True)
        owner.playback.mpv_command = Mock(return_value=True)
        with patch.object(trace, 'record'):
            for position, seeking in ((0., True), (0., False), (123., False)):
                props.update({'time-pos': position, 'seeking': seeking})
                owner.playback.tick_binding(binding, [tile])
                self.assertEqual(binding.progress, 123.)
        self.assertEqual([call.args[0] for call in widget.set_position.call_args_list], [123., 123., 123.])
        owner.playback.mpv_command.assert_called_once_with(owner._host_player(tile), 'seek', 123., 'absolute')
        self.assertEqual(binding.pending_seek, 0.)

    def test_actual_zero_without_pending_restore_is_not_hidden(self):
        owner, binding, tile, _, _ = self.make_playback(position=0.)
        binding.progress = 123.
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        self.assertEqual(binding.progress, 0.)

    def test_manual_seek_to_zero_cancels_pending_restore(self):
        owner, binding, tile, player, _ = self.make_playback(position=0.)
        binding.pending_seek, binding.seek_issued = 123., True
        owner._player_for_binding = lambda _: player
        owner.playback.mpv_command = Mock(return_value=True)
        owner.playback.seek_binding(binding, 0.)
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        self.assertEqual((binding.pending_seek, binding.progress), (0., 0.))
        self.assertFalse(binding.seek_issued)
        owner.playback.mpv_command.assert_called_once_with(player, 'seek', 0., 'absolute')

    def test_fullscreen_quality_handoff_uses_latest_pause_position_only_for_same_part(self):
        from ddm_plugin_bili_watchlater.workers import VodResolveRequest
        for quality, expected in ((80, 33.5), (None, 0.)):
            with self.subTest(quality=quality):
                owner, binding, tile, _, _ = self.make_playback(position=33.5)
                owner._host_tiles = lambda: [tile]
                owner._bindings[binding.bvid] = binding
                playback = owner.playback
                stream = object()
                with patch.object(playback, 'cookie_snapshot', return_value={}), \
                        patch.object(VodResolveRequest, 'start'), patch.object(playback, 'inject_playback') as inject:
                    playback.start_resolution(binding, start=0., qn=quality)
                    playback.on_vod_completed(binding.request_id, playback.account_generation, stream)
                inject.assert_called_once_with(binding, stream, expected)

    def test_closed_reserved_slot_rejects_late_stream_even_with_same_empty_room_id(self):
        owner, binding, tile, _, _ = self.make_playback()
        tile.room = {}
        binding.request_id = 7
        owner._host_tiles = lambda: [tile]
        owner._bindings[binding.bvid] = binding
        owner.playback.cell_vod[id(binding.cell)] = 7
        owner.playback.vod_context[7] = dict(tile=tile, cell=binding.cell, generation=0,
            bvid=binding.bvid, expected_room='', expected_video=binding.bvid)
        with patch.object(owner.playback, 'inject_playback') as inject:
            owner.playback.on_vod_completed(7, 0, object())
        inject.assert_not_called()

    def test_failed_restore_seek_warns_once_and_does_not_retry_forever(self):
        owner, binding, tile, _, _ = self.make_playback(position=0.)
        binding.pending_seek = binding.progress = 123.
        owner.playback.mpv_command = Mock(return_value=False)
        owner._notify_warning = Mock()
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
            owner.playback.tick_binding(binding, [tile])
        owner._notify_warning.assert_called_once()
        self.assertEqual(owner.playback.mpv_command.call_count, 1)

    def test_paused_loaded_frame_clears_connecting_without_resuming(self):
        owner, binding, tile, player, _ = self.make_playback()
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        tile.set_video_active.assert_called_once_with(True)
        tile.set_buffering.assert_called_once_with(False)
        tile.set_status.assert_called_once_with('')
        tile.set_paused.assert_called_once_with(True)
        player.set_paused.assert_not_called()
        self.assertEqual(binding.state, 'paused')

    def test_metadata_or_position_alone_does_not_claim_a_ready_frame(self):
        for ready, position in ((False, 30.), (True, None)):
            with self.subTest(ready=ready, position=position):
                owner, binding, tile, _, _ = self.make_playback(ready=ready, position=position)
                with patch.object(trace, 'record'):
                    owner.playback.tick_binding(binding, [tile])
                tile.set_video_active.assert_not_called()
                tile.set_status.assert_not_called()

    def test_active_paused_frame_does_not_repeat_ui_transition(self):
        owner, binding, tile, _, _ = self.make_playback()
        tile._player_active = True
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        tile.set_status.assert_not_called()

    def test_pausing_during_refill_clears_only_stale_feedback_after_cache_recovers(self):
        owner, binding, tile, player, props = self.make_playback()
        binding.state = 'playing'
        tile._player_active = tile._buffering = True
        tile.set_buffering.side_effect = lambda value: setattr(tile, '_buffering', value)
        props['paused-for-cache'] = True
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
            self.assertEqual(binding.state, 'paused')
            tile.pause_overlay.stop.assert_called_once_with()
            tile.set_buffering.assert_not_called()
            tile.set_status.assert_not_called()
            props['paused-for-cache'] = False
            owner.playback.tick_binding(binding, [tile])
            owner.playback.tick_binding(binding, [tile])
        tile.set_video_active.assert_not_called()
        tile.set_buffering.assert_called_once_with(False)
        tile.set_status.assert_called_once_with('')
        tile.set_paused.assert_called_once_with(True)
        player.set_paused.assert_not_called()
        self.assertEqual((binding.state, binding.progress), ('paused', 30.))

    def test_buffering_vod_skips_pause_overlay_before_its_first_paint(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from ddm_plugin_bili_watchlater.tile_presentation import _TileEventFilter
        owner, binding, _, _, _ = self.make_playback()
        tile = QWidget()
        tile.room = {'watchlater_bvid': binding.bvid}
        tile._buffering = True
        tile.video = QWidget(tile)
        tile.pause_overlay = QWidget(tile)
        tile.pause_overlay.hide()
        events = _TileEventFilter(owner)
        tile.pause_overlay.installEventFilter(events)
        try:
            tile.show()
            # A previous pause leaves a native child window for subsequent pauses.
            if QApplication.platformName() == 'windows':
                import ctypes
                from ctypes.wintypes import HWND
                hwnd = HWND(int(tile.pause_overlay.winId()))
                native_visible = ctypes.windll.user32.IsWindowVisible
                tile._buffering = False
                tile.pause_overlay.show()
                self.assertTrue(native_visible(hwnd))
                tile.pause_overlay.hide()
                tile._buffering = True
            tile.pause_overlay.show()
            self.assertFalse(tile.pause_overlay.isVisible())
            if QApplication.platformName() == 'windows':
                self.assertFalse(native_visible(hwnd))
            tile._buffering = False
            tile.pause_overlay.show()
            self.assertTrue(tile.pause_overlay.isVisible())
            tile.pause_overlay.hide()
            tile.room, tile._buffering = {'room_id': '123'}, True
            tile.pause_overlay.show()
            self.assertTrue(tile.pause_overlay.isVisible())
        finally:
            tile.pause_overlay.removeEventFilter(events)
            tile.close()

    def test_paused_feedback_waits_for_current_video_frame(self):
        for flag in ('paused-for-cache', 'seeking', 'idle-active', 'eof-reached'):
            for active in (True, False):
                with self.subTest(flag=flag, active=active):
                    owner, binding, tile, _, props = self.make_playback()
                    tile._player_active, tile._buffering = active, True
                    props[flag] = True
                    with patch.object(trace, 'record'):
                        owner.playback.tick_binding(binding, [tile])
                    tile.set_video_active.assert_not_called()
                    tile.set_buffering.assert_not_called()
                    tile.set_status.assert_not_called()
                    tile.set_paused.assert_not_called()

    def test_paused_loading_never_acknowledges_previous_frame_while_resolving(self):
        owner, binding, tile, _, _ = self.make_playback()
        binding.state = 'resolving'
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        tile.set_video_active.assert_not_called()
        tile.set_status.assert_not_called()

    def test_audio_sample_counts_tracks_without_serializing_identifiers(self):
        _, binding, tile, player, props = self.make_playback()
        props.update({'track-list': [dict(type='audio', selected=True, title='secret-title',
                      external_filename='secret-url'), dict(type='video')],
                      'audio-params': {'format': 'secret-format'},
                      'audio-out-params': {'format': 'secret-format'}, 'volume': 70.})
        with patch.object(trace, 'record') as record:
            for index in range(100):
                tile.paused = index % 2 == 0
                trace.playback_sample(binding, player)
        self.assertEqual(record.call_count, 8)
        first = record.call_args_list[0].kwargs
        self.assertEqual(first['audio_tracks'], 1)
        self.assertEqual(first['selected_audio'], 1)
        self.assertTrue(first['audio_output'])
        self.assertEqual(first['volume'], 70.)
        text = json.dumps([call.kwargs for call in record.call_args_list])
        self.assertNotIn('secret', text)
        self.assertNotIn(binding.bvid, text)

    def test_new_decoder_session_reattaches_dash_audio_after_load_once(self):
        owner, binding, tile, player, props = self.make_playback(position=None, duration=0.)
        binding.audio_session = 'old'
        player.play_session = 'new'
        command = player.player.command_async
        command.return_value = Future()
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
            command.assert_not_called()
            props['time-pos'] = 0.
            owner.playback.tick_binding(binding, [tile])
            command.return_value.set_result(None)
            props['track-list'] = [dict(type='audio', selected=True, external=True)]
            owner.playback.tick_binding(binding, [tile])
        command.assert_called_once_with('audio-add', binding.stream.audio_url, 'select')
        self.assertEqual(binding.pending_audio, '')

    def test_dash_audio_uses_selected_track_backups_then_lower_bandwidth(self):
        dash = dict(video=[dict(id=80, baseUrl='https://media/v')], audio=[
            dict(id=30216, bandwidth=1, baseUrl='https://media/low'),
            dict(id=30280, bandwidth=9, baseUrl='https://media/main',
                 segment_base=dict(index_range='9-88'),
                 backupUrl=['https://media/main', 'file:///no', 'https://media/alt']),
            dict(id=30250, bandwidth=10, baseUrl='https://media/dolby')])
        stream = streams._from_dash(dict(dash=dash), 'test', 'fixture')
        self.assertEqual(stream.audio_url, 'https://media/main')
        self.assertEqual((stream.audio_index, stream.audio_mirrors), ('9-88', ('https://media/alt',)))
        self.assertEqual(stream.audio_backup_urls, ('https://media/alt','https://media/low'))

    def test_failed_external_audio_tries_backup_without_pausing_or_adding_twice(self):
        owner, binding, tile, player, props = self.make_playback()
        binding.stream.audio_backup_urls = ('https://media/backup',)
        owner._notify_warning = Mock()
        player.play_session = 'session'
        owner.playback.prepare_audio(binding, player.play_session)
        failed, ready = Future(), Future()
        command = player.player.command_async
        command.side_effect = [failed, ready]
        with patch.object(trace, 'record'):
            for _ in range(6):
                owner.playback.tick_binding(binding, [tile])
            command.assert_called_once_with('audio-add', binding.stream.audio_url, 'select')
            failed.set_exception(RuntimeError('network error'))
            for _ in range(3):
                owner.playback.tick_binding(binding, [tile])
            command.assert_called_with('audio-add', 'https://media/backup', 'select')
            ready.set_result(None)
            props['track-list'] = [dict(type='audio', selected=True, external=True)]
            for _ in range(3):
                owner.playback.tick_binding(binding, [tile])
        self.assertEqual(command.call_count, 2)
        self.assertFalse(binding.pending_audio)
        self.assertEqual(binding.progress, 30.)
        self.assertEqual(binding.state, 'paused')
        owner._notify_warning.assert_not_called()

    def test_audio_failure_is_bounded_and_does_not_log_media_urls(self):
        owner, binding, tile, player, props = self.make_playback()
        player.play_session = 'session'
        owner.playback.prepare_audio(binding, player.play_session)
        owner._notify_warning = Mock()
        player.player.command_async.side_effect = RuntimeError('secret')
        with patch.object(trace, 'record') as record:
            for _ in range(12):
                owner.playback.tick_binding(binding, [tile])
        self.assertEqual(player.player.command_async.call_count, 3)
        self.assertFalse(binding.pending_audio)
        owner._notify_warning.assert_called_once()
        self.assertNotIn('secret', str(record.call_args_list)+str(owner._notify_warning.call_args_list))

    def test_new_decoder_session_leaves_muxed_audio_to_player(self):
        owner, binding, tile, player, _ = self.make_playback(position=0.)
        binding.stream = SimpleNamespace(is_dash=False, audio_url='')
        binding.audio_session = 'old'
        player.play_session = 'new'
        owner.playback.mpv_command = command = Mock()
        with patch.object(trace, 'record'):
            owner.playback.tick_binding(binding, [tile])
        command.assert_not_called()

    def watch_audio(self, *, dash=True):
        owner, binding, tile, player, props = self.make_playback(duration=7210.)
        tile.paused = False
        binding.state = 'playing'
        binding.stream.is_dash = dash
        player.play_session = 'session'
        owner.playback.prepare_audio(binding, player.play_session)
        props['track-list'] = [dict(type='audio', selected=True, external=True, id=7)]
        def sample(position, pts, **flags):
            props.update({'time-pos': position, 'audio-pts': pts, **flags})
            with patch.object(trace, 'record'):
                owner.playback.tick_binding(binding, [tile])
        return binding, player, sample

    def audio_failure(self):
        binding, player, sample = self.watch_audio()
        binding.stream.audio_backup_urls = ('file:///bad', 'https://audio/alt')
        cmd = player.player.command_async
        sample(10., 10.)
        sample(10.3, 10.3)
        sample(10.6, None)
        cmd.assert_not_called()
        first = Future()
        cmd.return_value = first
        sample(10.9, None)
        self.assertEqual(cmd.call_args.args[:3], ('audio-add', binding.stream.audio_url, 'auto'))
        main = dict(type='audio', external=True, selected=True, id=7)
        new = dict(type='audio', external=True, selected=False, id=8, title=cmd.call_args.args[3])
        return binding, sample, cmd, first, main, new

    def test_slow_audio_request_does_not_block_backup_or_reselect_after_switch(self):
        binding, sample, cmd, first, main, new = self.audio_failure()
        other = cmd.return_value = Future()
        sample(11.2, None)
        self.assertEqual(cmd.call_args.args[:3], ('audio-add', 'https://audio/alt', 'auto'))
        backup = dict(id=9, type='audio', external=True, selected=False, title=cmd.call_args.args[3])
        other.set_result(None)
        sample(11.5, None, **{'track-list': [main, backup]})
        cmd.assert_called_with('set', 'aid', '9')
        main['selected'], backup['selected'] = False, True
        sample(11.8, 11.8)
        cmd.assert_called_with('set', 'aid', '9')
        sample(12.1, 12.1)
        cmd.assert_called_with('audio-remove', 7)
        first.set_result(None)
        sample(12.4, 12.4, **{'track-list': [new, backup]})
        cmd.assert_called_with('audio-remove', 8)
        self.assertEqual(cmd.call_count, 5)
        self.assertEqual(binding.state, 'playing')

    def test_primary_wins_while_backup_is_loading_and_late_backup_is_removed(self):
        binding, sample, cmd, first, main, new = self.audio_failure()
        other = cmd.return_value = Future()
        sample(11.2, None)
        backup = dict(id=9, type='audio', external=True, selected=False, title=cmd.call_args.args[3])
        first.set_result(None)
        sample(11.5, None, **{'track-list': [main, new]})
        cmd.assert_called_with('set', 'aid', '8')
        main['selected'], new['selected'] = False, True
        other.set_result(None)
        sample(11.8, 11.8, **{'track-list': [main, new, backup]})
        sample(12.1, 12.1)
        self.assertEqual([call.args for call in cmd.call_args_list[3:]],
                         [('audio-remove', 7), ('audio-remove', 9)])
        self.assertFalse(binding.audio_watch.reloading)

    def test_timed_out_audio_preparations_warn_once_and_never_switch_late(self):
        binding, sample, cmd, first, main, new = self.audio_failure()
        other = cmd.return_value = Future()
        sample(11.2, None)
        backup = dict(id=9, type='audio', external=True, selected=False, title=cmd.call_args.args[3])
        watch = binding.audio_watch
        warn = Mock()
        player = Mock()
        player.player.command_async = cmd
        props = {'track-list': [main]}
        player._prop.side_effect = lambda key, default=None: props.get(key, default)
        for i in range(1, 50):
            watch.sample(player, 11.2 + .3*i, 100., warn)
        warn.assert_called_once()
        first.set_result(None)
        other.set_result(None)
        props['track-list'] += [new, backup]
        watch.sample(player, 26.2, 100., warn)
        self.assertEqual([call.args for call in cmd.call_args_list[2:]],
                         [('audio-remove', 8), ('audio-remove', 9)])

    def test_recovered_original_discards_late_tracks_without_switch(self):
        binding, sample, cmd, first, main, new = self.audio_failure()
        other = cmd.return_value = Future()
        sample(11.2, None)
        backup = dict(id=9, type='audio', external=True, selected=False, title=cmd.call_args.args[3])
        first.set_result(None)
        sample(11.5, 11.5, **{'track-list': [main, new]})
        sample(11.8, 11.8)
        other.set_result(None)
        sample(12.1, 12.1, **{'track-list': [main, backup]})
        self.assertEqual([call.args for call in cmd.call_args_list[2:]],
                         [('audio-remove', 8), ('audio-remove', 9)])
        self.assertFalse(binding.audio_watch.reloading)

    def test_audio_recovery_rearms_in_seconds_and_limits_repeated_requests(self):
        binding, player, sample = self.watch_audio()
        command = player.player.command_async
        command.return_value = Future()
        command.return_value.set_exception(RuntimeError('unavailable'))
        sample(1., 1.)
        sample(1.3, 1.3)
        with patch('ddm_plugin_bili_watchlater.audio_watch.monotonic', return_value=10.) as clock:
            for attempt in range(5):
                start = 1.6 + 1.5 * attempt
                sample(start, None)
                sample(start + .3, None)
                for i in (2, 3, 4):
                    sample(start + .3 * i, start + .3 * i)
                self.assertEqual(command.call_count, min(3, attempt + 1))
            for i in range(50):
                sample(9.1 + .3 * i, None)
            self.assertEqual(command.call_count, 3)
            clock.return_value = 41.
            sample(24.1, None)
            sample(24.4, None)
            sample(24.7, None)
        self.assertEqual(command.call_count, 4)

    def test_pending_audio_recovery_ignores_seek_pause_and_changed_selection(self):
        for flag in ('seeking', 'pause', 'paused-for-cache', 'other'):
            with self.subTest(flag=flag):
                _, sample, cmd, first, main, new = self.audio_failure()
                first.set_result(None)
                if flag == 'other':
                    main['id'] = 20
                sample(11.2, None, **{flag: True, 'track-list': [main, new]})
                sample(11.5, 11.5, **{flag: False})
                self.assertFalse(any(c.args[0] == 'set' for c in cmd.call_args_list))
                cmd.assert_called_with('audio-remove', 8)

    def test_frozen_clock_prepares_once_and_one_good_tick_does_not_rearm(self):
        _, player, sample = self.watch_audio()
        sample(1., 1.)
        sample(1.3, 1.3)
        for i in range(1, 5):
            sample(1.3 + .3 * i, 1.3)
        player.player.command_async.assert_not_called()
        sample(2.8, 1.3)
        self.assertEqual(player.player.command_async.call_count, 1)
        sample(3.1, 3.1)
        for i in range(1, 50):
            sample(3.1 + .3 * i, None)
        self.assertEqual(player.player.command_async.call_count, 1)

    def test_watchdog_ignores_muxed_media_unstarted_and_unselected_tracks(self):
        for mode in ('muxed', 'unstarted', 'unselected', 'internal', 'end'):
            with self.subTest(mode=mode):
                _, player, sample = self.watch_audio(dash=mode != 'muxed')
                if mode != 'unstarted':
                    sample(10., 10.)
                    sample(11., 11.)
                for second in range(12, 27):
                    sample(second if mode != 'end' else 7206. + (second - 12) / 2., None,
                           **{'track-list': [dict(type='audio', selected=mode != 'unselected',
                                                   external=mode != 'internal', id=7)]})
                player.player.command_async.assert_not_called()

    def test_audio_watchdog_ignores_seeks_pauses_buffering_and_transient_gaps(self):
        _, player, sample = self.watch_audio()
        sample(10., 10.)
        sample(11., 11.)
        sample(11.3, 11.)
        sample(11.6, None)
        sample(11.9, 11.9)
        for key in ('seeking', 'pause', 'paused-for-cache'):
            for second in range(12, 27):
                sample(second, None, **{key: True})
            sample(20., 20., **{key: False})
        sample(200., None)
        sample(201., None)
        sample(202., 202.)
        for _ in range(15):
            sample(202., None)
        player.player.command_async.assert_not_called()

    def stalled_video(self):
        owner, binding, tile, player, props = self.make_playback(position=946., duration=6341.)
        binding.state, tile.paused = 'playing', False
        binding.progress, binding.quality, binding.part = 945.8, 80, 1
        binding.stream = streams.VodStream(
            'https://video/main', ('https://video/main', 'file:///bad', 'https://video/a',
                                   'https://video/a', 'https://video/b', 'https://video/c'),
            is_dash=True, audio_url='https://audio/main', audio_backup_urls=('https://audio/b',),
            qn=80, cid=42)
        owner._bindings[binding.bvid] = binding
        owner._ensure_tile_widgets = Mock()
        player.play_session = 's1'
        player.state = 'error'
        props['paused-for-cache'] = True
        return owner.playback, binding, tile, player, props

    def video_only_eof(self):
        playback, binding, tile, player, props = self.stalled_video()
        player.state = 'playing'
        playback.prepare_audio(binding, player.play_session)
        playback.inject_playback = Mock()
        props.update({'paused-for-cache': False, 'eof-reached': False,
                      'track-list': [dict(type='audio', external=True, selected=True)],
                      'audio-out-params': {'samplerate': 48000},
                      'demuxer-cache-duration': 0., 'cache-speed': 0,
                      'demuxer-cache-state': {'eof': True, 'fw-bytes': 0, 'cache-end': 2029.918}})

        def tick(position, audio=None):
            props.update({'time-pos': position, 'audio-pts': position if audio is None else audio})
            with patch.object(trace, 'record'):
                playback.tick_binding(binding, [tile])

        return playback, binding, player, props, tick

    def test_video_only_eof_recovers_at_current_position_while_audio_keeps_playing(self):
        playback, binding, player, props, tick = self.video_only_eof()
        tick(2030.1)
        tick(2031.1)
        playback.inject_playback.assert_not_called()
        tick(2031.4)
        playback.inject_playback.assert_called_once()
        _, stream, start = playback.inject_playback.call_args.args
        self.assertEqual((stream.url, stream.qn, stream.cid, start, binding.part),
                         ('https://video/a', 80, 42, 2031.4, 1))
        self.assertEqual(binding.recovery.attempts, 1)
        self.assertFalse(binding.ended)

    def test_video_only_eof_without_backup_silences_old_track_during_refetch(self):
        playback, binding, player, props, tick = self.video_only_eof()
        binding.stream.backup_urls = ()
        playback.start_resolution = Mock()
        tick(2031.1)
        tick(2031.4)
        tick(2031.7)
        player.set_paused.assert_called_once_with(True)
        playback.inject_playback.assert_not_called()
        playback.start_resolution.assert_called_once_with(binding, start=2031.4, recovering=True)

    def test_video_only_eof_needs_drained_video_and_advancing_audio_away_from_end(self):
        for change in ('muxed', 'pause', 'seeking', 'paused-for-cache', 'no-output',
                       'cached', 'not-eof', 'missing-end', 'end', 'still-audio', 'closed'):
            with self.subTest(change=change):
                playback, binding, player, props, tick = self.video_only_eof()
                cache = props['demuxer-cache-state']
                if change == 'muxed':
                    binding.stream.is_dash = False
                    playback.prepare_audio(binding, player.play_session)
                elif change == 'no-output':
                    props['audio-out-params'] = None
                elif change == 'cached':
                    cache['fw-bytes'] = 4096
                elif change == 'not-eof':
                    cache['eof'] = False
                elif change == 'missing-end':
                    del cache['cache-end']
                elif change == 'end':
                    props['duration'] = 2035.
                elif change == 'closed':
                    playback.bindings.clear()
                elif change != 'still-audio':
                    props[change] = True
                for pos in (2031.2, 2031.5, 2031.8, 2032.1):
                    tick(pos, 2031.2 if change == 'still-audio' else pos)
                playback.inject_playback.assert_not_called()

    def test_video_only_eof_confirmation_does_not_cross_seek_session_or_recovery(self):
        for change in ('seek', 'manual', 'session', 'recovered', 'jump'):
            with self.subTest(change=change):
                playback, binding, player, props, tick = self.video_only_eof()
                tick(2031.2)
                if change == 'session':
                    player.play_session = 'replacement'
                elif change == 'manual':
                    playback._finish_manual_seek(binding, 2031., False)
                elif change == 'seek':
                    props['seeking'] = True
                    tick(2031.4)
                    props['seeking'] = False
                elif change == 'recovered':
                    props['demuxer-cache-duration'] = 3.
                    tick(2031.4)
                    props['demuxer-cache-duration'] = 0.
                tick(2040. if change == 'jump' else 2031.6)
                playback.inject_playback.assert_not_called()

    def test_stall_uses_distinct_backups_then_one_fresh_resolve(self):
        playback, binding, tile, player, props = self.stalled_video()
        playback.inject_playback = Mock()
        playback.start_resolution = Mock()
        binding.card = Mock()
        for index, suffix in enumerate(('a', 'b')):
            player.play_session = str(index)
            playback.on_host_player_state(binding, 'error')
            binding.card.show_error.assert_not_called()
            playback.tick_binding(binding, [tile])
            _, stream, position = playback.inject_playback.call_args.args
            self.assertEqual((stream.url, stream.qn, stream.cid, position),
                             ('https://video/' + suffix, 80, 42, 946.))
            self.assertTrue(stream.audio_url.startswith('https://audio/'))
            binding.stream = stream
            props['time-pos'] = None
            playback.tick_binding(binding, [tile])
            self.assertEqual(playback.inject_playback.call_count, index + 1)
        playback.on_host_player_state(binding, 'error')
        playback.tick_binding(binding, [tile])
        playback.start_resolution.assert_called_once_with(binding, start=946., recovering=True)
        binding.state = 'playing'
        playback.on_host_player_state(binding, 'error')
        playback.tick_binding(binding, [tile])
        self.assertEqual(binding.state, 'error')
        binding.card.show_error.assert_called_once()
        self.assertEqual(playback.inject_playback.call_count, 2)
        playback.start_resolution.assert_called_once()

    def test_cancel_pending_failover_after_pause_recovery_replacement_or_close(self):
        for change in ('pause', 'playing', 'session', 'resolving', 'close'):
            with self.subTest(change=change):
                playback, binding, tile, player, _ = self.stalled_video()
                playback.inject_playback = Mock()
                playback.start_resolution = Mock()
                playback.on_host_player_state(binding, 'error')
                if change == 'pause':
                    tile.paused = True
                elif change == 'playing':
                    playback.on_host_player_state(binding, 'playing')
                elif change == 'session':
                    player.play_session = 'replacement'
                elif change == 'resolving':
                    binding.state = 'resolving'
                else:
                    playback.bindings.clear()
                playback.tick_binding(binding, [tile])
                playback.inject_playback.assert_not_called()
                playback.start_resolution.assert_not_called()

    def test_recovery_uses_original_warm_urls_and_keeps_unconfirmed_seek(self):
        playback, binding, tile, player, props = self.stalled_video()
        binding.warm_lease = SimpleNamespace(stream=binding.stream)
        binding.stream = streams.VodStream('http://127.0.0.1:1/local')
        binding.pending_seek = binding.progress = 946.
        binding.seek_issued = True
        props['time-pos'] = 0.
        playback.inject_playback = Mock()
        playback.on_host_player_state(binding, 'error')
        playback.tick_binding(binding, [tile])
        _, stream, start = playback.inject_playback.call_args.args
        self.assertEqual((stream.url, stream.audio_url, start),
                         ('https://video/a', 'https://audio/b', 946.))

    def test_recovery_budget_requires_sustained_playback_after_reconnect(self):
        playback, binding, tile, player, props = self.stalled_video()
        binding.recovery.refreshed = True
        props['paused-for-cache'] = False
        with patch.object(trace, 'record'):
            for second in (946, 947, 1010, 1011):
                props['time-pos'] = float(second)
                playback.tick_binding(binding, [tile])
            self.assertTrue(binding.recovery.refreshed)
            for second in range(1012, 1042):
                props['time-pos'] = float(second)
                playback.tick_binding(binding, [tile])
            self.assertFalse(binding.recovery.refreshed)

    def test_failed_refresh_stops_buffering_and_manual_retry_rearms_recovery(self):
        from ddm_plugin_bili_watchlater.workers import VodResolveRequest
        playback, binding, tile, player, _ = self.stalled_video()
        binding.stream.backup_urls = ()
        playback.owner._host_tiles = lambda: [tile]
        binding.card = Mock()
        with patch.object(playback, 'cookie_snapshot', return_value={}), patch.object(VodResolveRequest, 'start'):
            playback.on_host_player_state(binding, 'error')
            playback.tick_binding(binding, [tile])
            self.assertEqual(binding.state, 'resolving')
            ctx = playback.vod_context[binding.request_id]
            self.assertEqual((ctx['qn'], ctx['target_part'], ctx['start']), (80, 1, 946.))
            playback.on_vod_failed(binding.request_id, playback.account_generation, ValueError())
            tile.set_buffering.assert_called_with(False)
            self.assertEqual(binding.state, 'error')
            self.assertTrue(binding.recovery.refreshed)
            playback.retry_binding(binding)
            self.assertFalse(binding.recovery.refreshed)

    def test_premature_eof_retries_current_part_from_interrupted_position_once(self):
        owner, binding, tile, _, props = self.make_playback(position=1052.4, duration=7210.1)
        binding.state = 'playing'
        binding.part = 1
        binding.progress = 1051.0
        tile.paused = False
        props['eof-reached'] = True
        playback = owner.playback
        with patch.object(playback, 'start_resolution') as retry, \
                patch.object(playback, 'show_card_error') as show_error, \
                patch.object(playback, 'enter_ended') as ended:
            playback.tick_binding(binding, [tile])
            retry.assert_called_once_with(binding, start=1052.4, recovering=True)
            self.assertEqual(binding.progress, 1052.4)
            self.assertEqual(binding.state, 'error')
            binding.state = 'playing'  # The replacement stream was loaded, then also ended early.
            playback.tick_binding(binding, [tile])
            retry.assert_called_once()
            show_error.assert_called_once()
            ended.assert_not_called()

    def test_eof_after_losing_the_clock_does_not_mark_a_partial_view_complete(self):
        owner, binding, tile, _, props = self.make_playback(position=None, duration=600.)
        binding.state, binding.progress = 'playing', 30.
        tile.paused = False
        props['eof-reached'] = True
        with patch.object(owner.playback, 'start_resolution') as retry, \
                patch.object(owner.playback, 'enter_ended') as ended:
            owner.playback.tick_binding(binding, [tile])
        retry.assert_called_once_with(binding, start=30., recovering=True)
        ended.assert_not_called()
        self.assertEqual(binding.progress, 30.)

    def test_natural_eof_still_uses_existing_end_path(self):
        owner, binding, tile, player, props = self.make_playback(position=59.8, duration=60.)
        binding.state = 'playing'
        tile.paused = False
        props['eof-reached'] = True
        with patch.object(owner.playback, 'start_resolution') as retry, \
                patch.object(owner.playback, 'enter_ended') as ended:
            owner.playback.tick_binding(binding, [tile])
        retry.assert_not_called()
        ended.assert_called_once_with(binding, tile, player)

    def test_slow_stream_restores_controls_when_the_same_session_starts_playing(self):
        owner, binding, tile, player, _ = self.make_playback()
        owner._bindings[binding.bvid] = binding
        player.play_session = 'slow-load'
        binding.state, tile.paused = 'playing', False
        binding.card = Mock()
        with patch.object(owner, '_ensure_tile_widgets'):
            owner.playback.on_host_player_state(binding, 'error')
            owner.playback.on_host_player_state(binding, 'buffering')
            self.assertFalse(owner.input.can_pause(binding))
            binding.card.hide.assert_not_called()
            owner.playback.on_host_player_state(binding, 'playing')
        self.assertTrue(owner.input.can_pause(binding))
        binding.card.hide.assert_called_once_with()
        owner.input.begin_hold(tile, right_key=True)
        try:
            self.assertIs(owner.input.hold_binding, binding)
        finally:
            owner.input.cancel_hold()

    def test_late_playing_does_not_clear_replacement_or_resolution_errors(self):
        for change in ('session', 'failed_retry', 'room'):
            with self.subTest(change=change):
                owner, binding, tile, player, _ = self.make_playback()
                player.play_session = 'first'
                binding.state = 'playing'
                binding.card = Mock()
                with patch.object(owner, '_ensure_tile_widgets'):
                    owner.playback.on_host_player_state(binding, 'error')
                    if change == 'session':
                        player.play_session = 'second'
                    elif change == 'room':
                        tile.room = {'room_id': '90001'}
                    else:
                        owner.playback.show_card_error(binding, '取流失败')
                    owner.playback.on_host_player_state(binding, 'playing')
                self.assertEqual(binding.state, 'error')
                binding.card.hide.assert_not_called()

    def test_resumed_stream_clears_transient_error_when_the_host_starts_playing(self):
        owner, binding, tile, _, _ = self.make_playback()
        binding.state = 'playing'
        binding.recovery.refreshed = True
        binding.card = Mock()
        with patch.object(owner.playback, 'cancel_host_retries') as cancel, \
                patch.object(owner, '_ensure_tile_widgets'):
            owner.playback.on_host_player_state(binding, 'error')
            cancel.assert_called_once_with(tile)
            self.assertEqual(binding.state, 'error')
        owner.playback.on_host_player_state(binding, 'playing')
        self.assertEqual(binding.state, 'playing')
        binding.card.hide.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
