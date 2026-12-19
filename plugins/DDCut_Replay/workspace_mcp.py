"""Opt-in current-user Qt endpoint for page inspection and local editing via MCP."""
import base64
import json
import math
import os
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap, QTransform, QWheelEvent
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox,
                               QApplication, QComboBox, QDialog, QKeySequenceEdit, QLabel, QLineEdit, QMenu,
                               QPlainTextEdit, QSplitterHandle, QTabBar, QTextEdit, QWidget, QWidgetAction)

from .preview_performance import PreviewPerformance


PAGES = {'home': 'home', 'library': 'listing', 'review': 'review_panel', 'projects': 'project_page',
         'editor': 'project_editor', 'cover': 'cover_editor', 'inputs': 'rtmp_page'}
CONTROL_TYPES = (QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox,
                 QComboBox, QKeySequenceEdit, QLineEdit, QPlainTextEdit, QSplitterHandle, QTabBar, QTextEdit)


def index_of(value, length):
    if type(value) is not int or not 0 <= value < length:
        raise ValueError('index-out-of-range')
    return value


def surface_rect(widget):
    return QRect(widget.mapToGlobal(QPoint()), widget.size())


def inspection_surfaces(widget):
    surfaces = [widget]
    island = getattr(widget, 'navigation_island', None)
    if island is not None and island.isVisible():
        surfaces.append(island)
    bounds = surface_rect(widget)
    for surface in surfaces[1:]:
        bounds = bounds.united(surface_rect(surface))
    return surfaces, bounds


def clipped_rect(child, root):
    rect = surface_rect(child)
    while child is not root and not rect.isEmpty():
        child = child.parentWidget()
        rect = rect.intersected(surface_rect(child))
    return rect


def controls(widget):
    surfaces, bounds = inspection_surfaces(widget)
    scale = min(1., 1440 / max(1, bounds.width()))
    transform = QTransform.fromScale(scale, scale)
    items = []

    def add(kind, style, label, enabled, rect):
        if not rect.isEmpty():
            rect = transform.mapRect(rect.translated(-bounds.topLeft()))
            items.append(dict(type=kind, style=style, label=label[:120], enabled=enabled, rect=list(rect.getRect())))

    for surface in surfaces:
        buddies = {label.buddy(): label.text() for label in surface.findChildren(QLabel) if label.buddy()}
        for child in [surface, *surface.findChildren(QWidget)]:
            if child.window() is not surface.window() or not child.isVisibleTo(surface):
                continue
            if isinstance(child, QMenu):
                origin = child.mapToGlobal(QPoint())
                for action in child.actions():
                    if action.isVisible() and not action.isSeparator() and not isinstance(action, QWidgetAction):
                        add('QAction', action.objectName(), action.text(), action.isEnabled(),
                            child.actionGeometry(action).translated(origin).intersected(surface_rect(child)))
            # Timelines, canvases and the calendar paint their own controls and handle pointer input.
            if not isinstance(child, CONTROL_TYPES) and not child.property('customControlSurface') and not any(
                cls.__module__.startswith(__package__ + '.') and
                ('mousePressEvent' in cls.__dict__ or 'mouseReleaseEvent' in cls.__dict__)
                for cls in type(child).__mro__
            ):
                continue
            rect = clipped_rect(child, surface)
            label = child.accessibleName() or buddies.get(child) or child.toolTip()
            if not label and isinstance(child, QAbstractButton):
                label = child.text()
            if not label and isinstance(child, (QLineEdit, QPlainTextEdit, QTextEdit)):
                label = child.placeholderText()
            add(type(child).__name__, child.objectName(), label, child.isEnabled(), rect)
            if isinstance(child, QTabBar):
                origin = child.mapToGlobal(QPoint())
                for index in range(child.count()):
                    if child.isTabVisible(index):
                        add('QTabBarTab', child.objectName(), child.tabText(index),
                            child.isEnabled() and child.isTabEnabled(index),
                            child.tabRect(index).translated(origin).intersected(rect))
    return items


def snapshot(widget):
    surfaces, bounds = inspection_surfaces(widget)
    scale = min(1., 1440 / max(1, bounds.width()))
    image = QPixmap(max(1, round(bounds.width() * scale)), max(1, round(bounds.height() * scale)))
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setWindow(bounds)
        for surface in surfaces:
            painter.drawPixmap(surface_rect(surface), surface.grab())
    data = QByteArray()
    stream = QBuffer(data)
    stream.open(QIODevice.WriteOnly)
    if not image.save(stream, 'PNG'):
        raise RuntimeError('capture-failed')
    return base64.b64encode(bytes(data)).decode('ascii')


def belongs_to(widget, owner):
    while widget is not None:
        if widget is owner:
            return True
        widget = widget.parentWidget()
    return False


class WorkspaceMcp(QObject):
    def __init__(self, plugin):
        super().__init__(plugin.action)
        self.plugin = plugin
        self.performance = PreviewPerformance(self)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        if not self.server.listen(f'DDCutReplay-mcp-{os.getpid()}'):
            raise RuntimeError(self.server.errorString())

    def close(self):
        self.performance.stop('endpoint-closed')
        self.server.close()

    def accept(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.setReadBufferSize(4097)
            timer = QTimer(socket)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda socket=socket: socket.abort())
            timer.start(4000)
            def read(socket=socket, timer=timer):
                if socket.bytesAvailable() > 4096:
                    socket.abort()
                    return
                if not timer.isActive() or not socket.canReadLine():
                    return
                timer.stop()
                try:
                    result = self.dispatch(json.loads(bytes(socket.readLine())))
                    reply = {'result': result}
                except Exception as error:
                    reply = {'error': str(error)}
                socket.write(json.dumps(reply, ensure_ascii=False).encode() + b'\n')
                socket.disconnectFromServer()
            socket.readyRead.connect(read)
            socket.disconnected.connect(socket.deleteLater)
            read()

    def dispatch(self, request):
        fields = {'state': (), 'controls': (), 'snapshot': (), 'page': ('page',),
                  'scroll_recent_materials': ('delta', 'unit'),
                  'performance_start': ('seconds', 'drag'), 'performance_result': ('capture_id',),
                  'settings_section': ('category', 'section'), 'tab': ('index',),
                  'material': ('index',), 'quick_material': ('index',), 'import': ('path',), 'seek': ('seconds',), 'clip': ('index',), 'press': ('button',)}
        if not isinstance(request, dict) or type(request.get('op')) is not str:
            raise ValueError('invalid-request')
        op = request['op']
        if op not in fields or set(request) != {'op', *fields[op]}:
            raise ValueError('invalid-request')
        if op == 'performance_result':
            return self.performance.result(request['capture_id'])
        view = self.plugin.workspace
        popup = QApplication.activePopupWidget()
        foreground = popup or QApplication.activeModalWidget()
        blocking = 'popup' if popup else 'modal'
        if op == 'page' and request['page'] == 'home' and (view is None or not view.isVisible()):
            if foreground is not None:
                raise ValueError(f'close-{blocking}-first')
            self.plugin.open()
            view = self.plugin.workspace
        if view is None or not view.isVisible():
            if op == 'state':
                return {'page': 'closed'}
            raise ValueError('open-home-first')
        page = next((key for key, attr in PAGES.items() if view.library_review.currentWidget()
                     is getattr(view, attr, None)), None)
        dialog = next((w for w in view.findChildren(QDialog, 'replayPluginSettings') if w.isVisible()), None)
        visible = dialog or view
        blocked = foreground is not None and foreground is not dialog
        if op == 'page' and request['page'] in ('tasks', 'dismiss', 'close_tasks') and foreground is view.task_panel:
            if request['page'] != 'tasks':
                view.toggle_tasks(False)
            return {'accepted': True}
        if op == 'page' and request['page'] == 'dismiss':
            if blocked and foreground is view.review_chat_popup:
                foreground.close()
            elif blocked and foreground is view.cut_export:
                foreground.reject()
            elif blocked:
                raise ValueError(f'close-{blocking}-first')
            else:
                raise ValueError('no-dismissible-overlay')
            return {'accepted': True}
        if blocked:
            if op not in ('state', 'snapshot', 'controls') or (
                op != 'state' and not belongs_to(foreground, view)
            ):
                raise ValueError(f'close-{blocking}-first')
            visible = foreground
        editor = view.project_editor
        if op == 'state':
            result = dict(page='settings' if dialog else page, tasks=view.task_panel.isVisible(),
                          materials=[e.get('title', '') for e in self.plugin.hub.entries],
                          jobs=[dict(id=j.id, kind=j.kind, state=j.state, message=j.message)
                                for j in self.plugin.hub.jobs[-12:]])
            if dialog:
                result['sections'] = [[name, [e[0] for e in entries]] for name, _, entries in dialog.catalog]
                result['selected'] = [dialog.navigation.currentRow(), dialog.subnavigation.currentRow()]
            if blocked:
                result['blocking'] = blocking
            if page == 'home':
                result['quick_ready'] = bool(view.home.watch.ready)
            if page == 'review' and view.current:
                result.update(ranges=view.current.get('ranges', []), position=view.timeline.position,
                              points=list(view.range_inputs()), ready=bool(view.preview.core), player_position=view.preview.position())
            if page == 'editor' and editor.document:
                result.update(clips=sum(item['kind'] == 'video' for item in editor.document.data['layers']), position=editor.position,
                              tab=editor.right_tabs.currentIndex())
            return result
        if op == 'controls':
            return controls(visible)
        if op == 'snapshot':
            return snapshot(visible)
        if op == 'page':
            navigate = {'home': view.show_home, 'library': view.show_library, 'projects': view.show_projects,
                        'editor': view.open_recent_project, 'settings': view.open_plugin_settings,
                        'cover': view.open_cover, 'inputs': view.show_inputs,
                        'tasks': lambda: view.toggle_tasks(True), 'close_tasks': lambda: view.toggle_tasks(False)}
            destination = request['page']
            if destination not in navigate:
                raise ValueError('unknown-page')
            if dialog and destination != 'settings':
                dialog.close()
            navigate[destination]()
        elif op == 'settings_section' and dialog:
            category = index_of(request['category'], len(dialog.catalog))
            section = index_of(request['section'], len(dialog.catalog[category][2]))
            dialog.navigation.setCurrentRow(category)
            dialog.subnavigation.setCurrentRow(section)
        elif dialog:
            raise ValueError('close-settings-first')
        elif op == 'scroll_recent_materials' and page == 'home':
            delta, unit = request['delta'], request['unit']
            if type(delta) is not int or unit not in ('notches', 'pixels'):
                raise ValueError('invalid-scroll-delta')
            amount = delta * 120 if unit == 'notches' else delta
            if not -(2**31) <= amount < 2**31:
                raise ValueError('invalid-scroll-delta')
            grid = view.home.assets
            viewport = grid.viewport()
            visible_rect = clipped_rect(viewport, view)
            if not viewport.isVisible() or not viewport.isEnabled() or visible_rect.isEmpty() or view.window().isMinimized():
                raise ValueError('control-unavailable')
            point = visible_rect.center()
            pixels = QPoint(0, amount) if unit == 'pixels' else QPoint()
            angle = QPoint(0, amount) if unit == 'notches' else QPoint()
            event = QWheelEvent(viewport.mapFromGlobal(point), point, pixels, angle, Qt.NoButton,
                                Qt.NoModifier, Qt.NoScrollPhase, False)
            bar = grid.verticalScrollBar()
            before = bar.value()
            QApplication.sendEvent(viewport, event)
            return dict(before=before, after=bar.value(), minimum=bar.minimum(), maximum=bar.maximum(),
                        single_step=bar.singleStep(), page_step=bar.pageStep(), row_height=grid.gridSize().height())
        elif op == 'performance_start':
            return self.performance.start(view, page, request['seconds'], request['drag'])
        elif op == 'import' and page in ('home', 'library'):
            if not isinstance(request['path'], str):
                raise ValueError('invalid-local-video')
            path = Path(request['path'])
            if (not path.is_absolute() or path.as_posix().startswith('//')
                    or path.suffix.lower() not in {'.mp4', '.mkv', '.mov', '.ts', '.flv', '.webm'}
                    or not path.is_file()):
                raise ValueError('invalid-local-video')
            view.import_media_path(path, paused=True)
        elif op == 'quick_material' and page == 'home':
            if not view.home.watch_visible:
                raise ValueError('control-unavailable')
            entries = self.plugin.hub.entries
            view.select_home_entry(entries[index_of(request['index'], len(entries))])
        elif op == 'material' and page in ('home', 'library', 'review'):
            entries = self.plugin.hub.entries
            entry = entries[index_of(request['index'], len(entries))]
            view.load_entry(entry, paused=True)
        elif op == 'tab' and page in ('review', 'editor'):
            tabs = view.tools if page == 'review' else editor.right_tabs
            tabs.setCurrentIndex(index_of(request['index'], tabs.count()))
        elif op == 'clip' and page == 'editor':
            clips = sorted((item for item in editor.document.data['layers'] if item['kind'] == 'video'),
                           key=lambda item: (item['at'], item['track']))
            editor.select_item(clips[index_of(request['index'], len(clips))]['id'])
        elif op == 'seek' and page in ('review', 'editor'):
            seconds = request['seconds']
            if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
                raise ValueError('invalid-time')
            if (page == 'review' and not view.current) or (page == 'editor' and not editor.document):
                raise ValueError('control-unavailable')
            (view.seek_position if page == 'review' else editor.seek)(seconds)
        elif op == 'press' and page in ('review', 'editor'):
            buttons = ({'in': view.review_in, 'out': view.review_out, 'mark': view.review_mark,
                        'add_range': view.new_range_button, 'create_project': view.review_project,
                        'play': view.play_button, 'chat_options': view.review_chat_settings,
                        'cut_options': view.export_button} if page == 'review' else
                       {'split': editor.split_button, 'save': editor.save_button, 'play': editor.play_button,
                        'undo': editor.undo_button, 'redo': editor.redo_button, 'export': editor.export_button})
            key = request['button']
            control = buttons.get(key)
            if control is None or not control.isEnabled() or not control.isVisible():
                raise ValueError('control-unavailable')
            if key == 'export':
                directory = self.plugin.hub.root/'exports'
                directory.mkdir(exist_ok=True)
                path = directory / f'edit-{uuid4().hex}.mp4'
                return {'job': editor.export_to(str(path)).id, 'output': str(path)}
            if key == 'split':
                editor.split()
            elif key == 'cut_options':
                QTimer.singleShot(0, control, control.click)
            else:
                control.click()
        else:
            raise ValueError('action-unavailable-on-page')
        return {'accepted': True}
