"""The compact controls for playback on the recording home page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPolygonF
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout

from ddm import theme
from ddm.ui import ActionButton, ElidedLabel, TitleLabel

from .library_widgets import MediaCover, media_type, picture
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
        self.full = ActionButton('打开完整回看')
        self.full.setObjectName('PrimaryButton')
        self.full.clicked.connect(view.open_full_from_home)
        header.addWidget(self.full)
        box.addLayout(header)
        self.surface = QStackedWidget()
        self.surface.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.surface.setMinimumHeight(96)
        self.poster = ActionButton()
        self.poster.setObjectName('replayHomePoster')
        self.poster.setAccessibleName('播放选中的素材')
        self.poster.clicked.connect(view.toggle_home_play)
        self.poster_grid = QGridLayout(self.poster)
        self.poster_grid.setContentsMargins(0, 0, 0, 0)
        self.cover = None
        self.surface.addWidget(self.poster)
        self.surface.addWidget(preview)
        preview.clicked.connect(view.toggle_home_play)
        box.addWidget(self.surface, 1)
        self.timeline = HomeTimeline()
        self.timeline.seekRequested.connect(view.seek_home)
        self.timeline.selectionChanged.connect(view.set_selection)
        box.addWidget(self.timeline)
        controls = QHBoxLayout()
        self.play = self.add_button(controls, '播放', view.toggle_home_play)
        self.mute = self.add_button(controls, '开启声音', view.toggle_home_mute)
        self.stamp = ElidedLabel()
        self.stamp.setObjectName('SettingsHint')
        controls.addWidget(self.stamp, 1)
        self.control_rows = QBoxLayout(QBoxLayout.TopToBottom)
        self.control_rows.addLayout(controls, 1)
        tools = QHBoxLayout()
        self.marks = self.add_button(tools, '标记 M', lambda: view.add_marker(instant=True))
        self.in_point = self.add_button(tools, '设入点 I', lambda: view.set_home_point(0))
        self.out_point = self.add_button(tools, '设出点 O', lambda: view.set_home_point(1))
        tools.addStretch()
        self.chat = self.add_button(tools, '弹幕', view.toggle_home_chat)
        self.chat.setCheckable(True)
        self.heat = self.add_button(tools, '弹幕热度', view.sync_home_review)
        self.heat.setCheckable(True)
        self.heat.setChecked(True)
        self.control_rows.addLayout(tools)
        box.addLayout(self.control_rows)
        self.details = ElidedLabel()
        self.details.setObjectName('SettingsHint')
        box.addWidget(self.details)
        self.set_candidate(None)

    @staticmethod
    def add_button(layout, text, slot):
        button = ActionButton(text)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def set_candidate(self, entry, position=0):
        self.entry, self.position, self.ready = entry, position, False
        self.draft = [None, None]
        self.surface.setCurrentWidget(self.poster)
        if self.cover is not None:
            self.poster_grid.removeWidget(self.cover)
            self.cover.hide()
            self.cover.deleteLater()
            self.cover = None
        self.poster.setText('选择素材后播放' if not entry else '▶')
        if entry:
            room = entry.get('room') or {}
            title = room.get('title') or entry['title']
            self.title.setText(title)
            self.title.setToolTip(title)
            self.cover = MediaCover(picture(entry, 'cover_path', room), media_type(entry), '')
            self.cover.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            self.poster_grid.addWidget(self.cover, 0, 0)
            overlay = ActionButton('▶', self.cover)
            overlay.setAccessibleName('播放')
            overlay.clicked.connect(self.view.toggle_home_play)
            layout = QVBoxLayout(self.cover)
            layout.addWidget(overlay, 0, Qt.AlignCenter)
            overlay.setAttribute(Qt.WA_TransparentForMouseEvents)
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
        self.surface.setCurrentWidget(self.preview if ready else self.poster)
        for button in (self.marks, self.in_point, self.out_point, self.chat, self.mute):
            button.setEnabled(ready)
        self.play.setEnabled(bool(self.entry))
        self.full.setEnabled(bool(self.entry))
        self.poster.setEnabled(bool(self.entry))
        self.details.setText('默认暂停，点击播放' if self.entry else '暂无录像素材')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.LeftToRight if self.width() >= 735 else QBoxLayout.TopToBottom
        if self.control_rows.direction() != direction:
            self.control_rows.setDirection(direction)

    def update_position(self, position, *, paused):
        self.position = position
        self.timeline.set_position(position)
        self.stamp.setText(f'{timecode(position)} / {timecode(self.timeline.duration)}')
        self.play.setText('播放' if paused else '暂停')
