"""Recording and monitoring rows, with the tray's compact overflow treatment."""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm import streamer_monitor_panel, theme
from ddm.avatar_widgets import Avatar, FollowAvatar
from ddm.room_artwork import room_platform
from ddm.sidebar_navigation import NavigationButton
from ddm.streamer_monitor_panel import STATUS_LABELS, monitor_platform_badge, monitor_status_badge
from ddm.ui import ActionButton, ElidedLabel, HintLabel, TitleLabel

from .library_widgets import picture
from .timeline import timecode


class RecordingRow(QFrame):
    def __init__(self, entry, mode, state, action, opened, *, compact=False):
        super().__init__()
        self.setObjectName('replayRecordingRow')
        room = entry['room']
        self.start = entry['created_at']
        self.opened = opened if action else None
        self.setProperty('compactOverview', compact)
        self.setProperty('overviewAction', bool(self.opened))
        if self.opened:
            self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(*(2, 2, 6, 2) if compact else (7, 4, 7, 4))
        row.setSpacing(8)
        margin, size = (3, 34) if compact else (6, 38)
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
            logo = 13 if compact else 16
            monitor_platform_badge(portrait, platform, logo).move(margin + size - logo, margin + size - logo)
        row.addWidget(portrait)

        identity = QVBoxLayout()
        identity.setSpacing(0)
        identity.setAlignment(Qt.AlignVCenter)
        name = ElidedLabel(title)
        name.setTextFormat(Qt.PlainText)
        name.setToolTip(title)
        if compact:
            name.setObjectName('replayMediaTitle')
        identity.addWidget(name)
        account_id = entry.get('account_id') or room.get('anchor_uid') or room.get('uid')
        room_id = entry.get('display_room_id') or room.get('room_id')
        identifier = f'ID {account_id}' if account_id else f'房间号 {room_id}' if room_id else mode
        label = ElidedLabel((room.get('title') or identifier) if compact else identifier)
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
        if compact and action:
            self.action = ActionButton(STATUS_LABELS[room_state])
            self.action.setObjectName('replayCompactRecordingAction')
            self.action.setAccessibleName(action + ' · ' + title)
            self.action.setToolTip(action + ' · ' + title)
            self.action.clicked.connect(opened)
            self.status = self.action
        elif compact:
            self.status = QLabel(STATUS_LABELS[room_state], objectName='replayOverviewStatus')
        else:
            self.status = (monitor_status_badge(room_state, live=live) if apply_badge
                           else monitor_status_badge(room_state))
        if compact and apply_badge:
            apply_badge(self.status, room_state, live=live)
        detail = self.status.accessibleDescription() if apply_badge else state
        self.setToolTip(' · '.join(filter(None, (title, identifier, mode if action else '', detail))))
        status.addWidget(self.status, 0, Qt.AlignRight)
        status.addWidget(self.elapsed, 0, Qt.AlignRight)
        row.addLayout(status)
        if not compact and action:
            self.action = ActionButton(action)
            self.action.clicked.connect(opened)
            row.addWidget(self.action)
        if compact:
            self.setMaximumWidth(336)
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


class MonitorOverflow(ActionButton):
    def __init__(self):
        super().__init__()
        self.setObjectName('replayMonitorOverflow')
        self.content = QHBoxLayout(self)
        self.content.setContentsMargins(7, 4, 7, 4)
        self.content.setSpacing(4)
        self.stack = None
        self.count = QLabel(objectName='replayOverviewStatus')
        self.count.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.content.addWidget(self.count)
        self.setFixedHeight(32)

    def set_rows(self, records):
        if self.stack is not None:
            self.content.removeWidget(self.stack)
            self.stack.hide()
            self.stack.deleteLater()
        self.stack = QWidget()
        self.stack.setAttribute(Qt.WA_TransparentForMouseEvents)
        size, stride = 22, 14
        for index, (entry, _, _, _) in enumerate(records[:3]):
            room = entry['room']
            title = room.get('uname') or room.get('title') or '?'
            avatar = Avatar(title, index, size=size, parent=self.stack)
            avatar.set_pixmap_image(picture(entry, 'avatar_path', room), ring=True)
            avatar.move(index * stride, 0)
        self.stack.setFixedSize(size + stride * max(0, min(3, len(records)) - 1), size)
        self.content.insertWidget(0, self.stack)
        self.count.setText(f'+{len(records)}')
        label = f'展开全部，另有 {len(records)} 位主播'
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setFixedWidth(self.stack.width() + self.count.sizeHint().width() + 18)


class RecordingPanel(QWidget):
    """Two rows of compact sources and a scrollable dialog for the full list."""

    def __init__(self, open_source):
        super().__init__()
        self.open_source = open_source
        self.records = ()
        self.rows = []
        self.dialog_rows = []
        self.dialog_filter = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('录制动态'))
        self.count = ElidedLabel()
        self.count.setObjectName('SettingsHint')
        heading.addWidget(self.count, 1)
        box.addLayout(heading)
        self.columns = 1
        self.cards = QGridLayout()
        self.cards.setSpacing(8)
        self.more = MonitorOverflow()
        self.more.clicked.connect(lambda: self.show_all())
        self.more.hide()
        heading.addWidget(self.more)
        self.all_button = ActionButton('全部  ›')
        self.all_button.setProperty('homeLink', True)
        self.all_button.setAccessibleName('全部录制与监控')
        self.all_button.clicked.connect(lambda: self.show_all())
        heading.addWidget(self.all_button)
        strip = QHBoxLayout()
        strip.setSpacing(0)
        strip.addLayout(self.cards, 1)
        strip.addStretch()
        box.addLayout(strip)
        self.empty = HintLabel('暂无录制或监控中的主播')
        self.empty.setAlignment(Qt.AlignCenter)
        self.recording_settings = ActionButton('录制设置')
        self.recording_settings.setProperty('workflowAction', True)
        box.addWidget(self.empty)
        box.addWidget(self.recording_settings, 0, Qt.AlignCenter)
        self.dialog = QDialog(self)
        self.dialog.resize(398, 360)
        dialog_box = QVBoxLayout(self.dialog)
        dialog_heading = QHBoxLayout()
        self.dialog_title = TitleLabel()
        dialog_heading.addWidget(self.dialog_title, 1)
        close = NavigationButton('关闭录制与监控', 'close')
        close.clicked.connect(self.dialog.close)
        dialog_heading.addWidget(close)
        dialog_box.addLayout(dialog_heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel = QWidget()
        self.all_cards = QVBoxLayout(panel)
        self.all_cards.addStretch()
        scroll.setWidget(panel)
        dialog_box.addWidget(scroll)

    def make_row(self, row, from_dialog=False):
        entry, mode, state, action = row
        def opened():
            if from_dialog:
                self.dialog.close()
            self.open_source(entry['source_id'], entry['session_id'])
        return RecordingRow(entry, mode, state, action, opened, compact=not from_dialog)

    def set_records(self, records):
        if records != self.records:
            self.records = records
            self.fill_rows()
            if self.dialog.isVisible():
                self.fill_dialog()
        for row in self.rows + self.dialog_rows:
            row.tick()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        gap = self.cards.horizontalSpacing()
        columns = max(1, (event.size().width() + gap) // (256 + gap))
        if columns != self.columns:
            reflow = len(self.records) > min(columns, self.columns)
            self.columns = columns
            if reflow:
                self.fill_rows()

    def fill_rows(self):
        for row in self.rows:
            self.cards.removeWidget(row)
            row.hide()
            row.deleteLater()
        recording = [row for row in self.records if row[3]]
        monitored = [row for row in self.records if not row[3]]
        ordered = recording + monitored
        visible = ordered[:2 * self.columns]
        self.rows = [self.make_row(row) for row in visible]
        used = min(self.columns, len(self.rows))
        for column in range(max(self.cards.columnCount(), used)):
            self.cards.setColumnStretch(column, int(column < used))
        for index, row in enumerate(self.rows):
            self.cards.addWidget(row, index // self.columns, index % self.columns)
        self.count.setText(f'{len(recording)} 项录制 · {len(monitored)} 项监控' if self.records else '')
        self.count.setToolTip(self.count.text())
        hidden = ordered[len(visible):]
        if hidden:
            self.more.set_rows(hidden)
        self.more.setVisible(bool(hidden))
        self.empty.setVisible(not self.records)
        self.recording_settings.setVisible(not self.records)

    def fill_dialog(self):
        for row in self.dialog_rows:
            self.all_cards.removeWidget(row)
            row.hide()
            row.deleteLater()
        rows = [row for row in self.records
                if self.dialog_filter is None or bool(row[3]) == (self.dialog_filter == 'recording')]
        self.dialog_rows = [self.make_row(row, from_dialog=True) for row in rows]
        for index, row in enumerate(self.dialog_rows):
            self.all_cards.insertWidget(index, row)

    def show_all(self, kind=None):
        self.dialog_filter = kind
        title = {'recording': '正在录制', 'monitoring': '正在监控'}.get(kind, '录制与监控')
        self.dialog.setWindowTitle(title)
        self.dialog_title.setText(title)
        self.fill_dialog()
        self.dialog.open()
