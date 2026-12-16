"""Exercise the opt-in F1 control pipe with the stock Match Sync package."""
from argparse import ArgumentParser
from contextlib import ExitStack
import json
import os
from pathlib import Path
from shutil import copytree, ignore_patterns
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget


def call(**request):
    socket = QLocalSocket()
    try:
        socket.connectToServer(f'ddm-f1-monitor-{os.getpid()}')
        assert socket.waitForConnected(500)
        socket.write(json.dumps(request).encode() + b'\n')
        socket.flush()
        end = monotonic() + 3
        while not socket.canReadLine() and monotonic() < end:
            QTest.qWait(5)
        assert socket.canReadLine(), request
        return json.loads(bytes(socket.readLine()))
    finally:
        socket.abort()


def exercise(plugin):
    match, tools = plugin.workspace, plugin.tools
    assert call(command='f1_state')['state']['workspace'] == 'f1_play'
    assert call(command='inventory')['state']['buttons']
    empty_picture = call(command='picture_state')['state']
    assert not empty_picture['native_replay']['available'] and not empty_picture['alignment']['active']
    assert 'error' in call(command='send', text='test')
    assert 'error' in call(command='click', index=1)
    assert 'error' in call(command='f1_sample', seconds=True)
    assert 'error' in call(command='f1_action', action='telemetry_enhance', enabled=True)
    assert match.add_room('101') and match.add_room('102')
    QTest.qWait(25)
    state = call(command='f1_state')['state']
    assert len(state['geometry']['viewport']) == 4 and state['rows'][0]['main']
    assert 'assist_enabled' in state['rows'][0] and state['rows'][1]['actual_position'] is None
    for index in (1, 0):
        reply = call(command='f1_select', control='row_main', index=index)
        assert reply['state']['index'] == index, reply
    for action, key in [('picture_danmaku', 'danmaku'), ('picture_muted', 'muted')]:
        before = state[key]
        for enabled in [not before, before]:
            reply = call(command='f1_action', action=action, enabled=enabled)
            assert reply['state']['checked'] == enabled, reply
    assert call(command='comparison', opened=True)['state']['opened']
    for value in (not state['comparison_zoom'], state['comparison_zoom']):
        assert call(command='f1_action', action='comparison_zoom', enabled=value)['state']['checked'] == value
    assert not call(command='f1_action', action='comparison_close')['state']['opened']
    assert call(command='f1_action', action='trophy', enabled=True)['state']['checked']
    tower = tools.live_tower
    image = QImage(100, 80, QImage.Format_RGB32)
    image.fill(Qt.GlobalColor.green)
    tower.current = (1., image)
    tower.display(image)
    tower.pick.setEnabled(True)
    assert call(command='f1_action', action='telemetry_enhance', enabled=True)['state']['checked']
    for action in ('telemetry_menu', 'telemetry_crop', 'telemetry_zoom', 'telemetry_apply_trial',
                   'picture_danmaku_settings', 'picture_fullscreen'):
        assert call(command='f1_action', action=action)['state']['pending']
        stop = monotonic() + 3
        while monotonic() < stop:
            result = call(command='f1_probe_result')['state']
            if not result['pending']:
                break
            QTest.qWait(15)
        assert result['observed'] and 'first_paint_ms' in result, (action, result)
        assert not QApplication.activeModalWidget() and not QApplication.activePopupWidget()
        if action == 'telemetry_apply_trial':
            assert result.get('applied') and tower.manual is not None, result
            assert call(command='f1_action', action='telemetry_clear_trial')['state']['cleared']
    assert match.fullscreen_dialog is None and not match.picture.danmaku_settings_menu.isVisible()
    saved = tower.manual = QRectF(.1, .1, .4, .4)
    tower.auto.setEnabled(True)
    restored = call(command='f1_action', action='telemetry_restore')['state']
    assert restored['cleared'] and restored['restored'] and tower.manual == saved
    tower.source.addItem('special action', 'not-a-room')
    assert 'error' in call(command='f1_select', control='telemetry_source', index=tower.source.count()-1)
    assert call(command='f1_sample', seconds=1)['state']['pending']
    assert 'error' in call(command='f1_sample', seconds=1)
    QTest.qWait(1150)
    sample = call(command='f1_sample_result')['state']
    assert not sample['pending'] and sample['phase_samples']['idle'] >= 2
    assert sample['mpv_segments'] is None
    assert sample['position_advances'] == 0 and sample['last']['native_state'] is None
    assert call(command='buttons')['state']['recent']
    check_listener_recovery(match)
    check_crop_preview(match, tools.playback)

    # The poller reads observations already made by the real workspace. A player
    # exposing only its cached state cannot issue libmpv property queries.
    row = SimpleNamespace(paused=False)
    player = SimpleNamespace(state='playing')
    native = SimpleNamespace(player=player, position=12.4, progress_at=monotonic(), epoch=7)
    viewer = SimpleNamespace(running=True, native_picture=native, native_main=row, rows={'one': row},
                             main=SimpleNamespace(currentData=lambda: 'one'),
                             replay=SimpleNamespace(active=False, delay=0.))
    bridge = match.monitor_bridge
    with patch.object(bridge, 'viewer', viewer):
        for status in ('playing', 'frozen', 'buffering', 'connecting', 'error'):
            player.state = status
            state = bridge.playback_state()
            assert state['phase'] == status and state['position'] == native.position
        row.paused = True
        viewer.replay.active, viewer.replay.delay = True, 2.
        state = bridge.playback_state()
        assert state['phase'] == 'paused' and state['native_state'] == 'error'
        assert state['replay'] and state['replay_delay_s'] == 2.

    class Player(QObject):
        stateChanged = Signal(str)

    class Core:
        def __init__(self):
            self.callbacks = {}

        def observe_property(self, name, callback):
            self.callbacks[name] = callback

        def unobserve_property(self, name, callback):
            assert self.callbacks.pop(name) == callback

    viewer.isVisible = lambda: True
    viewer.window = match.window
    core = Core()
    player = native.player = Player()
    player.player, player.state = core, 'playing'
    with patch.object(bridge, 'viewer', viewer):
        bridge.sample.start(1)
        assert len(core.callbacks) == 3
        old = core.callbacks['frame-drop-count']
        old('frame-drop-count', 8)
        old('frame-drop-count', 10)
        for value in (False, True, True, False, True):
            core.callbacks['paused-for-cache']('paused-for-cache', value)
        native.epoch += 1
        bridge.sample.tick()
        old('frame-drop-count', 1000)
        segment = bridge.sample.result['mpv_segments'][0]
        assert segment['start']['display_drops'] == 8 and segment['end']['display_drops'] == 10
        assert segment['end']['decoder_drops'] is None and segment['cache_entries'] == 2
        player.state = 'idle'
        player.stateChanged.emit('idle')
        assert not core.callbacks
        bridge.sample.stop()
        assert len(bridge.sample.result['mpv_segments']) == 2

    # Real callback delivery from python-mpv without opening an output window
    # or reading a stream from the network.
    from ddm.player import mpv
    player.player = mpv.MPV(ao='null', vo='null', config=False)
    player.state = 'playing'
    try:
        player.player.play('av://lavfi:testsrc2=size=64x48:rate=12')
        with patch.object(bridge, 'viewer', viewer):
            bridge.sample.start(1)
            QTest.qWait(1200)
            result = bridge.sample.result
            assert not result['pending'] and len(result['mpv_segments']) == 1, result
            segment = result['mpv_segments'][0]
            assert type(segment['end']['display_drops']) is int and type(segment['cache_entries']) is int, segment
    finally:
        bridge.sample.stop()
        player.player.terminate()

    check_crop_tier_reuse(match)
    check_native_handover(match)
    from check_f1_independent_offset import check_independent_offset, check_reference_change
    check_independent_offset(match)
    check_reference_change(match)


def check_listener_recovery(match):
    def wait_for(predicate):
        until = monotonic() + 3
        while not predicate() and monotonic() < until:
            QTest.qWait(30)
        return predicate()

    bridge = match.monitor_bridge
    server = bridge.server
    assert match.isVisible() and server.isListening()
    server.close()
    # The page remains open. The first attempt to rebind also fails.
    with patch.object(server, 'listen', return_value=False) as failed:
        assert wait_for(lambda: failed.call_count > 0), 'visible listener never retried'
    assert wait_for(server.isListening)
    assert call(command='f1_state')['state']['visible']

    # Keep one client connected while another completes its own request. The
    # first client's command must also respect a subsequent workspace hide.
    idle = QLocalSocket()
    try:
        idle.connectToServer(server.serverName())
        assert idle.waitForConnected(500)
        assert call(command='buttons')['state']['recent']
        match.hide()
        idle.write(b'{"command":"f1_state"}\n')
        idle.flush()
        assert wait_for(idle.canReadLine)
        assert 'error' in json.loads(bytes(idle.readLine()))
    finally:
        idle.abort()
        match.show()

    for parent in (match, match.window()):
        parent.hide()
        assert not server.isListening()
        bridge.listen()
        assert not server.isListening()
        parent.show()
        assert call(command='f1_state')['state']['visible']

    window = match.window()
    window.showMinimized()
    assert wait_for(lambda: not server.isListening())
    bridge.listen()
    assert not server.isListening()
    window.showNormal()
    assert wait_for(server.isListening)

    with patch.dict(os.environ, DDM_F1_MONITOR='0'):
        assert wait_for(lambda: not server.isListening())
        bridge.listen()
        assert not server.isListening()
    assert wait_for(server.isListening)


def check_native_handover(match):
    ordinary, iptv = match.rows.values()
    old_decoder = Mock(seed={'highest_quality': False})
    old_chat = Mock()
    players = []
    platform = Mock(kind='m3u', **{'play_url.return_value': ('fixture', 250, 'm3u_live', {}),
                                    'room_quality_options.return_value': []})

    def create_player(*_args, **_kwargs):
        assert iptv.decoder is None and iptv.chat is None
        old_decoder.stop.assert_called_once()
        old_chat.stop.assert_called_once()
        player = Mock(paused=False, state='playing')
        players.append(player)
        return player

    with (patch.object(iptv, 'platform', platform), patch.object(iptv, 'decoder', old_decoder),
          patch.object(iptv, 'chat', old_chat), patch.object(iptv, 'quality_auto', True),
          patch.object(match.context, 'create_workspace_player', side_effect=create_player)):
        with patch.object(match, 'running', True):
            iptv.main_button.click()
            assert len(players) == 1 and match.native_picture.player is players[0]
            assert match.rows[match.alignment.reference] is iptv and iptv.decoder is None
            match.update_main_choices()  # Room metadata refreshes this selector during playback.
            assert len(players) == 1 and not players[0].release.called
            match._reload_picture()
            assert len(players) == 2 and match.native_picture.player is players[1]
            players[0].release.assert_called_once()
            assert not players[1].release.called and iptv.decoder is None and iptv.chat is None
        ordinary.main_button.click()
        players[1].release.assert_called_once()


def check_crop_preview(match, playback):
    main, peer = match.rows.values()
    crop = QWidget(match)
    crop.resize(160, 90)
    crop.frame_key = 90.
    crop.show()
    bounds = (60., 99.)
    history = SimpleNamespace(bounds=lambda: bounds, bounds_at=lambda _target: bounds)
    decoder = SimpleNamespace(history=history, last_frame_received=monotonic() - 12.)
    shifts = {main.room_id: 0., peer.room_id: 35.}
    try:
        with (patch.object(peer, 'decoder', decoder),
              patch.dict(match.floating_crops, {peer.room_id: {0: crop}})):
            first = playback.crop_shifts(100., shifts)
            assert first[peer.room_id] == -10. and shifts[peer.room_id] == 35.
            assert crop.f1_cache_badge.text() == '未同步预览'
            bounds = (60., 101.)
            second = playback.crop_shifts(101., shifts)
            assert second == first, 'a newly received segment must not jump the preview clock'
            bounds = (60., 136.1)
            assert playback.crop_shifts(101., shifts) == first
            assert crop.f1_cache_badge.text() == '未同步预览'
            bounds = (60., 137.)
            assert playback.crop_shifts(101., shifts) is shifts and crop.f1_cache_badge.isHidden()
            bounds = (60., 101.)
            crop.frame_key = 101.
            assert playback.crop_shifts(101., shifts) is shifts
            assert crop.f1_cache_badge.text() == '等待副路缓存'
            match.replay.delay = 2.
            try:
                assert playback.crop_shifts(101., shifts) is shifts and crop.f1_cache_badge.isHidden()
            finally:
                match.replay.delay = 0.
            with patch.object(peer, 'paused', True):
                assert playback.crop_shifts(101., shifts) is shifts and crop.f1_cache_badge.isHidden()
    finally:
        crop.close()
        crop.deleteLater()


def check_crop_tier_reuse(match):
    main, peer = match.rows.values()
    qie = SimpleNamespace(kind='qie')
    qie_decoder = SimpleNamespace(seed={'crop_quality_policy': 'source', 'quality': 1440})
    with (patch.object(peer, 'platform', qie), patch.object(peer, 'decoder', qie_decoder),
          patch.object(peer, 'quality_options', [{'qn': 1440, 'desc': '1440p'}]),
          patch.object(match, 'running', True), patch.dict(match.floating_crops, {peer.room_id: {}}),
          patch.object(match, '_stop_row') as stop, patch.object(match, '_start_row') as start):
        match._apply_crop_quality()
        stop.assert_not_called()
        start.assert_not_called()
        assert qie_decoder.seed == {'crop_quality_policy': 'source', 'quality': 1440}

    decoder = SimpleNamespace(seed={'crop_quality_policy': 'source', 'quality': 10000, 'highest_quality': True})
    with (patch.object(main, 'platform', SimpleNamespace(kind='m3u')),
          patch.object(peer, 'decoder', decoder), patch.object(peer, 'actual_quality', 250),
          patch.object(peer, 'quality', 250), patch.object(peer, 'quality_options', []),
          patch.object(match, 'running', True),
          patch.dict(match.floating_crops, {peer.room_id: {}}),
          patch.object(match, '_stop_row') as stop, patch.object(match, '_start_row') as start):
        match._apply_crop_quality()
        stop.assert_not_called()
        start.assert_not_called()
        assert decoder.seed == dict(crop_quality_policy='balanced', balanced_quality=True,
                                    quality=250, highest_quality=False)
        match.floating_crops.pop(peer.room_id)
        match._apply_crop_quality()
        assert decoder.seed['crop_quality_policy'] == 'source' and not decoder.seed['balanced_quality']
        stop.assert_not_called()
        match.floating_crops[peer.room_id] = {}
        peer.quality_options = [{'qn': 1250, 'desc': '720P'}, {'qn': 250, 'desc': '标准'}]
        match._apply_crop_quality()
        stop.assert_called_once_with(peer)
        start.assert_called_once_with(peer)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--match-archive', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.host.resolve()))
    os.environ.update(DDM_NO_SAVE='1', DDM_F1_MONITOR='1', DDM_MATCH_MONITOR='0', QT_QPA_PLATFORM='offscreen')
    from ddm import config, images, plugins
    from ddm.app import MainWindow
    app = QApplication([])
    with TemporaryDirectory() as directory, ExitStack() as stack:
        config.DATA_ROOT = images.REPO = plugins.DEFAULT_PLUGINS_DIR = directory
        config.CONFIG_PATH = str(Path(directory) / 'config.json')
        manager = plugins.PluginManager(plugins_dir=directory, enabled=[])
        assert manager.install_zip(str(args.match_archive.resolve())) == 'match_sync'
        copytree(Path(__file__).resolve().parents[1] / 'plugins/f1_play', Path(directory) / 'f1_play',
                 ignore=ignore_patterns('__pycache__'))
        for name in ('_restore_platform_accounts', 'refresh_account', 'load_room_avatars', 'refresh_status',
                     '_check_startup_update'):
            stack.enter_context(patch.object(MainWindow, name))
        window = MainWindow([], [], layout_id='1x1',
                            state={'plugins_enabled': ['f1_play', 'match_sync'],
                                   'settings': {'auto_update': False, 'close_behavior': 'exit'}})
        try:
            window.resize(1440, 900)
            window.show()
            f1 = next(p for p in window.plugins.plugins if p.context.name == 'f1_play')
            assert f1.open_workspace()
            QTest.qWait(50)
            exercise(f1)
            bridge = f1.tools.monitor
            window.plugins.unload()
            bridge.listen()
            assert not bridge.listener_check.isActive() and not bridge.server.isListening()
        finally:
            window.close()
            window.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
    print('PASS: F1 monitor scope, telemetry actions, samples and visibility')


if __name__ == '__main__':
    main()
