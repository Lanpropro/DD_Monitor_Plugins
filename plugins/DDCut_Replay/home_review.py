"""The compact controls for playback on the recording home page."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from ddm import theme
from ddm.dock_feedback import icon_color
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton, ElidedLabel, SettingsSlider, SettingsValueLabel, TitleLabel

from .home_appearance import OverviewCard
from .home_overlay import HomeOverlay
from .timeline import Timeline, timecode


class HomeTimeline(Timeline):
    endpointMoved = Signal(int, float)
    annotationsChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(0)
        self.setFixedHeight(24)
        self.endpoints = (None, None)
        self.selected_markers = set()
        self.selected_endpoints = set()
        self.setAccessibleName('快捷回看时间轴，上方拖动播放进度，下方拖动入出点')
        self.setToolTip('上轨拖动播放进度，下轨拖动入出点。单击选中标记或端点，Ctrl＋单击可多选。')

    def track(self):
        return QRectF(18, 13 if self.height() > 24 else 3, max(1, self.width() - 36), 18)

    def heat_track(self):
        return QRectF(self.track().left(), 0, self.track().width(), 13)

    def range_track(self):
        return QRectF(self.track().left(), 31, self.track().width(), 15)

    def marker_y(self):
        return 53

    def endpoint_at(self, point):
        lane = self.range_track()
        if not lane.top() <= point.y() <= lane.bottom():
            return None
        hits = [(abs(point.x() - self.x_for(stamp)), index)
                for index, stamp in enumerate(self.endpoints) if stamp is not None
                and lane.left() <= self.x_for(stamp) <= lane.right()]
        distance, index = min(hits, default=(float('inf'), None))
        return index if distance <= 10 else None

    def marker_at(self, point):
        if abs(point.y() - self.marker_y()) > 7:
            return None
        distance, index = min(((abs(point.x() - self.x_for(row['time'])), index)
                               for index, row in enumerate(self.markers)
                               if self.track().left() <= self.x_for(row['time']) <= self.track().right()),
                              default=(float('inf'), None))
        return index if distance <= 8 else None

    def select_annotation(self, *, marker=None, endpoint=None, additive=False):
        if not additive:
            self.selected_markers.clear()
            self.selected_endpoints.clear()
        for group, value in ((self.selected_markers, marker), (self.selected_endpoints, endpoint)):
            if value is not None:
                if additive and value in group:
                    group.remove(value)
                else:
                    group.add(value)
        self.annotationsChanged.emit()
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.duration:
            event.ignore()
            return
        point = event.position()
        endpoint = self.endpoint_at(point)
        additive = bool(event.modifiers() & Qt.ControlModifier)
        self.setFocus(Qt.MouseFocusReason)
        if endpoint is not None:
            self.select_annotation(endpoint=endpoint, additive=additive)
            if not additive:
                self.dragging = 'start' if endpoint == 0 else 'end'
        elif self.track().top() <= point.y() <= self.track().bottom() or self.heat_track().contains(point):
            self.dragging = 'seek'
            self.seekRequested.emit(self.seconds_at(point.x()))
        else:
            marker = self.marker_at(point)
            self.select_annotation(marker=marker, additive=additive)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not event.modifiers() & Qt.ControlModifier:
            point = event.position()
            endpoint = self.endpoint_at(point)
            marker = self.marker_at(point)
            if endpoint is not None or marker is not None:
                self.dragging = None
                self.seekRequested.emit(self.endpoints[endpoint] if endpoint is not None
                                        else self.markers[marker]['time'])
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.dragging in ('start', 'end'):
            self.endpointMoved.emit(0 if self.dragging == 'start' else 1, self.seconds_at(point.x()))
        elif self.dragging == 'seek':
            self.seekRequested.emit(self.seconds_at(point.x()))
        elif self.endpoint_at(point) is not None:
            self.setCursor(Qt.SizeHorCursor)
        elif self.track().contains(point) or self.marker_at(point) is not None:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track, heat = self.track(), self.heat_track()
        accent = theme.qcolor(theme.ACCENT)
        painter.setPen(Qt.NoPen)
        if self.heat_points and self.height() > 24:
            painter.fillRect(heat, theme.qcolor(theme.BG))
            painter.save()
            painter.setClipRect(heat)
            peak = max(point['count'] for point in self.heat_points)
            for point in self.heat_points:
                left = self.x_for(point['time'] - 2.5)
                right = self.x_for(point['time'] + 2.5)
                height = heat.height() * point['count'] / max(1, peak)
                color = QColor(accent)
                color.setAlpha(175 if point['level'] == 'core' else 96)
                painter.fillRect(QRectF(left, heat.bottom() - height, max(1, right - left - 1), height), color)
            painter.restore()
        progress = QRectF(track.left(), track.center().y() - 2, track.width(), 4)
        painter.fillRect(progress, QColor('#555d6a'))
        position = self.x_for(self.position)
        width = max(0, min(track.width(), position - track.left()))
        painter.fillRect(QRectF(progress.left(), progress.top(), width, progress.height()), accent)
        if track.left() <= position <= track.right():
            painter.setBrush(Qt.white)
            painter.setPen(QPen(accent, 1.5))
            painter.drawEllipse(QPointF(position, track.center().y()), 6.5, 6.5)
        lane = self.range_track()
        start, end = self.endpoints
        painter.setPen(Qt.NoPen)
        if start is not None or end is not None:
            band = lane.adjusted(0, 7, 0, -3)
            painter.fillRect(band, theme.qcolor(theme.BG))
            if start is not None and end is not None and start < end:
                left = max(lane.left(), self.x_for(start))
                right = min(lane.right(), self.x_for(end))
                fill = QColor(accent)
                fill.setAlpha(82)
                if left < right:
                    painter.fillRect(QRectF(left, band.top(), right - left, band.height()), fill)
        painter.setBrush(accent)
        selected_color = theme.qcolor(theme.TEXT1)
        for index, (value, direction) in enumerate(((start, 1), (end, -1))):
            if value is not None:
                x, y = self.x_for(value), lane.top()
                if lane.left() <= x <= lane.right():
                    selected = index in self.selected_endpoints
                    if selected:
                        left = x if direction == 1 else x - 7
                        painter.setBrush(theme.qcolor(theme.ACCENT_SOFT))
                        painter.drawRoundedRect(QRectF(left - 3, y - 2, 13, lane.height() + 4), 3, 3)
                    painter.setBrush(selected_color if selected else accent)
                    painter.fillRect(QRectF(x - 1, y + 3, 2, lane.height() - 3),
                                     selected_color if selected else accent)
                    painter.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x + direction * 7, y + 4),
                                                    QPointF(x, y + 8)]))
        for index, marker in enumerate(self.markers):
            x, y = self.x_for(marker['time']), self.marker_y()
            if track.left() <= x <= track.right():
                painter.setBrush(accent)
                if index in self.selected_markers:
                    painter.setPen(QPen(selected_color, 1.7))
                else:
                    painter.setPen(Qt.NoPen)
                painter.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y),
                                                QPointF(x, y + 4), QPointF(x - 4, y)]))
        if self.span < self.duration and not self.markers and start is None and end is None:
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawText(QRectF(track.left(), 34, 100, 20), Qt.AlignLeft, timecode(self.view_start))
            painter.drawText(QRectF(track.right() - 100, 34, 100, 20), Qt.AlignRight,
                             timecode(min(self.duration, self.view_start + self.span)))


class ReviewToolButton(NavigationButton):
    """Use the rail's icon treatment for playback and editing tools."""

    def _paint_icon(self, painter):
        if self.kind == 'more' and self.property('homeTransport'):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#f4f6fa'))
            for x in (-5, 0, 5):
                painter.drawEllipse(QPointF(x, 0), 1.2, 1.2)
            return
        if self.kind not in ('play', 'pause', 'skip_back', 'skip_forward', 'in_point', 'out_point',
                             'chat', 'speaker', 'speaker_muted', 'clear_all', 'zoom_in', 'zoom_out', 'zoom_fit',
                             'move_up', 'move_down', 'range_saved', 'save_range', 'cut'):
            return super()._paint_icon(painter)
        color = icon_color(self)
        if self.property('homeTransport') and self.isEnabled() and not self.underMouse():
            color = QColor('#f4f6fa')
        if self.kind in ('skip_back', 'skip_forward'):
            font = painter.font()
            font.setPixelSize(12)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QRectF(-10, -8, 20, 16), Qt.AlignCenter, '−5' if self.kind == 'skip_back' else '+5')
            return
        if self.kind in ('play', 'pause'):
            painter.setBrush(color)
            painter.setPen(Qt.NoPen)
            if self.kind == 'play':
                painter.drawPolygon(QPolygonF([QPointF(-4, -6.5), QPointF(7, 0), QPointF(-4, 6.5)]))
            else:
                for x in (-5, 2):
                    painter.drawRoundedRect(QRectF(x, -6.5, 3, 13), 1, 1)
            return
        painter.setPen(QPen(color, 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        if self.kind == 'range_saved':
            painter.drawPolyline(QPolygonF([QPointF(-6, 0), QPointF(-2, 4), QPointF(6, -4)]))
        elif self.kind == 'save_range':
            painter.drawRoundedRect(QRectF(-7, -7, 14, 14), 2, 2)
            painter.drawPolyline(QPolygonF([QPointF(-4, 5), QPointF(-4, 0), QPointF(4, 0), QPointF(4, 5)]))
            painter.drawLine(QPointF(2, -6), QPointF(2, -3))
        elif self.kind == 'cut':
            painter.drawEllipse(QPointF(-5, -4.5), 2.5, 2.5)
            painter.drawEllipse(QPointF(-5, 4.5), 2.5, 2.5)
            painter.drawLine(QPointF(-3, -3), QPointF(7, 6))
            painter.drawLine(QPointF(-3, 3), QPointF(7, -6))
        elif self.kind in ('zoom_in', 'zoom_out'):
            painter.drawEllipse(QRectF(-7, -7, 11, 11))
            painter.drawLine(QPointF(2.5, 2.5), QPointF(7.5, 7.5))
            painter.drawLine(QPointF(-4, -1.5), QPointF(1, -1.5))
            if self.kind == 'zoom_in':
                painter.drawLine(QPointF(-1.5, -4), QPointF(-1.5, 1))
        elif self.kind == 'zoom_fit':
            painter.drawLine(QPointF(-8, -6), QPointF(-8, 6))
            painter.drawLine(QPointF(8, -6), QPointF(8, 6))
            painter.drawLine(QPointF(-5, 0), QPointF(5, 0))
            painter.drawPolyline(QPolygonF([QPointF(-2, -3), QPointF(-5, 0), QPointF(-2, 3)]))
            painter.drawPolyline(QPolygonF([QPointF(2, -3), QPointF(5, 0), QPointF(2, 3)]))
        elif self.kind in ('move_up', 'move_down'):
            if self.kind == 'move_down':
                painter.scale(1, -1)
            painter.drawLine(QPointF(0, -6), QPointF(0, 6))
            painter.drawPolyline(QPolygonF([QPointF(-4, -2), QPointF(0, -6), QPointF(4, -2)]))
        elif self.kind == 'clear_all':
            eraser = QPolygonF([QPointF(-8, 1), QPointF(1, -8), QPointF(8, -1), QPointF(0, 7), QPointF(-3, 7)])
            painter.drawPolygon(eraser)
            painter.drawLine(QPointF(-4.5, -2.5), QPointF(3, 4.5))
            painter.drawLine(QPointF(0, 7), QPointF(8, 7))
        elif self.kind == 'chat':
            painter.drawRoundedRect(QRectF(-7.5, -6, 15, 11), 2, 2)
            painter.drawLine(QPointF(-4, -2.5), QPointF(4.5, -2.5))
            painter.drawLine(QPointF(-4, .7), QPointF(2, .7))
            painter.drawLine(QPointF(-4, 5), QPointF(-5.5, 7.5))
        elif self.kind in ('speaker', 'speaker_muted'):
            speaker = QPainterPath(QPointF(-8, -2.5))
            for x, y in ((-5, -2.5), (-1, -6), (-1, 6), (-5, 2.5), (-8, 2.5)):
                speaker.lineTo(x, y)
            speaker.closeSubpath()
            painter.drawPath(speaker)
            if self.kind == 'speaker_muted':
                painter.drawLine(QPointF(2.5, -2.5), QPointF(7.5, 2.5))
                painter.drawLine(QPointF(2.5, 2.5), QPointF(7.5, -2.5))
            else:
                painter.drawArc(QRectF(-3.5, -4, 9, 8), -55 * 16, 110 * 16)
                painter.drawArc(QRectF(-4.5, -7, 14, 14), -52 * 16, 104 * 16)
        else:
            if self.kind == 'out_point':
                painter.scale(-1, 1)
            painter.drawLine(QPointF(-6.5, -6.5), QPointF(-6.5, 6.5))
            painter.drawLine(QPointF(-3, 0), QPointF(6.5, 0))
            painter.drawPolyline(QPolygonF([QPointF(2.5, -4), QPointF(6.5, 0), QPointF(2.5, 4)]))


class HomeReview(OverviewCard):
    def __init__(self, view, preview, material):
        super().__init__(material)
        self.setObjectName('replayHomePlayer')
        self.setStyleSheet("""
            #replayHomeTransport {background:#07090f; border:none;
                border-bottom-left-radius:9px; border-bottom-right-radius:9px;}
            #replayHomeTransport QLabel {color:#d7deec;}
            #replayHomeEdits {background:palette(window); border-radius:6px;}
            #replayHomePlayer #replayHomePlaceholder {background:#0c1017; color:#a9b2c0;}
            #replayHomePlayer #replayHomeOpen {color:white; background:transparent;
                border:none; padding:0 4px; border-radius:6px;}
            #replayHomePlayer #replayHomeOpen:hover {background:#28313e;}
        """)
        self.view, self.preview = view, preview
        self.overlay = HomeOverlay(preview)
        self.entry = None
        self.ready = False
        self.position = 0
        self.draft = [None, None]
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.tools = QWidget()
        header = QHBoxLayout(self.tools)
        header.setContentsMargins(12, 2, 8, 2)
        header.setSpacing(2)
        header.addWidget(TitleLabel('快捷回看'))
        header.addSpacing(8)
        self.title = ElidedLabel()
        self.title.setObjectName('SettingsHint')
        header.addWidget(self.title, 1)
        self.hide_button = self.add_button(header, '隐藏快捷回看', 'close', lambda: view.set_home_watch_visible(False))
        box.addWidget(self.tools)
        self.tools.hide()
        self.surface = QStackedWidget()
        self.surface.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.surface.setMinimumHeight(96)
        self.placeholder = QLabel(objectName='replayHomePlaceholder')
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.surface.addWidget(self.placeholder)
        self.surface.addWidget(preview)
        preview.clicked.connect(view.toggle_home_play)
        box.addWidget(self.surface, 1)
        self.transport = transport = QFrame(objectName='replayHomeTransport')
        transport.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        strip = QVBoxLayout(transport)
        strip.setContentsMargins(0, 0, 0, 7)
        strip.setSpacing(0)
        box.addWidget(transport)
        self.timeline = HomeTimeline()
        self.timeline.seekRequested.connect(view.seek_home)
        self.timeline.endpointMoved.connect(view.set_home_point)
        self.timeline.annotationsChanged.connect(self.update_annotation_controls)
        strip.addWidget(self.timeline)
        controls = QHBoxLayout()
        controls.setContentsMargins(12, 0, 12, 0)
        controls.setSpacing(2)
        self.leading = QHBoxLayout()
        self.leading.setSpacing(12)
        controls.addLayout(self.leading, 1)
        self.stamp = ElidedLabel()
        self.stamp.setObjectName('SettingsHint')
        self.leading.addWidget(self.stamp)
        self.edits = QFrame(objectName='replayHomeEdits')
        edits = QHBoxLayout(self.edits)
        edits.setContentsMargins(3, 0, 3, 0)
        edits.setSpacing(2)
        self.marks = self.add_button(edits, '添加标记', 'pin', lambda: view.add_marker(instant=True))
        self.in_point = self.add_button(edits, '设为入点', 'in_point', lambda: view.set_home_point(0))
        self.out_point = self.add_button(edits, '设为出点', 'out_point', lambda: view.set_home_point(1))
        self.delete_points = self.add_button(edits, '清除所选', 'clear', lambda: view.clear_home_annotations())
        self.clear_all = self.add_button(edits, '清除全部', 'clear_all', lambda: view.clear_home_annotations(all_items=True))
        self.clear_all.setToolTip('清除全部标记与当前选区')
        self.edit_selection = self.add_button(edits, '用当前选区新建剪辑工程', 'rename', view.open_project_from_home)
        edits.addSpacing(8)
        self.chat = self.add_button(edits, '画面弹幕', 'chat', view.toggle_home_chat)
        self.chat.setCheckable(True)
        self.heat = self.add_button(edits, '弹幕热度', 'monitor', view.sync_home_review)
        self.heat.setCheckable(True)
        self.heat.setChecked(True)
        self.leading.addStretch()
        self.back = self.add_button(controls, '后退 5 秒', 'skip_back', lambda: view.seek_home(max(0, self.position - 5)))
        self.play = self.add_button(controls, '播放', 'play', view.toggle_home_play)
        self.forward = self.add_button(controls, '前进 5 秒', 'skip_forward',
                                       lambda: view.seek_home(min(self.timeline.duration, self.position + 5)))
        self.play.setToolTip('播放')
        audio = QHBoxLayout()
        audio.setSpacing(3)
        audio.addStretch()
        controls.addLayout(audio, 1)
        self.mute = self.add_button(audio, '开启声音', 'speaker_muted', view.toggle_home_mute)
        self.volume = SettingsSlider(fixed_width=False)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(68)
        self.volume.setAccessibleName('快捷回看音量')
        self.volume.valueChanged.connect(view.set_home_volume)
        audio.addWidget(self.volume)
        self.volume_label = SettingsValueLabel()
        audio.addWidget(self.volume_label)
        self.full = ActionButton('进入预览 ↗')
        self.full.setAccessibleName('进入素材预览')
        self.full.setObjectName('replayHomeOpen')
        self.full.clicked.connect(view.open_full_from_home)
        audio.addWidget(self.full)
        self.more = self.add_button(audio, '回看详情与隐藏选项', 'more', self.toggle_tools)
        self.more.setCheckable(True)
        for control in (self.back, self.play, self.forward, self.mute, self.more):
            control.setProperty('homeTransport', True)
        self.set_audio(True, view.home_volume())
        strip.addLayout(controls)
        strip.addWidget(self.edits, 0, Qt.AlignHCenter)
        self.details = ElidedLabel()
        self.details.setObjectName('SettingsHint')
        self.feedback = ElidedLabel()
        self.feedback.setObjectName('replayHomeFeedback')
        self.annotations = QWidget()
        footer = QHBoxLayout(self.annotations)
        footer.setContentsMargins(16, 0, 16, 0)
        footer.addWidget(self.details, 1)
        footer.addWidget(self.feedback)
        strip.insertWidget(1, self.annotations)
        self.annotations.hide()
        self.has_annotations = False
        self.feedback_timer = QTimer(self)
        self.feedback_timer.setSingleShot(True)
        self.feedback_timer.timeout.connect(self.feedback.hide)
        self.feedback_timer.timeout.connect(self.update_lanes)
        self.set_candidate(None)

    @staticmethod
    def add_button(layout, text, kind, slot):
        button = ReviewToolButton(text, kind)
        button.setFixedSize(30, 30)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def set_candidate(self, entry, position=0):
        self.entry, self.position, self.ready = entry, position, False
        self.draft = [None, None]
        if entry:
            room = entry.get('room') or {}
            title = room.get('title') or entry['title']
            self.title.setText(title)
            self.title.setToolTip(title)
        else:
            self.title.clear()
            self.title.setToolTip('')
        self.timeline.markers = []
        self.timeline.selected_range = -1
        self.timeline.endpoints = (None, None)
        self.timeline.heat_points = []
        self.timeline.set_duration((entry.get('duration') or 0) if entry else 0, reset=True)
        self.set_active(False)
        self.update_position(position, paused=True)

    def toggle_tools(self, visible):
        self.more.setChecked(visible)
        self.tools.setVisible(visible)
        self.update_lanes()

    def update_lanes(self):
        expanded = self.has_annotations or self.more.isChecked()
        self.annotations.setVisible(expanded or self.feedback_timer.isActive())
        height = 59 if expanded else 37 if self.ready and self.timeline.heat_points else 24
        if self.timeline.height() != height:
            self.timeline.setFixedHeight(height)

    def set_active(self, ready):
        self.ready = ready
        self.surface.setCurrentWidget(self.preview if ready else self.placeholder)
        for button in (self.marks, self.in_point, self.out_point, self.chat, self.mute, self.volume,
                       self.back, self.forward):
            button.setEnabled(ready)
        self.play.setEnabled(bool(self.entry))
        self.full.setEnabled(bool(self.entry))
        self.edit_selection.setEnabled(False)
        self.delete_points.setEnabled(False)
        self.clear_all.setEnabled(False)
        self.feedback_timer.stop()
        self.feedback.hide()
        self.timeline.select_annotation()
        if not ready:
            self.chat.setChecked(False)
        self.placeholder.setText('等待载入录像' if self.entry else '暂无录像素材')
        self.details.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Leave equal space beside playback. On small players use a second row
        # rather than dropping the editing shortcuts into the overflow menu.
        leading_width = self.stamp.sizeHint().width() + self.edits.sizeHint().width() + self.leading.spacing()
        inline = self.width() >= 2 * leading_width + 124  # three playback buttons, gaps and side margins
        if inline != (self.leading.indexOf(self.edits) >= 0):
            strip = self.transport.layout()
            if inline:
                strip.removeWidget(self.edits)
                self.leading.insertWidget(1, self.edits)
            else:
                self.leading.removeWidget(self.edits)
                strip.addWidget(self.edits, 0, Qt.AlignHCenter)
        self.volume_label.setVisible(self.width() >= 720)
        self.volume.setVisible(self.width() >= 580)
        self.transport.layout().activate()

    def update_position(self, position, *, paused):
        self.position = position
        self.timeline.set_position(position)
        if self.ready:
            self.overlay.update(self.entry, paused)
        self.stamp.setText(f'{timecode(position)} / {timecode(self.timeline.duration)}')
        kind = 'play' if paused else 'pause'
        if self.play.kind != kind:
            self.play.kind = kind
            self.play.setAccessibleName('播放' if paused else '暂停')
            self.play.setToolTip('播放' if paused else '暂停')
            self.play.update()

    def set_audio(self, muted, volume):
        level = self.volume.value() if volume is None else round(volume)
        blocked = self.volume.blockSignals(True)
        self.volume.setValue(level)
        self.volume.blockSignals(blocked)
        self.volume_label.setText(f'{level}%')
        label = '开启声音' if muted else '静音'
        self.mute.setAccessibleName(label)
        self.mute.setToolTip(label)
        self.mute.kind = 'speaker_muted' if muted else 'speaker'
        self.mute.update()

    def show_feedback(self, text):
        self.feedback.setText(text)
        self.feedback.show()
        self.feedback_timer.start(1400)
        self.update_lanes()

    def selection_span(self):
        start, end = self.draft
        if self.ready and start is not None and end is not None and end > start:
            return start, end
        return None

    def update_annotation_controls(self):
        timeline = self.timeline
        self.has_annotations = self.ready and (bool(timeline.markers)
                                                or any(value is not None for value in timeline.endpoints))
        self.update_lanes()
        timeline.selected_markers.intersection_update(range(len(timeline.markers)))
        timeline.selected_endpoints.intersection_update(index for index, value in enumerate(timeline.endpoints)
                                                        if value is not None)
        count = len(timeline.selected_markers) + len(timeline.selected_endpoints)
        self.delete_points.setEnabled(self.ready and bool(count))
        self.delete_points.setToolTip(f'清除所选（{count} 项）' if count else '左键选中，Ctrl＋左键多选后清除')
        self.clear_all.setEnabled(self.has_annotations)
        self.edit_selection.setEnabled(self.selection_span() is not None)
        if self.ready:
            start, end = timeline.endpoints
            parts = [f'标记 {len(timeline.markers)} 项',
                     '入点 ' + (timecode(start) if start is not None else '未设'),
                     '出点 ' + (timecode(end) if end is not None else '未设')]
            if count:
                parts.insert(0, f'已选 {count} 项')
            self.details.setText(' · '.join(parts))
