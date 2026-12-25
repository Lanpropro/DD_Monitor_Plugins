"""Attach a DASH audio track and recover its clock without replacing the video."""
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
        self.reload_request = None
        self.retry_at = 0
        self.replaced_id = None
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

    def sample(self, player, position, duration, warn, backups=()):
        previous, self.position = self.position, position
        if (position is None or previous is None or not 0 < position - previous <= 2
                or duration - position <= 5):
            self.stalled = self.missing = 0
            return
        prop = player._prop
        pts = prop('audio-pts', None)
        if pts is not None and pts != self.pts:
            self.pts = pts
            self.stalled = self.missing = 0
            if self.replaced_id is not None:
                tracks = prop('track-list', []) or []
                if any(t.get('type') == 'audio' and t.get('external') and t.get('selected')
                       and t.get('id') != self.replaced_id for t in tracks):
                    try:
                        player.player.command_async('audio-remove', self.replaced_id)
                    except (AttributeError, RuntimeError, ValueError):
                        pass
                    self.replaced_id = None
            if self.reloading:
                self.retry_at = 0
                self.healthy += 1
                if self.healthy == 1:
                    acceptance_trace.record('dash_audio_resumed', position=position, audio_pts=pts)
                # A flaky server must not cause repeated reloads.
                if self.healthy >= 100:
                    self.reloading = False
                    self.replaced_id = None
            return
        if self.pts is None or prop('pause', False) or prop('paused-for-cache', False):
            self.stalled = self.missing = 0
            return
        self.healthy = 0
        self.stalled += 1
        self.missing = self.missing + 1 if pts is None else 0
        # A missing clock is stronger evidence than a temporarily repeated PTS.
        if (self.stalled == 10 or self.missing == 2) and not self.reloading:
            tracks = prop('track-list', []) or []
            track = next((t for t in tracks if t.get('type') == 'audio'
                          and t.get('selected') and t.get('external')), None)
            if track is None:
                return
            self.reloading = True
            try:
                self.reload_request = player.player.command_async('audio-reload', track['id'])
                self.retry_at = self.stalled + 4
            except (AttributeError, RuntimeError, ValueError):
                warn('重新加载音轨失败，可刷新视频重试。')
                self.reloading = False
                return
            acceptance_trace.record('dash_audio_reload', position=position, audio_pts=pts)
        elif self.retry_at and self.stalled >= self.retry_at and self.stalled < 40:
            if self.reload_request is not None and not self.reload_request.done():
                return
            self.retry_at = 0
            tracks = prop('track-list', []) or []
            track = next((t for t in tracks if t.get('type') == 'audio' and t.get('selected')), None)
            if track and not track.get('external'):
                return
            alternate = next((url for url in backups if is_direct_url(url) and url != self.source), None)
            if alternate:
                try:
                    player.player.command_async('audio-add', alternate, 'select')
                except (AttributeError, RuntimeError, ValueError):
                    return
                self.replaced_id = track.get('id') if track else None
                self.source = alternate
                acceptance_trace.record('dash_audio_backup', position=position)
        elif self.stalled == 40 and self.reloading:
            warn('独立音轨仍未恢复，可刷新视频重试。')
