"""Single-tile memory replay without replacing the live player's input."""
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel, QMessageBox
from ddm.plugins import Plugin

if not __package__:
    __path__ = [str(Path(__file__).parent)]
    __spec__.submodule_search_locations = __path__
    __package__ = __spec__.parent

from .budget import normal_duration
from .capture import Capture
from .controls import DurationDialog, DurationOptions, ReplayControls
from .export import export_snapshot


class ReplaySettingsSignals(QObject):
    estimate_changed = Signal()
    duration_changed = Signal(int)


class MemoryReplay(Plugin):
    def __init__(self):
        super().__init__()
        self.duration = 0
        self.rate = 0
        self.lease = None
        self.capture = None
        self.view = None
        self._selected_room = ''
        self._target_room = ''
        self._expanded = False
        self._resume_tile = None
        self._resume_timer = QTimer()
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self._resume_capture)
        self._dialog = None
        self._portable = None
        self._pending = None
        self._window = None
        self._history_url = ''
        self._next_seek = 0
        self._pending_since = 0
        self._settings_signals = ReplaySettingsSignals()
        self._export_results = SimpleQueue()
        self._saving = False
        self._export_timer = QTimer()
        self._export_timer.setInterval(120)
        self._export_timer.timeout.connect(self._poll_export)
        self._timer = QTimer()
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    def on_load(self, context):
        if not callable(getattr(context, 'begin_live_replay', None)) and callable(
                getattr(context, 'create_workspace_player', None)):
            from .portable import PortableContext
            self._portable = context = PortableContext(context)
        self.context = context
        self.duration = normal_duration(context.setting('duration_seconds', 0))
        saved_room = context.setting('selected_room', '')
        self._selected_room = saved_room if isinstance(saved_room, str) else ''
        required = ('begin_live_replay', 'can_begin_tile_replay', 'replace_wall_replay',
                    'start_ffmpeg', 'sync_wall_replay')
        if not all(callable(getattr(context, name, None)) for name in required):
            raise RuntimeError('请使用带内存回放宿主接口的 DD监控室CE 开发版')
        context.replace_wall_replay(self)
        context.sync_wall_replay()

    def supports_tile(self, tile):
        lease = self.lease
        return (lease is not None and lease.tile is tile and lease.active
                or self.context.can_begin_tile_replay(tile))

    def is_selected(self, tile):
        return bool(self._selected_room and self._selected_room == str(tile.room.get('room_id') or ''))

    def sync_capture(self, rooms, fullscreen_tile, global_enabled):
        tile = fullscreen_tile
        if tile is None and global_enabled:
            # Keep the current fullscreen capture when returning to the wall.
            tile = rooms.get(self._target_room)
            if tile is None or not self.supports_tile(tile):
                tile = rooms.get(self._selected_room)
        room_id = str(tile.room.get('room_id') or '') if tile is not None else ''
        if room_id != self._target_room and (self.lease is None or self.lease.tile is not tile):
            self._expanded = False
        self._target_room = room_id
        self._resume_timer.stop()
        self._resume_tile = None
        if self.lease is not None and (self.lease.tile is not tile or not self.lease.active):
            self._stop()
        if tile is not None and room_id and self.lease is None and tile.room.get('live') and self.supports_tile(tile):
            self._resume_tile = tile
            self._resume_timer.start(0)

    def _resume_capture(self, *, interactive=False):
        tile, self._resume_tile = self._resume_tile, None
        if (tile is not None and self.lease is None and tile.room.get('live')
                and str(tile.room.get('room_id') or '') == self._target_room and self.supports_tile(tile)):
            self._start(tile, interactive=interactive)

    def tile_actions(self, tile):
        if (self.lease is not None and self.lease.tile is tile) or (
                tile.room and tile.room.get('live') and self.supports_tile(tile)):
            return [('内存回放时长…', self.settings)]
        return []

    def duration_options(self, parent):
        options = DurationOptions(self, parent)
        self._settings_signals.estimate_changed.connect(options.refresh)
        return options

    def recording_settings_view(self, page, controls):
        """Replace only the replay card in the host's recording settings page."""
        card = page.sections.section('replay')
        card.findChild(QLabel, 'SettingsSectionTitle').setText('插件即时回放')
        grid = card.grid
        switch = controls['replay_enabled']
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not switch:
                widget.hide()
        switch.setEnabled(True)
        switch.setToolTip('关闭后仅在全屏缓存，退出全屏自动清空。')
        page._field(grid, 0, '窗口模式启用即时回放', switch)
        options = self.duration_options(card)
        self._settings_signals.duration_changed.connect(options.sync_duration)
        options.options.currentIndexChanged.connect(lambda _index: self.apply_options(options))
        grid.addWidget(options, 1, 0, 1, 3)
        hint = QLabel('关闭后仅在全屏缓存。回放文件保存到上方的录像目录。', card,
                      objectName='SettingsHint', wordWrap=True)
        grid.addWidget(hint, 2, 0, 1, 3)
        page.sections.refresh_section('replay')
        return None

    def apply_options(self, options):
        self.set_duration(options.duration())

    def apply_selection(self, tile, options):
        self.apply_options(options)
        room_id = str(tile.room.get('room_id') or '') if tile is not None else ''
        if self._selected_room != room_id:
            self._selected_room = room_id
            self.context.set_setting('selected_room', room_id)
        if self._target_room != room_id:
            self._target_room = ''
        self.context.sync_wall_replay()
        if tile is not None and self._resume_tile is tile:
            self._resume_timer.stop()
            self._resume_capture(interactive=True)

    def toggle_review(self, tile):
        lease = self.lease
        if lease is None or lease.tile is not tile or not lease.active:
            return
        if self.view is not None:
            self._expanded = False
            self.go_live()
            self.view = None
            lease.detach_controls()
            return
        self._expanded = True
        self._open_timeline()
        self._tick()

    def _open_timeline(self):
        self.view = ReplayControls(self)
        self.lease.attach_controls(self.view)

    def _start(self, tile, *, interactive):
        capture = None
        lease = None
        try:
            executable = self.context.ffmpeg_executable()
            if not executable:
                raise RuntimeError('找不到 FFmpeg')
            lease = self.context.begin_live_replay(tile, self._detached)
            capture = Capture(self.duration)
            self.lease, self.capture = lease, capture
            lease.record(capture.start_from_player(self.context.start_ffmpeg))
            if self._expanded:
                self._open_timeline()
            self._timer.start()
        except (OSError, RuntimeError, ValueError) as error:
            if lease is not None:
                lease.close()
            if capture is not None:
                capture.close()
            if interactive:
                QMessageBox.warning(self.context.window, '内存即时回放', str(error))
            else:
                self.context.log(f'无法开启内存即时回放：{type(error).__name__}')

    def _stop(self):
        if self.lease is not None:
            self.lease.close()

    def _detached(self):
        self._timer.stop()
        capture, self.capture = self.capture, None
        self.lease = self.view = None
        self._window = self._pending = None
        self._history_url = ''
        self._next_seek = 0
        self.rate = 0
        if capture is not None:
            capture.close()
        self._settings_signals.estimate_changed.emit()

    def on_unload(self):
        self._resume_timer.stop()
        self._export_timer.stop()
        self._resume_tile = None
        self._stop()
        if self._dialog is not None:
            self._dialog.reject()
        if self._portable is not None:
            self._portable.close()
            self._portable = None

    def settings(self):
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = self._dialog = DurationDialog(self, self.context.window)
        self._settings_signals.estimate_changed.connect(dialog.duration_options.refresh)
        dialog.finished.connect(self._close_settings)
        dialog.show()

    def _close_settings(self):
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            dialog.deleteLater()

    def set_duration(self, value):
        duration = normal_duration(value)
        if duration == self.duration:
            return
        self.duration = duration
        self.context.set_setting('duration_seconds', self.duration)
        if self.capture is not None:
            self.capture.buffer.set_duration(self.duration)
        self._settings_signals.duration_changed.emit(duration)

    def save_replay(self):
        if self._saving or self.capture is None or self.lease is None:
            return
        context, room = self.context, dict(self.lease.tile.room)
        settings = context.window.settings
        directory = str(settings.get('recording_dir') or '').strip()
        name = str(room.get('uname') or room.get('room_id') or '直播')
        if not directory:
            context.notify('请先在「录制与即时回放」中设置录像保存目录', rooms=(room,), kind='warning')
            return
        try:
            threshold = max(0, int(settings.get('recording_min_free_mb', 2048))) * 1024 ** 2
            snapshot = self.capture.buffer.begin_export()
        except (RuntimeError, TypeError, ValueError) as error:
            context.notify(str(error), rooms=(room,), kind='warning')
            return
        self._saving = True
        if self.view is not None:
            self.view.set_save_state(True)
        format = settings.get('recording_format', 'mp4')
        results = self._export_results

        def save():
            try:
                path = export_snapshot(snapshot, context.start_ffmpeg, directory, name, format, threshold)
            except (OSError, RuntimeError, ValueError) as error:
                results.put((room, None, str(error)))
            else:
                results.put((room, path, ''))

        try:
            Thread(target=save, name='ddcut-export', daemon=True).start()
        except RuntimeError as error:
            snapshot.close()
            results.put((room, None, str(error)))
        self._export_timer.start()

    def _poll_export(self):
        try:
            room, path, error = self._export_results.get_nowait()
        except Empty:
            return
        self._export_timer.stop()
        self._saving = False
        if self.view is not None:
            self.view.set_save_state(False)
        message = f'即时回放已保存：{path.name}' if path is not None else f'即时回放保存失败：{error}'
        self.context.notify(message, rooms=(room,), kind='info' if path is not None else 'warning')

    def drag(self, milliseconds):
        self._schedule(milliseconds / 1000, False)

    def seek(self, milliseconds):
        self._schedule(milliseconds / 1000, True)

    def _schedule(self, seconds, exact, *, refresh=False):
        self._pending = (seconds, exact, refresh)
        self._pending_since = time.monotonic()
        if exact:
            self._next_seek = 0

    def go_live(self):
        was_in_history = self._window is not None
        self._pending = self._window = None
        self._history_url = ''
        if was_in_history and self.lease is not None and self.capture is not None:
            self.lease.return_live()
            self.capture.clear_history()

    def _load_history(self, parts):
        url, duration = self.capture.snapshot(parts)
        self._window = (parts[0][1], parts[0][1] + duration)
        self._history_url = url
        self.lease.play(url)
        self.lease.pause(True)

    def _apply_seek(self, parts, now):
        if self._pending is None or now < self._next_seek:
            return
        target, exact, refresh = self._pending
        start, end = parts[0][1], parts[-1][2]
        if exact and target >= end - .002:
            self.go_live()
            return
        target = min(max(target, start), end - .10)
        if (refresh or self._window is None or not (self._window[0] <= target < self._window[1] - .05)
                or self.capture.history_missed(self._history_url)):
            self._pending = (target, exact, False)
            self._load_history(parts)
        relative = max(0, min(target - self._window[0], self._window[1] - self._window[0] - .10))
        if self.lease.seek(relative, exact=exact):
            self.lease.pause(not exact)
            self._pending = None
            self._next_seek = now + .10
        elif now - self._pending_since > 8:
            self.go_live()

    def _tick(self):
        if self.lease is None or self.capture is None:
            return
        if not self.lease.active:
            self._stop()
            return
        if self.capture.ended:
            self.lease.notice('内存回放采集已结束，正在恢复直播')
            self._stop()
            return
        parts, rate, _ = self.capture.buffer.history()
        if rate and (not self.rate or abs(self.rate - rate) >= self.rate * .10):
            self.rate = rate
            self._settings_signals.estimate_changed.emit()
        if not parts or self.view is None:
            return
        now = time.monotonic()
        try:
            self._apply_seek(parts, now)
            window = self._window
            end = parts[-1][2]
            position = end
            if window is not None:
                timing = self.lease.position()
                elapsed = timing[0] if timing else None
                position = window[0] + (elapsed or 0)
                if self._pending is None and not self.view.timeline.isSliderDown() and not self.lease.paused:
                    if self.capture.history_missed(self._history_url):
                        self._schedule(max(position, parts[0][1]), True, refresh=True)
                    elif elapsed is not None and position >= window[1] - .25:
                        if end - window[1] > 3:
                            self._schedule(position, True, refresh=True)
                        else:
                            self.go_live()
            if self.view is not None:
                self.view.update_window(round(parts[0][1] * 1000), round(end * 1000),
                                        round(position * 1000), self._window is not None, saving=self._saving)
        except (OSError, RuntimeError, ValueError):
            if self.lease is not None:
                self.lease.notice('内存回放连接已中断，正在恢复直播')
            self._stop()


plugin = MemoryReplay()
