"""Attach a DASH audio track and recover its clock without replacing the video."""
from . import acceptance_trace


class DashAudioWatch:
    def __init__(self):
        self.add_request = None
        self.position = None
        self.pts = None
        self.stalled = 0
        self.reloading = False
        self.healthy = 0

    def attach(self, binding, player, warn):
        """Poll one mpv request at a time on the current file's playback tick."""
        if self.add_request is not None and not self.add_request.done():
            return
        # Verify the selected track even if mpv reported command success.
        tracks = player._prop('track-list', []) or []
        if any(t.get('type') == 'audio' and t.get('selected') for t in tracks):
            self.add_request = None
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

    def sample(self, player, position, duration, warn):
        previous, self.position = self.position, position
        if (position is None or previous is None or not 0 < position - previous <= 2
                or duration - position <= 5):
            self.stalled = 0
            return
        prop = player._prop
        pts = prop('audio-pts', None)
        if pts is not None and pts != self.pts:
            self.pts = pts
            self.stalled = 0
            if self.reloading:
                self.healthy += 1
                if self.healthy == 1:
                    acceptance_trace.record('dash_audio_resumed', position=position, audio_pts=pts)
                # A flaky server must not cause repeated reloads.
                if self.healthy >= 100:
                    self.reloading = False
            return
        if self.pts is None or prop('pause', False) or prop('paused-for-cache', False):
            self.stalled = 0
            return
        self.healthy = 0
        self.stalled += 1
        # Ten consecutive 300 ms ticks with moving video and no audio progress.
        if self.stalled == 10 and not self.reloading:
            tracks = prop('track-list', []) or []
            track = next((t for t in tracks if t.get('type') == 'audio'
                          and t.get('selected') and t.get('external')), None)
            if track is None:
                return
            self.reloading = True
            try:
                player.player.command_async('audio-reload', track['id'])
            except (AttributeError, RuntimeError, ValueError):
                warn('重新加载音轨失败，可刷新视频重试。')
                self.reloading = False
                return
            acceptance_trace.record('dash_audio_reload', position=position, audio_pts=pts)
        elif self.stalled == 40 and self.reloading:
            warn('独立音轨仍未恢复，可刷新视频重试。')
