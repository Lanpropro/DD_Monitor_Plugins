"""Attach a DASH audio track and recover its clock without replacing the video."""
from time import monotonic

from . import acceptance_trace
from .vod_headers import is_direct_url


class DashAudioWatch:
    def __init__(self):
        self.add_request = None
        self.position = None
        self.pts = None
        self.stalled = 0
        self.missing = 0
        self.reloading = False
        self.healthy = 0
        self.attempts = []
        self.limited_until = 0.
        self.serial = 0
        self.pending = {}  # candidate title -> (URL, mpv future)
        self.discard = {}  # late candidates from completed attempts
        self.retired = set()
        self.current_id = None
        self.retry_at = 0
        self.backup = None
        self.source = ''

    def attach(self, binding, player, warn):
        """Poll one mpv request at a time on the current file's playback tick."""
        if self.add_request is not None and not self.add_request.done():
            return
        # Verify the selected track even if mpv reported command success.
        tracks = player._prop('track-list', []) or []
        if any(t.get('type') == 'audio' and t.get('selected') for t in tracks):
            self.add_request = None
            self.source = binding.pending_audio
            binding.pending_audio = ''
            return
        if self.add_request is None:
            try:
                self.add_request = player.player.command_async(
                    'audio-add', binding.pending_audio, 'select')
                return
            except (AttributeError, RuntimeError, ValueError, OSError):
                # mpv errors can contain signed URLs. Record counts only.
                pass
        self.add_request = None
        binding.audio_attempts += 1
        backups = getattr(binding.stream, 'audio_backup_urls', ())
        if binding.audio_attempts >= 3:
            binding.pending_audio = ''
            acceptance_trace.record('dash_audio_unavailable', attempts=binding.audio_attempts)
            warn('视频音轨加载失败，请刷新视频重试。')
        elif binding.audio_attempts <= len(backups):
            binding.pending_audio = backups[binding.audio_attempts - 1]
        else:
            binding.pending_audio = binding.stream.audio_url

    @staticmethod
    def _tracks(player):
        return [t for t in player._prop('track-list', []) or []
                if t.get('type') == 'audio' and t.get('external')]

    def _prepare(self, player, url):
        # An async audio-reload or audio-add/select can steal selection long
        # after the old track has recovered. Stage unselected tracks instead.
        self.serial += 1
        title = f'WatchLater-{self.serial}'
        try:
            future = player.player.command_async('audio-add', url, 'auto', title)
        except (AttributeError, RuntimeError, ValueError, OSError):
            return
        self.pending[title] = (url, future)

    def _finish(self, player):
        self.reloading = False
        self.retry_at = 0
        self.backup = None
        self.discard.update(self.pending)
        self.pending.clear()
        self._cleanup(player)

    def _cleanup(self, player):
        # A late auto-add never switches tracks. Reap it on this session's tick.
        done = {name for name, (_, req) in self.discard.items() if req.done()}
        if not done and (self.reloading or not self.retired):
            return
        tracks = self._tracks(player)
        if not tracks:
            return
        for track in tracks:
            tid = track.get('id')
            replaced = not self.reloading and tid in self.retired
            if not track.get('selected') and (replaced or track.get('title') in done):
                try:
                    player.player.command_async('audio-remove', tid)
                except (AttributeError, RuntimeError, ValueError, OSError):
                    pass
        if not self.reloading:
            self.retired.clear()
        for name in done:
            del self.discard[name]

    def _recover(self, player, position, backups):
        # Take the track snapshot *after* the completion check. A worker can
        # finish while we are reading the list.
        completed = [title for title, (_, req) in self.pending.items() if req.done()]
        if self.reloading and not completed and not self.backup:
            return
        tracks = self._tracks(player)
        current = next((t.get('id') for t in tracks if t.get('selected')), None)
        if not self.reloading:
            if current is None:
                return
            now = monotonic()
            self.attempts = [at for at in self.attempts if now - at < 30]
            if len(self.attempts) >= 3:
                self.limited_until = self.attempts[0] + 30
                return
            self.attempts.append(now)
            self.reloading = True
            self.current_id = current
            self.backup = next((url for url in backups if is_direct_url(url)
                                and url != self.source), None)
            self._prepare(player, self.source)
            self.retry_at = self.stalled + 1
            acceptance_trace.record('dash_audio_reload', position=position)
            return
        if current != self.current_id:
            self._finish(player)
            return
        if self.stalled < self.retry_at:
            return
        for title in completed:
            url, _ = self.pending.pop(title)
            ready = next((t for t in tracks if t.get('title') == title and not t.get('selected')), None)
            if ready is None:
                continue
            try:
                player.player.command_async('set', 'aid', str(ready['id']))
            except (AttributeError, RuntimeError, ValueError, OSError):
                self.retired.add(ready['id'])
                continue
            # On a failed selection, discard the new track instead of the old one.
            self.retired.update((current, ready['id']))
            self.current_id = ready['id']
            self.source = url
            # Give the newly selected decoder time to produce its first PTS.
            self.retry_at = self.stalled + 3
            acceptance_trace.record('dash_audio_switch', position=position)
            return
        if self.backup:
            self._prepare(player, self.backup)
            self.backup = None
            acceptance_trace.record('dash_audio_backup', position=position)

    def sample(self, player, position, duration, warn, backups=()):
        previous, self.position = self.position, position
        if self.discard or (self.retired and not self.reloading):
            self._cleanup(player)
        prop = player._prop
        if (position is None or previous is None or not 0 < position - previous <= 2
                or duration - position <= 5 or prop('pause', False) or prop('paused-for-cache', False)):
            self.stalled = self.missing = self.healthy = 0
            if self.reloading:
                self._finish(player)
            return
        pts = prop('audio-pts', None)
        if pts is not None and pts != self.pts:
            advancing = self.pts is None or pts > self.pts
            self.pts = pts
            self.limited_until = 0.
            self.stalled = self.missing = 0
            if self.reloading:
                self.retry_at = 0
                self.healthy = self.healthy + 1 if advancing else 0
                if self.healthy >= 2:
                    self._finish(player)
                    acceptance_trace.record('dash_audio_resumed', position=position, audio_pts=pts)
            return
        if self.pts is None:
            return
        self.healthy = 0
        self.stalled += 1
        self.missing = self.missing + 1 if pts is None else 0
        if self.limited_until:
            if monotonic() < self.limited_until:
                if self.stalled == 40:
                    warn('独立音轨反复中断，稍后自动重试。')
                return
            # A continuous outage can outlast the rate limit.
            self.limited_until = 0.
            self.stalled = self.missing = 0
        elif self.stalled == 40 and self.reloading:
            self._finish(player)
            warn('独立音轨仍未恢复，可刷新视频重试。')
        elif self.stalled < 40 and (self.missing >= 2 or self.stalled >= 5):
            self._recover(player, position, backups)
