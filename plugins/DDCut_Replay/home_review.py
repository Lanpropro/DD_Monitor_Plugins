"""The compact controls for playback on the recording home page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QVBoxLayout

from ddm import theme
from ddm.dock_feedback import icon_color
from ddm.playback_controls import PauseButton, VolumeButton
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ElidedLabel, TitleLabel

from .timeline import Timeline, timecode


class HomeTimeline(Timeline):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(0)
        self.setFixedHeight(70)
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
        if self.selected_range >= 0:
            left, right = self.x_for(self.start), self.x_for(self.end)
            fill = QColor(accent)
            fill.setAlpha(82)
            painter.fillRect(QRectF(left, track.top(), right - left, track.height()), fill)
            for x in (left, right):
                painter.fillRect(QRectF(x - 2, track.top() - 2, 4, track.height() + 4), accent)
        if track.left() <= position <= track.right():
            painter.setBrush(theme.qcolor(theme.TEXT1))
            painter.drawEllipse(QPointF(position, track.center().y()), 4, 4)
        painter.restore()
        painter.setBrush(accent)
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
    """The three review tools without an icon in the host rail."""

    def _paint_icon(self, painter):
        if self.kind not in ('in_point', 'out_point', 'chat'):
            return super()._paint_icon(painter)
        painter.setPen(QPen(icon_color(self), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        if self.kind == 'chat':
            painter.drawRoundedRect(QRectF(-7.5, -6, 15, 11), 2, 2)
            painter.drawLine(QPointF(-4, -2.5), QPointF(4.5, -2.5))
            painter.drawLine(QPointF(-4, .7), QPointF(2, .7))
            painter.drawLine(QPointF(-4, 5), QPointF(-5.5, 7.5))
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
        self.play = PauseButton(size=34)
        self.play.setObjectName('IconButton')
        self.play.setFixedSize(34, 34)
        self.play.clicked.connect(view.toggle_home_play)
        controls.addWidget(self.play)
        self.mute = VolumeButton(size=34)
        self.mute.setObjectName('IconButton')
        self.mute.clicked.connect(view.toggle_home_mute)
        self.mute.volumeChanged.connect(view.set_home_volume)
        controls.addWidget(self.mute)
        self.set_audio(True, 50)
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
        self.timeline.heat_points = []
        self.timeline.set_duration((entry.get('duration') or 0) if entry else 0, reset=True)
        self.set_active(False)
        self.update_position(position, paused=True)

    def set_active(self, ready):
        self.ready = ready
        self.surface.setCurrentWidget(self.preview if ready else self.placeholder)
        for button in (self.marks, self.in_point, self.out_point, self.chat, self.mute):
            button.setEnabled(ready)
        self.play.setEnabled(bool(self.entry))
        self.full.setEnabled(bool(self.entry))
        if not ready:
            self.chat.setChecked(False)
        self.placeholder.setText('等待载入录像' if self.entry else '暂无录像素材')
        self.details.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.LeftToRight if self.width() >= 495 else QBoxLayout.TopToBottom
        if self.control_rows.direction() != direction:
            self.control_rows.setDirection(direction)

    def update_position(self, position, *, paused):
        self.position = position
        self.timeline.set_position(position)
        self.stamp.setText(f'{timecode(position)} / {timecode(self.timeline.duration)}')
        if self.play.paused != paused or not self.play.accessibleName():
            self.play.set_paused(paused)
            self.play.setAccessibleName('播放' if paused else '暂停')
            self.play.setToolTip('播放（空格）' if paused else '暂停（空格）')

    def set_audio(self, muted, volume):
        self.mute.set_state(muted, round(volume) if volume is not None else self.mute.level)
        label = '开启声音' if muted else '静音'
        self.mute.setAccessibleName(label)
        self.mute.setToolTip(label + ' · 滚轮调音量')
