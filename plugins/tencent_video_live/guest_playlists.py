"""Verify live media windows using playlist responses already received by the guest page."""
from base64 import b64decode
from binascii import Error as Base64Error
from collections import OrderedDict, deque
from dataclasses import dataclass
from ipaddress import ip_address
import re
from urllib.parse import urlsplit

from .hls_playlist import Playlist, parse_playlist
from .room_page import RoomPageError


def is_hls_response(response):
    try:
        parts = urlsplit(response.get('url', ''))
        host = parts.hostname
        if (response.get('status') != 200 or parts.scheme != 'https' or not host
                or parts.username is not None or parts.password is not None or parts.port not in (None, 443)):
            return False
        if not (parts.path.lower().endswith('.m3u8') or 'mpegurl' in response.get('mimeType', '').lower()):
            return False
        if host.endswith(('.qq.com', '.smtcdns.com', '.gtimg.cn')):
            return True
        # A different CDN must be a successful TLS connection by the official page to a public peer.
        # Its address is eligible for handoff only after the active player and live window both match.
        if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*', host):
            return False
        peer = ip_address(response.get('remoteIPAddress', ''))
        return (response.get('securityState') == 'secure' and not response.get('fromServiceWorker')
                and peer.is_global and not peer.is_multicast
                and not host.endswith(('.localhost', '.local', '.internal', '.test', '.invalid')))
    except (TypeError, ValueError):
        return False


@dataclass
class Receipt:
    number: int
    request_id: str
    playlist: Playlist | None = None


class GuestPlaylists(OrderedDict):
    """Keep distinct URLs and a few recent responses per URL, including repeated identical windows."""
    def __init__(self):
        super().__init__()
        self.serial = 0
        self._requests = OrderedDict()
        self._origins = OrderedDict()

    def reset_source_links(self):
        # A gateway used by the ad may later identify a different program.
        self._origins.clear()
        self._requests.clear()

    def network_event(self, method, params, frame_id, accept_hls):
        request_id = params.get('requestId')
        if not request_id:
            return
        if method == 'Network.requestWillBeSent':
            chain = self._requests.pop(request_id, ())
            if not frame_id or params.get('frameId') != frame_id:
                return
            redirect = params.get('redirectResponse') or {}
            origin = redirect.get('url')
            if (redirect.get('status') not in (301, 302, 303, 307, 308)
                    or not chain or chain[-1] != origin):
                chain = ()
            self._requests[request_id] = (*chain[-20:], params['request']['url'])
            if len(self._requests) > 256:
                self._requests.popitem(last=False)
        elif method in ('Network.loadingFailed', 'Network.loadingFinished'):
            self._requests.pop(request_id, None)
        elif method == 'Network.responseReceived':
            chain = self._requests.pop(request_id, ())
            response = params['response']
            if frame_id and params.get('frameId') == frame_id and accept_hls(response):
                url = response['url']
                self.observe(url, request_id)
                for origin in chain:
                    if origin != url:
                        self._origins[origin, url] = self[url]
                        self._origins.move_to_end((origin, url))
                while len(self._origins) > 256:
                    self._origins.popitem(last=False)

    def loaded_url(self, source):
        """Resolve only exact addresses or redirects witnessed for a retained HLS response."""
        matches = {url for (origin, url), history in self._origins.items()
                   if origin == source and self.get(url) is history}
        if source in self:
            matches.add(source)
        return matches.pop() if len(matches) == 1 else ''

    def observe(self, url, request_id):
        self.serial += 1
        history = self.setdefault(url, deque(maxlen=4))
        if not history or history[-1].request_id != request_id:
            history.append(Receipt(self.serial, request_id))
        self.move_to_end(url)
        if len(self) > 64:
            self.popitem(last=False)

    async def _read(self, receipt, url, command):
        if receipt.playlist is None:
            result = await command('Network.getResponseBody', {'requestId': receipt.request_id})
            body = result.get('body')
            if not isinstance(body, str):
                return None  # Response headers can arrive before the complete body is available.
            if len(body) > 256 * 1024:
                receipt.playlist = Playlist('unknown')
            else:
                if result.get('base64Encoded'):
                    try:
                        body = b64decode(body, validate=True).decode('utf-8-sig')
                    except (Base64Error, UnicodeError, ValueError):
                        body = ''
                receipt.playlist = parse_playlist(body, url)
        return receipt.playlist

    async def quality_url(self, url, height, after, command):
        history = self.get(url)
        if not history:
            return ''
        receipt = history[-1]
        playlist = await self._read(receipt, url, command)
        if playlist is None or self.get(url, (None,))[-1] is not receipt:
            return ''
        if playlist.kind != 'master':
            return url
        sizes = {size for _, size in playlist.variant_sizes}
        if len(playlist.variants) == 1 and sizes <= {0, height}:
            return url  # Keep the audio groups attached to the single video variant.
        if playlist.external_renditions:
            raise RoomPageError('腾讯官网本场使用带独立音轨或字幕的多档主清单，暂不能按所选画质完整播放。')
        candidates = {self.loaded_url(variant) for variant, size in playlist.variant_sizes if size == height}
        recent = [v for v in candidates if v and self[v][-1].number > after]
        return recent[0] if len(recent) == 1 else ''

    async def rolling(self, url, after, command, *, allow_master=True):
        history = tuple(self.get(url, ()))
        if not history:
            return False
        latest = await self._read(history[-1], url, command)
        if latest is None:
            return False
        if allow_master and latest.kind == 'master':
            for variant in latest.variants:
                loaded = self.loaded_url(variant)
                if loaded and await self.rolling(loaded, after, command, allow_master=False):
                    return self.get(url, (None,))[-1] is history[-1]
        if latest.kind != 'media' or history[-1].number <= after:
            return False
        for receipt in reversed(history[:-1]):
            if receipt.number <= after:
                break
            earlier = await self._read(receipt, url, command)
            if earlier is None:
                continue
            if earlier.kind != 'media' or earlier.end_sequence > latest.end_sequence:
                return False
            if earlier.end_sequence < latest.end_sequence:
                # Reading a body can deliver a newer network event, including a final ENDLIST.
                return self.get(url, (None,))[-1] is history[-1]
        return False
