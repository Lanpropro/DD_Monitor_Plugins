"""Exercise the replay cache, settings, and real FFmpeg/libmpv loopback playback."""
import argparse
from contextlib import ExitStack
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from queue import Queue
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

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


def publish_part(buffer, number, size, *, timing):
    assert buffer.open_part(number)
    while size:
        count = min(size, 64 * 1024)
        assert buffer.append(number, bytes(count))
        size -= count
    buffer.finish_part(number)
    if timing is not None:
        buffer.describe(number, *timing)


class ReplayTests(unittest.TestCase):
    def test_adaptive_buffer_uses_cache_starvation_and_releases_the_reserve(self):
        from ddcut_replay_ram.adaptive_buffer import AdaptiveBuffer

        settings = {'options/cache-pause-wait': 1.0, 'options/demuxer-max-bytes': 16 * 1024**2}
        core = SimpleNamespace(_get_property=settings.__getitem__,
                               command=lambda action, name, value: settings.__setitem__(name, value))
        props = {'demuxer-cache-state': {'cache-end': 10.0}, 'paused-for-cache': True}
        set_speed = Mock()
        player = SimpleNamespace(player=core, _prop=props.get, _released=False, paused=False,
                                 state='connecting', _set_catchup_speed=set_speed)
        adaptive = AdaptiveBuffer(player)
        self.addCleanup(adaptive.close)
        adaptive.tick(0)
        adaptive.tick(5)
        self.assertEqual(settings['options/cache-pause-wait'], 1.0)
        player.state = 'playing'
        props['paused-for-cache'] = False
        adaptive.tick(6)
        player.paused = True
        props['paused-for-cache'] = True
        adaptive.tick(7)
        adaptive.tick(12)
        self.assertEqual(settings['options/cache-pause-wait'], 1.0)
        player.paused = False
        adaptive.tick(13)
        adaptive.tick(13.75)
        self.assertEqual(settings['options/cache-pause-wait'], 1.5)
        for tick in range(14, 22):
            props['demuxer-cache-state']['cache-end'] += .5
            adaptive.tick(tick)
        self.assertEqual(settings['options/cache-pause-wait'], 1.5)
        adaptive.tick(27)
        self.assertEqual(settings['options/cache-pause-wait'], 5.0)
        player._set_catchup_speed(1.3)
        set_speed.assert_called_with(1.0)
        props['paused-for-cache'] = False
        adaptive.tick(72)
        self.assertEqual(settings, {'options/cache-pause-wait': 1.0, 'options/demuxer-max-bytes': 16 * 1024**2})
        self.assertIs(player._set_catchup_speed, set_speed)

    def test_gif_timeline_keeps_native_drag_keyboard_and_visibility(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMovie
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from ddcut_replay_ram.timeline import ReplayTimeline

        app = QApplication.instance() or QApplication([])
        with patch('ddcut_replay_ram.timeline.motion.enabled', return_value=True):
            slider = ReplayTimeline()
            slider.resize(360, 28)
            slider.setRange(0, 100)
            slider.setValue(20)
            slider.show()
            wait_for(lambda: slider._movie.currentFrameNumber() > 0, 'GIF advances while shown',
                     pump=QTest.qWait)
            self.assertEqual(slider._handle_rect().width(), 26)
            self.assertTrue(slider.rect().contains(slider._handle_rect()))
            start = slider._handle_rect().center()
            end = start + QPoint(115, 0)
            QTest.mousePress(slider, Qt.LeftButton, pos=start)
            self.assertTrue(slider.isSliderDown())
            self.assertFalse(slider._keyboard_focus)
            QTest.mouseMove(slider, end)
            QTest.mouseRelease(slider, Qt.LeftButton, pos=end)
            self.assertGreater(slider.value(), 20)
            value = slider.value()
            QTest.keyClick(slider, Qt.Key_Right)
            self.assertEqual(slider.value(), value + 1)
            self.assertTrue(slider._keyboard_focus)
            QTest.mouseClick(slider, Qt.LeftButton, pos=slider._handle_rect().center())
            self.assertFalse(slider._keyboard_focus)
            slider.hide()
            self.assertEqual(slider._movie.state(), QMovie.Paused)
            app.processEvents()
        with patch('ddcut_replay_ram.timeline.motion.enabled', return_value=False):
            slider.show()
            QTest.qWait(60)
            self.assertEqual(slider._movie.state(), QMovie.Paused)
            self.assertFalse(slider._movie.currentPixmap().isNull())
            slider.close()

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
        from ddcut_replay_ram.budget import MEDIA_BYTES, estimate, normal_duration
        from ddcut_replay_ram.buffer import ReplayBuffer

        self.assertEqual(normal_duration(None), 0)
        self.assertEqual(estimate(0, 6_000_000), (933, MEDIA_BYTES))
        self.assertEqual(estimate(300, 6_000_000), (300, 225_000_000))
        self.assertEqual(estimate(1800, 6_000_000), (1800, 1_350_000_000))
        self.assertEqual(estimate(3600, 6_000_000), (3600, 2_700_000_000))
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

    def test_packet_tap_closes_an_overrun_instead_of_blocking_the_producer(self):
        from ddcut_replay_ram.packet_tap import PacketTap

        with patch.object(PacketTap, 'MAX_BYTES', 1024):
            tap = PacketTap()
            self.addCleanup(tap.close)
            target = urlsplit(tap.url)
            with socket.create_connection((target.hostname, target.port), timeout=3) as producer:
                producer.sendall(bytes(4096))
                try:
                    self.assertEqual(producer.recv(1), b'')
                except ConnectionResetError:
                    pass
                self.assertLessEqual(len(b''.join(tap.chunks())), tap.MAX_BYTES)

    def test_capture_flv_skips_fps_estimation_without_limiting_track_discovery(self):
        from ddcut_replay_ram.capture import Capture

        for name, faster_probe in (('fixture.FLV?token=fixture', True), ('fixture.m3u8', False)):
            with self.subTest(name=name):
                capture = Capture(0)
                self.addCleanup(capture.close)
                process = Mock()
                process.poll.return_value = 0
                launch = Mock(return_value=process)
                with patch.object(capture, '_read_index'):
                    capture.start(launch, f'http://127.0.0.1:9/{name}', {})
                args = launch.call_args.args[0]
                input_args = args[:args.index('-i')]
                self.assertEqual('-fpsprobesize' in input_args, faster_probe)
                if faster_probe:
                    self.assertEqual(input_args[input_args.index('-fpsprobesize') + 1], '0')
                self.assertNotIn('-analyzeduration', input_args)
                self.assertIn('0:a:0?', args)
    def test_missing_oldest_index_does_not_block_duration_eviction(self):
        from ddcut_replay_ram.buffer import ReplayBuffer

        ring = ReplayBuffer(duration=60, limit=1024 * 1024)
        publish_part(ring, 0, 1024, timing=None)
        for number in range(1, 91):
            publish_part(ring, number, 1024, timing=(number, number + 1))
        self.assertEqual(ring.history()[0][0], (31, 31, 32))
        self.assertEqual(ring.history()[2], 60 * 1024)
        ring.describe(0, 0, 1)
        self.assertEqual(ring.history()[0][0], (31, 31, 32))

    def test_retained_parts_and_inflight_reads_have_separate_bounds(self):
        from ddcut_replay_ram.buffer import ReplayBuffer, ReplayReadBusy

        with patch('ddcut_replay_ram.buffer.EVICTION_GRACE_BYTES', 8), \
                patch('ddcut_replay_ram.buffer.REPLAY_READ_BYTES', 6):
            ring = ReplayBuffer(limit=4)
            ring.set_history_open(True)
            publish_part(ring, 0, 4, timing=(0, 1))
            with ring.read_part(0) as (length, chunks), ring.read_part(0):
                self.assertEqual((length, b''.join(chunks)), (4, b'\x00' * 4))
                publish_part(ring, 1, 4, timing=(1, 2))
                publish_part(ring, 2, 4, timing=(2, 3))
                publish_part(ring, 3, 4, timing=(3, 4))
                self.assertEqual(ring.history()[2], 4)
                with self.assertRaises(FileNotFoundError), ring.read_part(0):
                    self.fail('oldest retired part had to be evicted')
                with self.assertRaises(ReplayReadBusy), ring.read_part(3):
                    self.fail('the response reserve is full')
            with ring.read_part(3) as (length, _chunks):
                self.assertEqual(length, 4)
            ring.set_history_open(False)
            with self.assertRaises(FileNotFoundError), ring.read_part(2):
                self.fail('returning to live must release retired parts')

    def test_inflight_http_part_completes_while_ring_evicts_it(self):
        from ddcut_replay_ram.capture import Capture

        size = 12 * 1024 * 1024
        capture = Capture(0, limit=size)
        self.addCleanup(capture.close)
        publish_part(capture.buffer, 0, size, timing=(0, 1))
        manifest, _duration = capture.snapshot(capture.buffer.history()[0])
        with urlopen(manifest, timeout=5) as response:
            segment = next(line for line in response.read().decode('ascii').splitlines() if not line.startswith('#'))
        target = urlsplit(urljoin(manifest, segment))
        connection = HTTPConnection(target.hostname, target.port, timeout=5)
        self.addCleanup(connection.close)
        connection.connect()
        connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16_384)
        connection.request('GET', target.path)
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(int(response.getheader('Content-Length')), size)
        self.assertEqual(response.read(1), b'\x00')
        publish_part(capture.buffer, 1, size, timing=(120, 121))
        self.assertIsNone(capture.buffer.length(0))
        self.assertEqual(capture.buffer.history()[2], size)
        self.assertEqual(len(response.read()), size - 1)
        with urlopen(urljoin(manifest, segment), timeout=5) as reread:
            self.assertEqual(len(reread.read()), size)
        fresh, _duration = capture.snapshot(capture.buffer.history()[0])
        with patch.object(capture.buffer, 'EVICTION_GRACE_SECONDS', 0):
            with self.assertRaises(HTTPError) as expired:
                urlopen(urljoin(manifest, segment), timeout=5)
        expired.exception.close()
        self.assertEqual(expired.exception.code, 410)
        self.assertTrue(capture.history_missed(manifest))
        self.assertFalse(capture.history_missed(fresh))

    def test_playlist_refresh_waits_for_seekability_without_reloading(self):
        from ddcut_replay_ram.session import RoomReplay

        replay = RoomReplay(SimpleNamespace(duration=0), "fixture", None)
        self.addCleanup(replay.capture.close)
        replay.capture = Mock()
        replay.capture.snapshot.return_value = ('http://127.0.0.1:9/fresh.m3u8', 4.0)
        replay.capture.history_missed.return_value = False
        replay.lease = Mock()
        replay.lease.seek.side_effect = (False, False, True)
        parts = ((4, 4, 6), (5, 6, 8))
        replay._schedule(5.0, exact=True, refresh=True)
        for _attempt in range(3):
            replay._apply_seek(parts, time.monotonic())
        replay.capture.snapshot.assert_called_once_with(parts)
        replay.lease.play.assert_called_once_with('http://127.0.0.1:9/fresh.m3u8')
        self.assertEqual(replay.lease.seek.call_count, 3)
        self.assertIsNone(replay._pending)

    def test_manual_cache_retains_long_windows_and_restores_auto_budget(self):
        from ddcut_replay_ram.buffer import ReplayBuffer

        with patch('ddcut_replay_ram.buffer.MEDIA_BYTES', 128 * 1024), \
                patch('ddcut_replay_ram.buffer.memory_headroom', return_value=4_000_000):
            for seconds in (1800, 3600):
                with self.subTest(seconds=seconds):
                    ring = ReplayBuffer(duration=seconds)
                    end = seconds + 80
                    for start in range(0, end, 10):
                        publish_part(ring, start // 10, 1024, timing=(start, start + 10))
                    parts, _, size = ring.history()
                    self.assertEqual(parts[-1][2] - parts[0][1], seconds)
                    self.assertGreater(size, 128 * 1024)
                    ring.set_duration(0)
                    self.assertLessEqual(ring.history()[2], 128 * 1024)

    def test_export_snapshot_survives_eviction_and_capture_close_without_copying_media(self):
        from io import BytesIO
        from ddcut_replay_ram.buffer import ReplayBuffer

        ring = ReplayBuffer(limit=8)
        for index, data in enumerate((b'aaaa', b'bbbb')):
            self.assertTrue(ring.open_part(index))
            self.assertTrue(ring.append(index, data))
            ring.finish_part(index)
            ring.describe(index, index, index + 1)
        snapshot = ring.begin_export()
        try:
            with self.assertRaises(RuntimeError):
                ring.begin_export()
            publish_part(ring, 2, 4, timing=(2, 3))
            self.assertEqual(ring._export_detached_bytes, 4)
            ring.close()
            storage = BytesIO()
            snapshot.write_to(storage)
            self.assertEqual(storage.getvalue(), b'aaaabbbb')
            self.assertEqual(ring._export_detached_bytes, 0)
        finally:
            snapshot.close()

    def test_active_rooms_split_the_auto_media_budget(self):
        from ddcut_replay_ram.buffer import ReplayBuffer

        with patch('ddcut_replay_ram.buffer.MEDIA_BYTES', 6 * 1024):
            buffers = [ReplayBuffer() for _ in range(3)]
            for ring in buffers:
                ring.set_duration(0, len(buffers))
                for number in range(10):
                    publish_part(ring, number, 1024, timing=(number, number + 1))
                parts, _, size = ring.history()
                self.assertEqual(size, 2 * 1024)
                self.assertEqual([number for number, _, _ in parts], [8, 9])
            self.assertEqual(sum(ring.history()[2] for ring in buffers), 6 * 1024)

    def test_settings_display_default_and_manual_estimate(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication
        from ddcut_replay_ram.controls import DurationDialog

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
        for seconds, amount, clock in ((1800, '1.65 GB', '30:00'), (3600, '3 GB', '60:00')):
            options.options.setCurrentIndex(options.options.findData(seconds))
            self.assertIn(amount, options.memory.text())
            self.assertIn(clock, options.detail.text())
        dialog.close()
        app.processEvents()

    def test_saved_room_and_fullscreen_capture_lifecycle(self):
        from PySide6.QtTest import QTest
        from ddm.dialogs import SettingsDialog
        from ddm.player import TilePlayer
        from ddm.plugins import PluginContext
        from ddcut_replay_ram.capture import Capture
        from ddcut_replay_ram.plugin import MemoryReplay
        from selfcheck_main_notices import MainNoticesTests

        MainNoticesTests.setUpClass()
        fixture = MainNoticesTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        rooms = [dict(room_id=str(index), uname=f'回放测试 {index}', live=True) for index in (1, 2)]
        def bind(player):
            if player.player is None:
                player.player = SimpleNamespace(command=Mock(), command_async=Mock(), terminate=Mock())

        self.enterContext(patch.object(TilePlayer, 'bind', bind))
        self.enterContext(patch.object(TilePlayer, '_start_pending_media'))
        start = self.enterContext(patch.object(Capture, 'start_from_player', autospec=True,
                                             return_value='tcp://127.0.0.1:9/replay.ts'))

        def play(window, tile):
            url = f"http://127.0.0.1:9/{tile.room['room_id']}"
            window._play_on(tile, url, profile='web', source_codec='avc')
            return url

        def create_window(rooms, enabled):
            window = fixture.window(rooms, offscreen=True)
            window.settings['recording_replay_enabled'] = enabled
            return window

        def load(window):
            context = PluginContext(window.plugins, 'ddcut_replay_ram')
            plugin = MemoryReplay()
            plugin.on_load(context)
            fixture.addCleanup(context._clear_wall_replay_replacement)
            fixture.addCleanup(plugin.on_unload)
            return context, plugin

        window = create_window(rooms, False)
        first, second = window.wall.tiles[:2]
        play(window, first)
        second_url = play(window, second)
        second.set_quality_options([{'qn': 10000}, {'qn': 400}])
        second.quality = 400
        player = window.players[second]
        playback_session = player.play_session
        context, plugin = load(window)
        window.plugins.plugins.append(plugin)
        dialog = SettingsDialog(window.settings, {}, window, plugin_manager=window.plugins)
        page = dialog._recording_settings_page(window.settings)
        self.assertTrue(page.replay_enabled.isHidden())
        self.assertTrue(page.replay_scope.isHidden())
        self.assertTrue(plugin.fullscreen_auto)
        from ddm.ui import ToggleSwitch
        adaptive = next(switch for switch in page.findChildren(ToggleSwitch)
                        if switch.accessibleName() == '卡顿时自适应直播缓冲')
        self.assertFalse(adaptive.isChecked())
        adaptive.click()
        self.assertIs(context.setting('adaptive_buffer'), True)
        self.assertTrue(plugin.adaptive_buffer)
        adaptive.click()
        self.assertIs(context.setting('adaptive_buffer'), False)
        dialog.deleteLater()

        first.set_muted(False)
        second.set_muted(True)
        with patch.object(window, 'start_tile') as restart:
            window._on_fullscreen(second)
            self.assertEqual(second.quality, 10000)
            self.assertTrue(window.players[first].muted)
            self.assertFalse(player.muted)
            window._exit_fullscreen()
            self.assertEqual(second.quality, 400)
            self.assertFalse(window.players[first].muted)
            self.assertTrue(player.muted)
            self.assertEqual(restart.call_args_list, [call(second), call(second)])
        second.quality = second.room['quality'] = 10000

        window._on_fullscreen(second)
        window._exit_fullscreen()
        QTest.qWait(30)
        start.assert_not_called()  # A fullscreen-only target disappears before the queued start.
        plugin.set_fullscreen_auto(False)
        window._on_fullscreen(second)
        QTest.qWait(30)
        start.assert_not_called()
        window._exit_fullscreen()
        plugin.set_fullscreen_auto(True)

        window.sidebar.replay_button.click()
        picker = window.wall_replay.dialog
        picker.checks['1'].click()
        picker.confirm.click()
        first_session = wait_for(lambda: plugin.sessions.get('1'), 'room 1 starts even with the legacy switch off',
                                 pump=QTest.qWait)
        first_cache = first_session.capture
        publish_part(first_cache.buffer, 0, 1024, timing=(0, 1))
        self.assertEqual(context.setting('selected_rooms'), ['1'])
        self.assertEqual(set(plugin.sessions), {'1'})

        window._on_fullscreen(second)
        second_session = wait_for(lambda: plugin.sessions.get('2'), 'fullscreen adds a temporary second capture',
                                  pump=QTest.qWait)
        temporary = second_session.capture
        self.assertIs(plugin.sessions['1'].capture, first_cache)
        self.assertEqual(first_cache.buffer._streams, 2)
        self.assertEqual(first_cache.buffer.history()[2], 1024)
        self.assertEqual(second.quality, 10000)
        self.assertEqual(player.play_session, playback_session)
        self.assertEqual(player._media, second_url)
        second.replay_button.click()
        self.assertIsNotNone(second_session.view)
        publish_part(temporary.buffer, 0, 1024, timing=(0, 1))
        window._exit_fullscreen()
        self.assertEqual(set(plugin.sessions), {'1'})
        self.assertIs(plugin.sessions['1'].capture, first_cache)
        self.assertEqual(first_cache.buffer._streams, 1)
        self.assertEqual(temporary.buffer.history(), ((), 0, 0))
        self.assertIsNone(second._memory_replay_controls)
        self.assertEqual(player.play_session, playback_session)

        window.sidebar.replay_button.click()
        picker = window.wall_replay.dialog
        picker.checks['2'].click()
        self.assertEqual(set(picker.selected_rooms()), {'1', '2'})
        picker.options.options.setCurrentIndex(picker.options.options.findData(-1))
        picker.options.custom.setValue(32)
        picker.confirm.click()
        wait_for(lambda: len(plugin.sessions) == 2, 'both side-bar rooms start', pump=QTest.qWait)
        self.assertEqual(context.setting('selected_rooms'), ['1', '2'])
        self.assertEqual(context.setting('duration_seconds'), 32 * 60)
        self.assertEqual(first_cache.buffer._duration, 16 * 60)
        persistent = plugin.sessions['2'].capture
        window._on_fullscreen(second)
        window._exit_fullscreen()
        self.assertIs(plugin.sessions['2'].capture, persistent)
        self.assertIs(plugin.sessions['1'].capture, first_cache)
        plugin.on_unload()
        context._clear_wall_replay_replacement()

        restored = create_window(list(reversed(rooms)), False)
        restored.plugins.plugin_settings['ddcut_replay_ram'] = {'selected_room': '1', 'fullscreen_auto': False,
                                                            'adaptive_buffer': True}
        restored_context, reloaded = load(restored)
        different_slot = restored.wall.tiles[1]
        self.assertEqual(different_slot.room['room_id'], '1')
        self.assertEqual(reloaded.selected_rooms, {'1'})
        self.assertFalse(reloaded.fullscreen_auto)
        self.assertTrue(reloaded.adaptive_buffer)
        play(restored, restored.wall.tiles[0])
        play(restored, different_slot)
        wait_for(lambda: reloaded.sessions.get('1'), 'legacy room selection follows room ID', pump=QTest.qWait)
        self.assertIs(reloaded.sessions['1'].tile, different_slot)
        restored._stop_tile(different_slot)
        different_slot.set_room(None)
        restored.sidebar.replay_button.click()
        picker = restored.wall_replay.dialog
        self.assertEqual(picker.selected_rooms(), ('1',))
        picker.checks['1'].click()
        picker.confirm.click()
        self.assertEqual(restored_context.setting('selected_rooms'), [])
        self.assertFalse(reloaded.sessions)

    def test_live_seek_and_return_with_one_upstream_request(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from ddm.player import EMBEDDED_OPTIONS, TilePlayer, mpv
        from ddm.plugins import PluginContext
        from ddm.recording import RecordingManager
        from ddcut_replay_ram.plugin import MemoryReplay
        from selfcheck_main_notices import MainNoticesTests

        executable = HOST / 'ffmpeg.exe'
        with tempfile.TemporaryDirectory(prefix='ddcut-selfcheck-') as folder, ExitStack() as cleanup:
            path = Path(folder) / 'source.mkv'
            subprocess.run([str(executable), '-nostdin', '-hide_banner', '-loglevel', 'error',
                            '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=30',
                            '-f', 'lavfi', '-i', 'sine=frequency=440',
                            '-t', '36', '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1',
                            '-b:v', '2M', '-minrate', '2M', '-maxrate', '2M', '-bufsize', '2M',
                            '-x264-params', 'nal-hrd=cbr', '-g', '30', '-sc_threshold', '0',
                            '-c:a', 'aac', str(path)], check=True, timeout=20)

            feed = Event()
            feed.set()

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
                                if not feed.wait(12):
                                    return
                                self.wfile.write(block)
                                time.sleep(.05)
                        except OSError:
                            pass

            server = ThreadingHTTPServer(('127.0.0.1', 0), Source)
            server.daemon_threads = False
            Thread(target=server.serve_forever, daemon=True).start()
            cleanup.callback(server.server_close)
            cleanup.callback(server.shutdown)
            cleanup.callback(feed.set)
            MainNoticesTests.setUpClass()
            fixture = MainNoticesTests()
            cleanup.callback(fixture.doCleanups)
            fixture.setUp()
            window = fixture.window([dict(room_id='1', uname='回放测试', live=True)],
                                    offscreen=True, layout_id='1x1')
            window.resize(1140, 748)
            tile = window.wall.tiles[0]
            plugin = MemoryReplay()
            context = PluginContext(window.plugins, 'ddcut_replay_ram')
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

                window.settings['recording_replay_enabled'] = False
                live_session = player.play_session
                tile.set_quality_options([{'qn': 10000}, {'qn': 400}])
                tile.quality = 10000
                before = core.time_pos
                window._on_fullscreen(tile)
                wait(lambda: '1' in plugin.sessions and plugin.sessions['1'].capture is not None and (core.time_pos or 0) > before + .1,
                     'fullscreen capture and live clock without reloading')
                self.assertEqual(core.path, url)
                self.assertEqual(player.play_session, live_session)
                self.assertEqual(tile.quality, 10000)
                self.assertEqual(Source.requests, 1)
                before = core.time_pos
                window._exit_fullscreen()
                self.assertNotIn('1', plugin.sessions)
                wait(lambda: (core.time_pos or 0) > before + .1, 'live clock continues after exiting fullscreen')
                self.assertEqual(core.path, url)
                self.assertEqual(player.play_session, live_session)
                self.assertEqual(tile.quality, 10000)
                self.assertEqual(Source.requests, 1)
                window.settings['recording_replay_enabled'] = True

                window.sidebar.replay_button.click()
                picker = window.wall_replay.dialog
                self.assertIsNotNone(picker)
                self.assertEqual(picker.options.duration(), 0)
                picker.checks['1'].click()
                picker.confirm.click()
                capture = wait(lambda: plugin.sessions.get('1') and plugin.sessions['1'].capture, 'capture starts after confirming the room')
                self.assertIsNone(plugin.sessions['1'].view)
                self.assertFalse(tile.replay_button.isHidden())
                self.assertEqual(core.path, url)
                tile.replay_button.click()
                self.assertIsNotNone(plugin.sessions['1'].view)
                wait(lambda: plugin.sessions['1'].view.timeline.maximum() >= 3000, 'closed segments and tile progress')
                wait(lambda: plugin.sessions['1'].view.timeline.isVisible() and plugin.sessions['1'].view.timeline.width() > 120,
                     'usable tile slider width while plugin replay is attached')
                self.assertIs(plugin.sessions['1'].view.parentWidget(), tile.bottom)
                self.assertGreater(plugin.sessions['1'].view.save.x(), plugin.sessions['1'].view.live.x())
                self.assertTrue(plugin.sessions['1'].view.save.isEnabled())
                destination = Path(window.settings['recording_dir'])
                window.settings['recording_format'] = 'mp4'
                with patch.object(context, 'notify', wraps=context.notify) as notice:
                    plugin.sessions['1'].view.save.click()
                    wait(lambda: not plugin.saving, 'end of replay export')
                    self.assertTrue(list(destination.glob('*.mp4')), notice.call_args)
                saved = next(destination.glob('*.mp4'))
                subprocess.run([str(executable), '-nostdin', '-v', 'error', '-xerror',
                                '-i', str(saved), '-f', 'null', '-'], check=True, timeout=10)
                self.assertIs(plugin.sessions['1'].capture, capture)
                self.assertEqual(Source.requests, 1)
                extension = tile._plugin_controls.widget
                self.assertLess(plugin.sessions['1'].view.geometry().bottom(), extension.mapTo(tile.bottom, QPoint()).y())
                self.assertTrue(tile._plugin_controls.widget.isVisible())
                self.assertFalse(any(button.text() == '时长' for button in
                                     plugin.sessions['1'].view.findChildren(type(plugin.sessions['1'].view.live))))
                window.settings.update(windowed_transparent_controls=True, windowed_auto_hide_controls=True)
                tile._layout_areas()
                self.assertTrue(tile.bottom.windowed_overlay)
                tile.set_controls_visible(False)
                self.assertFalse(tile.bottom.controls_exposed())
                tile.set_controls_visible(True)
                self.assertTrue(tile.bottom.controls_exposed())
                self.assertTrue(plugin.sessions['1'].view.isVisible())
                window.settings.update(windowed_transparent_controls=False)
                tile.setProperty('fullscreen', True)
                tile._layout_areas()
                tile.set_fullscreen_controls_hidden(True)
                self.assertFalse(tile.bottom.controls_exposed())
                tile.set_fullscreen_controls_hidden(False)
                self.assertTrue(tile.bottom.controls_exposed())
                self.assertTrue(plugin.sessions['1'].view.isVisible())
                tile.setProperty('fullscreen', False)
                tile._layout_areas()
                wait(lambda: core.time_pos is not None and core.time_pos > 2.5,
                     'continuous live playback across segment boundaries')
                parts = capture.buffer.history()[0]
                self.assertFalse(capture.ended)
                self.assertIs(window.players[tile], player)
                self.assertIs(player.player, core)
                slider = plugin.sessions['1'].view.timeline
                slider.setSliderDown(True)
                slider.setSliderPosition(slider.minimum() + 1250)
                wait(lambda: tile._memory_replay_surface is not None, 'drag previews historical video')
                history = plugin.sessions['1'].lease._history.player
                self.assertTrue(history.pause)
                slider.setSliderDown(False)
                wait(lambda: not history.pause and history.time_pos is not None and 1.15 < history.time_pos < 2.4,
                     'release seeks precisely and resumes playback')
                wait(lambda: capture.buffer.history()[0][-1][0] > parts[-1][0],
                     'capture advanced while history played')
                plugin.sessions['1'].view.live.click()
                self.assertIsNone(tile._memory_replay_surface)
                self.assertEqual(core.path, url)
                self.assertEqual(player.play_session, live_session)
                tile.replay_button.click()
                self.assertIsNone(plugin.sessions['1'].view)
                self.assertIs(plugin.sessions['1'].capture, capture)
                self.assertFalse(tile.replay_button.isChecked())
                self.assertTrue(tile._plugin_controls.widget.isVisible())
                last_part = capture.buffer.history()[0][-1][0]
                wait(lambda: capture.buffer.history()[0][-1][0] > last_part,
                     'capture advances with the replay timeline collapsed')
                tile.replay_button.click()
                self.assertIsNotNone(plugin.sessions['1'].view)
                self.assertIs(plugin.sessions['1'].capture, capture)
                self.assertEqual(Source.requests, 1, 'both live and replay use the original upstream request')
                self.assertIs(player.player, core)

                replay = plugin.sessions['1']
                plugin.set_adaptive_buffer(True)
                wait(lambda: player.state == 'playing' and replay._adaptive is not None,
                     'adaptive buffering observes normal playback')
                refill_option = 'options/cache-pause-wait'
                base_refill = core._get_property(refill_option)
                source = capture._input
                with patch.object(player, '_buffer_limit', 20):
                    feed.clear()
                    try:
                        wait(lambda: core._get_property(refill_option) > base_refill,
                             'a live cache underrun increases the player refill target')
                        QTest.qWait(10500)  # Outlast the former FFmpeg and segment upload timeouts.
                        self.assertLessEqual(core._get_property(refill_option), base_refill + 4)
                        self.assertIs(capture._input, source)
                        self.assertFalse(capture.ended)
                        self.assertIs(replay.capture, capture)
                        self.assertEqual(Source.requests, 1)
                    finally:
                        feed.set()
                    wait(lambda: not player._prop('paused-for-cache', True) and player.state == 'playing',
                         'live playback resumes after the temporary upstream stall')
                plugin.set_adaptive_buffer(False)
                self.assertEqual(core._get_property(refill_option), base_refill)

                before_recovery = capture.buffer.history()[0]
                lease = replay.lease
                source.process.kill()
                wait(lambda: capture.buffer.discontinuities(number for number, _, _ in capture.buffer.history()[0]),
                     'FFmpeg restarts and appends new segments after an unexpected exit')
                self.assertIs(replay.lease, lease)
                self.assertIs(replay.capture, capture)
                self.assertEqual(capture.buffer.history()[0][:len(before_recovery)], before_recovery)
                self.assertEqual(Source.requests, 1)

                next_url = url + '?decode-restart'
                def resolve_after_codec_change(target):
                    self.assertIs(target, tile)
                    window._play_on(tile, next_url, profile='web', source_codec='avc')
                with patch.object(window, 'start_tile', side_effect=resolve_after_codec_change) as restart:
                    window._set_tile_codecs(tile, {'decode_mode': 'none'})
                    restart.assert_called_once_with(tile)
                saved_parts = capture.buffer.history()[0]
                self.assertTrue(saved_parts)
                self.assertIs(plugin.sessions['1'], replay)
                self.assertTrue(window.wall_replay.is_selected(tile))
                window.sidebar.replay_button.click()
                picker = window.wall_replay.dialog
                self.assertEqual(picker.selected_rooms(), ('1',))
                picker.reject()
                wait(lambda: replay.active and replay.view is not None
                     and capture.buffer.history()[0][-1][2] > saved_parts[-1][2] + 1,
                     'live reload reuses the same timeline and appends new segments')
                parts = capture.buffer.history()[0]
                self.assertEqual(parts[:len(saved_parts)], saved_parts)
                self.assertIs(replay.capture, capture)
                self.assertTrue(tile.replay_button.isChecked())
                wait(lambda: core.path == next_url and bool(core.time_pos), 'new live source displayed')
                history_url, _ = capture.snapshot(parts)
                with urlopen(history_url, timeout=5) as response:
                    self.assertGreaterEqual(response.read().count(b'#EXT-X-DISCONTINUITY'), 2)
                capture.clear_history()
                boundary = saved_parts[-1][2]
                replay.seek(round((boundary - .65) * 1000))
                wait(lambda: tile._memory_replay_surface is not None, 'history before the live reload')
                wait(lambda: replay._review_position and replay._review_position[0] > boundary + .2,
                     'history plays across the reload boundary')
                replay.go_live()
                with patch.object(context, 'notify', wraps=context.notify) as notice:
                    replay.view.save.click()
                    wait(lambda: not plugin.saving, 'export across capture restarts')
                    files = set(destination.glob('*.mp4')) - {saved}
                    self.assertEqual(len(files), 1, notice.call_args)
                subprocess.run([str(executable), '-nostdin', '-v', 'error', '-xerror',
                                '-i', str(files.pop()), '-f', 'null', '-'], check=True, timeout=10)
                limit = 1_800_000
                restarted = capture
                restarted.buffer._fixed_limit = limit
                restarted.buffer.set_duration(plugin.duration)
                live_session = player.play_session
                slider = plugin.sessions['1'].view.timeline
                wait(lambda: slider.maximum() - slider.minimum() >= 4800, 'five seconds ready for eviction test')
                initial_part = restarted.buffer.history()[0][0][0]
                slider.setSliderDown(True)
                slider.setSliderPosition(slider.minimum() + 350)
                wait(lambda: tile._memory_replay_surface is not None, 'preview near the oldest cached position')
                preview = plugin.sessions['1'].lease._history
                history = preview.player
                slider.setSliderDown(False)
                wait(lambda: not history.pause and (history.time_pos or 0) >= .4, 'replay playing near the oldest position')
                history_url = history.path
                history_session = preview.play_session
                initial_pts = history.time_pos
                position, last_advance = initial_pts, time.monotonic()

                def replay_crossed_eviction():
                    nonlocal position, last_advance
                    self.assertEqual(preview.play_session, history_session)
                    self.assertEqual(history.path, history_url)
                    self.assertFalse(history.eof_reached)
                    self.assertFalse(history.pause)
                    current = history.time_pos
                    self.assertIsNotNone(current)
                    if current > position:
                        position, last_advance = current, time.monotonic()
                    self.assertLess(time.monotonic() - last_advance, 1.25)
                    self.assertIs(plugin.sessions['1'].capture, restarted)
                    self.assertFalse(restarted.ended)
                    parts, _rate, size = restarted.buffer.history()
                    self.assertLessEqual(size, limit)
                    return parts[0][0] >= initial_part + 2 and position >= initial_pts + 1.5

                wait(replay_crossed_eviction, 'playing history across two cache evictions without a reload')
                with urlopen(history_url, timeout=5) as response:
                    old_segment = next(line for line in response.read().decode('ascii').splitlines()
                                       if not line.startswith('#'))
                with patch.object(restarted.buffer, 'EVICTION_GRACE_SECONDS', 0):
                    restarted.buffer.set_duration(plugin.duration)
                with self.assertRaises(HTTPError) as expired:
                    urlopen(urljoin(history_url, old_segment), timeout=5)
                expired.exception.close()
                self.assertEqual(expired.exception.code, 410)
                wait(lambda: history.path and history.path.endswith('.m3u8') and history.path != history_url
                     and not history.pause and (history.time_pos or 0) > .1, 'expired playlist automatically resumes from retained media')
                self.assertIs(plugin.sessions['1'].capture, restarted)
                window._on_fullscreen(tile)
                plugin.apply_rooms([], SimpleNamespace(duration=lambda: plugin.duration))
                self.assertIs(plugin.sessions['1'].capture, restarted)
                before = core.time_pos
                window._exit_fullscreen()
                self.assertNotIn('1', plugin.sessions)
                self.assertIsNone(tile._memory_replay_surface)
                self.assertEqual(restarted.buffer.history(), ((), 0, 0))
                wait(lambda: restarted.ended, 'fullscreen exit ended the FFmpeg capture process')
                wait(lambda: restarted.buffer._reading_bytes == 0, 'fullscreen exit released active segment reads')
                self.assertEqual(restarted.buffer._retired_bytes, 0)
                wait(lambda: core.path == next_url and (core.time_pos or 0) > before + .1,
                     'live clock advances across exit from history')
                self.assertEqual(player.play_session, live_session)
                self.assertEqual(Source.requests, 2, 'only the explicit codec change reopens the upstream stream')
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
