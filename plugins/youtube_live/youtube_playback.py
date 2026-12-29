"""Independent YouTube plugin playback; legacy global_live retains its HLS implementation."""
import threading
import time

from ddm.auto_quality import AUTO_QUALITY
from ddm.global_danmaku import request_proxy
from .youtube_platform import YouTubePlatform
from .youtube_adaptive import AdaptiveReader
from .youtube_quality import fallback_quality, quality_formats
from .youtube_runtime import ensure_runtime
from .youtube_tools import extract_live, YouTubeMediaError, YouTubeVerificationRequired


class YouTubePlayback(YouTubePlatform):
    def __init__(self, context):
        super().__init__()
        self._context = context
        self._metadata = {}
        self._metadata_lock = threading.Lock()
        self._access = {}
        self._blocked = {}
        self._status = {}

    def _reset_room(self, canonical, grant=None):
        if grant is None:
            self._access.pop(canonical, None)
        else:
            self._access[canonical] = grant
        self._metadata.pop(canonical, None)
        self._qualities.pop(canonical, None)

    def _room_access(self, canonical):
        with self._metadata_lock:
            grant = self._access.get(canonical)
            if grant is not None and not grant.valid():
                self._reset_room(canonical)
                return None
            return grant

    def playback_status(self, room_id):
        """Last main resolution for this room. Never read a session from diagnostics."""
        canonical = self.normalize(room_id)
        with self._metadata_lock:
            return self._status.get(canonical, dict(mode='unknown', stage='unknown')).copy()

    def invalidate_playback_cache(self, room_id):
        # An explicit reconnect needs fresh media URLs, not a new account or quality list.
        canonical = self.normalize(room_id)
        with self._metadata_lock:
            self._metadata.pop(canonical, None)

    def _begin_resolution(self, canonical):
        lookup = getattr(self._context, 'youtube_playback_access', None)
        adaptive = callable(getattr(self._context, 'retain_media_source', None))
        access = lookup(canonical) if adaptive and callable(lookup) else None
        with self._metadata_lock:
            if access is not None and not access.valid():
                access = None
            if access is not None and self._blocked.get(canonical) is access:
                raise YouTubeVerificationRequired('YouTube 账号需验证或已受限，请在官网确认后重新登录')
            self._blocked.pop(canonical, None)
            if self._access.get(canonical) is not access:
                self._reset_room(canonical, access)
            status = dict(mode='account' if access is not None else 'anonymous', stage='resolving')
            self._status[canonical] = status
            return access, status

    def _hls_play_url(self, room_id, quality=10000, *, preview=False):
        canonical = self.normalize(room_id)
        # A preview/fallback probe must not mutate the main adaptive catalogue.
        legacy = YouTubePlatform()
        target = self._premieres.get(canonical, canonical)
        result = legacy.play_url(target, quality, preview=preview)
        options = legacy._qualities.get(target, [])
        if preview:
            return result
        known = self._qualities.get(canonical, [])
        actual, catalogue = fallback_quality(known, options, result[1])
        if catalogue is not known:
            self._qualities[canonical] = catalogue
        return result[0], actual, result[2], result[3]

    def play_url(self, room_id, quality=10000, *, preview=False, cancelled=lambda: False):
        canonical = self.normalize(room_id)
        if cancelled():
            raise YouTubeMediaError('YouTube 高画质取流已取消')
        if preview:
            return self._resolve(canonical, quality, True, cancelled, None)
        access, status = self._begin_resolution(canonical)
        stage = 'failed'
        try:
            result = self._resolve(canonical, quality, False, cancelled, access)
            stage = 'ready'
            return result
        except YouTubeVerificationRequired:
            stage = 'verification_required'
            with self._metadata_lock:
                if (access is not None and self._access.get(canonical) is access
                        and self._status.get(canonical) is status):
                    self._blocked[canonical] = access
                    self._reset_room(canonical)
            raise
        finally:
            # A newer resolution owns a different status object.
            with self._metadata_lock:
                status['stage'] = stage

    def _resolve(self, canonical, quality, preview, cancelled, access):
        advertised = any('video' in item for item in self._qualities.get(canonical, []))
        try:
            return self._adaptive_play_url(canonical, quality, preview=preview, cancelled=cancelled, access=access)
        except YouTubeVerificationRequired:
            raise
        except YouTubeMediaError:
            if access or cancelled() or (not preview and self._room_access(canonical) is not None):
                raise
            if quality != AUTO_QUALITY and (quality != 10000 or advertised):
                raise
            # First-open/auto remains usable where the original HLS route works.
            # A previously advertised manual high tier must fail explicitly instead.
            return self._hls_play_url(canonical, quality, preview=preview)

    def _adaptive_play_url(self, room_id, quality=10000, *, preview=False, cancelled=lambda: False, access=None):
        # Existing hosts remain able to use this candidate's original HLS playback.
        if not callable(getattr(self._context, 'retain_media_source', None)):
            return self._hls_play_url(room_id, quality, preview=preview)
        canonical = self.normalize(room_id)
        def permitted():
            return preview or self._room_access(canonical) is access

        def stopped():
            return cancelled() or not permitted()

        url = self.room_url(canonical)
        proxy = request_proxy(url)
        runtime = ensure_runtime(proxy, stopped)
        with self._metadata_lock:
            cached = self._metadata.get(canonical)
        if cached and time.monotonic() - cached[0] < 60 and cached[1] == (proxy, url, access):
            options = cached[2]
        else:
            info = extract_live(runtime, url, proxy, stopped, access=access)
            if stopped():
                raise YouTubeMediaError('YouTube 播放授权已变更或取流已取消')
            options = quality_formats(info)
            if not options:
                raise YouTubeMediaError('YouTube 未返回可用的直播音视频格式')
        if not preview:
            with self._metadata_lock:
                if self._access.get(canonical) is not access:
                    raise YouTubeMediaError('YouTube 播放授权已变更')
                if not cached or cached[2] is not options:
                    self._metadata[canonical] = (time.monotonic(), (proxy, url, access), options)
                self._qualities[canonical] = options
        selected = options[-1] if preview or quality == AUTO_QUALITY else next(
            (item for item in options if item['qn'] == quality), None)
        if selected is None:
            raise YouTubeMediaError('YouTube 当前不提供所选画质，请从最新列表选择')
        ffmpeg = self._context.ffmpeg_executable()
        def invalidate():
            with self._metadata_lock:
                current = self._metadata.get(canonical)
                if current is not None and current[2] is options:
                    self._metadata.pop(canonical, None)
        def create(stopped):
            if not permitted():
                raise YouTubeMediaError('YouTube 播放授权已变更')
            return AdaptiveReader(selected['video'], selected['audio'], selected['duration'],
                                  proxy, ffmpeg, stopped, invalidated=invalidate, permitted=permitted)
        try:
            reader = create(stopped)
        except OSError:
            invalidate()
            raise
        if stopped():
            reader.close()
            raise YouTubeMediaError('YouTube 高画质取流已取消')
        return self._context.retain_media_source(create, reader), selected['qn'], self.kind, {}

    def preview_url(self, room_id, *, cancelled=lambda: False):
        # Preview remains the original low-bitrate HLS route where available.
        try:
            return self._hls_play_url(room_id, preview=True)
        except RuntimeError:
            return self.play_url(room_id, preview=True, cancelled=cancelled)
