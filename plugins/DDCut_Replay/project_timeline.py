"""Project time ruler and editable video, audio and caption tracks."""
from math import ceil, floor

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget
from ddm import theme
from .project import next_project_track, placed_clips, placed_layers, project_track_numbers
from .project_assets import accept_file_reference
from .project_tools import ProjectToolButton
from .subtitles import placed_cues
from .timeline import timecode
from .review_timeline import WHEEL_MODIFIERS, audio_waveform_path, timeline_wheel_modifier

HEADER_WIDTH = 84
RULER_HEIGHT = 30
ROW_HEIGHT = 54
CUT_SNAP_DISTANCE = 8
DARK_TRACKS = {
    'video': ('#18516b', '#2a7896'),
    'audio': ('#19414b', '#27676d'),
    'subtitle': ('#704e37', '#936446'),
    'graphic': ('#554b7a', '#74679c'),
}
TICK_INTERVALS = (.05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200)


class ProjectTimeline(QWidget):
    selected = Signal(str)
    selectionChanged = Signal(object)
    seekRequested = Signal(float)
    zoomRequested = Signal(float, float)
    panRequested = Signal(float)
    editRequested = Signal(dict)
    stickerPreviewChanged = Signal(object)
    videoTrimPreviewChanged = Signal(object)
    filesDropped = Signal(list)
    mediaDropped = Signal(list, float, str, int)
    trackRequested = Signal(str)
    cutRequested = Signal(str, float)
    cutModeChanged = Signal(bool)

    def __init__(self, preferences=None):
        super().__init__()
        self.preferences = preferences if preferences is not None else {}
        self.project = None
        self.show_caption_track = False
        self.length = 0
        self.scale = 1
        self.position = 0
        self.selection = set()
        self.box_origin = None
        self.selection_box = None
        self.extend_box = False
        self.zoom = 1
        self.snap = True
        self.rows = []
        self.blocks = []
        self.drag = None
        self.scrubbing = False
        self.cut_mode = False
        self.cut_hover = None
        self.waveforms = {}
        self.setMinimumHeight(180)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('剪辑工程时间轴')
        self.setToolTip('拖动时间尺定位。缩放和横移手势可在插件快捷键中调整。')
        theme.signals().changed.connect(self.update)

    def set_project(self, project, selected=()):
        if project is not self.project:
            self.cancel_drag()
        self.project = project
        self.reflow()
        ids = {selected} if isinstance(selected, str) else set(selected)
        self.selection = ids.intersection(row[0]['id'] for row in self.blocks)

    def reflow(self, width=None):
        if self.project is None:
            return
        if width is None:
            width = self.parentWidget().width() if self.parentWidget() else self.width()
        clips, layers, captions = placed_clips(self.project), placed_layers(self.project), placed_cues(self.project)
        self.length = max((end for _, _, end in clips + layers), default=0)
        span = max(10, self.length)
        self.scale = max(1, width - HEADER_WIDTH - 16) / span * self.zoom
        self.setMinimumWidth(round(self.x(span) + 16))
        visual = sorted(project_track_numbers(self.project, 'visual'), reverse=True)
        audio = sorted(project_track_numbers(self.project, 'audio'))
        next_visual = next_project_track(self.project, 'visual')
        next_audio = next_project_track(self.project, 'audio')
        self.rows = ([('subtitle', 0)] if captions or self.show_caption_track else [])
        if next_visual <= 999 and not self.project.get('free_tracks'):
            self.rows.append(('visual_new', next_visual))
        self.rows.extend(('visual', track) for track in visual)
        if not self.project.get('free_tracks'):
            self.rows.append(('main', 0))
        self.rows.extend(('audio', track) for track in audio)
        if next_audio <= 999 and not self.project.get('free_tracks'):
            self.rows.append(('audio_new', next_audio))
        self.setMinimumHeight(max(180, RULER_HEIGHT + len(self.rows) * ROW_HEIGHT))
        positions = {row: self.row_top(index) for index, row in enumerate(self.rows)}
        self.blocks = []
        for items, lane in ((clips, 'main'), (layers, 'layer'), (captions, 'subtitle')):
            for item, start, end in items:
                row = (lane, 0)
                if lane == 'layer':
                    row = ('audio' if item['kind'] == 'audio' else 'visual', item['track'])
                elif lane == 'subtitle':
                    item = dict(item, kind='subtitle')
                main = lane == 'main'
                rect = QRectF(self.x(start), positions[row], max(5, (end - start) * self.scale), ROW_HEIGHT - (4 if main else 6))
                self.blocks.append((item, start, end, rect, main))
        self.update()

    def eventFilter(self, watched, event):
        if (watched is self.parentWidget() and event.type() == QEvent.Resize
                and event.oldSize().width() != event.size().width()):
            self.reflow(event.size().width())
        return super().eventFilter(watched, event)

    def visible_window(self):
        parent = self.parentWidget()
        return QRectF(self.mapFromParent(QPoint()), parent.size()) if parent else QRectF(self.rect())

    def x(self, stamp):
        return HEADER_WIDTH + stamp * self.scale

    def seconds(self, x):
        return max(0, (x - HEADER_WIDTH) / self.scale)

    def row_top(self, index):
        return RULER_HEIGHT + index * ROW_HEIGHT

    def row_index(self, y):
        return max(0, min(len(self.rows) - 1, floor((y - RULER_HEIGHT) / ROW_HEIGHT)))

    def snapped(self, stamp, exclude='', *, include_playhead=True):
        fps = self.project['render']['fps']
        stamp = round(max(0, stamp) * fps) / fps
        if self.snap:
            points = [0, self.position] if include_playhead else [0]
            points.extend(edge for item, start, end, _, _ in self.blocks
                          if item['id'] != exclude for edge in (start, end))
            closest = min(points, key=lambda value: abs(value - stamp))
            if abs(closest - stamp) * self.scale <= 8:
                return closest
        return stamp

    def paintEvent(self, event):
        painter = QPainter(self)
        base = theme.qcolor(theme.BG if theme.is_light() else '#101216')
        alternate = theme.qcolor(theme.CONTENT if theme.is_light() else '#15171b')
        painter.fillRect(event.rect(), base)
        if self.project is None:
            return
        visible = self.visible_window()
        left = visible.left() + HEADER_WIDTH
        top = visible.top()
        lanes = visible.adjusted(0, RULER_HEIGHT, 0, 0)
        canvas = lanes.adjusted(HEADER_WIDTH, 0, 0, 0)
        painter.save()
        painter.setClipRect(lanes)
        for index in range(self.row_index(lanes.top()), self.row_index(lanes.bottom()) + 1):
            y = self.row_top(index)
            painter.fillRect(QRectF(lanes.left(), y, lanes.width(), ROW_HEIGHT), alternate if index % 2 else base)
            painter.setPen(theme.qcolor(theme.BORDER if theme.is_light() else '#202429'))
            painter.drawLine(QPointF(lanes.left(), y + ROW_HEIGHT - 1), QPointF(lanes.right(), y + ROW_HEIGHT - 1))
        painter.setClipRect(canvas)
        selection = self.box_selection() if self.selection_box is not None else self.selection
        for item, start, end, rect, main in self.blocks:
            draft = self.drag_rect(rect) if self.drag and self.drag['id'] == item['id'] else None
            if draft is not None:
                rect = draft
            if rect.intersects(canvas):
                self.paint_block(painter, item, rect, main, canvas, draft is not None, item['id'] in selection)
        if self.selection_box is not None:
            accent = theme.qcolor(theme.ACCENT)
            painter.setPen(QPen(accent, 1))
            accent.setAlpha(42)
            painter.setBrush(accent)
            painter.drawRect(self.selection_box)
        if self.cut_hover:
            _, stamp, rect = self.cut_hover
            line_x = self.x(stamp)
            painter.setPen(QPen(theme.qcolor(theme.TEXT1), 1, Qt.DashLine))
            painter.drawLine(QPointF(line_x, rect.top()+1), QPointF(line_x, rect.bottom()-1))
        painter.restore()
        self.paint_headers(painter, lanes, left)
        self.paint_ruler(painter, visible, left)
        x = self.x(self.position)
        if left <= x <= visible.right():
            accent = theme.qcolor(theme.ACCENT)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(x, top + 9), QPointF(x, visible.bottom()))
            painter.setBrush(accent)
            painter.drawPolygon(QPolygonF([QPointF(x - 5, top + 2), QPointF(x + 5, top + 2),
                                           QPointF(x + 5, top + 7), QPointF(x, top + 12),
                                           QPointF(x - 5, top + 7)]))

    def paint_headers(self, painter, lanes, left):
        headers = QRectF(lanes.left(), lanes.top(), HEADER_WIDTH, lanes.height())
        painter.fillRect(headers, theme.qcolor(theme.CONTENT_HOVER if theme.is_light() else '#30353c'))
        painter.save()
        painter.setClipRect(headers)
        names = {'main': '主视频', 'subtitle': '字幕', 'visual_new': '+ 画面', 'audio_new': '+ 音频'}
        for index in range(self.row_index(lanes.top()), self.row_index(lanes.bottom()) + 1):
            kind, track = self.rows[index]
            y = self.row_top(index)
            color = theme.ACCENT if kind.endswith('_new') else theme.TEXT1 if kind == 'main' else theme.TEXT2
            painter.setPen(theme.qcolor(color))
            label = names.get(kind) or ('音频 ' if kind == 'audio' else '视频 ') + str(track)
            offset = 10
            if kind in ('audio', 'visual'):
                icon = 'music' if kind == 'audio' else 'film'
                ProjectToolButton.draw_icon(painter, icon, theme.qcolor(color),
                                            QRectF(lanes.left()+6, y+(ROW_HEIGHT-14)/2, 14, 14))
                offset = 24
            painter.drawText(QRectF(lanes.left()+offset, y, HEADER_WIDTH-offset, ROW_HEIGHT), Qt.AlignVCenter, label)
            painter.setPen(theme.qcolor(theme.BORDER))
            painter.drawLine(QPointF(lanes.left(), y + ROW_HEIGHT), QPointF(left, y + ROW_HEIGHT))
        painter.restore()
        painter.setPen(theme.qcolor(theme.BORDER))
        painter.drawLine(QPointF(left, lanes.top()), QPointF(left, lanes.bottom()))

    def paint_ruler(self, painter, visible, left):
        top = visible.top()
        bottom = top + RULER_HEIGHT
        painter.fillRect(QRectF(visible.left(), top, visible.width(), RULER_HEIGHT),
                         theme.qcolor(theme.CONTENT_HOVER if theme.is_light() else '#373c44'))
        painter.setPen(theme.qcolor(theme.TEXT2))
        painter.drawText(QRectF(visible.left() + 10, top, HEADER_WIDTH - 12, RULER_HEIGHT),
                         Qt.AlignVCenter, '时间轴')
        painter.save()
        painter.setClipRect(QRectF(left, top, visible.right() - left, RULER_HEIGHT))
        metrics = painter.fontMetrics()
        label_width = metrics.horizontalAdvance('00:00:00.000') + 12
        major = next((interval for interval in TICK_INTERVALS if interval * self.scale >= label_width),
                     TICK_INTERVALS[-1])
        minor = major / 5
        first = max(0, ceil(self.seconds(left) / minor - 1e-8))
        last = floor(min(self.seconds(visible.right()), self.length or 10) / minor + 1e-8)
        for tick in range(first, last + 1):
            stamp = tick * minor
            x = self.x(stamp)
            long_tick = tick % 5 == 0
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawLine(QPointF(x, bottom - (8 if long_tick else 4)), QPointF(x, bottom))
            if long_tick:
                label = timecode(stamp, milliseconds=major < 1)
                if x + 4 + metrics.horizontalAdvance(label) <= visible.right():
                    painter.setPen(theme.qcolor(theme.TEXT1))
                    painter.drawText(QRectF(x + 4, top + 2, label_width, RULER_HEIGHT - 9),
                                     Qt.AlignVCenter, label)
        painter.restore()
        painter.setPen(theme.qcolor(theme.BORDER))
        painter.drawLine(QPointF(visible.left(), bottom), QPointF(visible.right(), bottom))

    def paint_block(self, painter, item, rect, main, canvas, dragging, selected):
        info = self.project['media'].get(item.get('source'), {})
        kind = 'main' if main else item['kind']
        color = theme.ACCENT if kind in ('main', 'video') else theme.SUCCESS if kind == 'audio' else '#936cd5'
        if theme.is_light():
            fill = theme.qcolor(theme.mix(theme.CONTENT, color, .34 if selected else .21))
            edge = theme.qcolor(theme.ACCENT if selected else theme.BORDER_STRONG)
        else:
            key = 'video' if main else kind
            background, border = DARK_TRACKS.get(key, DARK_TRACKS['graphic'])
            fill = QColor(background).lighter(120 if selected else 100)
            edge = QColor('#28d9ff' if selected else border)
        painter.setBrush(fill)
        painter.setPen(QPen(edge, 2 if selected else 1))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 4, 4)
        peaks = self.waveforms.get(item.get('source')) or info.get('peaks', [])
        if peaks and not dragging and (kind == 'audio' or not self.project.get('free_tracks')):
            painter.save()
            painter.setClipRect(rect.intersected(canvas))
            wave = QColor(theme.qcolor(color))
            wave.setAlpha(175)
            if kind == 'audio':
                lane = rect.adjusted(1, 17, -1, -2).intersected(canvas)
                rate = len(peaks) / max(.001, info['duration'])
                pixels = self.scale / (item['speed'] * rate)
                origin = rect.left() - item['in'] * rate * pixels
                first = max(0, floor((lane.left() - origin) / pixels))
                last = min(len(peaks), ceil((lane.right() - origin) / pixels))
                painter.setClipRect(lane)
                bars = theme.qcolor(theme.ACCENT)
                if not theme.is_light():
                    bars = QLinearGradient(0, 0, 2, 0)
                    bars.setSpread(QLinearGradient.RepeatSpread)
                    bars.setColorAt(0, QColor('#32aec2'))
                    bars.setColorAt(.5, QColor('#32aec2'))
                    bars.setColorAt(1, fill)
                painter.fillPath(audio_waveform_path(peaks, lane, first, last,
                                                    lambda index: origin + index * pixels), bars)
            else:
                painter.setPen(wave)
                for x in range(round(max(rect.left(), canvas.left())), round(min(rect.right(), canvas.right())), 3):
                    source = (item['start'] if main else item.get('in', 0)) + (x - rect.left()) / self.scale * item.get('speed', 1)
                    index = min(len(peaks) - 1, max(0, int(source / max(.001, info['duration']) * len(peaks))))
                    y = rect.bottom() - 4
                    painter.drawLine(QPointF(x, y), QPointF(x, y - peaks[index] * 15))
            painter.restore()
        label = info.get('title', '') if main or kind in ('video', 'audio', 'image') else {'text': '文字', 'image': '贴纸', 'video': '画中画',
                                                   'audio': '音频', 'subtitle': '字幕'}[kind]
        if kind in ('text', 'subtitle'):
            label += ' · ' + item['text']
        label_rect = rect.adjusted(7, 4, -5, -4).intersected(canvas)
        painter.setPen(theme.qcolor(theme.TEXT1))
        painter.drawText(label_rect, Qt.AlignTop | Qt.AlignLeft,
                         painter.fontMetrics().elidedText(label, Qt.ElideRight, max(0, int(label_rect.width()))))

    def drag_rect(self, rect):
        move = self.drag
        if not move['moved']:
            return None
        draft = QRectF(rect)
        x = self.x(move['preview'])
        if move['edge'] == 'left':
            draft.setLeft(min(x, draft.right() - 5))
        elif move['edge'] == 'right':
            draft.setRight(max(x, draft.left() + 5))
        else:
            draft.moveTo(x, self.row_top(move['row']))
        return draft

    def scrub(self, event):
        stamp = self.seconds(max(event.position().x(), self.visible_window().left() + HEADER_WIDTH))
        if event.modifiers() & Qt.ShiftModifier:
            stamp = self.snapped(stamp, include_playhead=False)
        self.seekRequested.emit(min(self.length, stamp))

    def new_track_at(self, point):
        visible = self.visible_window()
        if self.rows and point.x() < visible.left() + HEADER_WIDTH and point.y() >= visible.top() + RULER_HEIGHT:
            index = floor((point.y() - RULER_HEIGHT) / ROW_HEIGHT)
            if index < len(self.rows):
                lane = self.rows[index][0]
                if lane.endswith('_new'):
                    return lane.removesuffix('_new')
        return ''

    def set_cut_mode(self, active):
        active = bool(active)
        if self.cut_mode == active:
            return
        self.cut_mode, self.cut_hover = active, None
        self.cancel_drag()
        self.scrubbing = False
        self.setCursor(ProjectToolButton.cut_cursor() if active else Qt.ArrowCursor)
        self.cutModeChanged.emit(active)
        self.update()

    def cancel_drag(self):
        if self.box_origin is not None:
            self.box_origin = self.selection_box = None
            self.update()
        if self.drag is None:
            return
        move, self.drag = self.drag, None
        self.emit_drag_preview(move, None)
        self.update()

    def emit_drag_preview(self, move, draft):
        if move['kind'] == 'image':
            self.stickerPreviewChanged.emit(draft)
        elif move['kind'] == 'video' and move['edge'] != 'move':
            self.videoTrimPreviewChanged.emit(draft)

    def update_box(self, point):
        if self.selection_box is None and (point - self.box_origin).manhattanLength() < QApplication.startDragDistance():
            return
        canvas = self.visible_window().adjusted(HEADER_WIDTH, RULER_HEIGHT, 0, 0)
        area = QRectF(self.box_origin, point).normalized()
        area.setWidth(max(1, area.width()))
        area.setHeight(max(1, area.height()))
        self.selection_box = area.intersected(canvas)
        self.update()

    def box_selection(self):
        hits = {item['id'] for item, _, _, rect, _ in self.blocks if self.selection_box.intersects(rect)}
        return self.selection | hits if self.extend_box else hits

    def cut_target(self, point):
        visible = self.visible_window()
        if point.x() < visible.left() + HEADER_WIDTH or point.y() < visible.top() + RULER_HEIGHT:
            return None
        for item, start, end, rect, _ in reversed(self.blocks):
            if not rect.contains(point):
                continue
            stamp = self.seconds(point.x())
            if self.snap and abs(point.x()-self.x(self.position)) <= CUT_SNAP_DISTANCE:
                stamp = self.position
            else:
                fps = self.project['render']['fps']
                stamp = round(stamp*fps)/fps
            if start+.04 < stamp < end-.04:
                return item['id'], stamp, rect
            return None
        return None

    def mousePressEvent(self, event):
        if self.project is None or event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        visible = self.visible_window()
        point = event.position()
        if point.x() < visible.left() + HEADER_WIDTH:
            lane = self.new_track_at(point)
            if lane:
                self.trackRequested.emit(lane)
            return
        if point.y() < visible.top() + RULER_HEIGHT:
            self.scrubbing = True
            self.scrub(event)
            return
        if self.cut_mode:
            target = self.cut_target(point)
            if target:
                self.cutRequested.emit(*target[:2])
                self.cut_hover = self.cut_target(point)
                self.update()
            return
        hit = next((block for block in reversed(self.blocks) if block[3].contains(point)), None)
        if hit is None:
            self.box_origin = point
            self.selection_box = None
            self.extend_box = bool(event.modifiers() & Qt.ControlModifier)
            return
        item, start, end, rect, main = hit
        if event.modifiers() & Qt.ControlModifier:
            self.selection ^= {item['id']}
            self.selectionChanged.emit(self.selection)
            self.update()
            return
        self.selection = {item['id']}
        self.selected.emit(item['id'])
        edge = 'left' if abs(point.x() - rect.left()) < 7 else 'right' if abs(point.x() - rect.right()) < 7 else 'move'
        self.drag = {'id': item['id'], 'kind': item.get('kind'), 'edge': edge, 'main': main, 'start': start, 'end': end,
                     'origin': point, 'preview': start, 'row': self.row_index(point.y()), 'moved': False}
        self.update()

    def update_drag(self, point):
        move = self.drag
        delta = point - move['origin']
        move['moved'] = abs(delta.x()) > 3 or abs(delta.y()) > 12
        initial = move['end'] if move['edge'] == 'right' else move['start']
        move['preview'] = self.snapped(initial + delta.x() / self.scale, move['id'])
        move['row'] = self.row_index(point.y())
        if move['edge'] == 'move':
            move['target_kind'], move['track'] = self.rows[move['row']]

    def mouseMoveEvent(self, event):
        if self.box_origin is not None:
            self.update_box(event.position())
        elif self.scrubbing:
            self.scrub(event)
        elif self.drag:
            self.update_drag(event.position())
            self.emit_drag_preview(self.drag, self.drag if self.drag['moved'] else None)
            self.update()
        elif self.cut_mode:
            self.cut_hover = self.cut_target(event.position())
            self.update()
        else:
            self.setCursor(Qt.PointingHandCursor if self.new_track_at(event.position()) else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        if self.box_origin is not None:
            self.update_box(event.position())
            if self.selection_box is not None:
                self.selection = self.box_selection()
                self.selectionChanged.emit(self.selection)
            elif not self.extend_box:
                self.selection.clear()
                self.selected.emit('')
                self.scrub(event)
            self.box_origin = self.selection_box = None
            self.update()
        elif self.scrubbing:
            self.scrubbing = False
            self.scrub(event)
        elif self.drag:
            self.update_drag(event.position())
            move, self.drag = self.drag, None
            if move['moved']:
                self.editRequested.emit(move)
            self.emit_drag_preview(move, None)
            self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.cut_mode:
            self.set_cut_mode(False)
            event.accept()
        elif event.key() == Qt.Key_Escape and (self.drag or self.scrubbing or self.box_origin is not None):
            self.cancel_drag()
            self.scrubbing = False
            event.accept()
        else:
            super().keyPressEvent(event)

    def leaveEvent(self, event):
        if self.cut_hover:
            self.cut_hover = None
            self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.cancel_drag()
        self.set_cut_mode(False)
        self.scrubbing = False
        super().hideEvent(event)

    def event(self, event):
        if event.type() in (QEvent.UngrabMouse, QEvent.FocusOut) and (self.drag or self.box_origin is not None):
            self.cancel_drag()
        return super().event(event)

    def wheelEvent(self, event):
        pixel, angle = event.pixelDelta(), event.angleDelta()
        steps = (pixel.y() or pixel.x()) / 60 if not pixel.isNull() else (angle.y() or angle.x()) / 120
        modifiers = event.modifiers()
        if not steps or self.project is None:
            event.ignore()
            return
        zoom = WHEEL_MODIFIERS.get(timeline_wheel_modifier(self.preferences, 'zoom'))
        pan = WHEEL_MODIFIERS.get(timeline_wheel_modifier(self.preferences, 'pan'))
        if modifiers == zoom:
            anchor = max(self.visible_window().left() + HEADER_WIDTH, event.position().x())
            self.zoomRequested.emit(1.25 ** steps, self.seconds(anchor))
        elif modifiers == pan:
            self.panRequested.emit(steps)
        else:
            event.ignore()
            return
        event.accept()

    def dragEnterEvent(self, event):
        accept_file_reference(event)

    def dropEvent(self, event):
        if not accept_file_reference(event):
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if self.project and self.project.get('free_tracks'):
            point = event.position()
            lane, track = self.rows[self.row_index(point.y())]
            if lane not in ('visual', 'audio') or point.y() < self.visible_window().top() + RULER_HEIGHT:
                event.ignore()
                return
            self.mediaDropped.emit(paths, self.snapped(self.seconds(point.x())), lane, track)
        else:
            self.filesDropped.emit(paths)
