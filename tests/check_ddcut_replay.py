"""Exercise the replay cache, settings, and real FFmpeg/libmpv loopback playback."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HOST = None


def wait_for(probe, description, seconds=10, pump=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := probe():
            return value
        if pump is None:
            time.sleep(.03)
        else:
            pump(30)
    raise AssertionError(f'Timed out: {description}')


class ReplayTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows process job')
    def test_ffmpeg_exits_when_host_is_killed(self):
        import ctypes
        import textwrap

        owner_code = textwrap.dedent("""
            import ctypes
            import subprocess
            import time
            from ddm.plugin_types import PluginContext
            from ddm.plugins import PluginManager
            from ddm.recording_process import _ensure_job, _kernel32

            context = PluginContext(PluginManager(), 'ddcut_job_check')
            ffmpeg = context.start_ffmpeg(
                ['-hide_banner', '-loglevel', 'error', '-re', '-f', 'lavfi', '-i', 'anullsrc',
                 '-t', '30', '-f', 'null', '-'], stdout=subprocess.DEVNULL)
            in_job = _kernel32.IsProcessInJob
            in_job.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            in_job.restype = ctypes.c_int
            inside = ctypes.c_int()
            assert in_job(int(ffmpeg._handle), _ensure_job(), ctypes.byref(inside)) and inside.value
            print(ffmpeg.pid, flush=True)
            time.sleep(30)
        """)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.TerminateProcess.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.restype = ctypes.c_int

        with subprocess.Popen([sys.executable, '-c', owner_code], cwd=HOST, stdout=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW, text=True) as owner:
            ready = Queue()
            Thread(target=lambda: ready.put(owner.stdout.readline()), daemon=True).start()
            handle = None
            try:
                pid = int(ready.get(timeout=10))
                handle = kernel.OpenProcess(0x00100001, False, pid)  # SYNCHRONIZE | PROCESS_TERMINATE
                self.assertTrue(handle)
                self.assertEqual(kernel.WaitForSingleObject(handle, 0), 0x102,
                                 'FFmpeg must still run before owner termination')
                owner.kill()
                owner.wait(timeout=5)
                self.assertEqual(kernel.WaitForSingleObject(handle, 5000), 0,
                                 'Windows must stop FFmpeg after owner termination')
            finally:
                if handle:
                    if kernel.WaitForSingleObject(handle, 0) == 0x102:
                        kernel.TerminateProcess(handle, 1)
                    kernel.CloseHandle(handle)
                if owner.poll() is None:
                    owner.kill()
                    owner.wait(timeout=5)

    def test_budget_and_index_publication_order(self):
        from ddcut_replay.budget import MEDIA_BYTES, estimate, normal_duration
        from ddcut_replay.buffer import ReplayBuffer

        self.assertEqual(normal_duration(None), 0)
        self.assertEqual(estimate(0, 6_000_000), (933, MEDIA_BYTES))
        self.assertEqual(estimate(300, 6_000_000), (300, 225_000_000))
        self.assertEqual(estimate(3600, 6_000_000)[0], 933)
        ring = ReplayBuffer(limit=6)
        self.assertTrue(ring.open_part(0))
        ring.describe(0, 0, 2)
        self.assertEqual(ring.history()[0], ())
        self.assertTrue(ring.append(0, b'abc'))
        ring.finish_part(0)
        self.assertEqual(ring.history()[0], ((0, 0, 2),))
        self.assertTrue(ring.open_part(1))
        self.assertTrue(ring.append(1, b'efgh'))
        self.assertIsNone(ring.length(0))
        self.assertLessEqual(ring.history()[2], 6)
        ring.finish_part(1)
        ring.describe(1, 2, 4)
        self.assertEqual(b''.join(ring.stream(number=1)), b'efgh')
        ring.close()
        self.assertEqual(ring.history()[2], 0)

    def test_settings_display_default_and_manual_estimate(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication
        from ddcut_replay.controls import DurationDialog

        app = QApplication.instance() or QApplication([])
        plugin = SimpleNamespace(duration=0, rate=0)
        dialog = DurationDialog(plugin, None)
        options = dialog.duration_options
        self.assertEqual(options.duration(), 0)
        self.assertIn('1 GB', options.memory.text())
        self.assertIn('15:33', options.detail.text())
        options.options.setCurrentIndex(options.options.findData(300))
        self.assertIn('525 MB', options.memory.text())
        self.assertIn('05:00', options.detail.text())
        dialog.close()
        app.processEvents()

    def test_saved_room_and_fullscreen_capture_lifecycle(self):
        from PySide6.QtTest import QTest
        from ddm.dialogs import SettingsDialog
        from ddm.player import TilePlayer
        from ddm.plugins import PluginContext
        from ddcut_replay.capture import Capture
        from ddcut_replay.plugin import MemoryReplay
        from selfcheck_main_notices import MainNoticesTests

        MainNoticesTests.setUpClass()
        fixture = MainNoticesTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        rooms = [dict(room_id=str(index), uname=f'回放测试 {index}', live=True) for index in (1, 2)]
        self.enterContext(patch.object(TilePlayer, 'bind'))
        self.enterContext(patch.object(TilePlayer, '_start_pending_media'))
        start = self.enterContext(patch.object(Capture, 'start', autospec=True))

        def play(window, tile):
            url = f"http://127.0.0.1:9/{tile.room['room_id']}"
            window._play_on(tile, url, profile='web', source_codec='avc')
            return url

        def create_window(rooms, enabled):
            window = fixture.window(rooms, offscreen=True)
            window.settings['recording_replay_enabled'] = enabled
            self.enterContext(patch.object(window, '_upgrade_fullscreen_quality', return_value=False))
            return window

        def load(window):
            context = PluginContext(window.plugins, 'ddcut_replay')
            plugin = MemoryReplay()
            plugin.on_load(context)
            fixture.addCleanup(context._clear_wall_replay_replacement)
            fixture.addCleanup(plugin.on_unload)
            return context, plugin

        window = create_window(rooms, False)
        first, second = window.wall.tiles[:2]
        play(window, first)
        second_url = play(window, second)
        context, plugin = load(window)
        dialog = SettingsDialog(window.settings, {}, window, plugin_manager=window.plugins)
        page = dialog._recording_settings_page(window.settings)
        self.assertTrue(page.replay_enabled.isEnabled())
        self.assertFalse(page.replay_enabled.isChecked())
        self.assertFalse(page.replay_scope.isEnabled())
        dialog.deleteLater()
        window.sidebar.replay_button.click()
        picker = window.wall_replay.dialog
        picker.checks['1'].click()
        picker.confirm.click()
        QTest.qWait(30)
        self.assertEqual(context.setting('selected_room'), '1')
        self.assertIsNone(plugin.capture)

        window._on_fullscreen(second)
        window._exit_fullscreen()
        QTest.qWait(30)
        start.assert_not_called()  # Exiting before source binding cancels the queued start.
        window._on_fullscreen(second)
        capture = wait_for(lambda: plugin.capture, 'fullscreen capture with the switch off', pump=QTest.qWait)
        self.assertIs(plugin.lease.tile, second)
        self.assertFalse(window.settings['recording_replay_enabled'])
        self.assertEqual(context.setting('selected_room'), '1')
        self.assertFalse(second.replay_button.isHidden())
        second.replay_button.click()
        self.assertIsNotNone(plugin.view)
        self.assertTrue(capture.buffer.open_part(0))
        self.assertTrue(capture.buffer.append(0, b'cached'))
        capture.buffer.finish_part(0)
        capture.buffer.describe(0, 0, 1)
        capture.snapshot(capture.buffer.history()[0])
        self.assertGreater(capture.buffer.history()[2], 0)
        window._exit_fullscreen()
        self.assertIsNone(plugin.capture)
        self.assertIsNone(second._memory_replay_controls)
        self.assertTrue(second.replay_button.isHidden())
        self.assertEqual(window.players[second]._media, second_url)
        self.assertEqual(capture.buffer.history(), ((), 0, 0))
        self.assertFalse(capture._manifests)

        window.settings['recording_replay_enabled'] = True
        window._sync_replay_scope()
        wait_for(lambda: plugin.capture, 'saved room restored in windowed mode', pump=QTest.qWait)
        self.assertIs(plugin.lease.tile, first)
        previous = plugin.capture
        window._on_fullscreen(second)
        fullscreen = wait_for(lambda: plugin.capture, 'fullscreen takes the single capture', pump=QTest.qWait)
        self.assertIs(plugin.lease.tile, second)
        self.assertEqual(previous.buffer.history(), ((), 0, 0))
        window._exit_fullscreen()
        self.assertIs(plugin.capture, fullscreen)
        self.assertEqual(context.setting('selected_room'), '1')
        window.sidebar.replay_button.click()
        picker = window.wall_replay.dialog
        self.assertIn('2', picker.checks)
        self.assertEqual(picker.selected_rooms(), ('1',))
        picker.reject()
        plugin.on_unload()
        context._clear_wall_replay_replacement()

        restored = create_window(list(reversed(rooms)), True)
        restored.plugins.plugin_settings['ddcut_replay'] = {'selected_room': context.setting('selected_room')}
        restored_context, reloaded = load(restored)
        different_slot = restored.wall.tiles[1]
        self.assertEqual(different_slot.room['room_id'], '1')
        play(restored, restored.wall.tiles[0])
        QTest.qWait(30)
        self.assertIsNone(reloaded.capture)
        play(restored, different_slot)
        wait_for(lambda: reloaded.capture, 'persisted room starts in its new slot', pump=QTest.qWait)
        self.assertIs(reloaded.lease.tile, different_slot)
        restored.sidebar.replay_button.click()
        picker = restored.wall_replay.dialog
        self.assertEqual(picker.selected_rooms(), ('1',))
        picker.checks['1'].click()
        picker.confirm.click()
        self.assertEqual(restored_context.setting('selected_room'), '')
        self.assertIsNone(reloaded.capture)

    def test_live_seek_and_return_with_one_upstream_request(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from ddm.player import EMBEDDED_OPTIONS, TilePlayer, mpv
        from ddm.plugins import PluginContext
        from ddm.recording import RecordingManager
        from ddcut_replay.plugin import MemoryReplay
        from selfcheck_main_notices import MainNoticesTests

        executable = HOST / 'ffmpeg.exe'
        with tempfile.TemporaryDirectory(prefix='ddcut-selfcheck-') as folder, ExitStack() as cleanup:
            path = Path(folder) / 'source.mkv'
            subprocess.run([str(executable), '-nostdin', '-hide_banner', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=30',
                            '-f', 'lavfi', '-i', 'sine=frequency=440',
                            '-t', '18', '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1',
                            '-b:v', '2M', '-minrate', '2M', '-maxrate', '2M', '-bufsize', '2M',
                            '-x264-params', 'nal-hrd=cbr', '-g', '30', '-sc_threshold', '0',
                            '-c:a', 'aac', str(path)], check=True, timeout=20)

            class Source(BaseHTTPRequestHandler):
                requests = 0

                def log_message(self, *args):
                    pass

                def do_GET(self):
                    Source.requests += 1
                    self.send_response(200)
                    self.send_header('Content-Type', 'video/x-matroska')
                    self.end_headers()
                    with path.open('rb') as media:
                        try:
                            while block := media.read(16 * 1024):
                                self.wfile.write(block)
                                time.sleep(.05)
                        except OSError:
                            pass

            server = ThreadingHTTPServer(('127.0.0.1', 0), Source)
            server.daemon_threads = False
            Thread(target=server.serve_forever, daemon=True).start()
            cleanup.callback(server.server_close)
            cleanup.callback(server.shutdown)
            MainNoticesTests.setUpClass()
            fixture = MainNoticesTests()
            cleanup.callback(fixture.doCleanups)
            fixture.setUp()
            window = fixture.window([dict(room_id='1', uname='回放测试', live=True)],
                                    offscreen=True, layout_id='1x1')
            window.resize(1140, 748)
            tile = window.wall.tiles[0]
            plugin = MemoryReplay()
            context = PluginContext(window.plugins, 'ddcut_replay')
            cleanup.callback(plugin.on_unload)

            def bind(player):
                if player.player is None:
                    player.player = mpv.MPV(vo='null', ao='null', idle=True, keep_open=True,
                                            cache=True, **EMBEDDED_OPTIONS)
                player._bound = True

            def wait(probe, description):
                return wait_for(probe, description, pump=QTest.qWait)

            with patch.object(TilePlayer, 'bind', bind):
                url = f'http://127.0.0.1:{server.server_port}/input'
                window._play_on(tile, url, profile='web', source_codec='avc')
                player = window.players[tile]
                core = player.player
                wait(lambda: core.time_pos is not None and core.time_pos > .05, 'normal live output')
                self.assertEqual(Source.requests, 1)
                window.settings['recording_dir'] = str(Path(folder) / 'native-caches')
                with patch.object(RecordingManager, '_launch', autospec=True):
                    window.wall_replay.configure({'1': 5})
                    self.assertTrue(window.wall_replay.sources)
                    self.assertTrue(window.recorder.start(tile, recording=False))
                plugin.on_load(context)
                window.plugins.plugins.append(plugin)
                self.assertTrue(window.wall_replay.has_replacement)
                self.assertTrue(window.settings['recording_replay_enabled'])
                self.assertFalse(window._replay_enabled())
                self.assertFalse(window.recorder.sessions)
                self.assertFalse(window.recorder.start(tile, recording=False))
                window.wall_replay.configure({'1': 5})
                self.assertFalse(window.wall_replay.sources)
                window.sidebar.replay_button.click()
                picker = window.wall_replay.dialog
                self.assertIsNotNone(picker)
                self.assertEqual(picker.replacement_options.duration(), 0)
                picker.checks['1'].click()
                picker.confirm.click()
                capture = wait(lambda: plugin.capture, 'capture starts after confirming the room')
                self.assertIsNone(plugin.view)
                self.assertFalse(tile.replay_button.isHidden())
                wait(lambda: core.path == capture.live_url and core.time_pos is not None, 'captured live output')
                tile.replay_button.click()
                self.assertIsNotNone(plugin.view)
                wait(lambda: plugin.view.timeline.maximum() >= 3000, 'closed segments and tile progress')
                wait(lambda: plugin.view.timeline.isVisible() and plugin.view.timeline.width() > 120,
                     'usable tile slider width while plugin replay is attached')
                self.assertIs(plugin.view.parentWidget(), tile.bottom)
                extension = tile._plugin_controls.widget
                self.assertLess(plugin.view.geometry().bottom(), extension.mapTo(tile.bottom, QPoint()).y())
                self.assertTrue(tile._plugin_controls.widget.isVisible())
                self.assertFalse(any(button.text() == '时长' for button in
                                     plugin.view.findChildren(type(plugin.view.live))))
                window.settings.update(windowed_transparent_controls=True, windowed_auto_hide_controls=True)
                tile._layout_areas()
                self.assertTrue(tile.bottom.windowed_overlay)
                tile.set_controls_visible(False)
                self.assertFalse(tile.bottom.controls_exposed())
                tile.set_controls_visible(True)
                self.assertTrue(tile.bottom.controls_exposed())
                self.assertTrue(plugin.view.isVisible())
                window.settings.update(windowed_transparent_controls=False)
                tile.setProperty('fullscreen', True)
                tile._layout_areas()
                tile.set_fullscreen_controls_hidden(True)
                self.assertFalse(tile.bottom.controls_exposed())
                tile.set_fullscreen_controls_hidden(False)
                self.assertTrue(tile.bottom.controls_exposed())
                self.assertTrue(plugin.view.isVisible())
                tile.setProperty('fullscreen', False)
                tile._layout_areas()
                wait(lambda: core.time_pos is not None and core.time_pos > 2.5,
                     'continuous live playback across segment boundaries')
                parts = capture.buffer.history()[0]
                self.assertFalse(capture.ended)
                self.assertIs(window.players[tile], player)
                self.assertIs(player.player, core)
                slider = plugin.view.timeline
                slider.setSliderDown(True)
                slider.setSliderPosition(slider.minimum() + 1250)
                wait(lambda: bool(core.path and core.path.endswith('.m3u8')) and core.time_pos is not None
                     and core.pause, 'drag previews historical video')
                slider.setSliderDown(False)
                wait(lambda: not core.pause and core.time_pos is not None and 1.15 < core.time_pos < 2.4,
                     'release seeks precisely and resumes playback')
                wait(lambda: capture.buffer.history()[0][-1][0] > parts[-1][0],
                     'capture advanced while history played')
                plugin.view.live.click()
                wait(lambda: core.path == capture.live_url and core.time_pos is not None, 'return to live')
                tile.replay_button.click()
                self.assertIsNone(plugin.view)
                self.assertIs(plugin.capture, capture)
                self.assertFalse(tile.replay_button.isChecked())
                self.assertTrue(tile._plugin_controls.widget.isVisible())
                last_part = capture.buffer.history()[0][-1][0]
                wait(lambda: capture.buffer.history()[0][-1][0] > last_part,
                     'capture advances with the replay timeline collapsed')
                tile.replay_button.click()
                self.assertIsNotNone(plugin.view)
                self.assertIs(plugin.capture, capture)
                self.assertEqual(Source.requests, 2, 'one normal request plus one continuous replay ingest')
                self.assertIs(player.player, core)

                next_url = url + '?decode-restart'
                def resolve_after_codec_change(target):
                    self.assertIs(target, tile)
                    window._play_on(tile, next_url, profile='web', source_codec='avc')
                with patch.object(window, 'start_tile', side_effect=resolve_after_codec_change) as restart:
                    window._set_tile_codecs(tile, {'decode_mode': 'none'})
                    restart.assert_called_once_with(tile)
                self.assertIsNone(plugin.capture)
                self.assertTrue(window.wall_replay.is_selected(tile))
                window.sidebar.replay_button.click()
                picker = window.wall_replay.dialog
                self.assertEqual(picker.selected_rooms(), ('1',))
                picker.reject()
                wait(lambda: plugin.capture is not None and plugin.capture is not capture,
                     'capture resumes after changing decoding settings')
                restarted = plugin.capture
                self.assertEqual(capture.buffer.history()[2], 0)
                self.assertTrue(tile.replay_button.isChecked())
                self.assertIsNotNone(plugin.view)
                wait(lambda: core.path == restarted.live_url and bool(core.time_pos), 'new live source displayed')
                wait(lambda: restarted.buffer.history()[2], 'non-empty replay buffer before exiting fullscreen')
                with patch.object(window, '_upgrade_fullscreen_quality', return_value=False):
                    window._on_fullscreen(tile)
                window.settings['recording_replay_enabled'] = False
                window._sync_replay_scope()
                self.assertIs(plugin.capture, restarted)
                window._exit_fullscreen()
                self.assertIsNone(plugin.capture)
                self.assertEqual(restarted.buffer.history(), ((), 0, 0))
                wait(lambda: restarted.ended, 'fullscreen exit ended the FFmpeg capture process')
                wait(lambda: core.path == next_url and core.time_pos is not None, 'normal playback restored')
                plugin.on_unload()
                window.settings['recording_replay_enabled'] = True
                context._clear_wall_replay_replacement()
                self.assertTrue(window._replay_enabled())
                self.assertIsNone(player.replay_playback)
                self.assertIsNone(tile._memory_replay_controls)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, type=Path)
    args = parser.parse_args()
    HOST = args.host.resolve()
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path[:0] = [str(HOST), str(HOST / 'dev'), str(ROOT / 'plugins')]
    unittest.main(argv=[sys.argv[0]], verbosity=2)
