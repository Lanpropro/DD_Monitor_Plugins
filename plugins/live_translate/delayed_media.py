"""One FFmpeg input supplies recognition and a delayed copy of the same A/V packets."""
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
import secrets
import socket
from threading import Condition, Thread
from time import monotonic


class DelayedMedia:
    MAX_BYTES = 64 * 1024 * 1024

    def __init__(self, delay_seconds):
        self.delay = delay_seconds
        self._changed = Condition()
        self._chunks = deque()
        self._size = 0
        self._first = None
        self._buffered = False
        self._error = ''
        self._closed = self._eof = self._claimed = False
        self._writer = self._reader = None
        self._input = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        relay = self
        path = '/' + secrets.token_hex(16) + '/live.mkv'

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_args):
                pass

            def do_HEAD(self):
                self.serve_media(head=True)

            def do_GET(self):
                self.serve_media(head=False)

            def serve_media(self, *, head):
                if self.path != path:
                    self.send_error(404)
                    return
                if self.headers.get('Range') not in (None, 'bytes=0-'):
                    self.send_error(416)
                    return
                with relay._changed:
                    if not head and relay._claimed:
                        self.send_error(409)
                        return
                    if not head:
                        relay._claimed = True
                try:
                    self.send_response(200)
                    self.send_header('Content-Type', 'video/x-matroska')
                    self.send_header('Accept-Ranges', 'none')
                    self.send_header('Transfer-Encoding', 'chunked')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    if not head:
                        # mpv may pause reading when its demuxer cache is full.
                        self.connection.settimeout(.2)
                        while (data := relay._next_chunk()) is not None:
                            view = memoryview(f'{len(data):X}\r\n'.encode('ascii') + data + b'\r\n')
                            while view and not relay._closed and not relay._error:
                                try:
                                    size = self.connection.send(view)
                                except socket.timeout:
                                    continue
                                if not size:
                                    raise ConnectionError('reader closed')
                                view = view[size:]
                        if not relay._closed and not relay._error:
                            self.wfile.write(b'0\r\n\r\n')
                except OSError:
                    if not head:
                        relay._fail('延迟播放器已断开')

        class Server(HTTPServer):
            def get_request(self):
                conn, addr = super().get_request()
                conn.settimeout(5)
                with relay._changed:
                    relay._reader = conn
                    if relay._closed:
                        conn.close()
                        raise OSError('relay closed')
                return conn, addr

            def close_request(self, request):
                with relay._changed:
                    relay._reader = None
                super().close_request(request)

        try:
            self._input.bind(('127.0.0.1', 0))
            self._input.listen(1)
            self._input.settimeout(.2)
            self._server = Server(('127.0.0.1', 0), Handler)
        except OSError:
            self._input.close()
            raise
        port = self._input.getsockname()[1]
        self.video_arguments = ['-map', '0:v:0', '-map', '0:a:0', '-c', 'copy',
                                '-avoid_negative_ts', 'disabled', '-f', 'matroska', '-live', '1',
                                '-cluster_time_limit', '200', '-cluster_size_limit', '65536',
                                '-flush_packets', '1', f'tcp://127.0.0.1:{port}']
        self.url = f'http://127.0.0.1:{self._server.server_port}{path}'
        self._server.timeout = .15
        self._receive_thread = Thread(target=self._receive, name='translate-delay-input', daemon=True)
        self._http_thread = Thread(target=self._serve, name='translate-delay-player', daemon=True)
        self._receive_thread.start()
        self._http_thread.start()

    @property
    def ready(self):
        with self._changed:
            return self._buffered and not self._closed and not self._error

    @property
    def error(self):
        with self._changed:
            return self._error

    def _fail(self, message):
        with self._changed:
            if not self._closed and not self._error:
                self._error = message
            self._changed.notify_all()

    def _receive(self):
        try:
            while not self._closed:
                try:
                    conn, _ = self._input.accept()
                    break
                except socket.timeout:
                    continue
            else:
                return
            with conn:
                conn.settimeout(.2)
                with self._changed:
                    self._writer = conn
                    if self._closed:
                        return
                while not self._closed and not self._error:
                    try:
                        data = conn.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    now = monotonic()
                    with self._changed:
                        # Never drop the container head or jump the reader to live.
                        if (self._size + len(data) > self.MAX_BYTES
                                or self._chunks and now - self._chunks[0][0] > self.delay + 15):
                            self._fail('延迟播放缓存已满')
                            return
                        if self._first is None:
                            self._first = now
                        self._buffered = now - self._first >= self.delay
                        self._chunks.append((now, data))
                        self._size += len(data)
                        self._changed.notify_all()
        except OSError:
            self._fail('延迟播放未收到完整媒体流')
        finally:
            with self._changed:
                self._writer = None
                self._eof = True
                self._changed.notify_all()

    def _next_chunk(self):
        with self._changed:
            while not self._closed and not self._error:
                # Hold the opening once. The player then reads ahead from the
                # retained container head while its playback clock runs at 1x.
                if self._buffered and self._chunks:
                    _, data = self._chunks.popleft()
                    self._size -= len(data)
                    return data
                if self._eof:
                    break
                self._changed.wait()
            return None

    def _serve(self):
        while not self._closed:
            self._server.handle_request()

    def close(self):
        with self._changed:
            self._closed = True
            self._chunks.clear()
            self._size = 0
            self._changed.notify_all()
            for conn in (self._writer, self._reader):
                if conn is not None:
                    try:
                        conn.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
        self._receive_thread.join()
        self._http_thread.join()
        self._input.close()
        self._server.server_close()
