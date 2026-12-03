"""Exercise the replay cache, settings, and real FFmpeg/libmpv loopback playback."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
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
        self.assertEqual(dialog.options.currentData(), 0)
        self.assertIn('1 GB', dialog.memory.text())
        self.assertIn('15:33', dialog.detail.text())
        dialog.options.setCurrentIndex(dialog.options.findData(300))
        self.assertIn('525 MB', dialog.memory.text())
        self.assertIn('05:00', dialog.detail.text())
        dialog.close()
        app.processEvents()

    def test_live_seek_and_return_with_one_upstream_request(self):
        from PySide6.QtTest import QTest
        from ddm.player import EMBEDDED_OPTIONS, TilePlayer, mpv
        from ddm.plugins import PluginContext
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
            window = fixture.window([dict(room_id='1', uname='回放测试', live=True)], offscreen=True)
            tile = window.wall.tiles[0]
            plugin = MemoryReplay()
            plugin.on_load(PluginContext(window.plugins, 'ddcut_replay'))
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
                action = next(action for label, action in plugin.tile_actions(tile)
                              if label == '开启内存即时回放')
                action()
                capture = plugin.capture
                self.assertIsNotNone(capture)
                wait(lambda: core.path == capture.live_url and core.time_pos is not None, 'captured live output')
                wait(lambda: plugin.view.timeline.maximum() >= 3000, 'closed segments and tile progress')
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
                self.assertEqual(Source.requests, 2, 'one normal request plus one continuous replay ingest')
                self.assertIs(player.player, core)
                plugin.on_unload()
                self.assertIsNone(player.replay_playback)
                self.assertEqual(capture.buffer.history()[2], 0)
                wait(lambda: core.path == url and core.time_pos is not None, 'normal playback restored')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, type=Path)
    args = parser.parse_args()
    HOST = args.host.resolve()
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path[:0] = [str(HOST), str(HOST / 'dev'), str(ROOT / 'plugins')]
    unittest.main(argv=[sys.argv[0]], verbosity=2)
