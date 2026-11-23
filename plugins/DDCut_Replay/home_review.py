"""The compact controls for playback on the recording home page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QVBoxLayout

from ddm import theme
from ddm.dock_feedback import icon_color
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ElidedLabel, SettingsSlider, SettingsValueLabel, TitleLabel

from .timeline import Timeline, timecode


class HomeTimeline(Timeline):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(0)
        self.setFixedHeight(70)
        self.endpoints = (None, None)
        self.setAccessibleName('快捷回看时间轴，点击定位，拖动入点或出点')

    def track(self):
        return QRectF(7, 28, max(1, self.width() - 14), 15)

    def heat_track(self):
        return QRectF(7, 4, max(1, self.width() - 14), 16)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track, heat = self.track(), self.heat_track()
        accent = theme.qcolor(theme.ACCENT)
        painter.setPen(Qt.NoPen)
        if self.heat_points:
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
        painter.fillRect(track, theme.qcolor(theme.BG))
        painter.save()
        painter.setClipRect(track.adjusted(-4, -4, 4, 4))
        position = self.x_for(self.position)
        width = max(0, min(track.width(), position - track.left()))
        painter.fillRect(QRectF(track.left(), track.center().y() - 1, width, 2), accent)
        start, end = self.endpoints
        if start is not None and end is not None and start < end:
            left, right = self.x_for(start), self.x_for(end)
            fill = QColor(accent)
            fill.setAlpha(82)
            painter.fillRect(QRectF(left, track.top(), right - left, track.height()), fill)
        if track.left() <= position <= track.right():
            painter.setBrush(theme.qcolor(theme.TEXT1))
            painter.drawEllipse(QPointF(position, track.center().y()), 4, 4)
        painter.restore()
        painter.setBrush(accent)
        for value, direction in ((start, 1), (end, -1)):
            if value is not None:
                x, y = self.x_for(value), track.top()
                if track.left() <= x <= track.right():
                    painter.fillRect(QRectF(x - 1, y - 5, 2, track.height() + 8), accent)
                    painter.drawPolygon(QPolygonF([QPointF(x, y - 7), QPointF(x + direction * 7, y - 3),
                                                    QPointF(x, y + 1)]))
        for marker in self.markers:
            x, y = self.x_for(marker['time']), track.bottom() + 9
            if track.left() <= x <= track.right():
                painter.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y),
                                                QPointF(x, y + 4), QPointF(x - 4, y)]))
        painter.setPen(theme.qcolor(theme.TEXT3))
        painter.drawText(QRectF(track.left(), 53, 100, 16), Qt.AlignLeft, timecode(self.view_start))
        painter.drawText(QRectF(track.right() - 100, 53, 100, 16), Qt.AlignRight,
                         timecode(min(self.duration, self.view_start + self.span)))


class ReviewToolButton(NavigationButton):
    """Use the rail's icon treatment for playback and editing tools."""

    def _paint_icon(self, painter):
        if self.kind not in ('play', 'pause', 'in_point', 'out_point', 'chat', 'speaker', 'speaker_muted'):
            return super()._paint_icon(painter)
        color = icon_color(self)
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
        if self.kind == 'chat':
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


class HomeReview(QFrame):
    def __init__(self, view, preview):
        super().__init__(objectName='replayHomeSection')
        self.view, self.preview = view, preview
        self.entry = None
        self.ready = False
        self.position = 0
        self.draft = [None, None]
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 12)
        box.setSpacing(7)
        header = QHBoxLayout()
        header.addWidget(TitleLabel('快捷回看'))
        self.title = ElidedLabel()
        self.title.setObjectName('SettingsHint')
        header.addWidget(self.title, 1)
        self.full = self.add_button(header, '打开完整回看', 'external_link', view.open_full_from_home)
        self.hide_button = self.add_button(header, '隐藏快捷回看', 'close', lambda: view.set_home_watch_visible(False))
        box.addLayout(header)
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
        self.timeline = HomeTimeline()
        self.timeline.seekRequested.connect(view.seek_home)
        self.timeline.selectionChanged.connect(view.set_selection)
        box.addWidget(self.timeline)
        controls = QHBoxLayout()
        self.play = self.add_button(controls, '播放', 'play', view.toggle_home_play)
        self.play.setToolTip('播放（空格）')
        self.mute = self.add_button(controls, '开启声音', 'speaker_muted', view.toggle_home_mute)
        self.volume = SettingsSlider(fixed_width=False)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(82)
        self.volume.setAccessibleName('快捷回看音量')
        self.volume.valueChanged.connect(view.set_home_volume)
        controls.addWidget(self.volume)
        self.volume_label = SettingsValueLabel()
        controls.addWidget(self.volume_label)
        self.set_audio(True, view.home_volume())
        self.stamp = ElidedLabel()
        self.stamp.setObjectName('SettingsHint')
        controls.addWidget(self.stamp, 1)
        self.control_rows = QBoxLayout(QBoxLayout.TopToBottom)
        self.control_rows.addLayout(controls, 1)
        tools = QHBoxLayout()
        self.marks = self.add_button(tools, '添加标记（M）', 'pin', lambda: view.add_marker(instant=True))
        self.in_point = self.add_button(tools, '设为入点（I）', 'in_point', lambda: view.set_home_point(0))
        self.out_point = self.add_button(tools, '设为出点（O）', 'out_point', lambda: view.set_home_point(1))
        tools.addStretch()
        self.chat = self.add_button(tools, '画面弹幕', 'chat', view.toggle_home_chat)
        self.chat.setCheckable(True)
        self.heat = self.add_button(tools, '弹幕热度', 'monitor', view.sync_home_review)
        self.heat.setCheckable(True)
        self.heat.setChecked(True)
        self.control_rows.addLayout(tools)
        box.addLayout(self.control_rows)
        self.details = ElidedLabel()
        self.details.setObjectName('SettingsHint')
        box.addWidget(self.details)
        self.set_candidate(None)

    @staticmethod
    def add_button(layout, text, kind, slot):
        button = ReviewToolButton(text, kind)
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

    def set_active(self, ready):
        self.ready = ready
        self.surface.setCurrentWidget(self.preview if ready else self.placeholder)
        for button in (self.marks, self.in_point, self.out_point, self.chat, self.mute, self.volume):
            button.setEnabled(ready)
        self.play.setEnabled(bool(self.entry))
        self.full.setEnabled(bool(self.entry))
        if not ready:
            self.chat.setChecked(False)
        self.placeholder.setText('等待载入录像' if self.entry else '暂无录像素材')
        self.details.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.LeftToRight if self.width() >= 570 else QBoxLayout.TopToBottom
        if self.control_rows.direction() != direction:
            self.control_rows.setDirection(direction)

    def update_position(self, position, *, paused):
        self.position = position
        self.timeline.set_position(position)
        self.stamp.setText(f'{timecode(position)} / {timecode(self.timeline.duration)}')
        kind = 'play' if paused else 'pause'
        if self.play.kind != kind:
            self.play.kind = kind
            self.play.setAccessibleName('播放' if paused else '暂停')
            self.play.setToolTip('播放（空格）' if paused else '暂停（空格）')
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
