"""Recover a prematurely short DASH track without replacing the playing file."""
from dataclasses import replace
import re

import requests

from .vod_headers import is_direct_url, merge_headers
from .warm_media import WarmLease, _CONTENT_RANGE


def indexed_end(index):
    """Exclusive last byte of a flat ISO BMFF sidx. Ignore unsupported layouts."""
    if (len(index) < 32 or index[4:8] != b'sidx' or index[8] not in (0, 1)
            or int.from_bytes(index[:4], 'big') != len(index)):
        return 0
    width = 8 if index[8] else 4
    start = 24 + 2 * width
    count = int.from_bytes(index[start - 2:start], 'big')
    if not count or len(index) != start + count * 12:
        return 0
    size = int.from_bytes(index[20 + width:20 + 2 * width], 'big')
    for pos in range(start, len(index), 12):
        length = int.from_bytes(index[pos:pos + 4], 'big')
        if not 0 < length < 1 << 31:
            return 0
        size += length
    return size + len(index)


def bounds(response):
    match = _CONTENT_RANGE.fullmatch(response.headers.get('Content-Range', ''))
    if (match and response.status_code in (200, 206)
            and response.headers.get('Content-Encoding', 'identity') == 'identity'):
        first, last, total = map(int, match.groups())
        if first <= last < total and response.headers.get('Content-Length') == str(last - first + 1):
            return first, last, total
    return None


class TrackSource:
    def __init__(self, url, alternatives, index):
        self.url, self.alternatives = url, alternatives
        self.start, self.end = index
        self.marker = 'http://127.0.0.1/video.m4s'
        self.identity = None

    def alternate(self, session, prefix, total, kwargs):
        for url in self.alternatives:
            if url == self.url:
                continue
            headers = dict(kwargs['headers'], Range=f'bytes=0-{self.end}')
            try:
                with session.get(url, **dict(kwargs, headers=headers, timeout=(2, 3))) as check:
                    if (bounds(check) == (0, self.end, total)
                            and check.content == prefix):
                        return url
            except requests.RequestException:
                continue
        return None


class TrackSession:
    """One host proxy worker. Network I/O stays off the Qt thread."""
    def __init__(self, source):
        self.source = source
        self.session = requests.Session()

    def close(self):
        self.session.close()

    def get(self, url, **kwargs):
        source = self.source
        if url != source.marker:
            raise requests.RequestException('Unknown track resource')
        kwargs['headers'] = dict(kwargs['headers'], **{'Accept-Encoding': 'identity'})
        requested = kwargs['headers'].get('Range', 'bytes=0-')
        response = self.session.get(source.url, **kwargs)
        span = bounds(response)
        if (not span or requested != f'bytes={span[0]}-'
                or span[1] < source.end or span[1] + 1 != span[2]):
            return response
        try:
            chunks = response.iter_content(max(65536, source.end + 1))
            first = b''
            if span[0] == 0:
                first = next(chunks, b'')
                prefix = first[:source.end + 1]
                size = indexed_end(prefix[source.start:])
                source.identity = (prefix, source.start + size) if size else None
            identity = source.identity
            alternate = None
            if identity and identity[1] > span[2]:
                alternate = source.alternate(self.session, *identity, kwargs)
            if alternate:
                source.url = alternate
            return TrackResponse(response, chunks, first, span, identity[1] if alternate else span[2],
                                 self.session, kwargs, alternate)
        except Exception:
            response.close()
            raise


class TrackResponse(requests.Response):
    def __init__(self, response, chunks, prefix, span, total, session, kwargs, alternate):
        super().__init__()
        self.response, self.chunks, self.prefix = response, chunks, prefix
        self.url, self.status_code = response.url, response.status_code
        self.headers.update(response.headers)
        self.session, self.kwargs, self.alternate = session, kwargs, alternate
        self.size, self.total = span[2], total
        if alternate:
            self.headers.update({'Content-Length': str(total - span[0]),
                                 'Content-Range': f'bytes {span[0]}-{total-1}/{total}'})

    def iter_content(self, chunk_size=65536, decode_unicode=False):
        if self.prefix:
            yield self.prefix
        yield from self.chunks
        if self.alternate:
            headers = dict(self.kwargs['headers'], Range=f'bytes={self.size}-{self.total-1}')
            with self.session.get(self.alternate, **dict(self.kwargs, headers=headers)) as tail:
                if bounds(tail) != (self.size, self.total - 1, self.total) or tail.status_code != 206:
                    raise requests.RequestException('Unverified track continuation')
                yield from tail.iter_content(chunk_size)

    def close(self):
        self.response.close()


def _relay(url, backups, raw, headers, proxies):
    match = re.fullmatch(r'(\d{1,6})-(\d{1,6})', raw) if isinstance(raw, str) else None
    alternatives = tuple(dict.fromkeys(u for u in backups if is_direct_url(u) and u != url))[:2]
    if not match or not alternatives or not is_direct_url(url):
        return url
    start, end = map(int, match.groups())
    if not 0 < start < end < 262144:
        return url
    source = TrackSource(url, alternatives, (start, end))
    try:
        from ddm.hls_proxy import HlsProxy
        proxy = HlsProxy(source.marker, merge_headers(headers),
                         session_factory=lambda: TrackSession(source))
    except (ImportError, OSError, TypeError, RuntimeError):
        return url
    proxies.append(proxy)
    return proxy.url


def protect_tracks(stream):
    if not stream.is_dash:
        return stream, None
    proxies = []
    video = _relay(stream.url, stream.backup_urls, stream.video_index, stream.headers, proxies)
    audio = _relay(stream.audio_url, stream.audio_mirrors, stream.audio_index, stream.headers, proxies)
    if not proxies:
        return stream, None
    return replace(stream, url=video, audio_url=audio), WarmLease(proxies, stream)
