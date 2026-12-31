"""Offline watch-later regressions against the requested host, without real accounts."""
import argparse
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--archive', type=Path)
args, rest = parser.parse_known_args()
sys.argv = [sys.argv[0], *rest]
ROOT = Path(__file__).resolve().parents[1]
HOST = args.host.resolve()
ARCHIVE = args.archive.resolve() if args.archive else None
sys.path.insert(0, str(HOST))
os.chdir(HOST)
os.environ['DDM_NO_SAVE'] = '1'
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QPixmap
from PySide6.QtWidgets import QApplication, QLineEdit
from ddm import plugins as api
from ddm import theme
from ddm.app import MainWindow

APP = QApplication.instance() or QApplication([])
APP.setStyleSheet(theme.qss())  # Match ddm.app.run before constructing MainWindow.
installation = tempfile.TemporaryDirectory() if ARCHIVE else None
PLUGIN_DIR = Path(installation.name) if installation else ROOT / 'plugins'
loader = api.PluginManager(plugins_dir=str(PLUGIN_DIR), enabled=[])
if ARCHIVE:
    assert loader.install_zip(str(ARCHIVE)) == 'bili_watchlater'
    assert not loader.plugins
entry = loader._load_module('bili_watchlater', str(PLUGIN_DIR / 'bili_watchlater/plugin.py'))
plugin_module = sys.modules[type(entry).__module__]
models = importlib.import_module('ddm_plugin_bili_watchlater.models')
streams = importlib.import_module('ddm_plugin_bili_watchlater.vod_stream')
http_api = importlib.import_module('ddm_plugin_bili_watchlater.bili_api')
# The browser persists its geometry independently of the host's DDM_NO_SAVE.
page_module = importlib.import_module('ddm_plugin_bili_watchlater.page')
page_module.GEOMETRY_STORE_FACTORY = lambda: Mock(value=Mock(return_value=None))


class ProtocolTests(unittest.TestCase):
    def test_online_count_uses_public_all_device_total_or_hides(self):
        from ddm_plugin_bili_watchlater.viewer_counts import viewer_label
        data = dict(total="4000+", count="3792", show_switch={"total": True})
        self.assertEqual(viewer_label(dict(code=0, data=data)), "4000+")
        self.assertEqual(viewer_label(dict(code=0, data=dict(data, total="1.2万+"))), "1.2万+")
        for payload in (None, {}, dict(code=-412, data=data), dict(code=0, data=[]),
                        dict(code=0, data=dict(data, total="unknown")),
                        dict(code=0, data=dict(data, show_switch={"total": False, "count": True}))):
            self.assertEqual(viewer_label(payload), "")

    def test_online_count_requests_are_anonymous_bounded_and_part_specific(self):
        from ddm_plugin_bili_watchlater import viewer_counts
        from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
        provider = viewer_counts.ViewerCounts()
        bvid = 'BV1xx411c7mD'
        replies = [Mock(), Mock()]
        with patch.object(viewer_counts, 'QNetworkAccessManager') as manager, \
                patch.object(viewer_counts, 'QTimer') as timer:
            get = manager.return_value.get
            get.side_effect = replies
            self.assertEqual(provider.get(bvid, 101, visible=False), '')
            get.assert_not_called()
            for cid in (0, 101, 101, 202, 303):
                self.assertEqual(provider.get(bvid, cid), '')
            self.assertEqual(get.call_count, 2)
            req = get.call_args_list[0].args[0]
            self.assertEqual(req.url().query(), 'bvid=BV1xx411c7mD&cid=101')
            self.assertEqual(req.attribute(QNetworkRequest.CookieLoadControlAttribute), QNetworkRequest.Manual)
            self.assertNotIn(b'cookie', [bytes(name).lower() for name in req.rawHeaderList()])
            self.assertEqual(timer.singleShot.call_count, 2)
            second = replies[1]
            second.error.return_value = QNetworkReply.NoError
            second.attribute.return_value = 200
            second.readAll.return_value = b'{"code":0,"data":{"total":"7","show_switch":{"total":true}}}'
            second.finished.connect.call_args.args[0]()
            self.assertEqual(provider.get(bvid, 101), '')
            self.assertEqual(provider.get(bvid, 202), '7')
            self.assertEqual(provider.get(bvid, 202, visible=False), '7')
            first = replies[0]
            first.error.return_value = QNetworkReply.TimeoutError
            first.finished.connect.call_args.args[0]()
            self.assertEqual(provider.get(bvid, 101), '')
            self.assertEqual(get.call_count, 2)
            provider.shutdown()

    def test_last_list_video_can_still_advance_to_its_next_part(self):
        plugin = plugin_module.BiliWatchLaterPlugin()
        binding = SimpleNamespace(item=SimpleNamespace(parts=2), part=0, bvid='fixture', card=Mock())
        with patch.object(plugin, '_next_item_for', return_value=None):
            plugin._sync_next_button(binding)
            binding.card.set_next_available.assert_called_with(True)
            binding.part = 1
            plugin._sync_next_button(binding)
            binding.card.set_next_available.assert_called_with(False)

    def test_headless_load_and_unload(self):
        manager = api.PluginManager(plugins_dir=str(PLUGIN_DIR), enabled=['bili_watchlater'])
        manager.load()
        self.assertEqual([p.context.name for p in manager.plugins], ['bili_watchlater'])
        self.assertFalse([reason for key, reason in manager.skipped if key == 'bili_watchlater'])
        manager.unload()

    def test_risk_response_stops_list_fallback(self):
        for code in (-352, -401, -403):
            with self.subTest(code=code):
                session = Mock()
                session.get.return_value = SimpleNamespace(
                    status_code=200, json=lambda: {'code': code, 'message': 'blocked'})
                with self.assertRaises(http_api.BiliAPIError):
                    http_api.BiliWatchLaterAPI(session).list_all({'SESSDATA': 'fixture'})
                self.assertEqual(session.get.call_count, 1)

    def test_risk_response_stops_stream_fallback(self):
        session = Mock()
        session.get.return_value = SimpleNamespace(status_code=200,
                                                   json=lambda: {'code': -352})
        with self.assertRaises(streams.VodStreamError):
            streams.resolve_vod('BV1xx411c7mD', cid=101, session=session)
        self.assertEqual(session.get.call_count, 1)

    def test_voucher_stops_stream_fallback(self):
        session = Mock()
        session.get.return_value = SimpleNamespace(status_code=200,
            json=lambda: {'code': 0, 'data': {'v_voucher': 'fixture'}})
        with self.assertRaises(streams.VodStreamError):
            streams.resolve_vod('BV1xx411c7mD', cid=101, session=session)
        self.assertEqual(session.get.call_count, 1)

    def test_guest_playback_prefers_dash_at_requested_quality(self):
        stream = streams.VodStream('https://a.bilivideo.com/v.m4s', is_dash=True)
        with patch.object(streams, '_strategy_dash', return_value=stream) as dash, \
                patch.object(streams, '_strategy_durl') as durl:
            result = streams.resolve_vod('BV1xx411c7mD', cid=202, qn=32, hq=True, session=Mock())
        self.assertIs(result, stream)
        self.assertEqual(dash.call_args.args[2:], (202, {}, None, 32))
        durl.assert_not_called()

    def test_guest_missing_dash_falls_back_without_losing_part_or_quality(self):
        stream = streams.VodStream('https://a.bilivideo.com/v.mp4')
        with patch.object(streams, '_resolve_cid', return_value=202) as cid, \
                patch.object(streams, '_strategy_dash', side_effect=streams.VodStreamError('no dash')) as dash, \
                patch.object(streams, '_strategy_durl', return_value=stream) as durl:
            result = streams.resolve_vod('BV1xx411c7mD', page=1, qn=32, hq=True, session=Mock())
        cid.assert_called_once()
        self.assertEqual(cid.call_args.kwargs['page'], 1)
        dash.assert_called_once()
        self.assertEqual(durl.call_args.args[2:], (202, {}, None, 32))
        self.assertEqual(result.cid, 202)

    def test_guest_terminal_dash_error_does_not_retry(self):
        stop = streams.VodStreamError('permission denied', terminal=True)
        with patch.object(streams, '_strategy_dash', side_effect=stop), \
                patch.object(streams, '_strategy_durl') as durl:
            with self.assertRaises(streams.VodStreamError) as failure:
                streams.resolve_vod('BV1xx411c7mD', cid=202, hq=True, session=Mock())
        self.assertIs(failure.exception, stop)
        durl.assert_not_called()

    def test_second_part_durl_uses_second_cid(self):
        session = Mock()
        def get(url, **kwargs):
            payload = ({'code': 0, 'data': [{'cid': 101}, {'cid': 202}]}
                       if url == streams.PAGELIST_ENDPOINT else
                       {'code': 0, 'data': {'durl': [{'url': 'https://a.bilivideo.com/v.mp4'}]}})
            return SimpleNamespace(status_code=200, json=lambda: payload)
        session.get.side_effect = get
        result = streams.resolve_vod('BV1xx411c7mD', page=1, session=session)
        self.assertEqual(result.cid, 202)
        self.assertEqual(session.get.call_args.kwargs['params']['cid'], 202)

    def test_second_part_web_fallback_has_page_parameter(self):
        session = Mock()
        session.get.return_value = SimpleNamespace(status_code=200, text=(
            '<script>window.__playinfo__={"data":{"durl":'
            '[{"url":"https://a.bilivideo.com/v.mp4"}]}}</script>'))
        streams._strategy_playinfo(session, 'BV1xx411c7mD', {}, None, page=1)
        self.assertEqual(session.get.call_args.kwargs['params'], {'p': 2})


class HostTests(unittest.TestCase):
    def setUp(self):
        self.patches = [patch.object(api, 'DEFAULT_PLUGINS_DIR', str(PLUGIN_DIR)),
                        patch('ddm_plugin_bili_watchlater.history_report.HistoryReporter.submit', return_value=False),
                        patch('ddm_plugin_bili_watchlater.viewer_counts.ViewerCounts.get', return_value=''),
                        patch('ddm.config.save'),
                        patch('ddm.account_store.AccountStore.load_account', return_value={})]
        for name in ('refresh_account', 'refresh_status', 'refresh_stats',
                     'load_room_avatars', 'load_cached_covers', 'load_cached_avatars',
                     '_start_startup_tiles', '_check_startup_plugins', 'sync_danmaku',
                     'stop_danmaku'):
            self.patches.append(patch.object(MainWindow, name))
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.window = MainWindow([], [{'room_id': '90001', 'uname': 'Fixture', 'live': False}],
            layout_id='1x1', state={'sessdata': 'fixture', 'bili_jct': 'fixture-csrf',
            'buvid3': 'fixture-device', 'plugins_enabled': ['bili_watchlater'],
            'settings': {'auto_update': False, 'close_behavior': 'exit'}})
        self.window.resize(1000, 600)
        self.window.show()
        APP.processEvents()
        self.plugin = next(p for p in self.window.plugins.plugins
                           if p.context.name == 'bili_watchlater')
        self.tile = self.window.wall.tiles[0]
        self.item = models.WatchLaterItem(bvid='BV1xx411c7mD', aid=1, cid=101, videos=2)

    def tearDown(self):
        self.window.close()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def binding(self, state='playing'):
        cell = self.plugin._resolve_cell_from_tile(self.tile)
        self.assertIsNotNone(cell)
        binding = plugin_module._VodBinding(self.item, cell, self.tile)
        binding.state = state
        binding.prev_room = dict(self.tile.room)
        self.plugin._bindings[binding.bvid] = binding
        return binding

    def test_real_host_controls_and_page(self):
        keys = {e.key for e in self.tile._plugin_controls.entries if e.owner == 'bili_watchlater'}
        self.assertEqual(keys, {'watchlater', 'watchlater_progress', 'watchlater_speed', 'watchlater_parts', 'watchlater_subtitle'})
        self.assertIn(self.tile, self.plugin._cell_tiles.values())
        page = self.plugin._ensure_page()
        self.assertIsInstance(page._geometry_store(), Mock)
        page._save_geometry_now()
        page._geometry_settings.setValue.assert_called()
        snapshot = self.plugin._placement_snapshot()
        self.assertEqual(len(snapshot.cells), 1)
        self.assertIs(snapshot.cells[0].target, self.tile)
        self.assertEqual(snapshot.cells[0].kind, 'video')

    def test_host_player_injection_and_restore(self):
        binding = self.binding()
        original = dict(self.tile.room)
        stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101,
                                   quality=80, qn=80, accept_quality=(80,))
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        player = Mock()
        # Exercise real StreamPlayback; replace only the media engine and HTTP.
        with patch('ddm.app.TilePlayer', return_value=player), \
                patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._inject_playback(binding, stream, 0)
        self.assertIs(self.window.players[self.tile], player)
        self.assertEqual(player.play.call_args.args[0], stream.url)
        self.assertEqual(self.tile.stream_headers['Referer'], 'https://www.bilibili.com/')
        self.assertEqual(self.tile.room['watchlater_bvid'], binding.bvid)
        self.assertFalse(self.tile.room['live'])
        self.assertIs(self.tile.room.get('live_catchup_enabled'), False)
        self.assertIs(self.tile.room.get(api.ROOM_SUPPORTS_LIVE_DANMAKU), False)
        self.assertTrue(self.tile.room['video_danmaku_enabled'])
        wall = self.window.wall
        wall.set_layout('dm_main2')
        picker = wall.danmaku.source_picker
        picker.refresh()
        self.assertNotIn(self.tile, picker.buttons)
        self.assertIsNone(wall.pane_danmaku.automatic_target())
        self.assertFalse(self.tile._recording_available)
        self.plugin._release_binding(binding, restart=False)
        self.assertEqual(self.tile.room['room_id'], original['room_id'])
        picker.refresh()
        self.assertIn(self.tile, picker.buttons)
        self.assertIs(wall.pane_danmaku.automatic_target(), self.tile)
        self.assertNotIn(self.tile, self.window.players)
        self.assertEqual(self.plugin._bindings, {})

    @staticmethod
    def _bind_buffered_media(player):
        player.player = SimpleNamespace(
            speed=1., time_pos=10., demuxer_cache_state={'cache-end': 20.},
            vo_configured=True, command=Mock(), terminate=Mock())

    def test_slow_vod_keeps_its_player_until_video_recovers(self):
        from ddm.player import TilePlayer
        binding = self.binding()
        stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        with patch.object(TilePlayer, 'bind', self._bind_buffered_media), patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._inject_playback(binding, stream, 0)
            player = self.window.players[self.tile]
            player._set_state('error')
            self.assertEqual(binding.state, 'error')
            self.assertNotIn(self.tile, self.window._retry_timers)
            self.assertNotIn('重连', self.tile._status_text)
            player._check()
            self.assertEqual(binding.state, 'playing')
            self.assertTrue(binding.card.isHidden())
            self.plugin._release_binding(binding, restart=False)
            self.tile.set_live(True)
            self.window._play_on(self.tile, 'https://cdn.example.test/live.flv', profile='web')
            self.window.players[self.tile]._set_state('error')
            self.assertIn(self.tile, self.window._retry_timers)

    def test_vod_speed_is_independent_of_live_catchup(self):
        from ddm.player import TilePlayer
        if not hasattr(self.window.stream_playback, 'apply_live_catchup_default'):
            self.skipTest('host has no global Bilibili catch-up setting')

        self.window.settings['bili_live_catchup'] = True
        binding = self.binding()
        stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        with patch.object(TilePlayer, 'bind', self._bind_buffered_media), patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._inject_playback(binding, stream, 0)
            player = self.window.players[self.tile]
            player._check()
            player._check_live_catchup()
            self.assertEqual(player.player.speed, 1.)
            player.player.speed = 1.5
            for enabled in (False, True):
                self.window.settings['bili_live_catchup'] = enabled
                self.window.stream_playback.apply_live_catchup_default()
                player._check_live_catchup()
                self.assertFalse(player._catchup_watch.isActive())
                self.assertEqual(player.player.speed, 1.5)

            self.plugin._release_binding(binding, restart=False)
            self.tile.set_live(True)
            self.window._play_on(self.tile, 'https://cdn.example.test/live.flv', profile='web')
            live = self.window.players[self.tile]
            live._check()
            live._check_live_catchup()
            self.assertEqual(live.player.speed, 1.3)

    def test_paused_startup_acknowledges_real_tile_frame_without_resuming(self):
        binding = self.binding()
        binding.resume_paused = True
        stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        player = Mock()
        values = {'duration': 60., 'time-pos': 30., 'vo-configured': True}
        player._prop.side_effect = lambda key, default=None: values.get(key, default)
        with patch('ddm.app.TilePlayer', return_value=player), \
                patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._inject_playback(binding, stream, 30.)
        self.tile.set_status('连接中…')
        self.plugin.playback.tick_binding(binding, [self.tile])
        self.assertTrue(self.tile.paused)
        self.assertTrue(self.tile._player_active)
        self.assertFalse(self.tile._connecting)
        self.assertFalse(self.tile._buffering)
        self.assertEqual(self.tile._status_text, '')
        self.assertEqual(binding.state, 'paused')
        self.assertTrue(all(call.args == (True,) for call in player.set_paused.call_args_list))

    def test_restore_uses_video_controls_while_http_is_still_pending(self):
        self.item.duration = 600
        previous_recording = self.tile._recording_available
        previous_quality = self.tile.quality
        with patch.object(self.plugin.playback, 'start_resolution'), \
                patch.object(self.plugin.playback, 'ensure_tick_timer'):
            self.plugin._start_vod_for_tile(self.tile, self.item,
                resume=dict(part=0, quality=80, progress=123., paused=True))
        binding = self.plugin._bindings[self.item.bvid]
        self.assertEqual(binding.state, 'resolving')
        progress = self.plugin._bar_progress[id(self.tile)]['widget']
        subtitle = self.plugin._subtitle_controls[id(self.tile)]['widget']
        speed = self.plugin.presentation._speed_controls[id(self.tile)]['widget']
        self.assertFalse(speed.isHidden())
        self.assertFalse(speed.isEnabled())
        self.assertFalse(progress.isHidden())
        self.assertFalse(progress.isEnabled())
        self.assertFalse(progress.slider.isEnabled())
        self.assertEqual((progress._duration, progress._position), (600., 123.))
        self.assertFalse(subtitle.isHidden())
        self.assertFalse(subtitle.isEnabled())
        self.assertFalse(self.tile._recording_available)
        self.assertTrue(self.tile.volume_button.compact_popup)
        self.assertEqual(self.tile.quality, previous_quality)
        # Newer hosts clear the old live quality description for an empty VOD reservation.
        self.assertEqual(self.tile.quality_button.text(), self.tile._quality_text())
        # A narrow host can hide the wrapper while its child stays eligible.
        self.plugin._bar_progress[id(self.tile)]['visible'] = False
        self.plugin._release_binding(binding, restart=False)
        self.assertEqual(self.tile._recording_available, previous_recording)
        self.assertTrue(progress.isHidden())
        self.assertFalse(progress.slider.isVisible())
        self.assertTrue(subtitle.isHidden())
        self.assertTrue(speed.isHidden())

    def test_pending_restore_excludes_real_live_composer_and_skips_live_startup(self):
        live = loader._load_module('bili_live', str(ROOT / 'plugins/bili_live/plugin.py'))
        live.on_load(self.plugin.context)
        self.addCleanup(live.on_unload)
        composer = next(entry.control.widget for entry in self.tile._plugin_controls.entries
                        if entry.key == 'interaction')
        self.assertFalse(composer.isHidden())
        previous = self.tile.room['room_id']
        with patch.object(self.plugin.playback, 'start_resolution'), \
                patch.object(self.plugin.playback, 'ensure_tick_timer'):
            self.plugin._start_vod_for_tile(self.tile, self.item,
                resume=dict(part=0, quality=80, progress=123., paused=True))
        self.assertTrue(composer.isHidden())
        self.assertEqual(self.tile.room.get('watchlater_bvid'), self.item.bvid)
        self.assertFalse(self.tile.room.get('room_id'))
        self.assertIs(self.tile.room.get(api.ROOM_SUPPORTS_LIVE_DANMAKU), False)
        with patch('ddm.app.StreamResolver') as resolver:
            self.window.start_tile(self.tile)
        resolver.assert_not_called()
        self.assertNotEqual(self.tile._status_text, '未开播')
        binding = self.plugin._bindings[self.item.bvid]
        self.plugin._release_binding(binding, restart=False)
        self.assertEqual(self.tile.room['room_id'], previous)
        self.assertFalse(composer.isHidden())

    def test_vod_live_swap_icons_match_player_mute_in_both_directions(self):
        from ddm_plugin_bili_watchlater.tile_swap import swap_tiles_preserving_players
        self.window.wall.set_layout('2x2')
        APP.processEvents()
        video, live = self.window.wall.tiles[:2]
        video.set_room({'room_id':self.item.bvid, 'watchlater_bvid':self.item.bvid})
        live.set_room({'room_id':'90002', 'uname':'Fixture live', 'live':True})
        for tile, muted, volume in ((video, False, 70), (live, True, 25)):
            tile.set_volume(volume)
            tile.set_muted(muted)
            player = Mock(muted=muted, volume=volume)
            player.set_muted.side_effect = lambda value,p=player:setattr(p,'muted',value)
            player.set_volume.side_effect = lambda value,p=player:setattr(p,'volume',value)
            self.window.players[tile] = player
        for first, second in ((video,live), (live,video)):
            self.assertTrue(swap_tiles_preserving_players(self.window, first, second))
            for tile in (video,live):
                player = self.window.players[tile]
                self.assertEqual(tile.muted, player.muted)
                self.assertEqual(tile.volume_button.muted, player.muted)
                self.assertEqual(tile.volume_button.level, player.volume)

    def test_custom_grid_snapshot_and_vacant_menu_target_actual_positions(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QContextMenuEvent
        wall = self.window.wall
        wall.set_layout('custom_grid9')
        APP.processEvents()
        grid = wall.snap_grid
        cells = [(0, 0, 1, 2), (0, 2, 1, 1), None,
                 (1, 0, 1, 1), (1, 1, 1, 1), (1, 2, 1, 1),
                 (2, 0, 1, 1), (2, 1, 1, 1), (2, 2, 1, 1)]
        grid.set_cells(cells)
        snapshot = self.plugin._placement_snapshot()
        mapped = {cell.index: cell for cell in snapshot.cells}
        self.assertAlmostEqual(mapped[0].rect.width(), 2 / 3)
        self.assertAlmostEqual(mapped[1].rect.x(), 2 / 3)
        self.assertNotIn(2, mapped)
        point = grid.drag_units()[5].center()
        event = QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(point), wall.mapToGlobal(point))
        with patch.object(self.plugin, '_show_page') as picker:
            APP.sendEvent(wall, event)
            self.assertTrue(event.isAccepted())
            menu = APP.activePopupWidget()
            self.assertIsNotNone(menu)
            try:
                actions = {action.text(): action for action in menu.actions()}
                self.assertIn('添加弹幕格', actions)
                actions['添加稍后再看视频…'].trigger()
                picker.assert_called_once_with(pick_tile=mapped[5].target)
            finally:
                menu.close()
        tile = mapped[5].target
        self.assertTrue(tile.isHidden())
        stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        playback = self.plugin.playback
        with patch('ddm.app.TilePlayer', return_value=Mock()), \
                patch.object(workers.VodResolveRequest, 'start'), patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._place_item_from_page(self.item, tile)
            binding = self.plugin._bindings[self.item.bvid]
            playback.on_vod_completed(binding.request_id, playback.account_generation, stream)
        self.assertFalse(tile.isHidden())
        self.assertIs(wall.pane_danmaku.cell_tiles()[5], tile)
        self.plugin._release_binding(binding, restart=False)
        self.assertTrue(tile.isHidden())

    def test_free_drawing_picker_uses_wall_geometry_and_places_in_empty_video_pane(self):
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent
        wall = self.window.wall
        if not hasattr(wall, 'free_layouts'):
            self.skipTest('Host does not provide free drawing layouts')
        from ddm.free_layout import Pane
        from ddm.free_layout_wall import FreePage
        key = 'free:11111111111111111111111111111111:landscape'
        wall.free_layouts.applied[key] = FreePage.ordered('手绘测试', [
            Pane('画面', 2, (0, 100, 380, 820)),
            Pane('画面', 5, (420, 50, 740, 690)),
            Pane('弹幕', 3, (760, 50, 990, 900), source=2),
        ], fitted=True)
        wall.set_layout(key)
        APP.processEvents()
        page = self.plugin._ensure_page()
        page._select_item(self.item)
        picker = page._placement_picker
        self.assertIs(page.navigation.currentWidget(), page.browser_view)
        snapshot = picker.map.snapshot
        self.assertEqual(snapshot.title, '手绘测试')
        self.assertEqual([cell.kind for cell in snapshot.cells], ['video', 'empty', 'chat'])
        area = wall._corner_area()
        for cell in snapshot.cells:
            actual = wall.pane_danmaku.rectangles[cell.index]
            self.assertAlmostEqual(cell.rect.x(), (actual.x() - area.x()) / area.width())
            self.assertAlmostEqual(cell.rect.y(), (actual.y() - area.y()) / area.height())
            self.assertAlmostEqual(cell.rect.width(), actual.width() / area.width())
            self.assertAlmostEqual(cell.rect.height(), actual.height() / area.height())
        tile = wall.pane_danmaku.cell_tiles()[1]
        self.assertIs(snapshot.cells[1].target, tile)
        self.assertFalse(picker.map.buttons[2].isEnabled())
        mime = QMimeData()
        mime.setData(models.VOD_MIME, self.item.bvid.encode())
        enter = QDragEnterEvent(tile.rect().center(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        APP.sendEvent(tile, enter)
        self.assertTrue(enter.isAccepted())
        guide = wall.snap_grid.guide
        self.assertTrue(guide.isVisible())
        self.assertEqual(guide.target, tile.geometry())
        self.assertEqual(guide.units, ())
        APP.sendEvent(tile, QDragLeaveEvent())
        self.assertFalse(guide.isVisible())
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        playback = self.plugin.playback
        with patch('ddm.app.TilePlayer', return_value=Mock()), \
                patch.object(workers.VodResolveRequest, 'start'), patch.object(workers.DanmakuRequest, 'start'):
            picker.map.buttons[1].click()
            binding = self.plugin._bindings[self.item.bvid]
            self.assertIs(binding.tile, tile)
            stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
            playback.on_vod_completed(binding.request_id, playback.account_generation, stream)
        self.assertEqual(tile.room['watchlater_bvid'], self.item.bvid)
        self.assertTrue(tile.isVisible())
        self.assertIsNone(page._placement_picker)

    def test_vod_drag_guide_tracks_expanded_custom_tile_and_vacant_cell(self):
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent
        wall = self.window.wall
        wall.set_layout('custom_grid9')
        grid = wall.snap_grid
        cells = list(grid.cells())
        cells[0], cells[1] = (0, 0, 1, 2), None
        grid.set_cells(cells)
        wall.relayout(force=True)
        APP.processEvents()
        mime = QMimeData()
        mime.setData(models.VOD_MIME, self.item.bvid.encode())
        enter = QDragEnterEvent(grid.drag_units()[1].center(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        APP.sendEvent(wall, enter)
        self.assertTrue(enter.isAccepted())
        self.assertIsNotNone(grid.guide)
        self.assertTrue(grid.guide.isVisible())
        self.assertEqual(grid.guide.units, grid.drag_units())
        self.assertEqual(grid.guide.target, self.tile.geometry())
        self.assertEqual(grid.guide.action, 'move')
        self.window.settings['show_custom_grid_drag_dashes'] = False
        move = QDragMoveEvent(grid.drag_units()[8].center(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        APP.sendEvent(wall, move)
        self.assertEqual(grid.guide.units, ())
        self.assertEqual(grid.guide.target, wall.pane_danmaku.rectangles[8])
        APP.sendEvent(wall, QDragLeaveEvent())
        self.assertFalse(grid.guide.isVisible())

    def test_vod_card_drops_on_hidden_empty_custom_grid16_cell(self):
        from PySide6.QtCore import QMimeData, QPointF
        from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

        wall = self.window.wall
        wall.set_layout('custom_grid16')
        APP.processEvents()
        grid = wall.snap_grid
        grid.add_danmaku(grid.drag_units()[13].center())
        chat_index, = wall.pane_danmaku.bindings()
        chat_point = wall.pane_danmaku.rectangles[chat_index].center()
        point = grid.drag_units()[14].center()
        index = grid.cells().index((3, 2, 1, 1))
        tile = wall.pane_danmaku.cell_tiles()[index]
        self.assertTrue(tile.isHidden())
        page = self.plugin._ensure_page()
        page.list_controller.items = [self.item]
        mime = QMimeData()
        mime.setData(models.VOD_MIME, self.item.bvid.encode())
        chat_enter = QDragEnterEvent(chat_point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        APP.sendEvent(wall, chat_enter)
        self.assertFalse(chat_enter.isAccepted())
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        playback = self.plugin.playback
        with patch('ddm.app.TilePlayer', return_value=Mock()), \
                patch.object(workers.VodResolveRequest, 'start'), patch.object(workers.DanmakuRequest, 'start'):
            enter = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            move = QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            for event in (enter, move):
                APP.sendEvent(wall, event)
                self.assertTrue(event.isAccepted(), event.type())
                self.assertIsNotNone(grid.guide)
                self.assertTrue(grid.guide.isVisible())
                self.assertEqual(grid.guide.target, grid.drag_units()[14])
            invalid = QDragMoveEvent(chat_point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            APP.sendEvent(wall, invalid)
            self.assertFalse(invalid.isAccepted())
            self.assertFalse(grid.guide.isVisible())
            APP.sendEvent(wall, move)
            self.assertTrue(grid.guide.isVisible())
            APP.sendEvent(wall, drop)
            self.assertTrue(drop.isAccepted())
            self.assertFalse(grid.guide.isVisible())
            binding = self.plugin._bindings[self.item.bvid]
            self.assertIs(binding.tile, tile)
            stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
            playback.on_vod_completed(binding.request_id, playback.account_generation, stream)
        self.assertEqual(tile.room['watchlater_bvid'], self.item.bvid)
        self.assertTrue(tile.isVisible())

    def test_video_replaces_live_with_docked_chat_and_only_unlinks_its_panes(self):
        wall = self.window.wall
        wall.set_layout('custom_grid16')
        APP.processEvents()
        live, other = wall.tiles[:2]
        for index, tile in enumerate((live, other)):
            tile.set_room(dict(room_id=str(90001 + index), live=True))
            self.window.players[tile] = Mock()
        wall.snap_grid.sync_visibility()
        panes = wall.pane_danmaku
        panes.apply({5: live, 10: other, 15: live})
        # Keep the host's source tracking active, with no network clients.
        self.window.start_tile = Mock()
        self.window.start_danmaku = Mock()
        self.window._ensure_danmaku_client = Mock(return_value=None)
        self.window.sync_danmaku = self.window.danmaku_lifecycle.sync_danmaku
        self.window.sync_danmaku()
        original = dict(panes.bindings())
        other_player = self.window.players[other]
        self.assertIsNotNone(live._plugin_controls._panel)
        self.plugin._ensure_page().list_controller.items = [self.item]
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        playback = self.plugin.playback
        with patch.object(workers.VodResolveRequest, 'start'), \
                patch.object(workers.DanmakuRequest, 'start'), \
                patch.object(self.plugin, '_notify_warning') as warn, \
                patch('ddm.app.TilePlayer', return_value=Mock()) as player:
            self.plugin._on_video_dropped(live, self.item.bvid)
            warn.assert_not_called()
            binding = self.plugin._bindings[self.item.bvid]
            self.assertEqual(panes.bindings(), original)
            stream = streams.VodStream(url='https://a.bilivideo.com/v.mp4', cid=101)
            playback.on_vod_completed(binding.request_id, playback.account_generation, stream)
        self.assertIs(self.window.players[live], player.return_value)
        self.assertIs(self.window.players[other], other_player)
        self.assertEqual(live.room.get('watchlater_bvid'), self.item.bvid)
        self.assertEqual(panes.bindings(), {5: -1, 10: other, 15: -1})
        self.assertIsNone(live._plugin_controls._panel)
        self.assertIs(self.plugin._resolve_cell_from_tile(live), binding.cell)
        self.assertIsNone(panes.target(panes.panels[5]))
        self.assertIs(panes.target(panes.panels[10]), other)
        self.plugin._on_restore_requested(binding.cell)
        self.assertEqual(live.room['room_id'], '90001')
        self.assertIsNone(panes.target(panes.panels[15]))
        panes.choose_source(panes.panels[5], live)
        self.assertIs(panes.target(panes.panels[5]), live)
        self.assertIsNone(panes.target(panes.panels[15]))

    def test_failed_video_resolution_keeps_live_and_chat(self):
        wall = self.window.wall
        wall.set_layout('custom_grid9')
        APP.processEvents()
        tile = wall.tiles[0]
        tile.set_room(dict(room_id='90001', live=True))
        self.window.players[tile] = player = Mock()
        wall.snap_grid.sync_visibility()
        wall.pane_danmaku.apply({8: tile})
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        playback = self.plugin.playback
        with patch.object(workers.VodResolveRequest, 'start'):
            self.plugin._start_vod_for_tile(tile, self.item)
            binding = self.plugin._bindings[self.item.bvid]
            playback.on_vod_failed(binding.request_id, playback.account_generation,
                                   SimpleNamespace(message='No stream'))
        self.assertIs(self.window.players[tile], player)
        self.assertEqual(tile.room['room_id'], '90001')
        self.assertEqual(wall.pane_danmaku.bindings(), {8: tile})

    def test_repeat_card_moves_existing_video_to_hidden_custom_vacancy(self):
        from PySide6.QtCore import QMimeData, QPointF
        from PySide6.QtGui import QDragEnterEvent, QDropEvent

        wall = self.window.wall
        self.plugin._ensure_page().list_controller.items = [self.item]
        self.tile.set_room({'room_id': self.item.bvid, 'watchlater_bvid': self.item.bvid})
        binding = self.binding()
        binding.progress = 123.5
        self.window.players[self.tile] = player = Mock()
        mime = QMimeData()
        mime.setData(models.VOD_MIME, self.item.bvid.encode())
        for layout, state in (('custom_grid9', 'playing'), ('custom_grid16', 'paused')):
            with self.subTest(layout=layout):
                wall.set_layout(layout)
                APP.processEvents()
                binding.state = state
                grid = wall.snap_grid
                point = grid.drag_units()[-1].center()
                index = next(i for i, rect in wall.pane_danmaku.rectangles.items()
                             if rect.contains(point))
                target = wall.pane_danmaku.cell_tiles()[index]
                self.assertTrue(target.isHidden())
                self.assertFalse(target.room.get('room_id'))
                with patch.object(self.plugin, '_notify_warning') as warn, \
                        patch.object(self.window, '_stop_tile') as stop, \
                        patch.object(self.window, 'start_tile') as start:
                    enter = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    APP.sendEvent(wall, enter)
                    APP.sendEvent(wall, drop)
                    self.assertTrue(drop.isAccepted())
                    warn.assert_not_called()
                    stop.assert_not_called()
                    start.assert_not_called()
                self.assertTrue(self.tile.geometry().contains(point))
                self.assertIs(self.window.players[self.tile], player)
                self.assertIs(self.plugin._bindings[self.item.bvid], binding)
                self.assertEqual((binding.state, binding.progress), (state, 123.5))

    def test_custom_grid_drop_retains_vod_player_with_offline_and_live_rooms(self):
        from PySide6.QtCore import QByteArray, QMimeData, QPointF
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        from ddm.sidebar_drag import GRID_GRAB_MIME, TILE_MIME
        wall = self.window.wall
        wall.set_layout('custom_grid9')
        APP.processEvents()
        video, room = wall.tiles[:2]
        video.set_room({'room_id': self.item.bvid, 'watchlater_bvid': self.item.bvid})
        self.window.players[video] = player = Mock()
        for live in (False, True):
            room.set_room({'room_id': '90002', 'uname': 'Fixture', 'live': live})
            wall.snap_grid.sync_visibility()
            if live:
                self.window.players[room] = live_player = Mock()
            for source, target in ((video, room), (room, video)):
                tiles = list(wall.tiles)
                expected = [tiles.index(target), tiles.index(source)]
                index = wall.pane_danmaku.cell_for_tile(source)
                mime = QMimeData()
                mime.setData(TILE_MIME, QByteArray(source.room['room_id'].encode()))
                mime.setData(GRID_GRAB_MIME, QByteArray(bytes((index, 0, 0))))
                point = target.geometry().center()
                enter = QDragEnterEvent(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
                event = QDropEvent(QPointF(point), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
                with patch.object(self.window, 'start_tile') as start, patch.object(self.window, '_stop_tile') as stop:
                    APP.sendEvent(wall, enter)
                    APP.sendEvent(wall, event)
                    self.assertTrue(event.isAccepted())
                    self.assertIs(wall.tiles[expected[0]], source)
                    self.assertIs(wall.tiles[expected[1]], target)
                    start.assert_not_called()
                    stop.assert_not_called()
                self.assertIs(self.window.players[video], player)
                if live:
                    self.assertIs(self.window.players[room], live_player)

    def test_sidebar_refresh_and_sort_use_the_watchlater_page_only(self):
        from PySide6.QtTest import QSignalSpy
        from dataclasses import replace
        sidebar = self.window.sidebar
        button = sidebar.refresh_button
        follows = QSignalSpy(sidebar.refreshRequested)
        page = self.plugin._ensure_page()
        items = [replace(self.item, bvid=f'BV1xx411c7m{i}', add_at=i) for i in range(3)]
        page.list_controller.items = items
        page.list_controller.items_version += 1
        page._publish_to_wall()
        with patch.object(page, 'refresh_from_wall') as reload, patch.object(page.covers, '_pump'), \
                patch.object(self.window.room_status, 'refresh_follow') as refresh_follow:
            sidebar.plugin_pages.select(('bili_watchlater', 'watch_order'))
            APP.processEvents()
            reload.reset_mock()
            button.click()
            reload.assert_called_once_with()
            self.assertEqual(follows.count(), 0)
            page._set_refreshing(True)
            self.assertTrue(button.property('refreshing'))
            page._set_refreshing(False)
            self.assertFalse(button.property('refreshing'))
            panel = self.plugin.order_sidebar
            self.assertEqual(panel.list.model().items, items[::-1])
            page.sort_combo.setCurrentIndex(page.sort_combo.findData(models.SORT_OLDEST))
            self.assertEqual(panel.list.model().items, items)
            self.assertEqual(self.plugin._next_item_for(items[0].bvid), items[1])
            sidebar.plugin_pages.select()
            button.click()
            refresh_follow.assert_called_once_with()
            self.assertEqual(follows.count(), 1)
            reload.assert_called_once_with()

    def test_missing_online_count_reclaims_title_space_without_showing_a_blank_badge(self):
        from PySide6.QtCore import QObject

        class Shows(QObject):
            count = 0
            def eventFilter(self, watched, event):
                if event.type() == QEvent.Show:
                    self.count += 1
                return False

        binding = self.binding()
        self.tile.set_room({'room_id': binding.bvid, 'watchlater_bvid': binding.bvid, 'uname': 'Fixture'})
        badge = self.tile.stream_badge
        shows = Shows(badge)
        badge.installEventFilter(shows)
        self.plugin._sync_position_badge(binding)
        self.tile.set_controls_visible(True)
        self.assertTrue(self.tile.title_badge.isVisible())
        self.assertEqual(self.tile.title_badge.x(), badge.x())
        self.assertTrue(badge.isHidden())
        self.assertEqual(shows.count, 0)
        if hasattr(self.tile, 'info_rail'):
            self.assertTrue(self.tile.title_badge.ends[0])
            self.assertNotIn('show', badge.__dict__)
            self.assertNotIn('width', badge.__dict__)

    def test_vod_count_matches_native_status_badge_with_number_in_place_of_live(self):
        from PySide6.QtGui import QColor, QImage, QPainter

        def render(badge):
            image = QImage(badge.size(), QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                badge.paint_badge(painter)
            return image

        binding = self.binding()
        self.tile.set_room({'room_id': binding.bvid, 'watchlater_bvid': binding.bvid, 'live': False})
        badge = self.tile.stream_badge
        accent = QColor(theme.ACCENT)
        colors = 'ddm.info_rail' if hasattr(self.tile, 'info_rail') else 'ddm.playback_badges'
        self.tile.set_controls_visible(True)
        with patch.object(badge, '_text', return_value='4000+'), patch.object(badge, 'live', True), \
                patch(colors + '._top_badge_color', return_value=accent):
            badge._rebuild()
            expected = render(badge)
        badge._rebuild()
        with patch.object(self.plugin.presentation.viewer_counts, 'get', return_value='4000+'):
            self.tile.set_controls_visible(True)
            self.plugin._sync_position_badge(binding)
            image = render(badge)
            self.assertEqual(image.pixelColor(12, 12), accent)
            self.assertEqual(image, expected)
            self.assertEqual(badge.toolTip(), '4000+人正在看')
            self.assertFalse(badge.live)
            self.assertFalse(self.tile.room['live'])
            self.tile.set_room({'room_id': '90002', 'uname': 'Fixture', 'live': True, 'online': '123'})
            self.assertEqual(render(badge).pixelColor(12, 12), QColor('#fb7299'))

    def test_vod_progress_and_unchanged_viewer_count_follow_host_accent(self):
        from PySide6.QtGui import QColor, QImage, QPainter
        from ddm_plugin_bili_watchlater.vod_progress import VodBarProgress, VodProgressLine, VodProgressStrip

        binding = self.binding('paused')
        self.tile.set_room({'room_id': binding.bvid, 'watchlater_bvid': binding.bvid, 'live': False})
        badge = self.tile.stream_badge
        with patch.object(self.plugin.presentation.viewer_counts, 'get', return_value='10'):
            self.tile.set_controls_visible(True)
            self.plugin._sync_position_badge(binding)
        self.addCleanup(theme.apply, theme.mode())
        self.addCleanup(theme.configure_appearance, {'appearance_accent': ''})
        theme.configure_appearance({'appearance_accent': '#ff9933'})
        theme.apply('dark')
        bars = (VodBarProgress(self.tile), VodProgressStrip(self.tile))
        for bar in bars:
            bar.resize(480, bar.height())
            bar.layout().activate()
            bar.set_duration(120)
            bar.set_position(60)
        line = VodProgressLine(self.tile)
        line.resize(480, line.height())
        line.set_ratio(.5)
        for mode, color in (('dark', '#ff9933'), ('dark', '#42cf91'), ('light', '#42cf91'), ('dark', '')):
            theme.configure_appearance({'appearance_accent': color})
            theme.apply(mode)
            APP.processEvents()
            accent = QColor(theme.ACCENT)
            with self.subTest(mode=mode, color=color):
                for bar in bars:
                    image = bar.slider.grab().toImage()
                    x, y = image.width() // 2, image.height() // 2
                    self.assertEqual(image.pixelColor(x // 2, y), accent)
                    self.assertEqual(image.pixelColor(x, y - 4), image.pixelColor(x // 2, y - 4))
                    self.assertNotEqual(image.pixelColor(x + x // 2, y), accent)
                    self.assertEqual(bar.slider.value(), bar.slider.maximum() // 2)
                self.assertEqual(line.grab().toImage().pixelColor(50, 1), accent)
                image = QImage(badge.size(), QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                with QPainter(image) as painter:
                    badge.paint_badge(painter)
                self.assertEqual(badge._text(), '10')
                self.assertEqual(image.pixelColor(12, 12), accent)

    def test_replacing_vod_restores_live_badge_before_next_tick(self):
        binding = self.binding()
        self.tile.set_room({'room_id': binding.bvid, 'watchlater_bvid': binding.bvid, 'uname': 'Fixture'})
        badge = self.tile.stream_badge
        with patch.object(self.plugin.presentation.viewer_counts, 'get', return_value='4000+') as lookup:
            self.tile.set_controls_visible(True)
            self.plugin._sync_position_badge(binding)
            lookup.assert_called_with(binding.bvid, 101, True)
            self.assertEqual(badge._text(), '4000+')
            self.assertTrue(badge.isVisible())
            self.assertGreater(self.tile.title_badge.x(), badge.geometry().right())
            self.assertIsNone(binding.badge)
            self.tile.set_controls_visible(False)
            self.plugin._sync_position_badge(binding)
            self.assertTrue(badge.isHidden())
            self.tile.set_controls_visible(True)
            self.assertTrue(badge.isVisible())
            binding.part, binding.cid = 1, 202
            self.plugin._sync_position_badge(binding)
            self.assertFalse(badge.isVisible())
            self.tile.room['watchlater_part'] = 1
            lookup.return_value = '9'
            self.plugin._sync_position_badge(binding)
            lookup.assert_called_with(binding.bvid, 202, True)
            self.assertEqual(badge._text(), '9')
            self.tile.set_room({'room_id': '90002', 'uname': 'Fixture', 'live': True, 'online': '123'})
            self.assertEqual(badge._text(), 'LIVE')
            self.plugin._sync_position_badge(binding)
        self.assertEqual(badge._text(), 'LIVE')
        self.assertEqual(badge.viewers, '123')
        self.assertEqual(badge.toolTip(), '123 人在线')
        self.assertNotIn('paint_badge', badge.__dict__)
        self.assertNotIn('_sync_stream_badge', self.tile.__dict__)
        if hasattr(self.tile, 'info_rail'):
            self.assertNotIn('arrange', self.tile.info_rail.__dict__)

    def test_avatar_loader_uses_async_cover_lifecycle(self):
        avatars = importlib.import_module('ddm_plugin_bili_watchlater.avatars')
        pixmap = QPixmap(8, 8)
        pixmap.fill(Qt.black)
        with patch.object(avatars.CoverLoader, 'get', return_value=pixmap), \
                patch.object(avatars.CoverLoader, 'shutdown') as shutdown:
            provider = avatars.AvatarLoader()
            delivered = []
            provider.ready.connect(lambda bvid, image: delivered.append((bvid, image.size())))
            provider.get('fixture-video', 'https://i0.hdslb.com/bfs/face/test.jpg')
            self.assertEqual(delivered, [('fixture-video', pixmap.size())])
            provider.shutdown()
            provider.get('late', 'https://i0.hdslb.com/bfs/face/test.jpg')
            self.assertEqual(len(delivered), 1)
            shutdown.assert_called_once()
            provider.deleteLater()

    def test_qt6_keyboard_modifiers(self):
        binding = self.binding()
        with patch.object(self.plugin.input, 'key_window_ok', return_value=True), \
                patch.object(self.plugin.input, 'active_vod_tile', return_value=self.tile):
            self.tile.pause_button.setFocus()
            APP.processEvents()
            for key, action in ((Qt.Key_Space, 'space'), (Qt.Key_Left, 'left'),
                                (Qt.Key_Right, 'right')):
                event = QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)
                result = self.plugin._vod_key_action(event, self.tile)
                self.assertIsNotNone(result)
                self.assertEqual(result, (action, self.tile, binding))
            danmaku = QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier)
            self.assertIsNone(self.plugin._vod_key_action(danmaku, self.tile))
            self.assertIsNone(self.plugin._danmaku_shortcut)
            # Windows without the host shortcut still use the same Qt6 key
            # parsing, while the main window remains owned by the host.
            with patch.object(self.plugin.input, 'host_danmaku_shortcut_reachable', return_value=False):
                self.assertEqual(self.plugin._vod_key_action(danmaku, self.tile),
                                 ('danmaku', self.tile, binding))
            edit = QLineEdit(self.window)
            edit.show()
            edit.setFocus()
            APP.processEvents()
            self.assertIsNone(self.plugin._vod_key_action(
                QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier), edit))

    def test_cancelled_resolution_does_not_restore_over_replacement(self):
        binding = self.binding('resolving')
        self.tile.set_room({'room_id': '90002', 'uname': 'Replacement', 'live': False})
        with patch.object(self.plugin.host, 'stop') as stop:
            self.plugin._release_binding(binding, restart=False)
        self.assertEqual(self.tile.room['room_id'], '90002')
        stop.assert_not_called()

    def test_detach_rejects_late_danmaku_for_same_video(self):
        old = self.binding()
        workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
        with patch.object(workers.DanmakuRequest, 'start'):
            self.plugin._start_danmaku_fetch(old, {})
        request_id = self.plugin._dm_seq
        self.plugin._detach_binding(old)
        new = self.binding()
        self.plugin._on_danmaku_completed(request_id, [(1.0, 1, '#ffffff', 'stale')])
        self.assertIsNone(new.danmaku)

    def test_next_part_discards_previous_media(self):
        binding = self.binding('ended')
        binding.danmaku = [(1.0, 1, '#ffffff', 'P1')]
        binding.preview = Mock()
        preview = binding.preview
        with tempfile.TemporaryDirectory() as directory:
            subtitle = Path(directory) / 'p1.srt'
            subtitle.write_text('P1', encoding='utf-8')
            binding.subtitles = [('中文', str(subtitle))]
            binding.subtitle_on = binding.subtitle_loaded = True
            with patch.object(self.plugin.playback, 'start_resolution'):
                self.plugin._next_binding(binding)
            self.assertFalse(subtitle.exists())
        self.assertEqual(binding.part, 1)
        self.assertEqual(binding.cid, 0)
        self.assertIsNone(binding.preview)
        preview.release.assert_called_once()
        self.assertIsNone(binding.danmaku)
        self.assertEqual(binding.subtitles, [])


if __name__ == '__main__':
    if len(sys.argv) > 1:
        import faulthandler
        faulthandler.dump_traceback_later(20)
        unittest.main()
    else:
        # Each real application window gets its own process, as in production.
        # Repeated MainWindow construction shares host-global Qt theme filters.
        cases = [*unittest.defaultTestLoader.loadTestsFromTestCase(HostTests),
                 *unittest.defaultTestLoader.loadTestsFromTestCase(ProtocolTests)]
        logs = ROOT / 'work/bili-watchlater-checks'
        logs.mkdir(parents=True, exist_ok=True)
        failures = 0
        for case in cases:
            name = case.id().removeprefix('__main__.')
            command = [sys.executable, str(HOST / 'dev/checks/bootstrap.py'),
                       str(Path(__file__).resolve()), '--host', str(HOST)]
            if ARCHIVE:
                command += ['--archive', str(ARCHIVE)]
            command.append(name)
            try:
                result = subprocess.run(command, cwd=HOST, capture_output=True,
                    text=True, encoding='utf-8', errors='replace', timeout=60,
                    env=dict(os.environ, DDM_CHECK_MODE='offline', PYTHONIOENCODING='utf-8',
                             PYTHONFAULTHANDLER='1', PYTHONUNBUFFERED='1'))
                code, stdout, stderr = result.returncode, result.stdout, result.stderr
            except subprocess.TimeoutExpired as error:
                code = 124
                stdout, stderr = error.stdout or b'', error.stderr or b''
                stdout = stdout.decode('utf-8', 'replace') if isinstance(stdout, bytes) else stdout
                stderr = stderr.decode('utf-8', 'replace') if isinstance(stderr, bytes) else stderr
            output = f'exit_code={code}\n' + stdout + stderr
            (logs / (name + '.log')).write_text(output, encoding='utf-8')
            failed = code != 0 or 'Error calling Python override' in output
            failures += int(failed)
            print(('FAIL' if failed else 'PASS') + ': ' + name, flush=True)
            if failed:
                print(output[-4000:], flush=True)
        print(f'{len(cases) - failures}/{len(cases)} passed; logs: {logs}')
        raise SystemExit(bool(failures))
