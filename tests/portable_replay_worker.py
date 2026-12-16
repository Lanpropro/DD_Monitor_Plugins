"""Offline replay probe run by the original Windows portable executable."""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import traceback

from PySide6.QtCore import QEvent, QEventLoop, QPointF, QRect, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QSpinBox


def exercise():
    from ddm import theme
    from ddm.app import MainWindow
    from ddm.plugins import PluginManager
    from ddm.ui import ToggleSwitch

    program = Path(sys.executable).resolve().parent
    plugin_dir = program / 'plugins_user'
    manager = PluginManager(plugins_dir=str(plugin_dir), enabled=[])
    assert manager.install_zip(os.environ['DDCUT_PROBE_ZIP']) == 'ddcut_replay_ram'
    app = QApplication([])
    app.setStyleSheet(theme.qss())
    calls = []
    frames = []
    media = Path(os.environ['DDCUT_PROBE_MEDIA'])
    is_flv = media.suffix.lower() == '.flv'
    fixture = f'/fixture{media.suffix}'

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'video/x-flv' if is_flv else 'video/mp2t')
            self.end_headers()
            try:
                with media.open('rb') as data:
                    start = time.monotonic()
                    count = 0
                    while chunk := data.read(32768):
                        self.wfile.write(chunk)
                        count += len(chunk)
                        time.sleep(max(0, start + count / (1_650_000 if is_flv else 1_120_000) - time.monotonic()))
            except OSError:
                pass

    def wait(check, stage, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if value := check():
                return value
            loop = QEventLoop()
            QTimer.singleShot(20, loop.quit)
            loop.exec()
        raise AssertionError(stage)

    with ExitStack() as cleanup:
        recording_dir = Path(cleanup.enter_context(TemporaryDirectory(prefix='ddcut-stock-export-')))
        server = ThreadingHTTPServer(('127.0.0.1', 0), Source)
        Thread(target=server.serve_forever, daemon=True).start()
        cleanup.callback(server.server_close)
        cleanup.callback(server.shutdown)
        blocked_methods = ('_start_startup_tiles', 'start_tile', 'refresh_status', 'refresh_stats',
                           'refresh_account', 'sync_danmaku', 'load_avatars_for', 'load_room_avatars',
                           'load_cached_covers', 'load_cached_avatars', '_start_avatar_loader',
                           '_check_startup_update')
        for name in blocked_methods:
            if hasattr(MainWindow, name):
                setattr(MainWindow, name, lambda *_a, **_kw: None)
        room = dict(room_id='1', uname='Local replay fixture', live=True, quality=400)
        rooms = [room, dict(room, room_id='2', uname='Second local fixture')]
        window = MainWindow([dict(item) for item in rooms], [dict(item) for item in rooms], layout_id='2x2',
                            state={'plugins_enabled': ['ddcut_replay_ram'], 'settings': {
                                'close_behavior': 'exit', 'auto_update': False, 'recording_replay_enabled': False,
                                'recording_dir': str(recording_dir), 'recording_format': 'mp4',
                                'fullscreen_solo_audio': True}})
        cleanup.callback(window.close)
        window.setAttribute(Qt.WA_ShowWithoutActivating)
        window.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        window.move(-10000, -10000)
        window.resize(1100, 760)
        window.show()
        app.processEvents()
        plugin = next((item for item in window.plugins.plugins if item.context.name == 'ddcut_replay_ram'), None)
        assert plugin is not None, window.plugins.skipped
        assert plugin._portable is not None and not window._replay_enabled()
        settings = window._create_settings_dialog()
        page = settings._recording_settings_page(window.settings)
        cleanup.callback(settings.deleteLater)
        cleanup.callback(page.deleteLater)
        card = page.sections.section('replay')
        assert card.findChild(QLabel, 'SettingsSectionTitle').text() == '更好的即时回放'
        assert any('回放使用内存缓存' in label.text() for label in card.findChildren(QLabel))
        assert page.replay_scope.isHidden() and page.replay_max_stepper.isHidden()
        assert page.replay_minutes_stepper.isHidden() and page.replay_enabled.isHidden()
        assert page.directory.text() == str(recording_dir)
        adaptive = next(control for control in card.findChildren(ToggleSwitch)
                        if control.accessibleName() == '卡顿时自适应直播缓冲')
        assert not adaptive.isChecked()
        adaptive.click()
        assert plugin.adaptive_buffer and plugin.context.setting('adaptive_buffer') is True
        adaptive.click()
        assert not plugin.adaptive_buffer
        durations = next(control for control in card.findChildren(QComboBox) if control.findData(3600) != -1)
        for duration in (1800, 3600):
            durations.setCurrentIndex(durations.findData(duration))
            assert plugin.duration == duration and plugin.context.setting('duration_seconds') == duration
            assert any(f'{duration // 60}:00' in label.text() for label in card.findChildren(QLabel))
        durations.setCurrentIndex(durations.findData(0))
        tile, second = window.wall.tiles[:2]
        url = f'http://127.0.0.1:{server.server_port}{fixture}'
        codec = 'avc' if is_flv else 'hevc'
        for target, quality, address in ((tile, 10000, url), (second, 400, url + '?room=2')):
            target.set_quality_options([{'qn': 10000, 'desc': '原画'}, {'qn': 400, 'desc': '蓝光'}])
            target.set_quality(quality)
            window._play_on(target, address, quality=quality, profile='app', source_codec=codec,
                            requested_quality=quality)
        player = window.players[tile]
        second_player = window.players[second]
        core = player.player
        wait(lambda: player.state == 'playing' and (core.time_pos or 0) > .1, 'initial live')
        wait(lambda: second_player.state == 'playing', 'second initial live')
        session, hwnd = player.play_session, int(tile.video.winId())
        tile.set_muted(True)
        second.set_muted(False)

        def assert_source():
            assert tile.actual_quality == tile.quality == 10000
            assert player.player is core and player.play_session == session and core.path == url
            assert int(tile.video.winId()) == hwnd and tile.cover.isHidden() and calls.count(fixture) == 1

        def assert_frame():
            request = player.request_video_frame()
            wait(request.done, 'decoded frame')
            pixels = request.result()
            assert pixels['w'] >= 320 and len(set(pixels['data'][::2000])) > 8
            frames.append([pixels['w'], pixels['h']])

        window._on_fullscreen(tile)
        assert_source()
        assert not tile.muted and second.muted
        wait(lambda: core.mute is False and second_player.player.mute is True, 'fullscreen isolates live audio')
        replay = wait(lambda: plugin.sessions.get('1'), 'temporary fullscreen capture')
        wait(lambda: len(replay.capture.buffer.history()[0]) >= 2, 'cached segments')
        assert not tile.replay_button.isHidden()
        tile.replay_button.click()
        slider = replay.view.timeline
        assert slider._movie.isValid() and slider._movie.frameCount() == 18
        assert replay.view.parentWidget() == tile.bottom
        assert tile.bottom.height() >= replay.view.height() * 2
        wait(lambda: slider.maximum() - slider.minimum() >= 1000, 'history range')
        app.sendEvent(slider, QKeyEvent(QEvent.KeyPress, Qt.Key_Shift, Qt.ShiftModifier))
        assert slider._keyboard_focus
        center = slider._handle_rect().center()
        local, screen = QPointF(center), QPointF(slider.mapToGlobal(center))
        app.sendEvent(slider, QMouseEvent(QEvent.MouseButtonPress, local, screen,
                                         Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        assert slider.isSliderDown() and not slider._keyboard_focus
        app.sendEvent(slider, QMouseEvent(QEvent.MouseButtonRelease, local, screen,
                                         Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        if output := os.environ.get('DDCUT_TIMELINE_PREVIEW'):
            with QSignalBlocker(slider):
                previous = slider.value()
                slider.setValue((slider.minimum() + slider.maximum()) // 2)
                center = slider.mapTo(replay.view, slider._handle_rect().center())
                region = QRect(center.x() - 135, 0, 270, replay.view.height())
                assert replay.view.grab(region.intersected(replay.view.rect())).save(output)
                slider.setValue(previous)
        slider.setSliderDown(True)
        slider.setSliderPosition(slider.minimum() + 300)
        wait(lambda: replay.lease.showing, 'seek and reveal history')
        slider.setSliderDown(False)
        wait(lambda: not replay.lease.paused, 'resume history after releasing slider')
        assert_source()
        assert player._replay_muted
        tile.pause_button.click()
        assert replay.lease.paused and not player.paused
        previous = core.time_pos
        cache = replay.capture
        assert replay.view.save.x() > replay.view.live.x() and replay.view.save.isEnabled()
        replay.view.save.click()
        window._exit_fullscreen()
        assert '1' not in plugin.sessions and cache.buffer.history() == ((), 0, 0)
        assert tile.muted and not second.muted
        wait(lambda: core.mute is True and second_player.player.mute is False, 'windowed audio restored')
        wait(lambda: cache.ended and (core.time_pos or 0) > previous + .1, 'capture stopped and live advances')
        saved = wait(lambda: list(recording_dir.glob('*.mp4')), 'MP4 save finishes after fullscreen exit')
        assert len(saved) == 1
        subprocess.run([str(program / 'ffmpeg.exe'), '-nostdin', '-v', 'error', '-xerror',
                        '-i', str(saved[0]), '-f', 'null', '-'], stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
                       check=True, timeout=12)
        assert not player._replay_muted
        assert_source()
        assert_frame()
        window.sidebar.replayRequested.emit()
        picker = window.wall_replay.dialog
        assert picker is not None and picker.options.options.currentData() == 0 and '1 GB' in picker.options.memory.text()
        picker.checks['1'].setChecked(True)
        picker.checks['2'].setChecked(True)
        assert set(picker.selected_rooms()) == {'1', '2'}
        picker.options.options.setCurrentIndex(picker.options.options.findData(-1))
        picker.options.custom.setValue(37)
        assert '18:30' in picker.options.detail.text()
        picker.accept()
        wait(lambda: all(cache.capture.buffer.history()[0] for cache in plugin.sessions.values())
             and len(plugin.sessions) == 2, 'two captures populated')
        assert plugin.context.setting('selected_rooms') == ['1', '2'] and plugin.duration == 37 * 60
        assert all(cache.capture.buffer._duration == 37 * 30 for cache in plugin.sessions.values())
        assert next(spin for spin in card.findChildren(QSpinBox)
                    if spin.accessibleName() == '自定义回放时长').value() == 37
        first_session = plugin.sessions['1']
        tile.set_muted(False)
        second.set_muted(True)
        tile.replay_button.click()
        wait(lambda: first_session.view.timeline.maximum() - first_session.view.timeline.minimum() >= 1000,
             'history in the other room')
        first_session.seek(first_session.view.timeline.minimum() + 300)
        wait(lambda: first_session.lease.showing, 'history is visible in room 1')
        history = first_session.lease.history
        first_session.lease.pause(True)
        wait(lambda: not history.player.mute, 'history is audible before fullscreen')
        quality_changes = []

        def resolve_quality(target):
            assert target is second
            quality = target.quality
            quality_changes.append(quality)
            window._play_on(target, url + f'?room=2&quality={quality}', quality=quality,
                            profile='app', source_codec=codec, requested_quality=quality)

        window.start_tile = resolve_quality
        plugin.set_fullscreen_auto(False)
        second_cache = plugin.sessions['2'].capture
        previous_parts = second_cache.buffer.history()[0]
        window._on_fullscreen(second)
        assert second.quality == second.actual_quality == 10000 and not second.muted and tile.muted
        wait(lambda: second_player.state == 'playing' and second_player.player.mute is False
             and history.player.mute is True, 'fullscreen isolates audio even while another room shows history')
        wait(lambda: second_cache.buffer.history()[0][-1][0] > previous_parts[-1][0],
             'selected room caches the upgraded stream')
        assert second_cache.buffer.history()[0][:len(previous_parts)] == previous_parts
        previous_parts = second_cache.buffer.history()[0]
        window._exit_fullscreen()
        assert second.quality == second.actual_quality == 400 and second.muted and not tile.muted
        wait(lambda: second_player.state == 'playing' and second_player.player.mute is True
             and history.player.mute is False, 'windowed playback and history audio restored')
        wait(lambda: second_cache.buffer.history()[0][-1][0] > previous_parts[-1][0],
             'selected room caches the restored stream')
        assert plugin.sessions['2'].capture is second_cache
        assert second_cache.buffer.history()[0][:len(previous_parts)] == previous_parts
        assert quality_changes == [10000, 400] and plugin.sessions['1'] is first_session
        plugin.set_duration(0)
        assert all(cache.capture.buffer._limit == 350_000_000 for cache in plugin.sessions.values())
        assert_source()
        assert second_player.player.path == url + '?room=2&quality=400'
        assert sorted(calls) == sorted((fixture, fixture + '?room=2', fixture + '?room=2&quality=10000',
                                        fixture + '?room=2&quality=400'))
        assert_frame()
        return {'host': str(program), 'requests': len(calls), 'quality_changes': quality_changes,
                'fullscreen_solo_and_restore': True, 'history_audio_follows_solo_audio': True,
                'same_play_sessions': player.play_session == session, 'hardware_decoder': core.hwdec_current,
                'frames': frames, 'installed_via_zip': True, 'settings_and_history': 'passed',
                'history_retained_across_quality_reload': True, 'adaptive_switch_tested': True,
                'manual_settings_minutes': [30, 60], 'custom_minutes': 37, 'seconds_per_room': 1110,
                'two_simultaneous_captures': True, 'saved_mp4_decoded': True}


def run():
    output = Path(os.environ['DDCUT_PROBE_RESULT'])
    try:
        output.write_text(json.dumps(exercise(), ensure_ascii=False, indent=2), encoding='utf-8')
        return 0
    except BaseException:
        output.write_text(traceback.format_exc(), encoding='utf-8')
        return 1
