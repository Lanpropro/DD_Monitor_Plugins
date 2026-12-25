"""Bounded per-video failover. The playback coordinator owns all player calls."""
from dataclasses import replace

from .vod_headers import is_direct_url


class StreamRecovery:
    def __init__(self):
        self.pending_session = None
        self.attempts = 0
        self.refreshed = False
        self.last_position = None
        self.advanced = 0.
        self.video_end_sample = None

    def video_ended_early(self, player, position, duration):
        """An external DASH track can keep time-pos advancing past video EOF."""
        previous, self.video_end_sample = self.video_end_sample, None
        prop = player._prop
        if (position is None or duration - position <= 5
                or prop('demuxer-cache-duration') != 0 or prop('pause', False)
                or prop('paused-for-cache', False) or not prop('vo-configured', False)):
            return False
        cache = prop('demuxer-cache-state') or {}
        end = cache.get('cache-end')
        if (not cache.get('eof') or cache.get('fw-bytes') != 0
                or end is None or not 0 < end < position - 1):
            return False
        audio = prop('audio-pts')
        if audio is None or audio <= end + 1 or not prop('audio-out-params'):
            return False
        # Confirm the same drained video boundary on two consecutive ticks.
        self.video_end_sample = (end, position, audio)
        return (previous is not None and previous[0] == end
                and 0 < position - previous[1] <= 2 and 0 < audio - previous[2] <= 2)

    def backup(self, stream):
        self.last_position = None
        self.advanced = 0.
        if self.attempts >= 2 or self.refreshed:
            return None
        urls = list(dict.fromkeys(
            url.strip() for url in getattr(stream, 'backup_urls', ())
            if is_direct_url(url) and url.strip() != stream.url.strip()))
        if not urls:
            return None
        self.attempts += 1
        # DASH can stall on either connection. Keep the old audio as a fallback.
        audio = stream.audio_url
        alternatives = list(stream.audio_backup_urls)
        if audio and alternatives:
            audio = alternatives.pop(0)
            alternatives.append(stream.audio_url)
        return replace(stream, url=urls[0], backup_urls=tuple(urls[1:]),
                       audio_url=audio, audio_backup_urls=tuple(alternatives),
                       audio_mirrors=stream.audio_mirrors if audio in stream.audio_mirrors else ())

    def observe(self, position):
        """Re-arm only after sustained progress, never on the first restored frame."""
        previous, self.last_position = self.last_position, position
        if position is None or previous is None or not 0 < position - previous <= 2:
            self.advanced = 0.
            return
        self.advanced += position - previous
        if self.advanced >= 30:
            self.attempts = 0
            self.refreshed = False
