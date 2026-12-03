"""One FFmpeg upstream connection and a loopback media server."""
from collections import OrderedDict
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
import os
import re
import subprocess
from threading import BoundedSemaphore, Lock, Thread
import uuid

from .buffer import ReplayBuffer


PART = re.compile(r'part-(\d{5,})\.ts')
BLOCK = 64 * 1024


class Capture:
    def __init__(self, duration, *, limit=None):
        self.buffer = ReplayBuffer(duration) if limit is None else ReplayBuffer(duration, limit)
        self._manifests = OrderedDict()
        self._lock = Lock()
        self._closed = False
        self._process = None
        self.token = uuid.uuid4().hex
        collectors = self
        readers = BoundedSemaphore(4)

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(10)
                super().setup()

            def log_message(self, *args):
                pass

            def address(self, kind):
                prefix = f'/{collectors.token}/{kind}/'
                return self.path[len(prefix):] if self.path.startswith(prefix) else ''

            def do_POST(self):
                match = PART.fullmatch(self.address('input'))
                if match is None or self.headers.get('Transfer-Encoding', '').lower() != 'chunked':
                    self.send_error(400)
                    return
                number = int(match[1])
                if not collectors.buffer.open_part(number):
                    self.send_error(409)
                    return
                try:
                    while True:
                        line = self.rfile.readline(128)
                        size = int(line.split(b';', 1)[0], 16)
                        if size < 0:
                            raise ValueError
                        if size == 0:
                            self.rfile.readline(128)
                            break
                        while size:
                            count = min(size, BLOCK)
                            data = self.rfile.read(count)
                            if len(data) != count or not collectors.buffer.append(number, data):
                                raise ValueError
                            size -= count
                        if self.rfile.read(2) != b'\r\n':
                            raise ValueError
                except OSError:
                    return
                except ValueError:
                    self.send_error(400)
                    return
                collectors.buffer.finish_part(number)
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                if not readers.acquire(blocking=False):
                    self.send_error(503)
                    return
                try:
                    self.read_media()
                except OSError:
                    pass
                finally:
                    readers.release()

            def read_media(self):
                target = self.address('play')
                match = PART.fullmatch(target)
                if target == 'live.ts':
                    self.respond('video/mp2t')
                    chunks = collectors.buffer.stream()
                elif match:
                    number = int(match[1])
                    length = collectors.buffer.length(number)
                    if length is None:
                        self.send_error(410)
                        return
                    self.respond('video/mp2t', length)
                    chunks = collectors.buffer.stream(number=number)
                else:
                    with collectors._lock:
                        playlist = collectors._manifests.get(target)
                    if playlist is None:
                        self.send_error(404)
                        return
                    self.respond('application/vnd.apple.mpegurl', len(playlist))
                    chunks = (playlist,)
                for data in chunks:
                    self.wfile.write(data)

            def respond(self, content_type, length=None):
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Cache-Control', 'no-store')
                if length is not None:
                    self.send_header('Content-Length', str(length))
                self.end_headers()

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._base = f'http://127.0.0.1:{self._server.server_port}/{self.token}'
        self._server_thread = Thread(target=self._server.serve_forever, kwargs={'poll_interval': .1},
                                     name='ddcut-media', daemon=True)
        self._server_thread.start()

    @property
    def live_url(self):
        return f'{self._base}/play/live.ts'

    @property
    def ended(self):
        return self._process is not None and self._process.poll() is not None

    def start(self, executable, url, headers):
        header_lines = ''.join(f'{key}: {value}\r\n' for key, value in headers.items()
                               if value and not any(c in str(key) + str(value) for c in '\r\n'))
        command = [executable, '-nostdin', '-hide_banner', '-loglevel', 'error',
                   '-rw_timeout', '8000000']
        if header_lines:
            command += ['-headers', header_lines]
        command += ['-i', url, '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',
                    '-f', 'segment', '-segment_format', 'mpegts', '-segment_time', '1',
                    '-segment_format_options', 'mpegts_flags=+resend_headers+initial_discontinuity',
                    '-flush_packets', '1', '-segment_list', 'pipe:1', '-segment_list_type', 'csv',
                    f'{self._base}/input/part-%05d.ts']
        self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        Thread(target=self._read_index, name='ddcut-index', daemon=True).start()

    def _read_index(self):
        with self._process.stdout as output:
            for line in output:
                fields = next(csv.reader([line.decode('ascii', errors='replace')]))
                if len(fields) != 3 or not (match := PART.fullmatch(fields[0])):
                    continue
                try:
                    start, end = map(float, fields[1:])
                except ValueError:
                    continue
                if math.isfinite(start) and math.isfinite(end):
                    self.buffer.describe(int(match[1]), start, end)
        self.buffer.end()

    def snapshot(self, parts):
        durations = [end - start for _, start, end in parts]
        lines = ['#EXTM3U', '#EXT-X-VERSION:3',
                 f'#EXT-X-TARGETDURATION:{max(1, math.ceil(max(durations)))}',
                 f'#EXT-X-MEDIA-SEQUENCE:{parts[0][0]}', '#EXT-X-PLAYLIST-TYPE:VOD',
                 '#EXT-X-INDEPENDENT-SEGMENTS']
        for (number, _, _), duration in zip(parts, durations):
            lines.extend((f'#EXTINF:{duration:.6f},', f'part-{number:05d}.ts'))
        lines.extend(('#EXT-X-ENDLIST', ''))
        name = f'{uuid.uuid4().hex}.m3u8'
        with self._lock:
            self._manifests[name] = '\n'.join(lines).encode('ascii')
            while len(self._manifests) > 2:
                self._manifests.popitem(last=False)
        return f'{self._base}/play/{name}', sum(durations)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.buffer.close()
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
        Thread(target=self._finish, name='ddcut-close', daemon=True).start()

    def _finish(self):
        self._server.shutdown()
        self._server.server_close()
        if self._process is not None:
            self._process.wait()
