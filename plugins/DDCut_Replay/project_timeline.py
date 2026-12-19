"""Project time ruler and editable video, audio and caption tracks."""
from bisect import bisect_right
from html import escape
from math import ceil, floor

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QScrollArea, QToolTip, QWidget
from ddm import theme
from .home_review import draw_location_pin
from .project import next_project_track, placed_clips, placed_layers, project_track_numbers
from .project_assets import accept_file_reference
from .project_timeline_media import TimelineMedia, project_annotations
from .project_tools import ProjectToolButton
from .subtitles import placed_cues
from .timeline import timecode
from .review_timeline import WHEEL_MODIFIERS, audio_waveform_path, timeline_wheel_modifier

HEADER_WIDTH = 108
RULER_HEIGHT = 30
ROW_HEIGHT = 54
MIN_ROW_HEIGHT = 40
MAX_ROW_HEIGHT = 180
RESIZE_MARGIN = 4
CUT_SNAP_DISTANCE = 8
DARK_TRACKS = {
    'video': ('#18516b', '#2a7896'),
    'audio': ('#19414b', '#27676d'),
    'subtitle': ('#704e37', '#936446'),
    'graphic': ('#554b7a', '#74679c'),
}
TICK_INTERVALS = (.05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200)


class TrackIcons(ProjectToolButton):
    _eye = '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="2.5"/>'
    PATHS = {
        'plus': '<path d="M12 5v14M5 12h14"/>',
        'lock': '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v2"/>',
        'unlock': '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 7.8-1.2M12 14v2"/>',
        'eye': _eye,
        'hidden': _eye + '<path d="M3 3l18 18"/>',
        'speaker': '<path d="M3 9h4l5-4v14l-5-4H3zM16 8q4 4 0 8M19 5q7 7 0 14"/>',
        'muted': '<path d="M3 9h4l5-4v14l-5-4H3zM16 9l6 6m0-6-6 6"/>',
        'previous': '<path d="M5 5v14m13-14-9 7 9 7Z"/>',
        'next': '<path d="M19 5v14M6 5l9 7-9 7Z"/>',
        'heat': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M5 12h4l2-4 3 8 2-4h3"/>',
    }


class ProjectTimeline(QWidget):
    selected = Signal(str)
    captionRequested = Signal(str)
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
    addTrackRequested = Signal()
    cutRequested = Signal(str, float)
    cutModeChanged = Signal(bool)
    trackAction = Signal(str, int, str)
    trackHeightsChanged = Signal()
    sourceRequested = Signal(str, float)

    def __init__(self, preferences=None):
        super().__init__()
        self.preferences = preferences if preferences is not None else {}
        self.project = None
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
        self._row_offsets = [RULER_HEIGHT]
        self.resize_hover = self.resize_drag = None
        self.blocks = []
        self.drag = None
        self.scrubbing = False
        self.cut_mode = False
        self.cut_hover = None
        self.edge_hover = self.control_hover = None
        self.markers, self.heat_bars, self.videos = [], [], []
        self.media_tools = None
        self.show_heat = self.has_heat = False
        self.waveforms = {}
        self.setMinimumHeight(180)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('剪辑工程时间轴')
        self.setToolTip('拖动时间尺定位。缩放和横移手势可在插件快捷键中调整。')
        theme.signals().changed.connect(self.update)

    def set_media_tools(self, pool, ffmpeg, work):
        if self.media_tools:
            self.media_tools.dispose()
        self.media_tools = TimelineMedia(self, pool, ffmpeg, work)
        self.show_heat = False

    def set_project(self, project, selected=()):
        if project is not self.project:
            self.cancel_drag()
        self.edge_hover = self.control_hover = self.cut_hover = self.resize_hover = None
        self.project = project
        self.reflow()
        ids = {selected} if isinstance(selected, str) else set(selected)
        self.selection = ids.intersection(row[0]['id'] for row in self.blocks)

    def reflow(self, width=None):
        if self.project is None:
            return
        if width is None:
            width = self.parentWidget().width() if self.parentWidget() else self.width()
        clips, layers = placed_clips(self.project), placed_layers(self.project)
        self.videos = clips + [row for row in layers if row[0]['kind'] == 'video']
        self.refresh_annotations()
        self.length = max((end for _, _, end in clips + layers), default=0)
        span = max(10, self.length)
        self.scale = max(1, width - HEADER_WIDTH - 16) / span * self.zoom
        self.setMinimumWidth(round(self.x(span) + 16))
        visual = sorted(project_track_numbers(self.project, 'visual'), reverse=True)
        audio = sorted(project_track_numbers(self.project, 'audio'))
        next_visual = next_project_track(self.project, 'visual')
        next_audio = next_project_track(self.project, 'audio')
        self.rows = [('subtitle', 0)]
        if next_visual <= 999 and not self.project.get('free_tracks'):
            self.rows.append(('visual_new', next_visual))
        self.rows.extend(('visual', track) for track in visual)
        if not self.project.get('free_tracks'):
            self.rows.append(('main', 0))
        self.rows.extend(('audio', track) for track in audio)
        if next_audio <= 999 and not self.project.get('free_tracks'):
            self.rows.append(('audio_new', next_audio))
        self.blocks = []
        for items, main in ((clips, True), (layers, False)):
            for item, start, end in items:
                rect = QRectF(self.x(start), 0, max(5, (end - start) * self.scale), 0)
                self.blocks.append((item, start, end, rect, main))
        self.layout_rows()
        self.update_captions(self.project)

    def update_captions(self, project):
        # Streaming subtitles must not reset the media tracks, zoom or drag state.
        self.project = project
        while self.blocks and self.blocks[-1][0].get('kind') == 'subtitle':
            self.blocks.pop()
        for cue, start, end in placed_cues(project):
            rect = QRectF(self.x(start), self.row_top(0), max(1, (end-start)*self.scale), self.row_height(0)-6)
            self.blocks.append((dict(cue, kind='subtitle'), start, end, rect, False))
        self.selection.intersection_update(row[0]['id'] for row in self.blocks)
        self.update()

    def layout_rows(self):
        # Track height is a workspace preference. Keep an in-progress resize out of project edits.
        saved = self.preferences.get('project_layout', {}).get('track_heights', {})
        self._row_offsets = [RULER_HEIGHT]
        positions = {}
        for index, (lane, track) in enumerate(self.rows):
            height = saved.get(f'{lane}:{track}') if isinstance(saved, dict) else None
            if self.resize_drag and self.resize_drag['row'] == (lane, track):
                height = self.resize_drag['height']
            if not isinstance(height, int) or not MIN_ROW_HEIGHT <= height <= MAX_ROW_HEIGHT:
                height = ROW_HEIGHT
            positions[lane, track] = index
            self._row_offsets.append(self._row_offsets[-1] + height)
        for item, _, _, rect, main in self.blocks:
            if main or item['kind'] == 'subtitle':
                row = ('main' if main else 'subtitle', 0)
            else:
                row = ('audio' if item['kind'] == 'audio' else 'visual', item['track'])
            index = positions[row]
            rect.moveTop(self.row_top(index))
            rect.setHeight(self.row_height(index) - (4 if main else 6))
        self.setMinimumHeight(max(180, self._row_offsets[-1]))
        self.update()

    def refresh_annotations(self):
        self.has_heat = any(self.project['media'][item['source']].get('danmaku_path') for item, _, _ in self.videos)
        heat = self.media_tools.heat if self.show_heat and self.media_tools else {}
        self.markers, self.heat_bars = project_annotations(self.project, self.videos, heat)

    def marker_at(self, point):
        area = self.visible_window()
        left = area.left() + HEADER_WIDTH
        if point.x() < left or not area.top() <= point.y() <= area.top() + RULER_HEIGHT:
            return None
        hits = (mark for mark in self.markers if self.x(mark[0]) >= left and abs(self.x(mark[0]) - point.x()) <= 7)
        return min(hits, key=lambda mark: abs(self.x(mark[0]) - point.x()), default=None)

    def jump_marker(self, direction):
        if not self.markers:
            return
        ordered = self.markers if direction > 0 else self.markers[::-1]
        target = next((stamp for stamp, _, _ in ordered if direction * (stamp - self.position) > .0005), ordered[0][0])
        self.seekRequested.emit(target)
        viewport = self.parentWidget()
        scroll = viewport.parentWidget() if viewport else None
        if isinstance(scroll, QScrollArea):
            area = self.visible_window()
            if not area.left() + HEADER_WIDTH <= self.x(target) <= area.right():
                scroll.horizontalScrollBar().setValue(round(self.x(target) - (area.width() + HEADER_WIDTH)/2))

    def controls(self):
        visible = self.visible_window()
        left, top = visible.left(), visible.top()
        yield QRectF(left+HEADER_WIDTH-28, top+2, 26, 26), 'plus', '添加视频轨或音频轨', True, None
        if self.markers:
            yield QRectF(left+2, top+2, 26, 26), 'previous', '上一个标记', False, None
            yield QRectF(left+28, top+2, 26, 26), 'next', '下一个标记', False, None
        if self.has_heat:
            tip = '隐藏弹幕热度' if self.show_heat else '显示弹幕热度'
            yield QRectF(left+54, top+2, 26, 26), 'heat', tip, self.show_heat, None
        for i in range(self.row_index(top + RULER_HEIGHT), self.row_index(visible.bottom()) + 1):
            lane, track = self.rows[i]
            height = self.row_height(i)
            compact = height < ROW_HEIGHT
            y = self.row_top(i) + (height - 26)//2 + (0 if compact else 10)
            if lane not in ('visual', 'audio') or y < top + RULER_HEIGHT:
                continue
            state = self.track_state(lane, track)
            actions = [('locked', 'unlock', 'lock', '锁定轨道', '解锁轨道')]
            actions.append(('muted', 'speaker', 'muted', '静音轨道', '取消静音') if lane == 'audio' else
                           ('hidden', 'eye', 'hidden', '隐藏轨道', '显示轨道'))
            for index, (action, off, on, enable, disable) in enumerate(actions):
                active = bool(state.get(action))
                x, width = (49 + index*28, 26) if compact else (13 + index*40, 34)
                yield (QRectF(left + x, y, width, 26), on if active else off,
                       disable if active else enable, active, (lane, track, action))

    def control_at(self, point):
        if not self.rows or point.x() >= self.visible_window().left() + HEADER_WIDTH:
            return None
        return next((control for control in self.controls() if control[0].contains(point)), None)

    def track_state(self, lane, track):
        return self.project.get('track_states', {}).get(f'{lane}:{track}', {})

    def block_locked(self, rect):
        return self.track_state(*self.rows[self.row_index(rect.top())]).get('locked', False)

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
        return self._row_offsets[index]

    def row_height(self, index):
        return self._row_offsets[index+1] - self._row_offsets[index]

    def row_index(self, y):
        return max(0, min(len(self.rows) - 1, bisect_right(self._row_offsets, y) - 1))

    def resize_row_at(self, point):
        visible = self.visible_window()
        if not self.rows or not visible.left() <= point.x() < visible.left()+HEADER_WIDTH:
            return None
        index = self.row_index(point.y() - RESIZE_MARGIN)
        edge = self.row_top(index+1)
        if (min(edge, point.y()) > visible.top() + RULER_HEIGHT and abs(point.y()-edge) <= RESIZE_MARGIN
                and not self.rows[index][0].endswith('_new')):
            return index
        return None

    def update_resize(self, event):
        drag = self.resize_drag
        height = drag['initial'] + round(event.globalPosition().y() - drag['origin'])
        height = min(MAX_ROW_HEIGHT, max(MIN_ROW_HEIGHT, height))
        if height != drag['height']:
            drag['height'] = height
            self.layout_rows()

    def save_height(self, row, height):
        layout = self.preferences.setdefault('project_layout', {})
        if not isinstance(layout.get('track_heights'), dict):
            layout['track_heights'] = {}
        key = f'{row[0]}:{row[1]}'
        if height == ROW_HEIGHT:
            layout['track_heights'].pop(key, None)
        else:
            layout['track_heights'][key] = height
        self.layout_rows()
        self.trackHeightsChanged.emit()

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
            height = self.row_height(index)
            painter.fillRect(QRectF(lanes.left(), y, lanes.width(), height), alternate if index % 2 else base)
            painter.setPen(theme.qcolor(theme.BORDER if theme.is_light() else '#202429'))
            painter.drawLine(QPointF(lanes.left(), y + height - 1), QPointF(lanes.right(), y + height - 1))
        painter.setClipRect(canvas)
        if self.media_tools:
            self.media_tools.begin_paint()
        selection = self.box_selection() if self.selection_box is not None else self.selection
        for item, start, end, rect, main in self.blocks:
            draft = self.drag_rect(rect) if self.drag and self.drag['id'] == item['id'] else None
            if draft is not None:
                rect = draft
            if rect.intersects(canvas):
                state = self.track_state(*self.rows[self.row_index(rect.top())])
                if state.get('hidden') or state.get('muted'):
                    painter.setOpacity(.48)
                self.paint_block(painter, item, rect, main, canvas, draft is not None, item['id'] in selection)
                painter.setOpacity(1)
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
        for rect, icon, _, active, _ in self.controls():
            if icon == 'plus':
                painter.setBrush(theme.qcolor(theme.mix(theme.CONTENT, theme.ACCENT,
                                                       .28 if self.control_hover == rect else .14)))
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 4, 4)
            elif self.control_hover == rect:
                painter.fillRect(rect, theme.qcolor(theme.CONTENT))
            size = 20 if icon == 'plus' else 18
            TrackIcons.draw_icon(painter, icon, theme.qcolor(theme.ACCENT if active else theme.TEXT2),
                                 QRectF(rect.center().x()-size/2, rect.center().y()-size/2, size, size))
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
            height = self.row_height(index)
            color = theme.ACCENT if kind.endswith('_new') else theme.TEXT1 if kind == 'main' else theme.TEXT2
            painter.setPen(theme.qcolor(color))
            label = names.get(kind) or ('音频 ' if kind == 'audio' else '视频 ') + str(track)
            offset = 12
            label_y = y + height/2
            if height < ROW_HEIGHT and kind in ('audio', 'visual'):
                label = ('A' if kind == 'audio' else 'V') + str(track)
                offset = 8
            elif kind in ('audio', 'visual', 'subtitle'):
                if kind != 'subtitle':
                    label_y -= 12
                icon = {'audio': 'music', 'visual': 'film', 'subtitle': 'captions'}[kind]
                ProjectToolButton.draw_icon(painter, icon, theme.qcolor(color),
                                            QRectF(lanes.left()+12, label_y-8, 16, 16))
                offset = 34
            painter.drawText(QRectF(lanes.left()+offset, label_y-12, HEADER_WIDTH-offset, 24), Qt.AlignVCenter, label)
            active = self.resize_hover == (kind, track)
            painter.setPen(QPen(theme.qcolor(theme.ACCENT if active else theme.BORDER), 2 if active else 1))
            painter.drawLine(QPointF(lanes.left(), y + height - 1), QPointF(left, y + height - 1))
        painter.restore()
        painter.setPen(theme.qcolor(theme.BORDER))
        painter.drawLine(QPointF(left, lanes.top()), QPointF(left, lanes.bottom()))

    def paint_ruler(self, painter, visible, left):
        top = visible.top()
        bottom = top + RULER_HEIGHT
        painter.fillRect(QRectF(visible.left(), top, visible.width(), RULER_HEIGHT),
                         theme.qcolor(theme.CONTENT_HOVER if theme.is_light() else '#373c44'))
        painter.setPen(theme.qcolor(theme.TEXT2))
        if not self.markers:
            painter.drawText(QRectF(visible.left() + 12, top, 42, RULER_HEIGHT), Qt.AlignVCenter, '轨道')
        painter.save()
        painter.setClipRect(QRectF(left, top, visible.right() - left, RULER_HEIGHT))
        if self.heat_bars:
            peak = max(count for _, _, count in self.heat_bars)
            tint = theme.qcolor(theme.ACCENT)
            tint.setAlpha(110)
            for start, end, count in self.heat_bars:
                if self.x(end) > left and self.x(start) < visible.right():
                    height = 17 * count / peak
                    painter.fillRect(QRectF(self.x(start), bottom-height, max(1, (end-start)*self.scale-1), height), tint)
        pins = [self.x(stamp) for stamp, _, _ in self.markers if left <= self.x(stamp) <= visible.right()]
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
                right = x + 4 + metrics.horizontalAdvance(label)
                if right <= visible.right() and not any(x-4 < pin < right+8 for pin in pins):
                    painter.setPen(theme.qcolor(theme.TEXT1))
                    painter.drawText(QRectF(x + 4, top + 2, label_width, RULER_HEIGHT - 9),
                                     Qt.AlignVCenter, label)
        painter.setRenderHint(QPainter.Antialiasing)
        for x in pins:
            draw_location_pin(painter, max(left+6, x), top+12, theme.qcolor(theme.ACCENT))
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
        outline = rect.adjusted(1, 1, -1, -1)
        if kind == 'subtitle':
            inset = min(rect.width()/2, painter.pen().widthF()/2)
            outline = rect.adjusted(inset, inset, -inset, -inset)
        painter.drawRoundedRect(outline, 4, 4)
        if (self.media_tools and self.isVisible() and self.project.get('free_tracks')
                and kind == 'video' and not dragging):
            self.media_tools.paint_frames(painter, item, rect, canvas, self.scale)
        peaks = self.waveforms.get(item.get('source')) or info.get('peaks', [])
        if peaks and not dragging and (kind == 'audio' or not self.project.get('free_tracks')):
            painter.save()
            painter.setClipRect(rect.intersected(canvas))
            wave = QColor(theme.qcolor(color))
            wave.setAlpha(175)
            if kind == 'audio':
                lane = rect.adjusted(1, 17, -1, -2)
                visible = lane.intersected(canvas)
                rate = len(peaks) / max(.001, info['duration'])
                pixels = self.scale / (item['speed'] * rate)
                origin = rect.left() - item['in'] * rate * pixels
                first = max(0, floor((visible.left() - origin) / pixels))
                last = min(len(peaks), ceil((visible.right() - origin) / pixels))
                painter.setClipRect(visible)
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
        if kind == 'subtitle':
            label = item['text'].strip()
            pad = 3 if rect.width() < 70 else 6
            label_rect = rect.adjusted(pad, 2, -pad, -2)
        else:
            label = '文字 · ' + item['text'] if kind == 'text' else info.get('title', '')
            label_rect = rect.adjusted(7, 3, -7, -4)
        label_rect.setLeft(max(label_rect.left(), canvas.left()))
        label_rect.setRight(min(label_rect.right(), canvas.right()))
        if kind in ('main', 'video') and rect.right() <= canvas.right():
            for icon in ('transition', 'effect'):
                if item.get(icon, 'none') != 'none' and label_rect.width() >= 54:
                    ProjectToolButton.draw_icon(painter, icon, theme.qcolor(theme.TEXT1),
                                                QRectF(label_rect.right()-16, rect.top()+3, 16, 16))
                    label_rect.adjust(0, 0, -20, 0)
        painter.setPen(theme.qcolor(theme.TEXT1))
        if kind == 'subtitle':
            self.paint_caption(painter, label_rect, label)
        else:
            painter.drawText(label_rect, Qt.AlignTop | Qt.AlignLeft,
                             painter.fontMetrics().elidedText(label, Qt.ElideRight, max(0, int(label_rect.width()))))
        edge = self.drag['edge'] if self.drag and self.drag['id'] == item['id'] else None
        if self.edge_hover and item['id'] == self.edge_hover[0] and not self.drag:
            edge = self.edge_hover[1]
        if edge in ('left', 'right'):
            width = min(7, rect.width())
            left = rect.left() if edge == 'left' else rect.right() - width
            painter.save()
            clip = QPainterPath()
            clip.addRoundedRect(rect, 4, 4)
            painter.setClipPath(clip, Qt.IntersectClip)
            painter.fillRect(QRectF(left, rect.top(), width, rect.height()), theme.qcolor(theme.ACCENT))
            if width >= 4:
                painter.fillRect(QRectF(left+(width-1)/2, rect.center().y()-7, 1, 14), theme.qcolor(theme.BG))
            painter.restore()

    @staticmethod
    def paint_caption(painter, rect, text):
        if rect.width() <= 0 or not text:
            return
        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        metrics = painter.fontMetrics()
        lines = text.splitlines()
        if len(lines) == 1 and metrics.horizontalAdvance(text) > rect.width() and rect.height() >= 2*metrics.height():
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWrapAnywhere, text)
            painter.restore()
            return
        if len(lines) == 1 or rect.height() < 2*metrics.height():
            lines = [' '.join(lines)]
        else:
            lines = [lines[0], ' '.join(lines[1:])]
        height = rect.height()/len(lines)
        for index, line in enumerate(lines):
            visible = metrics.elidedText(line, Qt.ElideRight, int(rect.width()))
            if visible in ('', '…'):
                visible = line
            area = QRectF(rect.left(), rect.top()+index*height, rect.width(), height)
            painter.drawText(area, Qt.AlignVCenter | Qt.AlignLeft | Qt.TextSingleLine, visible)
        painter.restore()

    def drag_rect(self, rect):
        move = self.drag
        if not move['moved']:
            return None
        draft = QRectF(rect)
        x = self.x(move['preview'])
        minimum = 1 if move['kind'] == 'subtitle' else 5
        if move['edge'] == 'left':
            draft.setLeft(min(x, draft.right() - minimum))
        elif move['edge'] == 'right':
            draft.setRight(max(x, draft.left() + minimum))
        else:
            draft.moveTo(x, self.row_top(move['row']))
            draft.setHeight(self.row_height(move['row']) - (4 if move['main'] else 6))
        return draft

    def scrub(self, event):
        stamp = self.seconds(max(event.position().x(), self.visible_window().left() + HEADER_WIDTH))
        if event.modifiers() & Qt.ShiftModifier:
            stamp = self.snapped(stamp, include_playhead=False)
        self.seekRequested.emit(min(self.length, stamp))

    def new_track_at(self, point):
        visible = self.visible_window()
        if self.rows and point.x() < visible.left() + HEADER_WIDTH and point.y() >= visible.top() + RULER_HEIGHT:
            index = self.row_index(point.y())
            if point.y() < self.row_top(len(self.rows)):
                lane = self.rows[index][0]
                if lane.endswith('_new'):
                    return lane.removesuffix('_new')
        return ''

    def set_cut_mode(self, active):
        active = bool(active)
        if self.cut_mode == active:
            return
        self.cut_mode, self.cut_hover = active, None
        self.edge_hover = self.control_hover = self.resize_hover = None
        self.cancel_drag()
        self.scrubbing = False
        self.setCursor(ProjectToolButton.cut_cursor() if active else Qt.ArrowCursor)
        self.cutModeChanged.emit(active)
        self.update()

    def cancel_drag(self):
        if self.resize_drag:
            self.resize_drag = self.resize_hover = None
            self.layout_rows()
            self.setCursor(ProjectToolButton.cut_cursor() if self.cut_mode else Qt.ArrowCursor)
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
            if item.get('draft') or self.block_locked(rect):
                return None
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

    @staticmethod
    def block_edge(rect, point):
        if min(abs(point.x() - rect.left()), abs(point.x() - rect.right())) < 7:
            return 'left' if point.x() < rect.center().x() else 'right'
        return 'move'

    def mouseDoubleClickEvent(self, event):
        point, visible = event.position(), self.visible_window()
        index = self.resize_row_at(point)
        if event.button() == Qt.LeftButton and index is not None:
            self.cancel_drag()
            if self.row_height(index) != ROW_HEIGHT:
                self.save_height(self.rows[index], ROW_HEIGHT)
            self.update_hover(point)
            return
        if (event.button() == Qt.LeftButton and not self.cut_mode and point.x() >= visible.left() + HEADER_WIDTH
                and point.y() >= visible.top() + RULER_HEIGHT):
            hit = next((block for block in reversed(self.blocks) if block[3].contains(point)), None)
            if hit and hit[0].get('kind') == 'subtitle':
                self.cancel_drag()
                self.captionRequested.emit(hit[0]['id'])
                return
            if hit and (hit[4] or hit[0].get('kind') == 'video'):
                self.cancel_drag()
                self.sourceRequested.emit(hit[0]['id'], min(hit[2], max(hit[1], self.seconds(point.x()))))
                return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if self.project is None or event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        visible = self.visible_window()
        point = event.position()
        if point.x() < visible.left() + HEADER_WIDTH:
            index = self.resize_row_at(point)
            if index is not None:
                self.update_hover(point)
                height = self.row_height(index)
                self.resize_drag = {'row': self.rows[index], 'origin': event.globalPosition().y(),
                                    'initial': height, 'height': height}
                return
            control = self.control_at(point)
            if control:
                _, icon, _, _, track_action = control
                if track_action:
                    self.trackAction.emit(*track_action)
                elif icon == 'plus':
                    self.addTrackRequested.emit()
                elif icon == 'heat':
                    self.show_heat = not self.show_heat
                    self.refresh_annotations()
                    self.update()
                else:
                    self.jump_marker(1 if icon == 'next' else -1)
                return
            lane = self.new_track_at(point)
            if lane:
                self.trackRequested.emit(lane)
            return
        if point.y() < visible.top() + RULER_HEIGHT:
            marker = self.marker_at(point)
            if marker:
                self.seekRequested.emit(marker[0])
                return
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
        if item.get('draft') or self.block_locked(rect):
            self.update()
            return
        edge = self.block_edge(rect, point)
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
        if self.resize_drag:
            self.update_resize(event)
        elif self.box_origin is not None:
            self.update_box(event.position())
        elif self.scrubbing:
            self.scrub(event)
        elif self.drag:
            self.update_drag(event.position())
            self.emit_drag_preview(self.drag, self.drag if self.drag['moved'] else None)
            self.update()
        else:
            self.update_hover(event.position())

    def update_hover(self, point):
        visible = self.visible_window()
        index = self.resize_row_at(point)
        control = self.control_at(point) if index is None else None
        previous = self.control_hover, self.edge_hover, self.cut_hover, self.resize_hover
        self.resize_hover = self.rows[index] if index is not None else None
        self.control_hover = control[0] if control else None
        self.edge_hover = self.cut_hover = None
        cursor = Qt.ArrowCursor
        if self.resize_hover:
            cursor = Qt.SizeVerCursor
        elif control or self.new_track_at(point) or self.marker_at(point):
            cursor = Qt.PointingHandCursor
        elif self.cut_mode:
            self.cut_hover = self.cut_target(point)
            if self.cursor().shape() != Qt.BitmapCursor:
                self.setCursor(ProjectToolButton.cut_cursor())
            cursor = None
        elif point.x() >= visible.left() + HEADER_WIDTH and point.y() >= visible.top() + RULER_HEIGHT:
            hit = next((block for block in reversed(self.blocks) if block[3].contains(point)), None)
            if hit and not hit[0].get('draft') and not self.block_locked(hit[3]):
                edge = self.block_edge(hit[3], point)
                if edge != 'move':
                    self.edge_hover = hit[0]['id'], edge
                    cursor = Qt.SizeHorCursor
        if cursor is not None:
            self.setCursor(cursor)
        if previous != (self.control_hover, self.edge_hover, self.cut_hover, self.resize_hover):
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        if self.resize_drag:
            self.update_resize(event)
            drag, self.resize_drag = self.resize_drag, None
            if drag['height'] != drag['initial']:
                self.save_height(drag['row'], drag['height'])
            self.update_hover(event.position())
        elif self.box_origin is not None:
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
            if move['moved'] and not (move['edge'] == 'move' and
                                      self.track_state(*self.rows[move['row']]).get('locked')):
                self.editRequested.emit(move)
            self.emit_drag_preview(move, None)
            self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.resize_drag:
            self.cancel_drag()
            event.accept()
        elif event.key() == Qt.Key_Escape and self.cut_mode:
            self.set_cut_mode(False)
            event.accept()
        elif event.key() == Qt.Key_Escape and (self.drag or self.scrubbing or self.box_origin is not None):
            self.cancel_drag()
            self.scrubbing = False
            event.accept()
        else:
            super().keyPressEvent(event)

    def leaveEvent(self, event):
        if not self.resize_drag and (self.cut_hover or self.edge_hover or self.control_hover or self.resize_hover):
            self.cut_hover = self.edge_hover = self.control_hover = self.resize_hover = None
            self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        if self.media_tools:
            self.media_tools.stop()
        self.cancel_drag()
        self.set_cut_mode(False)
        self.scrubbing = False
        super().hideEvent(event)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            if self.resize_row_at(event.pos()) is not None:
                QToolTip.showText(event.globalPos(), '上下拖动调整轨道高度，双击恢复默认高度', self)
                return True
            marker = self.marker_at(event.pos())
            control = self.control_at(event.pos())
            if marker:
                label = f'{escape(marker[2])} · 原片 {timecode(marker[1], milliseconds=True)}'
                QToolTip.showText(event.globalPos(), label, self)
                return True
            if control:
                QToolTip.showText(event.globalPos(), control[2], self)
                return True
            visible = self.visible_window()
            if event.pos().x() >= visible.left()+HEADER_WIDTH and event.pos().y() >= visible.top()+RULER_HEIGHT:
                for item, start, end, rect, _ in reversed(self.blocks):
                    if item.get('kind') == 'subtitle' and rect.contains(event.pos()):
                        span = f'{timecode(start, milliseconds=True)} – {timecode(end, milliseconds=True)}'
                        text = escape(item['text']).replace('\n', '<br>')
                        QToolTip.showText(event.globalPos(), f'<b>{span}</b><br>{text}', self, rect.toRect())
                        return True
        if (event.type() in (QEvent.UngrabMouse, QEvent.FocusOut)
                and (self.drag or self.resize_drag or self.box_origin is not None)):
            self.cancel_drag()
        return super().event(event)

    def wheelEvent(self, event):
        if self.resize_drag:
            event.accept()
            return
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
            if (lane not in ('visual', 'audio') or point.y() < self.visible_window().top() + RULER_HEIGHT
                    or self.track_state(lane, track).get('locked')):
                event.ignore()
                return
            self.mediaDropped.emit(paths, self.snapped(self.seconds(point.x())), lane, track)
        else:
            self.filesDropped.emit(paths)
