"""The live recording summary on the DDCut home page."""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm.follow_folders import PLATFORM_NAMES
from ddm.room_artwork import room_platform
from ddm.ui import ActionButton, ElidedLabel, HintLabel, TitleLabel

from .library_widgets import picture
from .timeline import timecode


class RecordingRow(QFrame):
    def __init__(self, entry, mode, state, action, opened, *, compact=False):
        super().__init__()
        self.setObjectName('replayRecordingRow')
        room = entry['room']
        self.start = entry['created_at']
        row = QHBoxLayout(self)
        row.setContentsMargins(*(6, 4, 6, 4) if compact else (9, 6, 9, 6))
        cover = QLabel('' if compact else '暂无封面')
        cover.setObjectName('replayMediaCover')
        cover.setAlignment(Qt.AlignCenter)
        width, height = (32, 24) if compact else (68, 38)
        cover.setFixedSize(width, height)
        pixmap = picture(entry, 'cover_path', room) or picture(entry, 'avatar_path', room)
        if pixmap and not pixmap.isNull():
            fitted = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            cover.setPixmap(fitted.copy((fitted.width()-width)//2, (fitted.height()-height)//2, width, height))
        row.addWidget(cover)
        title = ' · '.join(dict.fromkeys(str(value) for value in (room.get('uname'), room.get('title')) if value))
        name = ElidedLabel(title or '未命名直播间')
        name.setToolTip(' · '.join(filter(None, (title, mode, state))))
        name.setObjectName('PluginName')
        self.action = None
        self.elapsed = QLabel()
        if compact:
            row.addWidget(name, 1)
            badge = HintLabel('● ' + state)
            badge.setProperty('replayRecordingState', entry['state'])
            if action:
                self.action = ActionButton(state)
                self.action.setObjectName('replayCompactRecordingAction')
                self.action.setAccessibleName(action + ' · ' + title)
                self.action.setToolTip(action + ' · ' + title)
                self.action.clicked.connect(opened)
                row.addWidget(self.action)
            else:
                row.addWidget(badge)
            self.elapsed.setParent(self)
            self.elapsed.hide()
            self.setMaximumWidth(212)
            self.setFixedHeight(38)
            return
        info = QVBoxLayout()
        info.setSpacing(2)
        info.addWidget(name)
        platform = room_platform(room)
        subtitle = ElidedLabel(' · '.join(filter(None, (PLATFORM_NAMES.get(platform, platform), mode))))
        subtitle.setObjectName('SettingsHint')
        info.addWidget(subtitle)
        row.addLayout(info, 1)
        status = QVBoxLayout()
        status.setSpacing(2)
        badge = HintLabel('● ' + state)
        badge.setProperty('replayRecordingState', entry['state'])
        status.addWidget(badge)
        status.addWidget(self.elapsed)
        row.addLayout(status)
        if action:
            self.action = ActionButton(action)
            self.action.clicked.connect(opened)
            row.addWidget(self.action)
        self.elapsed.setVisible(bool(self.start))
        self.tick()

    def tick(self):
        self.elapsed.setText(timecode(time.time() - self.start) if self.start else '—')


class RecordingPanel(QWidget):
    """One bounded row with the full tasks list in a scrollable dialog."""

    def __init__(self, open_source):
        super().__init__()
        self.open_source = open_source
        self.records = ()
        self.rows = []
        self.dialog_rows = []
        self.limit = 0
        self.dialog_filter = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('录制与监控'))
        self.count = HintLabel('0 项录制 · 0 项监控')
        heading.addWidget(self.count)
        heading.addStretch()
        self.more = ActionButton('展开全部')
        self.more.clicked.connect(lambda: self.show_all())
        self.more.hide()
        heading.addWidget(self.more)
        box.addLayout(heading)
        self.cards = QHBoxLayout()
        self.cards.addStretch()
        box.addLayout(self.cards)
        self.empty = HintLabel('暂无录制或监控中的主播')
        box.addWidget(self.empty)
        self.dialog = QDialog(self)
        self.dialog.setWindowTitle('正在录制与监控')
        self.dialog.resize(600, 430)
        dialog_box = QVBoxLayout(self.dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel = QWidget()
        self.all_cards = QVBoxLayout(panel)
        self.all_cards.addStretch()
        scroll.setWidget(panel)
        dialog_box.addWidget(scroll)
        close = ActionButton('关闭')
        close.clicked.connect(self.dialog.close)
        dialog_box.addWidget(close, 0, Qt.AlignRight)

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
        if self.limit != (4 if self.width() >= 650 else 2):
            self.fill_rows()

    def fill_rows(self):
        self.limit = 4 if self.width() >= 650 else 2
        for row in self.rows:
            self.cards.removeWidget(row)
            row.hide()
            row.deleteLater()
        recording = [row for row in self.records if row[3]]
        monitored = [row for row in self.records if not row[3]]
        visible = recording[:self.limit - bool(monitored)]
        visible.extend(monitored[:self.limit - len(visible)])
        self.rows = [self.make_row(row) for row in visible]
        for index, row in enumerate(self.rows):
            self.cards.insertWidget(index, row, 1)
        self.count.setText(f'{len(recording)} 项录制 · {len(monitored)} 项监控')
        self.more.setText(f'展开全部 {len(self.records)} 项')
        self.more.setVisible(len(self.records) > self.limit)
        self.empty.setVisible(not self.records)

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
        self.dialog.setWindowTitle({'recording': '正在录制', 'monitoring': '正在监控'}.get(kind, '录制与监控'))
        self.fill_dialog()
        self.dialog.open()
