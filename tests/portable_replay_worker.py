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

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel


def exercise():
    from ddm import theme
    from ddm.app import MainWindow
    from ddm.plugins import PluginManager

    program = Path(sys.executable).resolve().parent
    plugin_dir = program / 'plugins_user'
    manager = PluginManager(plugins_dir=str(plugin_dir), enabled=[])
    assert manager.install_zip(os.environ['DDCUT_PROBE_ZIP']) == 'ddcut_replay'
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
        window = MainWindow([dict(room)], [dict(room)], layout_id='1x1',
                            state={'plugins_enabled': ['ddcut_replay'], 'settings': {
                                'close_behavior': 'exit', 'auto_update': False, 'recording_replay_enabled': False,
                                'recording_dir': str(recording_dir), 'recording_format': 'mp4'}})
        cleanup.callback(window.close)
        window.setAttribute(Qt.WA_ShowWithoutActivating)
        window.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        window.move(-10000, -10000)
        window.resize(1100, 760)
        window.show()
        app.processEvents()
        plugin = next((item for item in window.plugins.plugins if item.context.name == 'ddcut_replay'), None)
        assert plugin is not None, window.plugins.skipped
        assert plugin._portable is not None and not window._replay_enabled()
        settings = window._create_settings_dialog()
        page = settings._recording_settings_page(window.settings)
        cleanup.callback(settings.deleteLater)
        cleanup.callback(page.deleteLater)
        card = page.sections.section('replay')
        assert card.findChild(QLabel, 'SettingsSectionTitle').text() == '插件即时回放'
        assert page.replay_scope.isHidden() and page.replay_max_stepper.isHidden()
        assert page.replay_minutes_stepper.isHidden() and not page.replay_enabled.isHidden()
        assert page.directory.text() == str(recording_dir)
        durations = next(control for control in card.findChildren(QComboBox) if control.findData(3600) != -1)
        for duration in (1800, 3600):
            durations.setCurrentIndex(durations.findData(duration))
            assert plugin.duration == duration and plugin.context.setting('duration_seconds') == duration
            assert any(f'{duration // 60}:00' in label.text() for label in card.findChildren(QLabel))
        durations.setCurrentIndex(durations.findData(0))
        tile = window.wall.tiles[0]
        tile.set_quality_options([{'qn': 10000, 'desc': '原画'}, {'qn': 400, 'desc': '蓝光'}])
        url = f'http://127.0.0.1:{server.server_port}{fixture}'
        window._play_on(tile, url, quality=400, profile='app',
                        source_codec='avc' if is_flv else 'hevc', requested_quality=400)
        player = window.players[tile]
        core = player.player
        wait(lambda: player.state == 'playing' and (core.time_pos or 0) > .1, 'initial live')
        session, hwnd = player.play_session, int(tile.video.winId())

        def assert_source():
            assert tile.actual_quality == tile.quality == 400
            assert player.player is core and player.play_session == session and core.path == url
            assert int(tile.video.winId()) == hwnd and tile.cover.isHidden() and calls == [fixture]

        def assert_frame():
            request = player.request_video_frame()
            wait(request.done, 'decoded frame')
            pixels = request.result()
            assert pixels['w'] >= 320 and len(set(pixels['data'][::2000])) > 8
            frames.append([pixels['w'], pixels['h']])

        window.sidebar.replayRequested.emit()
        picker = plugin._portable.panel_dialog
        assert picker is not None and picker.options.options.currentData() == 0 and '1 GB' in picker.options.memory.text()
        picker.checks['1'].setChecked(True)
        picker.accept()
        assert plugin._selected_room == '1' and plugin.capture is None
        window._on_fullscreen(tile)
        assert_source()
        wait(lambda: plugin.capture and len(plugin.capture.buffer.history()[0]) >= 2, 'cached segments')
        assert not tile.replay_button.isHidden()
        tile.replay_button.click()
        slider = plugin.view.timeline
        assert plugin.view.parentWidget() == tile.bottom
        assert tile.bottom.height() >= plugin.view.height() * 2
        wait(lambda: slider.maximum() - slider.minimum() >= 1000, 'history range')
        slider.setSliderDown(True)
        slider.setSliderPosition(slider.minimum() + 300)
        wait(lambda: plugin.lease.showing, 'seek and reveal history')
        slider.setSliderDown(False)
        wait(lambda: not plugin.lease.paused, 'resume history after releasing slider')
        assert_source()
        assert player._replay_muted
        tile.pause_button.click()
        assert plugin.lease.paused and not player.paused
        previous = core.time_pos
        cache = plugin.capture
        assert plugin.view.save.x() > plugin.view.live.x() and plugin.view.save.isEnabled()
        plugin.view.save.click()
        window._exit_fullscreen()
        assert plugin.capture is None and cache.buffer.history() == ((), 0, 0)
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
        window.settings['recording_replay_enabled'] = True
        window._sync_replay_scope()
        wait(lambda: plugin.capture, 'remembered room resumes capture with global switch')
        window._on_fullscreen(tile)
        active = plugin.capture
        window._exit_fullscreen()
        assert plugin.capture is active
        assert_source()
        assert_frame()
        return {'host': str(program), 'requests': len(calls), 'fixed_quality': tile.quality,
                'same_play_session': player.play_session == session, 'hardware_decoder': core.hwdec_current,
                'frames': frames, 'installed_via_zip': True, 'settings_and_history': 'passed',
                'manual_settings_minutes': [30, 60], 'saved_mp4_decoded': True}


def run():
    output = Path(os.environ['DDCUT_PROBE_RESULT'])
    try:
        output.write_text(json.dumps(exercise(), ensure_ascii=False, indent=2), encoding='utf-8')
        return 0
    except BaseException:
        output.write_text(traceback.format_exc(), encoding='utf-8')
        return 1
