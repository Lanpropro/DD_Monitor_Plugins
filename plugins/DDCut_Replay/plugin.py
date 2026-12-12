"""DDCut Replay entry point for the host's single-file loader."""
import json
import os
import sys
from weakref import WeakSet
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QMessageBox, QStyle, QToolBar, QToolButton

from ddm import config
from ddm import plugins as api
from ddm.online import version_key
from ddm.version import VERSION as APP_VERSION

_minimum_app_version = json.loads(Path(__file__).with_name('plugin.json').read_text(encoding='utf-8'))['min_app_version']
if version_key(APP_VERSION) < version_key(_minimum_app_version):
    raise RuntimeError(f'此插件需要本体 {_minimum_app_version} 或更高版本')

__path__ = [os.path.dirname(__file__)]
__package__ = __name__

from .media import TaskHub
from .preview_server import ArchiveServer
from .recorder import ReplayRecordingSession
from .shortcut_bindings import sequence, set_entry_shortcut
from .workspace import Workspace


class DDCutReplay(api.Plugin):
    name = '录制与切片'
    version = '0.1.3'

    def __init__(self):
        super().__init__()
        self.service = self.hub = self.workspace = self.toolbar = self.timer = None
        self.entry = self.action = None
        self.preview_server = None
        self._ticks = 0
        self.capture_mode = 'original'
        self.inputs = None
        self.links = None
        self.settings_panels = WeakSet()
        self.backends = None
        self.live_marker_controls = None
        self.workspace_mcp = None

    def on_load(self, context):
        self.context = context
        if context.window is None:
            return
        self.service = getattr(context, 'recording', None)
        if self.service is not None and self.service.api_version != 1:
            self.service = None
        action = self.action = QAction('录制切片', context.window)
        action.setCheckable(True)
        glyph = QPixmap(36, 36)
        glyph.setDevicePixelRatio(2)
        glyph.fill(Qt.transparent)
        painter = QPainter(glyph)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#dde3eb'), 1.5))
        painter.drawEllipse(2, 11, 4, 4)
        painter.drawEllipse(11, 11, 4, 4)
        painter.drawLine(5, 12, 13, 3)
        painter.drawLine(12, 12, 4, 3)
        painter.end()
        action.setIcon(QIcon(glyph))
        set_entry_shortcut(action, sequence({}, 'open'))
        action.setShortcutContext(Qt.ApplicationShortcut)
        action.triggered.connect(self.toggle)
        context.window.addAction(action)
        entry = QToolButton(context.window)
        entry.setDefaultAction(action)
        entry.setAccessibleName('录制切片')
        register = getattr(context, 'register_workspace_control', None)
        if register is not None and register('entry', entry, priority=10):
            self.entry = entry
        else:
            entry.deleteLater()
            action.setIcon(context.window.style().standardIcon(QStyle.SP_DialogSaveButton))
            self.toolbar = QToolBar('录制与切片', context.window)
            self.toolbar.setObjectName('DDCutReplayToolbar')
            self.toolbar.setMovable(False)
            self.toolbar.addAction(action)
            context.window.addToolBar(self.toolbar)
        if self.service is not None:
            self.preview_server = ArchiveServer()
            self.hub = TaskHub(Path(config.data_root()) / 'ddcut_replay')
            register_control = getattr(context, 'register_tile_control', None)
            if register_control is not None:
                from .live_marker_control import LiveMarkerControls
                self.live_marker_controls = LiveMarkerControls(
                    self.hub.preferences, self.live_markers_enabled(), notify=context.notify)
                register_control('live-marker', self.live_marker_controls.make_control)
            set_entry_shortcut(action, sequence(self.hub.preferences, 'open'))
            from .rtmp_inputs import RtmpInputs, InputRecordingService
            self.inputs = RtmpInputs(self.service,self.hub)
            self.service = InputRecordingService(self.service,self.inputs)
            from .deep_links import DeepLinks
            self.links = DeepLinks(self)
            from .dual_recorder import configured_backends
            self.backends = configured_backends(self.clip_options(), self.live_marker_controls)
            if self.takes_over_recording_settings():
                try:
                    self.context.set_recording_settings_managed(True)
                except RuntimeError as error:
                    self.hub.preferences['manage_host_recording_settings'] = False
                    self.context.log(str(error))
            self.capture_mode = (self.hub.preferences.get('capture_mode', 'original')
                                 if self.allows_capture_mode_selection() else 'original')
            if hasattr(self.service, 'register_backend'):
                self.service.register_backend(self.backends[self.capture_mode == 'both'],
                                              enabled=self.capture_mode != 'original')
                self._register_background_clip_backend()
            self.timer = QTimer(action)
            self.timer.setInterval(250)
            self.timer.timeout.connect(self.poll)
            self.timer.start()
            if os.environ.get('DDCUT_REPLAY_MCP') == '1':
                from .workspace_mcp import WorkspaceMcp
                self.workspace_mcp = WorkspaceMcp(self)

    def _register_background_clip_backend(self):
        register = getattr(self.service, 'register_background_clip_backend', None)
        if register is not None:
            register(self.backends[0])

    def set_capture_mode(self, mode):
        if mode not in ('clip', 'original', 'both'):
            raise ValueError('未知录制方式')
        if not self.allows_capture_mode_selection():
            if mode != 'original':
                raise RuntimeError('请先启用接管本体录制设置')
            return
        self._select_capture_mode(mode)
        self.hub.preferences['capture_mode'] = mode
        self.hub.save()
        for panel in self.settings_panels:
            panel.sync()

    def _select_capture_mode(self, mode, *, keep_recording=False):
        selector = getattr(self.service, 'select_backend_for_new_sessions', None) if keep_recording else None
        if selector is None:
            selector = getattr(self.service, 'select_backend', None)
        if selector is not None:
            if self.backends is None:
                from .dual_recorder import configured_backends
                self.backends = configured_backends(self.clip_options(), self.live_marker_controls)
            selector(None if mode == 'original' else self.backends[mode == 'both'])
        elif mode == 'both':
            raise RuntimeError('请更新配套本体，以支持同时录制')
        else:
            self.service.set_backend_enabled(mode == 'clip')
        self.capture_mode = mode

    def clip_options(self):
        return dict(self.hub.preferences.get('clip_recording', {}))

    def set_clip_options(self, options):
        seconds = int(options.get('segment_seconds', 2))
        if not 1 <= seconds <= 10:
            raise ValueError('HLS目标分段时长必须为1到10秒')
        options = dict(directory=str(options.get('directory') or ''),
                       segment_seconds=seconds, danmaku=bool(options.get('danmaku', True)))
        from .dual_recorder import configured_backends
        backends = configured_backends(options, self.live_marker_controls)
        selector = getattr(self.service, 'select_backend', None)
        if selector is None:
            raise RuntimeError('请更新配套本体，以支持独立切片录制设置')
        selector(None if self.capture_mode == 'original' else backends[self.capture_mode == 'both'])
        self.backends = backends
        self._register_background_clip_backend()
        self.hub.preferences['clip_recording'] = dict(options)
        self.hub.save()
        for panel in self.settings_panels:
            panel.sync()

    def create_recording_settings_panel(self, parent):
        from .recording_settings import RecordingOptions
        panel = RecordingOptions(self, parent)
        self.settings_panels.add(panel)
        return panel

    def live_markers_enabled(self):
        return self.hub.preferences.get('live_recording_markers', False) is True

    def set_live_markers_enabled(self, enabled):
        self.save_presentation_preference('live_recording_markers', enabled)
        if self.live_marker_controls is not None:
            self.live_marker_controls.enabled = enabled
            self.live_marker_controls.sync()
        for panel in self.settings_panels:
            panel.sync()

    def takes_over_recording_settings(self):
        return (hasattr(self.context, 'set_recording_settings_managed')
                and self.hub.preferences.get('manage_host_recording_settings', False))

    def allows_capture_mode_selection(self):
        return not hasattr(self.context, 'set_recording_settings_managed') or self.takes_over_recording_settings()

    def set_recording_settings_takeover(self, enabled):
        previous = self.takes_over_recording_settings()
        if enabled == previous:
            return
        previous_mode = self.capture_mode
        mode = self.hub.preferences.get('capture_mode', 'original') if enabled else 'original'
        self.context.set_recording_settings_managed(enabled)
        try:
            if mode != previous_mode:
                self._select_capture_mode(mode, keep_recording=True)
            self.save_presentation_preference('manage_host_recording_settings', enabled)
        except (OSError, RuntimeError):
            if self.capture_mode != previous_mode:
                self._select_capture_mode(previous_mode, keep_recording=True)
            self.context.set_recording_settings_managed(previous)
            raise
        for panel in self.settings_panels:
            panel.sync()

    def independent_window_enabled(self):
        return self.hub.preferences.get('independent_window', False)

    def save_presentation_preference(self, key, enabled):
        preferences = self.hub.preferences
        had_preference = key in preferences
        previous = preferences.get(key)
        preferences[key] = enabled
        try:
            self.hub.save()
        except OSError:
            if had_preference:
                preferences[key] = previous
            else:
                del preferences[key]
            raise

    def set_independent_window(self, enabled):
        self.save_presentation_preference('independent_window', enabled)
        if self.workspace is not None and self.workspace.isVisible():
            QTimer.singleShot(0, self.workspace, self._apply_window_mode)

    def _apply_window_mode(self):
        if self.workspace is not None and self.workspace.isVisible():
            if self.workspace.isWindow() != self.independent_window_enabled():
                self.open()

    def on_event(self, event, payload):
        if event != api.EVENT_DANMAKU or self.hub is None or self.hub.closed:
            return
        deliver = getattr(self.service, 'record_danmaku', None)
        if deliver is not None:
            deliver(payload.get('room_id') or '', payload.get('message') or {})
        else:
            recorder = getattr(self.context.window, 'recorder', None)
            for session in tuple(getattr(recorder, 'sessions', {}).values()):
                if isinstance(session, ReplayRecordingSession) and session.room_id == str(payload.get('room_id') or ''):
                    session.record_danmaku(payload.get('message') or {})

    def open(self, *_):
        if self.service is None:
            self.action.setChecked(False)
            QMessageBox.information(self.context.window, '需要配套开发版本',
                '本体缺少录制服务接口 v1。请使用 DDCut Replay 配套本体源码；仅安装插件不会增加宿主接口。')
            return
        independent = self.independent_window_enabled()
        show_embedded = getattr(self.context, 'show_workspace', None)
        if not independent and show_embedded is None:
            self.action.setChecked(False)
            QMessageBox.information(self.context.window, '需要配套开发版本', '本体缺少嵌入式工作区接口，请更新配套本体。')
            return
        first_open = self.workspace is None
        if first_open:
            self._independent_flags = Qt.Window
            self.workspace = Workspace(self)
            self.workspace.closed.connect(self._workspace_closed)
        workspace = self.workspace
        entering_embedded = not independent and (not workspace.isVisible() or workspace.isWindow())
        if workspace.isWindow() and not independent:
            # Reuse the host's title bar flags on the next detach.
            self._independent_flags = workspace.windowFlags()
        if workspace.isVisible() and workspace.isWindow() != independent:
            workspace.close()
            # Qt queues deletion on close. Finish it before restyling the workspace tree.
            for dialog in workspace.findChildren(QDialog, 'replayPluginSettings'):
                QCoreApplication.sendPostedEvents(dialog, QEvent.DeferredDelete)
        if independent:
            if not workspace.isWindow():
                workspace.setParent(None, self._independent_flags)
                area = self.context.window.screen().availableGeometry()
                bounds = QRect(0, 0, min(area.width(), 1200), min(area.height() - 48, 800))
                bounds.moveCenter(area.center())
                workspace.setGeometry(bounds)
            if workspace.isMinimized():
                workspace.setWindowState(workspace.windowState() & ~Qt.WindowMinimized)
            workspace.show()
            workspace.raise_()
            workspace.activateWindow()
        if independent or show_embedded(workspace):
            self.action.setChecked(True)
            collapse_follow = getattr(self.context, 'collapse_workspace_follow', None)
            if entering_embedded and collapse_follow and self.hub.preferences.get('auto_collapse_follow', True):
                collapse_follow()
            if not first_open:
                workspace.refresh_sources()
            workspace.scan()
            workspace.show_home()
        else:
            self.action.setChecked(False)

    def open_managed_recording_settings(self):
        if self.workspace is None or not self.workspace.isVisible() or self.workspace.isMinimized():
            self.open()
        if self.workspace is not None and self.action.isChecked():
            self.workspace.settings()

    def toggle(self, checked):
        if checked:
            self.open()
        elif self.workspace is not None:
            self.workspace.close()

    def _workspace_closed(self):
        if self.action is not None:
            self.action.setChecked(False)

    def tile_actions(self, tile):
        return [('录制与切片…', lambda: self.open_for(tile))]

    def open_for(self, tile):
        self.open()
        if self.workspace:
            self.workspace.refresh_sources()
            source = self.workspace.active_sources.get(str(id(tile)))
            if source:
                self.workspace.open_recording_task(source['source_id'], source['session_id'])

    def poll(self):
        self._ticks += 1
        if self.live_marker_controls is not None:
            self.live_marker_controls.sync()
        if self.inputs:
            self.inputs.poll()
        if self.links:
            self.links.poll()
        if self.workspace and hasattr(self.workspace,'rtmp_page'):
            self.workspace.rtmp_page.refresh()
        changed = False
        if self.live_marker_controls is not None:
            completed = self.live_marker_controls.completed
            while completed:
                try:
                    self.hub.add_entry(completed[0].copy())
                except OSError as error:
                    self.context.log(f'切片录制标记索引保存失败：{error}')
                    break
                completed.pop(0)
                changed = True
            if changed and self.workspace:
                self.workspace.refresh_markers()
                self.workspace.sync_home_review()
        for job in self.hub.jobs:
            if job.delivered or job.future is None or not job.future.done():
                continue
            job.delivered = True
            changed = True
            if self.workspace and self.workspace.pending_review == job.id and job.state != 'done':
                self.workspace.fail_review_request()
            if job.lease:
                self.service.release(job.lease)
            if job.kind == 'export' and job.result:
                self.hub.add_export(job, restore=True)
            if job.kind == 'library_delete' and job.result:
                self.hub.apply_library_delete(job)
                errors = job.result.get('errors', [])
                job.message = f"已删除 {len(job.result.get('removed', []))} 项" + ('；部分失败：' + '\n'.join(errors) if errors else '')
                if self.workspace:
                    self.workspace.report(job.message)
                    self.workspace.library_tools.next_check = 0
            if job.state == 'done':
                if job.kind == 'scan':
                    from .live_markers import import_recorded_markers
                    pending = set(self.service.options().get('pending_outputs', []))
                    for entry in job.result:
                        if entry['path'] not in pending and not self.hub.is_forgotten(entry['path']):
                            existing = next((item for item in self.hub.entries if item['path'] == entry['path']), None)
                            if existing:
                                existing.update({key: value for key, value in entry.items() if key not in existing})
                                if entry.get('complete') and entry.get('index_format') == 'hls':
                                    # A sealed archive owns its media index. Keep user annotations
                                    # on the catalog row while refreshing its playback timeline.
                                    existing.update({key: entry[key] for key in ('duration', 'segments', 'complete', 'ended_at')
                                                     if key in entry})
                                if (import_recorded_markers(existing) and self.workspace
                                        and self.workspace.current is existing):
                                    self.workspace.refresh_markers()
                                    self.workspace.sync_home_review()
                            else:
                                import_recorded_markers(entry)
                                self.hub.entries.append(entry)
                elif job.kind in {'snapshot', 'import'}:
                    self.hub.add_entry(job.result)
                    entry = next(item for item in self.hub.entries if item['path'] == job.result['path'])
                    if self.workspace and self.workspace.isVisible() and self.workspace.pending_review == job.id:
                        self.workspace.finish_review_request(entry, job.kind)
                elif job.kind == 'export':
                    outputs = job.result.get('outputs', [job.result])
                    actual = sum(result['actual_duration'] for result in outputs)
                    job.message = f"已生成 {len(outputs)} 个文件，总时长 {actual:.3f} 秒"
                    message = f'已生成 {len(outputs)} 个切片'
                    if self.workspace and self.workspace.isVisible():
                        self.workspace.report_export(job.output, message)
                    else:
                        self.context.notify(message)
            elif job.state == 'failed':
                self.context.notify(job.title + '失败：' + job.message[:240], kind='warning', on_click=self.open)
        if changed:
            self.hub.save()
            if self.workspace:
                self.workspace.refresh_library(after_job=True)
        if self.workspace and self.workspace.isVisible():
            self.workspace.refresh_tasks()
            if self._ticks % 8 == 0:
                self.workspace.refresh_sources(periodic=True)
                self.workspace.refresh_live()

    def on_unload(self):
        if self.workspace_mcp is not None:
            self.workspace_mcp.close()
            self.workspace_mcp = None
        for panel in tuple(self.settings_panels):
            panel.detach()
        self.settings_panels.clear()
        if self.timer:
            self.timer.stop()
        if self.links:
            self.links.close()
            manager = getattr(self.context,'_manager',None)
            if self.context.name in getattr(manager,'_removed',set()):
                try:
                    self.links.set_enabled(False)
                except (OSError,RuntimeError) as error:
                    print('DDCut快捷链接清理失败：'+str(error),file=sys.stderr)
        if self.workspace:
            self.workspace.home.hover_preview.shutdown()
            self.workspace.close()
            self.workspace.deleteLater()
            self.workspace = None
        if self.hub:
            if self.inputs:
                self.inputs.close()
            self.hub.close()
        if self.preview_server:
            self.preview_server.close()
            self.preview_server = None
        if self.service:
            self.service.close()
        if self.entry is not None:
            self.context.unregister_workspace_control('entry')
            self.entry = None
        if self.toolbar:
            self.context.window.removeToolBar(self.toolbar)
            self.toolbar.deleteLater()
            self.toolbar = None
        if self.action is not None:
            self.context.window.removeAction(self.action)
            self.action.deleteLater()
            self.action = None


plugin = DDCutReplay()
