"""Inline recording and monitoring cards for the overview."""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm import streamer_monitor_panel, theme
from ddm.avatar_widgets import Avatar, FollowAvatar
from ddm.room_artwork import room_platform
from ddm.streamer_monitor_panel import STATUS_LABELS, monitor_platform_badge
from ddm.ui import ActionButton, ElidedLabel, HintLabel, TitleLabel

from .library_widgets import picture
from .timeline import timecode


class RecordingRow(QFrame):
    def __init__(self, entry, mode, state, action, opened):
        super().__init__()
        self.setObjectName('replayRecordingRow')
        room = entry['room']
        self.start = entry['created_at']
        self.opened = opened if action else None
        self.setProperty('overviewAction', bool(self.opened))
        if self.opened:
            self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 6, 2)
        row.setSpacing(8)
        margin, size = 3, 34
        portrait = QWidget()
        portrait.setFixedSize(size + 2 * margin, size + 2 * margin)
        title = room.get('uname') or room.get('title') or '未命名直播间'
        if entry['state'] == 'recording':
            avatar = FollowAvatar(title, 2, size=portrait.width(), ring_margin=margin,
                                  recording_color=theme.PINK, parent=portrait)
            avatar.set_recording_state('recording')
        else:
            avatar = Avatar(title, 2, size=size, parent=portrait)
            avatar.move(margin, margin)
        avatar.set_pixmap_image(picture(entry, 'avatar_path', room))
        platform = room_platform(room)
        if platform:
            logo = 13
            monitor_platform_badge(portrait, platform, logo).move(margin + size - logo, margin + size - logo)
        row.addWidget(portrait)

        identity = QVBoxLayout()
        identity.setSpacing(0)
        identity.setAlignment(Qt.AlignVCenter)
        name = ElidedLabel(title)
        name.setTextFormat(Qt.PlainText)
        name.setToolTip(title)
        name.setObjectName('replayMediaTitle')
        identity.addWidget(name)
        account_id = entry.get('account_id') or room.get('anchor_uid') or room.get('uid')
        room_id = entry.get('display_room_id') or room.get('room_id')
        identifier = f'ID {account_id}' if account_id else f'房间号 {room_id}' if room_id else mode
        label = ElidedLabel(room.get('title') or identifier)
        label.setTextFormat(Qt.PlainText)
        label.setObjectName('AppSubtitle')
        label.setToolTip(identifier)
        identity.addWidget(label)
        row.addLayout(identity, 1)
        self.action = None
        self.elapsed = QLabel(objectName='AppSubtitle')
        self.elapsed.setAccessibleName('录制时长')
        self.elapsed.setVisible(bool(self.start))
        status = QVBoxLayout()
        status.setSpacing(1)
        status.setAlignment(Qt.AlignVCenter)
        room_state, live = entry['state'], entry.get('live')
        apply_badge = getattr(streamer_monitor_panel, 'apply_monitor_status_badge', None)
        if action:
            self.action = ActionButton(STATUS_LABELS[room_state])
            self.action.setObjectName('replayCompactRecordingAction')
            self.action.setAccessibleName(action + ' · ' + title)
            self.action.setToolTip(action + ' · ' + title)
            self.action.clicked.connect(opened)
            self.status = self.action
        else:
            self.status = QLabel(STATUS_LABELS[room_state], objectName='replayOverviewStatus')
        if apply_badge:
            apply_badge(self.status, room_state, live=live)
        detail = self.status.accessibleDescription() if apply_badge else state
        self.setToolTip(' · '.join(filter(None, (title, identifier, mode if action else '', detail))))
        status.addWidget(self.status, 0, Qt.AlignRight)
        status.addWidget(self.elapsed, 0, Qt.AlignRight)
        row.addLayout(status)
        self.setFixedHeight(48)
        self.tick()

    def tick(self):
        if self.start and not self.elapsed.isHidden():
            self.elapsed.setText(timecode(time.time() - self.start))

    def mouseReleaseEvent(self, event):
        if self.opened and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            event.accept()
            self.opened()
            return
        super().mouseReleaseEvent(event)


class RecordingPanel(QWidget):
    """Keep every source in the overview without growing the dashboard."""

    def __init__(self, open_source):
        super().__init__()
        self.open_source = open_source
        self.records = ()
        self.rows = []
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('录制动态'))
        self.count = ElidedLabel()
        self.count.setObjectName('SettingsHint')
        heading.addWidget(self.count, 1)
        box.addLayout(heading)

        self.scroll = QScrollArea()
        self.scroll.setAccessibleName('录制动态')
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.scroll.setMinimumHeight(48)
        self.scroll.hide()
        box.addWidget(self.scroll, 1)
        content = QWidget()
        self.columns = 1
        self.cards = QGridLayout()
        self.cards.setSpacing(8)
        self.cards.setAlignment(Qt.AlignTop)
        strip = QHBoxLayout(content)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(0)
        strip.addStretch()
        strip.addLayout(self.cards, 1)
        strip.addStretch()
        self.scroll.setWidget(content)
        content.setAutoFillBackground(False)

        self.empty = HintLabel('暂无录制或监控中的主播')
        self.empty.setAlignment(Qt.AlignCenter)
        self.recording_settings = ActionButton('录制设置')
        self.recording_settings.setProperty('workflowAction', True)
        box.addWidget(self.empty)
        box.addWidget(self.recording_settings, 0, Qt.AlignCenter)

    def make_row(self, row):
        entry, mode, state, action = row
        def opened():
            self.open_source(entry['source_id'], entry['session_id'])
        return RecordingRow(entry, mode, state, action, opened)

    def set_records(self, records):
        if records != self.records:
            self.records = records
            self.fill_rows()
        for row in self.rows:
            row.tick()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        gap = self.cards.horizontalSpacing()
        columns = max(1, (event.size().width() + gap) // (256 + gap))
        if columns != self.columns:
            self.columns = columns
            self.arrange_rows()

    def fill_rows(self):
        for row in self.rows:
            self.cards.removeWidget(row)
            row.hide()
            row.deleteLater()
        recording = [row for row in self.records if row[3]]
        monitored = [row for row in self.records if not row[3]]
        self.rows = [self.make_row(row) for row in recording + monitored]
        self.arrange_rows()
        self.count.setText(f'{len(recording)} 项录制 · {len(monitored)} 项监控' if self.records else '')
        self.count.setToolTip(self.count.text())
        self.scroll.setVisible(bool(self.records))
        self.empty.setVisible(not self.records)
        self.recording_settings.setVisible(not self.records)

    def arrange_rows(self):
        used = min(self.columns, len(self.rows))
        for column in range(max(self.cards.columnCount(), used)):
            self.cards.setColumnStretch(column, int(column < used))
        for index, row in enumerate(self.rows):
            # Let two cards fill the strip right up to the three-column breakpoint.
            row.setMaximumWidth(388 if used > 1 else 336)
            self.cards.addWidget(row, index // self.columns, index % self.columns)
            row.show()

    def scroll_to(self, kind):
        for row in self.rows:
            if bool(row.action) == (kind == 'recording'):
                self.scroll.verticalScrollBar().setValue(row.y())
                break
