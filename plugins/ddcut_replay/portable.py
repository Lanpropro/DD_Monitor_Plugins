"""Use CE 1.1.1's live player and existing replay controls from an installed ZIP."""
from collections import ChainMap
from contextlib import ExitStack
import ctypes
from functools import wraps
import os
import subprocess
from threading import Lock
from urllib.parse import urlsplit

from .portable_playback import PortablePlayback, replace_instance


class PortableContext:
    def __init__(self, context):
        self.context = context
        self.hooks = ExitStack()
        self.plugin = None
        self._job_lock = Lock()

    def __getattr__(self, name):
        return getattr(self.context, name)

    def replace_wall_replay(self, plugin):
        self.plugin = plugin
        host = self.window
        if host is None:
            return  # A separate settings process can construct the plugin too.
        replay = host.wall_replay
        replay.shutdown()
        try:
            replace_instance(self.hooks, host, '_upgrade_fullscreen_quality', lambda _tile: False)
            replace_instance(self.hooks, host.capture_control, 'replay_enabled', lambda: False)
            # Disable the old rolling output even while a full recording is running.
            recorder = host.recorder
            replace_instance(self.hooks, recorder, 'settings',
                             ChainMap({'recording_replay_enabled': False}, recorder.settings))
            host._drop_pure_caches()
            self._sync_after(host.capture_control, 'sync_replay_scope')
            self._sync_after(host.fullscreen_control, 'on_fullscreen')
            self._sync_after(host.fullscreen_control, 'exit_fullscreen')
            replace_instance(self.hooks, replay, 'sync', self.sync_buttons)
            replace_instance(self.hooks, replay, 'configure', lambda *_a, **_kw: None)
            replace_instance(self.hooks, replay, 'is_selected', self._active_tile)
            replace_instance(self.hooks, replay, 'toggle_review', plugin.toggle_review)
            original_pause = host.stream_playback.on_pause_toggled

            @wraps(original_pause)
            def pause(room):
                tile = host._sender_tile() or host._tile_of(str(room.get('room_id')))
                session = plugin.session_for(tile)
                if session is None or not session.active or not session.lease.toggle_pause():
                    original_pause(room)

            replace_instance(self.hooks, host.stream_playback, 'on_pause_toggled', pause)
        except BaseException:
            self.hooks.close()
            raise

    def _sync_after(self, owner, name):
        original = getattr(owner, name)

        @wraps(original)
        def sync_after(*args, **kwargs):
            result = original(*args, **kwargs)
            self.sync_wall_replay()
            return result

        replace_instance(self.hooks, owner, name, sync_after)

    def close(self):
        host = self.window
        self.hooks.close()
        if host is not None:
            host.wall_replay._sync_buttons(())
            if not host._closing:
                host._sync_replay_scope()

    def _active_tile(self, tile):
        session = self.plugin.session_for(tile)
        return session is not None and session.active

    def _rooms(self):
        return self.window.wall_replay._wall_rooms()

    def sync_wall_replay(self):
        host = self.window
        if host is not None and not host._closing:
            self.plugin.sync_capture(self._rooms(), host._fullscreen_tile,
                                     bool(host.settings.get('recording_replay_enabled', True)))

    def sync_buttons(self):
        active = [session for session in self.plugin.sessions.values() if session.active]
        self.window.wall_replay._sync_buttons(session.tile for session in active)
        for session in active:
            button = session.tile.replay_button
            opened = session.lease.controls is not None
            text = '关闭回放时间轴' if opened else '回看这路直播'
            button.setChecked(opened)
            button.setToolTip(text)
            button.setAccessibleName(text)

    def can_begin_tile_replay(self, tile):
        host = self.window
        player = host.players.get(tile) if host is not None else None
        url = tile.stream_url
        return (player is not None and player.player is not None and not player._released
                and player._play_request is not None and player._play_request[0] == url
                and player.caption_playback is None and player._hls_proxy is None
                and tile.stream_codec in ('', 'avc', 'hevc', 'h264', 'h265')
                and urlsplit(url).scheme in ('http', 'https'))

    def begin_live_replay(self, tile, detached):
        if not self.can_begin_tile_replay(tile):
            raise RuntimeError('当前直播源不支持内存回放')
        return PortablePlayback(self, tile, self.window.players[tile], detached)

    def start_ffmpeg(self, args, *, stdout):
        from ddm import recording_process

        executable = self.ffmpeg_executable()
        if not executable:
            raise RuntimeError('找不到 FFmpeg')
        with self._job_lock:
            job = recording_process._ensure_job() if os.name == 'nt' else None
        if os.name == 'nt' and not job:
            raise RuntimeError('无法创建 FFmpeg 所需的主进程作业对象')
        child = subprocess.Popen([executable, *args], stdin=subprocess.DEVNULL, stdout=stdout,
                                 stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if job and not recording_process._kernel32.AssignProcessToJobObject(
                ctypes.c_void_p(job), ctypes.c_void_p(int(child._handle))):
            try:
                child.kill()
                child.wait()
            finally:
                if child.stdout is not None:
                    child.stdout.close()
            raise RuntimeError('无法将 FFmpeg 绑定到主进程，采集已停止')
        return child
