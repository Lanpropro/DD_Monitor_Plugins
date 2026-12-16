"""Manage per-room replay sessions without replacing any live input."""
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel
from ddm.plugins import Plugin
from ddm.ui import ToggleSwitch

if not __package__:
    __path__ = [str(Path(__file__).parent)]
    __spec__.submodule_search_locations = __path__
    __package__ = __spec__.parent

from .budget import FALLBACK_RATE, normal_duration
from .controls import DurationDialog, DurationOptions
from .export import export_snapshot
from .fullscreen import FullscreenQuality
from .picker import ReplayPicker
from .session import RoomReplay


class ReplaySettingsSignals(QObject):
    estimate_changed = Signal()
    duration_changed = Signal(int)


class MemoryReplay(Plugin):
    def __init__(self):
        super().__init__()
        self.duration = 0
        self.rate = 0
        self.fullscreen_auto = True
        self.adaptive_buffer = False
        self.selected_rooms = set()
        self.expanded = set()
        self.sessions = {}
        self._targets = {}
        self._budget_streams = 0
        self._working = False
        self.saving = False
        self._dialog = self._picker = self._portable = None
        self._fullscreen_quality = None
        self._settings_signals = ReplaySettingsSignals()
        self._export_results = SimpleQueue()
        self._resume_timer = QTimer()
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self._resume_capture)
        self._export_timer = QTimer(interval=120)
        self._export_timer.timeout.connect(self._poll_export)
        self._timer = QTimer(interval=100)
        self._timer.timeout.connect(self._tick)

    @property
    def stream_count(self):
        return len(self.sessions)

    def on_load(self, context):
        if not callable(getattr(context, 'begin_live_replay', None)) and callable(
                getattr(context, 'create_workspace_player', None)):
            from .portable import PortableContext
            self._portable = context = PortableContext(context)
        self.context = context
        self.duration = normal_duration(context.setting('duration_seconds', 0))
        self.fullscreen_auto = context.setting('fullscreen_auto', True) is not False
        self.adaptive_buffer = context.setting('adaptive_buffer', False) is True
        saved = context.setting('selected_rooms', None)
        if saved is None:
            saved = [context.setting('selected_room', '')]
        if isinstance(saved, list):
            self.selected_rooms = {room for room in saved if isinstance(room, str) and room}
        context.replace_wall_replay(self)
        if context.window is not None:
            self._fullscreen_quality = FullscreenQuality(context.window)
            self._picker = ReplayPicker(context.window, self)
        context.sync_wall_replay()

    def session_for(self, tile):
        return next((session for session in self.sessions.values() if session.tile is tile), None)

    def supports_tile(self, tile):
        session = self.session_for(tile)
        return (session is not None and session.active) or self.context.can_begin_tile_replay(tile)

    def is_selected(self, tile):
        return str(tile.room.get('room_id') or '') in self.selected_rooms

    def sync_capture(self, rooms, fullscreen_tile, _legacy_global_enabled):
        candidates = {room: tile for room, tile in rooms.items() if room in self.selected_rooms}
        active_rooms = set(self.selected_rooms)
        if self.fullscreen_auto and fullscreen_tile is not None:
            room = str(fullscreen_tile.room.get('room_id') or '')
            if room:
                candidates[room] = fullscreen_tile
                active_rooms.add(room)
        self.expanded.intersection_update(active_rooms)
        self._targets = candidates
        for room, session in tuple(self.sessions.items()):
            if (tile := self._targets.get(room)) is None:
                session.close()
            else:
                session.retarget(tile)
        if any(room not in self.sessions and tile.room.get('live') and self.supports_tile(tile)
               for room, tile in candidates.items()):
            if not self._resume_timer.isActive():
                self._resume_timer.start(0)
        else:
            self._resume_timer.stop()

    def _resume_capture(self):
        if not self._targets:
            return
        self._working = True
        try:
            created = []
            for room, tile in self._targets.items():
                if room in self.sessions or not tile.room.get('live') or not self.supports_tile(tile):
                    continue
                try:
                    session = self.sessions[room] = RoomReplay(self, room, tile)
                except (OSError, RuntimeError, ValueError) as error:
                    self.context.notify(f'无法开启内存回放：{error}', rooms=(tile.room,), kind='warning')
                else:
                    created.append(session)
            self._apply_budget(len(self.sessions))
            for session in created:
                session.tick()
        finally:
            self._working = False
        if self.sessions and not self._timer.isActive():
            self._timer.start()
        self._update_estimate()

    def _apply_budget(self, streams, *, duration_changed=False):
        if streams == self._budget_streams and not duration_changed:
            return
        self._budget_streams = streams
        for session in self.sessions.values():
            session.update_budget(streams)

    def discard(self, session):
        if self.sessions.get(session.room_id) is not session:
            return
        self.sessions.pop(session.room_id)
        if not self._working:
            self._apply_budget(len(self.sessions))
            self._update_estimate()
        if not self.sessions:
            self._timer.stop()

    def _tick(self):
        for session in tuple(self.sessions.values()):
            session.tick()
        rates = [session.rate for session in self.sessions.values() if session.rate]
        if rates:
            rate = round((sum(rates) + (len(self.sessions) - len(rates)) * FALLBACK_RATE) / len(self.sessions))
            if not self.rate or abs(self.rate - rate) >= self.rate * .10:
                self._update_estimate(rate)

    def _update_estimate(self, rate=None):
        if rate is not None or not self.sessions:
            self.rate = rate or 0
        self._settings_signals.estimate_changed.emit()

    def tile_actions(self, tile):
        if self.supports_tile(tile):
            return [('内存回放时长…', self.settings)]
        return []

    def duration_options(self, parent):
        options = DurationOptions(self, parent)
        self._settings_signals.estimate_changed.connect(options.refresh)
        return options

    def recording_settings_view(self, page, controls):
        """Replace only the replay card in the host's recording settings page."""
        card = page.sections.section('replay')
        card.findChild(QLabel, 'SettingsSectionTitle').setText('更好的即时回放')
        grid = card.grid
        while grid.count():
            widget = grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
        switch = ToggleSwitch('全屏自动临时缓存当前直播间', card)
        switch.setChecked(self.fullscreen_auto)
        switch.toggled.connect(self.set_fullscreen_auto)
        page._field(grid, 0, '全屏自动临时缓存当前直播间', switch)
        adaptive = ToggleSwitch('卡顿时自适应直播缓冲', card)
        adaptive.setChecked(self.adaptive_buffer)
        adaptive.toggled.connect(self.set_adaptive_buffer)
        page._field(grid, 1, '卡顿时自适应直播缓冲', adaptive)
        options = self.duration_options(card)
        self._settings_signals.duration_changed.connect(options.sync_duration)
        options.duration_edited.connect(lambda: self.apply_options(options))
        grid.addWidget(options, 2, 0, 1, 3)
        hint = QLabel('回放使用内存缓存。在侧栏「直播回放」多选需要持续缓存的直播间。'
                      '全屏临时缓存会在退出全屏时清空。'
                      '自适应缓冲会在缓存中的直播发生卡顿时增加少量直播延迟。', card,
                      objectName='SettingsHint', wordWrap=True)
        grid.addWidget(hint, 3, 0, 1, 3)
        page.sections.refresh_section('replay')
        return None

    def set_fullscreen_auto(self, enabled):
        if self.fullscreen_auto != enabled:
            self.fullscreen_auto = enabled
            self.context.set_setting('fullscreen_auto', enabled)
            self.context.sync_wall_replay()

    def set_adaptive_buffer(self, enabled):
        if self.adaptive_buffer != enabled:
            self.adaptive_buffer = enabled
            self.context.set_setting('adaptive_buffer', enabled)
            if not enabled:
                for session in self.sessions.values():
                    session.disable_adaptive_buffer()

    def apply_options(self, options):
        self.set_duration(options.duration())

    def apply_selection(self, tile, options):
        # Compatibility with the host's original single-room provider contract.
        room = str(tile.room.get('room_id') or '') if tile is not None else ''
        self.apply_rooms([room] if room else [], options)

    def apply_rooms(self, rooms, options):
        selected = set(rooms)
        if self.selected_rooms != selected:
            self.selected_rooms = selected
            self.context.set_setting('selected_rooms', sorted(selected))
        self.apply_options(options)
        self.context.sync_wall_replay()

    def toggle_review(self, tile):
        session = self.session_for(tile)
        if session is not None and session.active:
            session.toggle_review()

    def on_unload(self):
        self._resume_timer.stop()
        self._export_timer.stop()
        self._timer.stop()
        self._targets.clear()
        if self._picker is not None:
            self._picker.close()
            self._picker = None
        for session in tuple(self.sessions.values()):
            session.close()
        if self._dialog is not None:
            self._dialog.reject()
        if self._fullscreen_quality is not None:
            self._fullscreen_quality.close()
            self._fullscreen_quality = None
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
        self.context.set_setting('duration_seconds', duration)
        self._apply_budget(len(self.sessions), duration_changed=True)
        self._settings_signals.duration_changed.emit(duration)

    def _set_saving(self, saving):
        self.saving = saving
        for session in self.sessions.values():
            if session.view is not None:
                session.view.set_save_state(saving)

    def save_replay(self, session):
        if self.saving or not session.active or session.capture is None:
            return
        context, room = self.context, dict(session.tile.room)
        settings = context.window.settings
        directory = str(settings.get('recording_dir') or '').strip()
        name = str(room.get('uname') or room.get('room_id') or '直播')
        if not directory:
            context.notify('请先在「录制与即时回放」中设置录像保存目录', rooms=(room,), kind='warning')
            return
        try:
            threshold = max(0, int(settings.get('recording_min_free_mb', 2048))) * 1024 ** 2
            snapshot = session.capture.buffer.begin_export()
        except (RuntimeError, TypeError, ValueError) as error:
            context.notify(str(error), rooms=(room,), kind='warning')
            return
        self._set_saving(True)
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
        self._set_saving(False)
        message = f'即时回放已保存：{path.name}' if path is not None else f'即时回放保存失败：{error}'
        self.context.notify(message, rooms=(room,), kind='info' if path is not None else 'warning')


plugin = MemoryReplay()
