"""Loopback transport checks, including an optional local libmpv playback."""
import http.client
from array import array
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from delayed_media import DelayedMedia


class DelayedMediaTests(unittest.TestCase):
    def relay(self, delay):
        relay = DelayedMedia(delay)
        self.addCleanup(relay.close)
        return relay

    def writer(self, relay):
        addr = urlsplit(relay.video_arguments[-1])
        writer = socket.create_connection((addr.hostname, addr.port), timeout=3)
        self.addCleanup(writer.close)
        return writer

    def request(self, relay, method='GET', **headers):
        url = urlsplit(relay.url)
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
        self.addCleanup(connection.close)
        connection.request(method, url.path, headers=headers)
        return connection.getresponse()

    def test_startup_buffer_keeps_the_header_then_allows_player_readahead(self):
        relay = self.relay(.8)
        self.assertFalse(relay.ready)
        self.assertEqual(self.request(relay, 'HEAD').status, 200)
        self.assertEqual(self.request(relay, Range='bytes=100-').status, 416)
        writer = self.writer(relay)
        response = self.request(relay, Range='bytes=0-')
        self.assertEqual(response.status, 200)
        writer.sendall(b'first')
        first_read = threading.Event()
        pieces = []
        def read_header():
            pieces.append(response.read(5))
            first_read.set()
        reader = threading.Thread(target=read_header, daemon=True)
        reader.start()
        with relay._changed:
            self.assertTrue(relay._changed.wait_for(lambda: relay._first is not None, timeout=2))
        self.assertFalse(first_read.wait(.85))
        self.assertFalse(relay.ready)
        writer.sendall(b'second')
        self.assertTrue(first_read.wait(1))
        reader.join()
        self.assertEqual(pieces, [b'first'])
        self.assertTrue(relay.ready)
        start = time.monotonic()
        writer.sendall(b'third')
        writer.shutdown(socket.SHUT_WR)
        self.assertEqual(response.read(), b'secondthird')
        self.assertLess(time.monotonic() - start, .6)
        self.assertEqual(self.request(relay).status, 409)
        self.assertFalse(relay.error)

    def test_unclaimed_media_is_bounded_and_shutdown_wakes_waiters(self):
        relay = self.relay(10)
        relay.MAX_BYTES = 1024
        writer = self.writer(relay)
        writer.sendall(bytes(2048))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not relay.error:
            time.sleep(.01)
        self.assertTrue(relay.error)
        self.assertFalse(relay.ready)
        other = self.relay(10)
        self.writer(other)
        self.request(other)
        start = time.monotonic()
        other.close()
        self.assertLess(time.monotonic() - start, 1)
        self.assertFalse(other._receive_thread.is_alive())
        self.assertFalse(other._http_thread.is_alive())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg is not available')
    def test_pcm_origin_preserves_late_audio_in_the_copied_picture(self):
        # The video starts first. A PCM counter that simply labels the first
        # decoded sample zero would put every caption roughly 400 ms early.
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'offset.mkv'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'color=size=96x64:rate=12:duration=2', '-itsoffset', '0.4',
                            '-f', 'lavfi', '-i', 'sine=duration=1.5', '-c:v', 'libx264',
                            '-c:a', 'aac', str(source)], check=True, timeout=10)
            relay = self.relay(0)
            pcm = ['-map', '0:a:0', '-af', 'aresample=16000:async=1:first_pts=0',
                   '-ar', '16000', '-ac', '1', '-f', 's16le', 'pipe:1']
            reference = subprocess.check_output(['ffmpeg', '-loglevel', 'error', '-i', str(source),
                                                 *pcm, *relay.video_arguments], timeout=10)
            played = subprocess.check_output(['ffmpeg', '-loglevel', 'error', '-i', relay.url,
                                              *pcm], timeout=10)
            starts = [next(i for i, sample in enumerate(array('h', data)) if abs(sample) > 256) / 16000
                      for data in (reference, played)]
            self.assertGreater(starts[0], .35)
            self.assertLess(abs(starts[1] - starts[0]), .03)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg is not available')
    def test_mpvs_audio_and_video_clocks_advance_on_the_delayed_stream(self):
        try:
            import mpv
        except (ImportError, OSError) as error:
            self.skipTest(str(error))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'source.mkv'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=96x64:rate=12:duration=3', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=3', '-c:v', 'libx264', '-g', '12',
                            '-c:a', 'aac', str(source)], check=True, timeout=10)
            relay = self.relay(.5)
            args = ['ffmpeg', '-loglevel', 'error', '-re', '-i', str(source), '-map', '0:a:0',
                    '-ac', '1', '-ar', '16000', '-af', 'aresample=16000:async=1:first_pts=0',
                    '-f', 's16le', 'pipe:1', *relay.video_arguments]
            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                output = []
                drain = threading.Thread(target=lambda: output.extend(process.communicate()), daemon=True)
                drain.start()
                player = mpv.MPV(vo='null', ao='null', config=False, cache=True, keep_open=True,
                                 rebase_start_time=False, network_timeout=3)
                try:
                    deadline = time.monotonic() + 10
                    while not relay.ready and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertTrue(relay.ready)
                    player.play(relay.url)
                    samples = []
                    while time.monotonic() < deadline:
                        position, audio = player.time_pos, player.audio_pts
                        if position is not None and audio is not None:
                            samples.append((position, audio))
                            if audio > 1.5:
                                break
                        time.sleep(.03)
                    self.assertTrue(samples)
                    self.assertGreater(samples[-1][0] - samples[0][0], .5)
                    self.assertGreater(samples[-1][1] - samples[0][1], .5)
                    self.assertLess(abs(samples[-1][0] - samples[-1][1]), .25)
                    self.assertFalse(relay.error)
                finally:
                    player.terminate()
                    if drain.is_alive():
                        process.kill()
                    drain.join(3)
                self.assertGreater(len(output[0]), 32000)


if __name__ == '__main__':
    unittest.main()
