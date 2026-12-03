"""Resolve the 720p HLS source published in the official public mobile room."""
import json
import re
from io import BytesIO
from itertools import chain
from threading import Event, Lock
from time import monotonic
from urllib.parse import urljoin, urlsplit

import av
import requests

from .media import PROBE_BYTES, PROBE_SECONDS
from .platform import QieError, USER_AGENT, cdn_url


MOBILE_ORIGIN = 'https://m.qie.tv/'
MOBILE_ROOM = re.compile(r'<script\b[^>]*>\s*window\.\$ROOM_INFO\s*=\s*', re.IGNORECASE)


def mobile_room_payload(page, number):
    assignment = MOBILE_ROOM.search(page)
    if assignment is None:
        raise QieError('企鹅体育官网未返回手机房间播放资料')
    try:
        room, _ = json.JSONDecoder().raw_decode(page, assignment.end())
    except ValueError as error:
        raise QieError('企鹅体育手机房间播放资料格式无效') from error
    if not isinstance(room, dict) or str(room.get('room_id')) != number:
        raise QieError('企鹅体育手机房间资料与当前房间不匹配')
    return room


def fetch_mobile_room(number):
    try:
        with requests.get(MOBILE_ORIGIN + number,
                          headers={'User-Agent': USER_AGENT, 'Cache-Control': 'no-cache'},
                          allow_redirects=False, timeout=(4, 6)) as response:
            if response.status_code != 200:
                raise QieError(f'企鹅体育手机房间请求失败（HTTP {response.status_code}）')
            return mobile_room_payload(response.text, number)
    except requests.RequestException as error:
        raise QieError('企鹅体育手机房间资料请求失败') from error


def mobile_hls_url(room, number):
    if str(room.get('show_status')) != '1':
        raise QieError('企鹅体育手机房间尚未提供直播')

    source = cdn_url(room.get('hls_url'))
    parts = urlsplit(source)
    if (parts.scheme != 'https' or not parts.query
            or not re.fullmatch(rf'/live/{re.escape(number)}(?:[A-Za-z_-][A-Za-z0-9_-]*)?\.m3u8',
                                parts.path, re.IGNORECASE)):
        raise QieError('企鹅体育官网未返回当前房间的 HLS 地址')
    return source


class LivePlaylist:
    """Keep one HLS demuxer across official playlist URL renewals."""

    def __init__(self, number, cancelled, check_access):
        self.number = number
        self.cancelled = cancelled
        self.check_access = check_access
        self.stopped = Event()
        self.headers = {'Referer': MOBILE_ORIGIN + number, 'User-Agent': USER_AGENT}
        self.initial = self.source = mobile_hls_url(fetch_mobile_room(number), number)
        self.window = None
        self.first_manifest = None

    def check_cancelled(self):
        if self.stopped.is_set() or self.cancelled():
            raise OSError('企鹅体育取流已取消')

    def manifest(self, *, initial=False):
        self.check_cancelled()
        for attempt in range(2):
            with requests.get(self.source, headers=self.headers, allow_redirects=False, timeout=(4, 32)) as response:
                if response.status_code == 200:
                    break
                if self.window is None or response.status_code != 403 or attempt:
                    raise QieError(f'企鹅体育 HLS 清单请求失败（HTTP {response.status_code}）')
            self.check_cancelled()
            self.check_access()
            fresh = mobile_hls_url(fetch_mobile_room(self.number), self.number)
            if fresh == self.source:
                raise QieError('企鹅体育官网未提供更新后的直播清单地址')
            self.source = fresh

        self.check_cancelled()
        lines = response.text.lstrip('\ufeff').splitlines()
        if (not lines or lines[0] != '#EXTM3U' or '#EXT-X-ENDLIST' in lines
                or any(line.startswith('#EXT-X-STREAM-INF:') for line in lines)
                or not any(line.startswith('#EXTINF:') for line in lines)):
            raise QieError('企鹅体育官网未提供可验证的单档直播清单')
        custom_ts = (not any(line.startswith(('#EXT-X-KEY:', '#EXT-X-MAP:', '#EXT-X-BYTERANGE:'))
                             for line in lines) and
                     all(urlsplit(line).path.lower().endswith('.ts') for line in lines
                         if line and not line.startswith('#')))
        if not custom_ts:
            if initial:
                return None  # Keep the native HLS path for other single-variant manifests.
            raise QieError('企鹅体育直播分片格式已切换')
        sequence = 0
        paths = []
        for index, line in enumerate(lines):
            if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
                value = line.partition(':')[2]
                if not value.isdecimal():
                    raise QieError('企鹅体育直播分片序号无效')
                sequence = int(value)
            elif line and not line.startswith('#'):
                lines[index] = self.segment_url(urljoin(self.source, line))
                paths.append(urlsplit(lines[index]).path)
        if not paths:
            raise QieError('企鹅体育直播清单缺少分片')
        if self.window:
            previous, old_paths = self.window
            offset = sequence - previous
            overlap = old_paths[offset:]
            if not 0 <= offset <= len(old_paths) or paths[:len(overlap)] != overlap:
                raise QieError('企鹅体育直播清单存在分片缺口或序号回退')
        self.window = sequence, paths
        return BytesIO(('\n'.join(lines) + '\n').encode())

    @staticmethod
    def segment_url(url):
        url = cdn_url(url)
        parts = urlsplit(url)
        if parts.scheme != 'https' or not parts.path.lower().endswith('.ts'):
            raise QieError('企鹅体育直播清单含无效的 TS 分片地址')
        return url

    def open(self, url, flags, options):
        self.check_cancelled()
        if url == self.initial:
            if self.first_manifest is not None:
                first, self.first_manifest = self.first_manifest, None
                return first
            return self.manifest()
        response = requests.get(self.segment_url(url), headers=self.headers, stream=True,
                                allow_redirects=False, timeout=(4, 8))
        if response.status_code != 200:
            response.close()
            raise QieError(f'企鹅体育直播分片请求失败（HTTP {response.status_code}）')
        return response.raw


class HlsReader:
    """Deliver continuous MPEG-TS, preserving the HLS video and AAC packets."""

    def __init__(self, media, cancelled, stopped):
        self._media = media
        self._stopped = stopped
        self._lock = Lock()
        self._buffer = bytearray()
        if not media.streams.video:
            raise QieError('企鹅体育未返回可确认的 720p 视频')
        video = media.streams.video[0]
        streams = [video, *media.streams.audio[:1]]
        packets = media.demux(streams)
        prefix = []
        deadline = monotonic() + PROBE_SECONDS
        remaining = PROBE_BYTES
        for packet in packets:
            if cancelled():
                raise QieError('企鹅体育取流已取消')
            remaining -= packet.size
            if remaining < 0 or monotonic() >= deadline:
                raise QieError('未能在探测限额内确认企鹅体育 720p 画质')
            prefix.append(packet)
            if packet.stream == video and (frames := packet.decode()):
                if (frames[0].width, frames[0].height) != (1280, 720):
                    raise QieError('企鹅体育当前源未提供 1280×720 视频')
                break
        else:
            raise QieError('企鹅体育未返回可确认的 720p 视频')
        self._packets = chain(prefix, packets)
        self._output = av.open(self, 'w', format='mpegts', buffer_size=4096,
                               options={'flush_packets': '1'})
        try:
            self._streams = {stream.index: self._output.add_stream_from_template(stream) for stream in streams}
        except Exception:
            self._output.close()
            raise

    def write(self, data):
        self._buffer.extend(data)
        return len(data)

    def read(self, size):
        try:
            return self._read(size)
        finally:
            if self._stopped.is_set():
                self.close()

    def _read(self, size):
        with self._lock:
            if self._media is None or self._stopped.is_set():
                return b''
            try:
                while not self._buffer:
                    packet = next(self._packets, None)
                    if packet is None:
                        return b''
                    if packet.dts is not None:
                        packet.stream = self._streams[packet.stream.index]
                        self._output.mux(packet)
            except (av.error.FFmpegError, QieError, requests.RequestException) as error:
                raise OSError('企鹅体育 HLS 直播连接已断开') from error
            data = bytes(self._buffer[:size])
            del self._buffer[:size]
            return data

    def close(self):
        self._stopped.set()
        if not self._lock.acquire(blocking=False):
            return  # The in-flight read closes both containers when it releases the lock.
        try:
            if self._media is None:
                return
            try:
                self._output.close()
            except av.error.FFmpegError:
                pass  # The player has already stopped reading this stream.
            finally:
                self._media.close()
                self._media = None
        finally:
            self._lock.release()


def open_mobile_720p(number, cancelled, check_access):
    if cancelled():
        raise QieError('企鹅体育取流已取消')
    playlist = LivePlaylist(number, cancelled, check_access)
    media = None
    try:
        # FFmpeg cannot reuse a native HTTP connection for these Python IO objects.
        playlist.first_manifest = playlist.manifest(initial=True)
        options = {'live_start_index': '-2', 'protocol_whitelist': 'https,tls,tcp,crypto',
                   'headers': ''.join(f'{key}: {value}\r\n' for key, value in playlist.headers.items())}
        custom_io = {}
        if playlist.first_manifest is not None:
            options.update(http_persistent='0', http_multiple='0')
            custom_io['io_open'] = playlist.open
        media = av.open(playlist.initial, format='hls', timeout=(40, 40), options=options, **custom_io)
        reader = HlsReader(media, cancelled, playlist.stopped)
        media = None
        return reader
    except (requests.RequestException, av.error.FFmpegError, OSError) as error:
        raise QieError('企鹅体育 HLS 连接或 720p 视频探测失败') from error
    finally:
        if media is not None:
            media.close()
