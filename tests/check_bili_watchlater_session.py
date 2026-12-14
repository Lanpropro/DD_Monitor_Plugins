"""Offline shutdown/startup snapshots and live autosave/button regressions."""
from copy import deepcopy
from types import SimpleNamespace
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from check_bili_watchlater import APP, models, plugin_module
from check_bili_watchlater_interactions import TileFixture
from check_bili_watchlater_preferences import context
from ddm_plugin_bili_watchlater.playback_session import KEY, seconds
from ddm_plugin_bili_watchlater.button_feedback import StableActionButton
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFocusEvent


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.values = dict(resume_session=True)
        self.tiles = [TileFixture({}) for _ in range(6)]
        self.chats = {3: None, 4: None}
        self.cells = dict(enumerate(self.tiles))
        panes = SimpleNamespace(bindings=lambda: self.chats, cell_tiles=lambda: self.cells,
            cell_for_tile=lambda tile: next((cell for cell, candidate in self.cells.items() if candidate is tile), None))
        self.window = SimpleNamespace(wall=SimpleNamespace(layout_id='corner', pane_danmaku=panes, tiles=self.tiles), _play_on=Mock())
        self.plugin = self.make_plugin()
        self.tile = self.tiles[5]
        self.item = models.WatchLaterItem(aid=1, bvid='BV1xx411c7mD', title='恢复视频', videos=3, cid=7, duration=900)
        self.binding = plugin_module._VodBinding(self.item, object(), self.tile)
        self.binding.part, self.binding.progress, self.binding.duration = 1, 50., 900.
        self.binding.quality, self.binding.state = 80, 'paused'
        self.binding.prev_room = {'room_id': '123', 'uname': '主播'}
        self.tile.room = dict(room_id=self.item.bvid, watchlater_bvid=self.item.bvid)
        self.tile.paused = True
        self.plugin._bindings[self.item.bvid] = self.binding

    def make_plugin(self):
        plugin = plugin_module.BiliWatchLaterPlugin()
        plugin.context = context(self.values)
        plugin.host.window = lambda: self.window
        plugin.playback.cookie_snapshot = lambda: {'DedeUserID': 'fixture-account', 'SESSDATA': 'fixture-secret'}
        plugin._resolve_cell_from_tile = lambda tile: tile
        plugin.host.player = lambda tile: None
        plugin._notify_warning = Mock()
        plugin._log = Mock()
        return plugin

    def saved(self):
        self.plugin.playback_session.capture()
        self.tile.room = dict(self.binding.prev_room)
        return deepcopy(self.values[KEY])

    def test_session_never_saves_the_previous_page_as_p1(self):
        self.binding.item = models.WatchLaterItem.from_api(dict(
            bvid=self.item.bvid, aid=1, videos=2, cid=202, page=dict(page=2, cid=202)))
        self.binding.part, self.binding.cid = 0, 101
        self.assertEqual(self.saved()['videos'][0]['cid'], 101)

    def test_real_host_cookie_contract_without_dedeuserid_can_save_and_restore(self):
        from ddm import bili,plugins as api
        manager=api.PluginManager(plugins_dir='unused',enabled=[])
        with patch.object(bili,'SESSION_DATA','fixture-host-session'), \
                patch.object(bili,'BILI_JCT','fixture-host-csrf'), \
                patch.object(bili,'BUVID3','fixture-host-device'):
            manager.register_credentials('bilibili',bili._cookies,identity_keys=('SESSDATA','bili_jct'))
            self.plugin.context.credentials=manager.credentials
            del self.plugin.playback.cookie_snapshot
            self.assertNotIn('DedeUserID',self.plugin._cookie_snapshot())
            self.plugin.playback_session.capture()
            saved=deepcopy(self.values[KEY])
            self.assertEqual(saved['videos'][0]['progress'],50.)
            serialized=json.dumps(saved)
            for value in ('fixture-host-session','fixture-host-csrf','fixture-host-device'):
                self.assertNotIn(value,serialized)
            self.tile.room=dict(self.binding.prev_room)
            second=self.make_plugin()
            second.context.credentials=manager.credentials
            del second.playback.cookie_snapshot
            with patch.object(second,'_start_vod_for_tile') as start:
                second.playback_session.restore()
                self.assertEqual(start.call_args.kwargs['resume']['progress'],50.)
                self.assertIs(start.call_args.args[0],self.tile)

    def test_changed_host_login_session_never_restores_another_login(self):
        self.plugin.playback.cookie_snapshot=lambda:{'SESSDATA':'fixture-old-login'}
        self.plugin.playback_session.capture()
        self.assertTrue(self.values[KEY])
        self.tile.room=dict(self.binding.prev_room)
        second=self.make_plugin()
        second.playback.cookie_snapshot=lambda:{'SESSDATA':'fixture-other-login'}
        with patch.object(second,'_start_vod_for_tile') as start:
            second.playback_session.restore()
        start.assert_not_called()
        self.assertEqual(self.values[KEY],{})

    def test_shutdown_snapshot_and_new_instance_restore_exact_cell_part_and_progress(self):
        self.plugin.host.player = lambda _: SimpleNamespace(_prop=lambda key, default: 123.5 if key == 'time-pos' else default)
        saved = self.saved()
        self.assertEqual(saved['videos'][0]['progress'], 123.5)
        self.assertNotIn('fixture-secret', json.dumps(saved))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'plugin-only.json'
            path.write_text(json.dumps(self.values), encoding='utf-8')
            self.values = json.loads(path.read_text(encoding='utf-8'))
        second = self.make_plugin()
        with patch.object(second, '_start_vod_for_tile') as start:
            second.playback_session.restore()
            tile, item = start.call_args.args
            self.assertIs(tile, self.tile)
            self.assertEqual(item.bvid, self.item.bvid)
            self.assertEqual(item.parts, 3)
            self.assertEqual(start.call_args.kwargs['resume'], dict(part=1, progress=123.5, quality=80, paused=True))
            second.playback_session.restore()
            self.assertEqual(start.call_count, 1)
        self.assertEqual(self.values[KEY], {})

    def test_snapshot_restores_owner_without_waiting_for_network(self):
        self.item.owner_name = 'Fixture UP'
        self.item.owner_mid = 123
        self.item.owner_face = 'https://i0.hdslb.com/bfs/face/fixture.jpg'
        saved = self.saved()
        self.assertEqual(saved['videos'][0]['owner_name'], 'Fixture UP')
        second = self.make_plugin()
        with patch.object(second, '_start_vod_for_tile') as start:
            second.playback_session.restore()
        item = start.call_args.args[1]
        self.assertEqual((item.owner_name, item.owner_mid, item.owner_face),
                         (self.item.owner_name, self.item.owner_mid, self.item.owner_face))

    def test_real_binding_resume_uses_saved_part_and_seek_and_respects_auto_play(self):
        second = self.make_plugin()
        self.values['auto_play'] = False
        self.tile.room = {}
        self.tile.set_room = lambda room: setattr(self.tile, 'room', dict(room or {}))
        resume = dict(part=2, progress=321.25, quality=64, paused=False)
        with patch.object(second.playback, 'start_resolution') as resolve, patch.object(second.playback, 'ensure_tick_timer'):
            second._start_vod_for_tile(self.tile, self.item, resume=resume)
            binding = second._bindings[self.item.bvid]
            self.assertEqual((binding.part, binding.quality, binding.progress), (2, 64, 321.25))
            self.assertTrue(binding.resume_paused)
            resolve.assert_called_once_with(binding, start=321.25)

    def test_exit_during_restore_keeps_saved_progress_instead_of_initial_zero(self):
        self.binding.pending_seek = self.binding.progress = 123.
        player = Mock()
        player._prop.side_effect = lambda key, default=None: 0. if key == 'time-pos' else default
        self.plugin._player_for_binding = lambda _: player
        self.plugin.playback_session.capture()
        self.assertEqual(self.values[KEY]['videos'][0]['progress'], 123.)

    def test_capture_happens_before_closing_cleanup_and_duplicate_close_does_not_erase_it(self):
        def unload():
            self.plugin._bindings.clear()
            self.plugin._shutting_down = True
        with patch.object(self.plugin, 'on_unload', side_effect=unload):
            self.plugin.on_event(plugin_module.api.EVENT_CLOSING, None)
            saved = deepcopy(self.values[KEY])
            self.assertEqual(saved['videos'][0]['progress'], 50.)
            self.plugin.on_event(plugin_module.api.EVENT_CLOSING, None)
            self.assertEqual(self.values[KEY], saved)

    def test_changed_account_layout_occupied_target_and_chat_cell_do_not_get_replaced(self):
        saved = self.saved()
        for change in ('account', 'layout', 'occupied', 'chat'):
            self.values[KEY] = deepcopy(saved)
            self.window.wall.layout_id = 'corner'
            self.tile.room = {'room_id': '123'}
            self.chats = {3: None, 4: None}
            second = self.make_plugin()
            if change == 'account':
                second._cookie_snapshot = lambda: {'DedeUserID': 'another-account'}
            elif change == 'layout':
                self.window.wall.layout_id = '1x1'
            elif change == 'occupied':
                self.tile.room = {'room_id': 'new-live'}
            else:
                self.chats[5] = None
            with patch.object(second, '_start_vod_for_tile') as start:
                second.playback_session.restore()
                start.assert_not_called()

    def test_invalid_records_duplicates_and_nonfinite_progress_are_bounded(self):
        saved = self.saved()
        record = saved['videos'][0]
        record['progress'] = float('nan')
        saved['videos'] = [None, dict(record, cell=-1), dict(record, bvid='invalid'), record, record]
        self.values[KEY] = saved
        second = self.make_plugin()
        with patch.object(second, '_start_vod_for_tile') as start:
            second.playback_session.restore()
            self.assertEqual(start.call_count, 1)
            self.assertEqual(start.call_args.kwargs['resume']['progress'], 0.)
        self.assertEqual(seconds(float('inf')), 0.)

    def test_capture_uses_current_cell_and_preserves_pending_seek_if_player_not_ready(self):
        self.cells[1], self.cells[5] = self.cells[5], self.cells[1]
        self.plugin.host.player = lambda _: SimpleNamespace(_prop=lambda *_: None)
        self.plugin.playback_session.capture()
        self.assertEqual(self.values[KEY]['videos'][0]['cell'], 1)
        self.assertEqual(self.values[KEY]['videos'][0]['progress'], 50.)

    def test_off_ended_replaced_and_account_change_clear_recovery(self):
        self.saved()
        self.values['resume_session'] = False
        self.plugin.playback_session.capture()
        self.assertEqual(self.values[KEY], {})
        self.values['resume_session'] = True
        for state in ('ended', 'replaced'):
            self.binding.state = 'ended' if state == 'ended' else 'playing'
            if state == 'replaced':
                self.tile.room = {'room_id': 'another-live'}
            self.plugin.playback_session.capture()
            self.assertEqual(self.values[KEY], {})
        self.values[KEY] = {'fixture': 'old'}
        self.plugin._bindings.clear()
        self.plugin.on_event(plugin_module.api.EVENT_ACCOUNT_CHANGED, {'platform': 'bilibili'})
        self.assertEqual(self.values[KEY], {})

    def test_startup_waits_for_registered_cells_and_stops_retrying_after_unload(self):
        self.saved()
        second = self.make_plugin()
        second._resolve_cell_from_tile = lambda _: None
        with patch('ddm_plugin_bili_watchlater.playback_session.QTimer.singleShot') as timer:
            second.playback_session.restore()
            timer.assert_called_once_with(400, second.playback_session.restore)
            self.assertTrue(self.values[KEY])
            second._shutting_down = True
            second.playback_session.restore()
            self.assertEqual(timer.call_count, 1)


class InterruptedSessionTests(unittest.TestCase):
    """A crash leaves just the ID in the host's autosaved wall, not the marker."""
    bvid = 'BV1JbKP6hERL'

    def setUp(self):
        from ddm import room_configuration
        from ddm.tile_widgets import Tile
        _, wall = room_configuration.build_rooms({'wall': [{'room_id': self.bvid, 'quality': 116}]})
        self.tile = Tile(wall[0])
        self.tile.setAttribute(Qt.WA_ShowWithoutActivating)
        self.tile.move(-10000, -10000)
        self.tile.resize(820, 400)
        self.values = {}
        self.plugin = plugin_module.BiliWatchLaterPlugin()
        self.plugin.context = context(self.values)
        self.plugin.host.supports_playback = lambda: True
        self.plugin.host.tiles = lambda: [self.tile]
        self.plugin.host.playback_tiles = lambda: [self.tile]
        self.plugin._resolve_cell_from_tile = lambda _: self.tile
        self.plugin._notify_warning = Mock()
        self.plugin.playback.cookie_snapshot = lambda: {'DedeUserID': 'fixture-user'}
        self.plugin.playback.ensure_tick_timer = Mock()
        self.resolve = self.plugin.playback.start_resolution = Mock()
        self.plugin._watch_tile(self.tile)

    def tearDown(self):
        self.plugin.playback.release_all(restart=False)
        self.plugin.presentation.disconnect_tiles()
        self.tile.close()
        self.tile.deleteLater()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def save_point(self, account='fixture-user'):
        self.values['watch_progress'] = [dict(account=account, bvid=self.bvid, title='两集视频',
            aid=42, videos=2, cid=101, part=1, part_cid=202, position=115., duration=500)]

    def test_bare_bv_resolves_once_before_first_paint_without_confirmation(self):
        self.assertEqual(self.tile.room['uname'], '房间 ' + self.bvid)
        self.tile.show()
        APP.processEvents()
        self.plugin.on_event(plugin_module.api.EVENT_STARTED, {})
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual(binding.state, 'resolving')
        self.assertFalse(binding.card and binding.card.isVisible())
        self.assertTrue(binding.allow_remote_resume)
        self.assertFalse(binding.resume_paused)
        self.resolve.assert_called_once_with(binding, start=0.)
        self.assertIsNone(binding.prev_room)
        self.plugin._release_binding(binding, restart=True)
        self.assertFalse(self.tile.room.get('room_id'))

    def test_interruption_restores_p2_pause_and_quality_with_retention_off(self):
        self.save_point()
        self.values['watch_progress'][0].update(paused=True, quality=80)
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual((binding.part, binding.progress), (1, 115.))
        self.assertEqual(binding.quality, 80)
        self.assertTrue(binding.resume_paused)
        self.resolve.assert_called_once_with(binding, start=115.)

    def test_automatic_recovery_respects_auto_play_off(self):
        self.values['auto_play'] = False
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.assertTrue(binding.resume_paused)
        self.resolve.assert_called_once_with(binding, start=0.)

    def test_rebuilt_room_prefers_in_memory_clock_and_pause_over_older_checkpoint(self):
        self.save_point()
        self.plugin.playback_session.restore()
        old = self.plugin._bindings[self.bvid]
        old.progress, old.state, old.quality = 141.5, 'paused', 64
        self.tile.set_room(dict(room_id=self.bvid, live=False))
        self.resolve.reset_mock()
        self.plugin.playback_session.recover_tile(self.tile, self.bvid)
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual((binding.part, binding.progress, binding.quality), (1, 141.5, 64))
        self.assertTrue(binding.resume_paused)
        self.resolve.assert_called_once_with(binding, start=141.5)

    def test_recovery_failure_cannot_show_a_card_over_newly_inserted_live_room(self):
        from ddm_plugin_bili_watchlater import workers
        del self.plugin.playback.start_resolution
        with patch.object(workers.VodResolveRequest, 'start'):
            self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.tile.set_room(dict(room_id='90001', live=True))
        play = self.plugin.playback
        with patch.object(play, 'show_card_error') as show:
            play.on_vod_failed(binding.request_id, play.account_generation, Exception())
            show.assert_not_called()
        self.assertEqual(self.tile.room['room_id'], '90001')

    def test_failed_automatic_request_can_be_dismissed_in_a_narrow_tile(self):
        self.tile.resize(230, 160)
        self.tile.show()
        APP.processEvents()
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.resolve.assert_called_once_with(binding, start=0.)
        self.plugin.playback.show_card_error(binding, '视频暂不可用')
        card = binding.card
        self.assertEqual(card.primary_button.toolTip(), '重试')
        self.assertTrue(card.restore_button.isVisible())
        self.assertTrue(card.rect().contains(card.restore_button.geometry()))
        card.restore_button.click()
        self.assertFalse(self.plugin._bindings)
        self.assertFalse(self.tile.room.get('room_id'))
        self.resolve.assert_called_once()

    def test_login_timeout_only_opens_the_public_video_paused(self):
        self.plugin.playback.cookie_snapshot = lambda: {}
        self.values.update(resume_session=True, playback_session=dict(account='another-user',
            layout='1x1', videos=[dict(bvid=self.bvid, part=1)]))
        self.plugin.playback_session.attempts = 10
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.resolve.assert_called_once_with(binding, start=0.)
        self.assertTrue(binding.resume_paused)
        self.assertIsNone(binding.watch)

    def test_refresh_reclaims_a_bare_bv_appearing_after_startup(self):
        self.plugin.playback_session.finished = True
        self.save_point()
        self.tile.reload_button.click()
        APP.processEvents()
        binding = self.plugin._bindings[self.bvid]
        self.assertIsNone(binding.prev_room)
        self.resolve.assert_called_once_with(binding, start=115.)

    def test_retention_requires_matching_account_for_automatic_recovery(self):
        self.values['resume_session'] = True
        self.save_point()
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual((binding.part, binding.progress), (1, 115.))
        self.resolve.assert_called_once_with(binding, start=115.)

    def test_different_login_opens_paused_without_using_previous_checkpoint(self):
        self.values['resume_session'] = True
        self.save_point('another-user')
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual(binding.item.aid, 0)
        self.assertTrue(binding.resume_paused)
        self.resolve.assert_called_once_with(binding, start=0.)

    def test_matching_snapshot_replaces_its_stale_bv_without_recreating_a_live_room(self):
        panes = SimpleNamespace(cell_tiles=lambda: {0: self.tile})
        self.plugin.host.window = lambda: SimpleNamespace(wall=SimpleNamespace(
            layout_id='1x1', pane_danmaku=panes))
        self.values.update(resume_session=True, playback_session=dict(account='fixture-user', layout='1x1',
            videos=[dict(cell=0, bvid=self.bvid, aid=42, videos=2, part=1, cid=101, progress=245.,
                         quality=80, paused=True, expected_room='12345')]))
        self.plugin.playback_session.restore()
        binding = self.plugin._bindings[self.bvid]
        self.assertEqual((binding.part, binding.progress, binding.quality), (1, 245., 80))
        self.assertTrue(binding.resume_paused)
        self.assertIsNone(binding.prev_room)
        self.resolve.assert_called_once_with(binding, start=245.)

    def test_active_live_platform_invalid_id_and_danmaku_cell_are_not_reclaimed(self):
        for room in ({'room_id': '12345'}, {'room_id': 'other:' + self.bvid},
                     {'room_id': self.bvid, 'live': True}, {'room_id': self.bvid, 'platform': 'other'},
                     {'room_id': self.bvid + 'x'}, {'room_id': 'BV../invalid'}):
            self.tile.set_room(room)
            self.plugin.playback_session.finished = False
            self.plugin.playback_session.restore()
            self.assertFalse(self.plugin._bindings)
            self.assertEqual(self.tile.room['room_id'], room['room_id'])
        self.plugin.host.playback_tiles = lambda: []
        self.tile.set_room({'room_id': self.bvid})
        self.plugin.playback_session.finished = False
        self.plugin.playback_session.restore()
        self.assertFalse(self.plugin._bindings)

    def test_refresh_after_interruption_rechecks_ownership_and_keeps_the_lost_player_clock(self):
        self.plugin.playback_session.restore()
        self.tile.reload_button.click()
        APP.processEvents()
        binding = self.plugin._bindings[self.bvid]
        self.resolve.assert_called_once_with(binding, start=0.)
        self.resolve.reset_mock()
        binding.state, binding.progress = 'error', 121.5
        self.tile.reload_button.click()
        APP.processEvents()
        self.resolve.assert_called_once_with(binding, start=121.5)
        self.resolve.reset_mock()
        self.tile.reload_button.click()
        self.tile.set_room(dict(room_id='10001', live=True))
        APP.processEvents()
        self.resolve.assert_not_called()
        self.assertEqual(self.tile.room['room_id'], '10001')


class InterruptedHostTests(unittest.TestCase):
    def test_autosaved_id_survives_real_host_round_trip_and_reloads_once(self):
        from check_bili_watchlater import HostTests, MainWindow
        from ddm import room_configuration
        from ddm_plugin_bili_watchlater import workers
        fixture = HostTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        bvid = InterruptedSessionTests.bvid
        fixture.tile.set_room(dict(room_id=bvid, watchlater_bvid=bvid, live=False, quality=116))
        slot = fixture.window.current_state()['wall'][0]
        self.assertEqual(slot['room_id'], bvid)
        self.assertNotIn('watchlater_bvid', slot)
        _, wall = room_configuration.build_rooms({'wall': [slot]})
        with patch.object(workers.VodResolveRequest, 'start') as start:
            window = MainWindow([], wall, layout_id='1x1', state={
                'sessdata': 'fixture', 'bili_jct': 'fixture-csrf', 'buvid3': 'fixture-device',
                'plugins_enabled': ['bili_watchlater'], 'settings': {'auto_update': False, 'close_behavior': 'exit'}})
            try:
                window.setAttribute(Qt.WA_ShowWithoutActivating)
                window.move(-10000, -10000)
                window.resize(1100, 600)
                window.show()
                APP.processEvents()
                plugin = next(p for p in window.plugins.plugins if p.context.name == 'bili_watchlater')
                tile = window.wall.tiles[0]
                window.start_tile(tile)
                APP.processEvents()
                binding = plugin._bindings[bvid]
                self.assertFalse(binding.card and binding.card.isVisible())
                self.assertFalse(tile.room.get('room_id'))
                self.assertNotEqual(tile._status_text, '未开播')
                start.assert_called_once()
                tile.reload_button.click()
                APP.processEvents()
                start.assert_called_once()
                binding = plugin._bindings[bvid]
                self.assertEqual(binding.state, 'resolving')
                self.assertIsNone(binding.prev_room)
                plugin.playback.show_card_error(binding, '连接失效')
                self.assertTrue(binding.card.isVisible())
                self.assertTrue(binding.card.browser_button.isVisible())
                binding.card.primary_button.click()
                APP.processEvents()
                self.assertEqual(start.call_count, 2)
                self.assertFalse(binding.card.isVisible())
                plugin._release_binding(binding, restart=False)
                tile.set_room(wall[0])
                tile.set_room(dict(room_id='6789', live=True))
                APP.processEvents()
                self.assertEqual(start.call_count, 2)
                self.assertEqual(tile.room.get('room_id'), '6789')
                tile.set_room(wall[0])
                APP.processEvents()
                self.assertEqual(start.call_count, 3)
                self.assertEqual(plugin._bindings[bvid].state, 'resolving')
            finally:
                window.close()
                APP.processEvents()
                APP.sendPostedEvents(None, QEvent.DeferredDelete)


class AcceptanceTraceTests(unittest.TestCase):
    def test_swap_probe_records_icon_player_and_paint_state_without_media_identifiers(self):
        from ddm_plugin_bili_watchlater import acceptance_trace as trace
        from ddm.tile_widgets import Tile
        from PySide6.QtWidgets import QWidget
        owner = QWidget()
        tiles = [Tile({'room_id':'private-live-title'}, owner),
                 Tile({'room_id':'private-video', 'watchlater_bvid':'private-video'},owner)]
        tiles[0].set_muted(True)
        tiles[1].set_muted(False)
        players = {tile:Mock(muted=tile.muted) for tile in tiles}
        for tile, player in players.items():
            player._prop.side_effect = lambda key, default=None, t=tile: t.muted if key=='mute' else default
        plugin = SimpleNamespace(_host_player=players.get, _host_tiles=lambda:tiles)
        try:
            with patch.object(trace,'record') as record:
                probe = trace.SwapAudioTrace(plugin, *tiles, 'tile', 1)
                tiles[0].muted = players[tiles[0]].muted = False
                probe.after_dispatch()
                rows = [call.kwargs for call in record.call_args_list]
                mismatch = next(row for row in rows if row['stage']=='after_dispatch' and row['member']==0)
                self.assertFalse(mismatch['tile_muted'])
                self.assertFalse(mismatch['player_muted'])
                self.assertFalse(mismatch['core_muted'])
                self.assertTrue(mismatch['button_muted'])
                self.assertNotIn('private',json.dumps(rows))
                probe.finish()
                APP.sendPostedEvents(None,QEvent.DeferredDelete)
                for player in players.values():
                    player.set_muted.assert_not_called()
                    player.set_volume.assert_not_called()
        finally:
            owner.deleteLater()
            APP.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_audio_drop_probe_is_bounded_and_ignores_non_video_swaps(self):
        from ddm_plugin_bili_watchlater import acceptance_trace as trace
        from PySide6.QtCore import QMimeData
        mime = QMimeData()
        mime.setData('application/x-ddm-tile',b'fixture')
        source,target = object(),object()
        plugin = SimpleNamespace(_drag_source_tile=lambda _:source, _binding_for_tile=lambda _:True)
        event = SimpleNamespace(mimeData=lambda:mime)
        with patch.object(trace,'_audio_swaps',0),patch.object(trace,'SwapAudioTrace') as probe:
            for _ in range(8):trace.trace_audio_drop(plugin,target,event)
            self.assertEqual(probe.call_count,4)
        plugin._binding_for_tile=lambda _:None
        with patch.object(trace,'_audio_swaps',0),patch.object(trace,'SwapAudioTrace') as probe:
            trace.trace_audio_drop(plugin,target,event)
            probe.assert_not_called()

    def test_first_tile_show_restores_synchronously_and_started_is_a_fallback(self):
        from ddm_plugin_bili_watchlater.tile_presentation import _TileEventFilter
        from PySide6.QtWidgets import QWidget
        plugin = plugin_module.BiliWatchLaterPlugin()
        tile = QWidget()
        tile.room = {}
        plugin._sanitize_stale_rooms = Mock()
        def restore():
            plugin.playback_session.finished = True
        plugin.playback_session.restore = Mock(side_effect=restore)
        watcher = _TileEventFilter(plugin)
        try:
            watcher.eventFilter(tile, QEvent(QEvent.Show))
            plugin._sanitize_stale_rooms.assert_called_once()
            plugin.playback_session.restore.assert_called_once()
            watcher.eventFilter(tile, QEvent(QEvent.Show))
            plugin.playback_session.restore.assert_called_once()
            plugin.on_event(plugin_module.api.EVENT_STARTED, {})
            self.assertEqual(plugin.playback_session.restore.call_count, 2)
        finally:
            tile.deleteLater()
            watcher.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_stale_sanitizer_leaves_a_restored_binding_intact(self):
        plugin = plugin_module.BiliWatchLaterPlugin()
        tile = Mock(room={'watchlater_bvid': 'BV1xx411c7mD'})
        tile.findChildren.return_value = []
        plugin._host_tiles = lambda: [tile]
        plugin._bindings['BV1xx411c7mD'] = SimpleNamespace(tile=tile)
        plugin._stop_host_tile = Mock()
        plugin._sanitize_stale_rooms()
        plugin._stop_host_tile.assert_not_called()
        tile.set_room.assert_not_called()

    def test_lift_trace_defers_file_io_and_caps_samples_without_identifiers(self):
        from ddm_plugin_bili_watchlater import acceptance_trace as trace
        from PySide6.QtWidgets import QWidget
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'trace.jsonl'
            view=QWidget()
            probe=trace.LiftTrace(view)
            with patch.object(trace,'trace_path',return_value=path),patch.object(trace,'_remaining',80):
                for _ in range(10):
                    probe.press()
                    probe.begin()
                    probe.mark('snapshot_ms')
                    probe.mark('host_start_ms')
                    probe.end()
                self.assertFalse(path.exists())
                APP.processEvents()
                rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                self.assertEqual(len(rows),8)
                self.assertTrue(all(row['phase']=='drag_lift' for row in rows))
                self.assertTrue(all(set(row)=={'phase','time','attempt','press_to_drag_ms','snapshot_ms','host_start_ms','total_ms','loop_return_ms'} for row in rows))
            view.deleteLater()
            APP.sendPostedEvents(None,QEvent.DeferredDelete)


class ButtonTests(unittest.TestCase):
    def test_settings_reuse_one_page_and_write_only_changed_keys(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        values, writes = {}, []
        ctx = context(values)
        def save(key, value):
            writes.append((key, value))
            values[key] = value
        ctx.set_setting = save
        page = WatchLaterPage(ctx)
        page._geometry_settings = Mock()
        try:
            page._open_settings()
            panel = page._settings_dialog
            panel.auto_play.setChecked(False)
            self.assertEqual(writes, [('auto_play', False)])
            page._back_to_browser()
            page._open_settings()
            self.assertIs(page._settings_dialog, panel)
            self.assertFalse(panel.auto_play.isChecked())
            self.assertEqual(len(writes), 1)
            panel.auto_play.setChecked(True)
            self.assertEqual(writes[-1], ('auto_play', True))
            self.assertEqual(len(writes), 2)
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_functional_autosave_and_return_do_not_reapply_styles_or_rebuild_grid(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(context({}))
        page._geometry_settings = Mock()
        try:
            page._open_settings()
            with patch.object(page, 'setStyleSheet') as styles, patch.object(page, '_fit_grid') as fit, patch.object(page, '_log') as log:
                page._settings_dialog.autoplay.setChecked(True)
                page._back_to_browser()
                styles.assert_not_called()
                fit.assert_not_called()
                records = [call.args[0] for call in log.call_args_list if call.args[0].startswith('settings change')]
                self.assertEqual([record.split('phase=')[1].split()[0] for record in records], ['persist', 'view', 'playback'])
                self.assertTrue(all('keys=autoplay ' in record for record in records))
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_capsule_corners_survive_press_disable_and_style_change(self):
        from ddm_plugin_bili_watchlater.page_shell import BrowserWindow
        root = BrowserWindow()
        root.resize(200, 100)
        button = StableActionButton('恢复默认', root)
        button.setGeometry(10, 10, 130, 38)
        root.show()
        APP.processEvents()
        try:
            for primary in (False, True):
                button.setObjectName('PrimaryButton' if primary else 'IconButton')
                for down, enabled in ((False, True), (True, True), (False, False)):
                    button.setEnabled(enabled)
                    button.setDown(down)
                    root.setStyleSheet('QPushButton {background: magenta; border-radius: 0px;}')
                    APP.processEvents()
                    image = button.grab().toImage()
                    corner = image.pixelColor(1, 1)
                    center = image.pixelColor(image.width() // 2, 2)
                    self.assertNotEqual(center, corner)
                    self.assertNotEqual(corner, QColor('magenta'))
        finally:
            root.close()
            root.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_only_keyboard_focus_draws_a_focus_outline(self):
        from ddm_plugin_bili_watchlater.page_panels import GalleryToolButton
        button = GalleryToolButton()
        try:
            button.show()
            button.setFocus(Qt.ActiveWindowFocusReason)
            APP.processEvents()
            self.assertFalse(button.focus_outline())
            button.setFocus(Qt.TabFocusReason)
            APP.sendEvent(button, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
            self.assertTrue(button.focus_outline())
            APP.sendEvent(button, QFocusEvent(QEvent.FocusIn, Qt.MouseFocusReason))
            self.assertFalse(button.focus_outline())
        finally:
            button.close()
            button.deleteLater()


if __name__ == '__main__':
    unittest.main()
