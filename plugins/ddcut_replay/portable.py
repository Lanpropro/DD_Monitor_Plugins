"""Use CE 1.1.1's live player and existing replay controls from an installed ZIP."""
from collections import ChainMap
from contextlib import ExitStack
import ctypes
from functools import wraps
import os
import subprocess
from urllib.parse import urlsplit

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout

from ddm.toolbar_panel import ToolbarPanel
from ddm.wall_replay_dialog import ReplaySelection, ReplayWallPreview

from .portable_playback import PortablePlayback, replace_instance


class PortableContext:
    def __init__(self, context):
        self.context = context
        self.hooks = ExitStack()
        self.plugin = None
        self.panel_dialog = None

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
                lease = plugin.lease
                if lease is None or lease.tile is not tile or not lease.toggle_pause():
                    original_pause(room)

            replace_instance(self.hooks, host.stream_playback, 'on_pause_toggled', pause)
            signal = host.sidebar.replayRequested
            original_choose = replay.choose
            signal.disconnect(original_choose)
            self.hooks.callback(signal.connect, original_choose)
            choose = self.choose
            signal.connect(choose)
            self.hooks.callback(signal.disconnect, choose)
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
        if self.panel_dialog is not None:
            self.panel_dialog.reject()
        self.hooks.close()
        if host is not None:
            host.wall_replay._sync_buttons(())
            if not host._closing:
                host._sync_replay_scope()

    def _active_tile(self, tile):
        lease = self.plugin.lease
        return lease is not None and lease.tile is tile and lease.active

    def _rooms(self):
        return self.window.wall_replay._wall_rooms()

    def sync_wall_replay(self):
        host = self.window
        if host is not None and not host._closing:
            self.plugin.sync_capture(self._rooms(), host._fullscreen_tile,
                                     bool(host.settings.get('recording_replay_enabled', True)))

    def sync_buttons(self):
        cache = self.plugin.lease
        active = cache is not None and cache.active
        self.window.wall_replay._sync_buttons((cache.tile,) if active else ())
        if active:
            button = cache.tile.replay_button
            text = '关闭回放时间轴' if cache.controls is not None else '回看这路直播'
            button.setChecked(cache.controls is not None)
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
        if not self.can_begin_tile_replay(tile) or self.plugin.lease is not None:
            raise RuntimeError('当前直播源不支持单路内存回放')
        return PortablePlayback(self, tile, self.window.players[tile], detached)

    def start_ffmpeg(self, args, *, stdout):
        from ddm import recording_process

        executable = self.ffmpeg_executable()
        if not executable:
            raise RuntimeError('找不到 FFmpeg')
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

    def choose(self):
        if self.panel_dialog is not None:
            self.panel_dialog.reject()
            return
        host = self.window
        sidebar = host.sidebar
        if not sidebar.replay_button.isVisible():
            return
        rooms = self._rooms()
        choices = {key: tile for key, tile in rooms.items()
                   if self.plugin.is_selected(tile) or (tile.room.get('live') and self.plugin.supports_tile(tile))}
        dialog = self.panel_dialog = PortableSelection(host, choices, self.plugin)

        def finished(result):
            self.panel_dialog = None
            dialog.deleteLater()
            if result == QDialog.Accepted:
                room = next((key for key, button in dialog.checks.items() if button.isChecked()), '')
                if not room and not dialog.initial_selection:
                    self.plugin.apply_options(dialog.options)
                else:
                    self.plugin.apply_selection(self._rooms().get(room), dialog.options)

        dialog.finished.connect(finished)
        size = host.wall_replay.picker_size
        panel = ToolbarPanel(dialog, host, sidebar.replay_button, below=sidebar.side == 'top',
                             preferred_size=QSize(*size) if size else QSize(424, 420),
                             remember_size=host.wall_replay._remember_picker_size)
        if panel.attach():
            dialog.show()
            dialog.activateWindow()
        else:
            dialog.reject()


class PortableSelection(QDialog):
    """Use the native wall picker without constructing its disk-caching controls."""
    def __init__(self, host, choices, plugin):
        super().__init__(host)
        self.setWindowTitle('直播回放')
        layout = QVBoxLayout(self)
        hint = QLabel('选择要记住回放开关的直播间。总开关关闭时仅在全屏缓存。', self)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.preview = ReplayWallPreview(self)
        self.checks = {}
        selected = {key for key, tile in choices.items() if plugin.is_selected(tile)}
        faces = {str(item.room.get('room_id')): item.thumb.face_pixmap() for item in host.sidebar.items()}
        ReplaySelection._add_wall_cells(self, host.wall, choices, selected, faces)
        self.initial_selection = selected
        if self.preview.cells:
            layout.addWidget(self.preview)
        for key, tile in choices.items():
            if key in self.checks:
                continue
            button = QPushButton(str(tile.room.get('uname') or key), self, checkable=True)
            button.setChecked(key in selected)
            self.checks[key] = button
            layout.addWidget(button)
        if not choices:
            layout.addWidget(QLabel('当前画面墙没有可缓存的直播', self))
        for button in self.checks.values():
            button.toggled.connect(lambda checked, selected=button: self._select_only(selected) if checked else None)
        self.options = plugin.duration_options(self)
        layout.addWidget(self.options)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText('确认')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _select_only(self, selected):
        for button in self.checks.values():
            if button is not selected:
                button.setChecked(False)
