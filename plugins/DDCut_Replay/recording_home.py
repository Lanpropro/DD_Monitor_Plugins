"""The live recording summary on the DDCut home page."""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm.follow_folders import PLATFORM_NAMES
from ddm.room_artwork import room_platform
from ddm.ui import ActionButton, ElidedLabel, HintLabel, TitleLabel

from .library_widgets import picture
from .timeline import timecode


class RecordingRow(QFrame):
    def __init__(self, entry, mode, state, action, opened, parent=None):
        super().__init__(parent)
        self.setObjectName('replayRecordingRow')
        room = entry['room']
        self.start = entry['created_at']
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 6, 9, 6)
        cover = QLabel('暂无封面')
        cover.setObjectName('replayMediaCover')
        cover.setAlignment(Qt.AlignCenter)
        cover.setFixedSize(68, 38)
        pixmap = picture(entry, 'cover_path', room) or picture(entry, 'avatar_path', room)
        if pixmap and not pixmap.isNull():
            fitted = pixmap.scaled(68, 38, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            cover.setPixmap(fitted.copy((fitted.width() - 68) // 2, (fitted.height() - 38) // 2, 68, 38))
        row.addWidget(cover)
        info = QVBoxLayout()
        info.setSpacing(2)
        title = ' · '.join(dict.fromkeys(str(value) for value in (room.get('uname'), room.get('title')) if value))
        name = ElidedLabel(title or '未命名直播间')
        name.setToolTip(title)
        name.setObjectName('PluginName')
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
        self.elapsed = QLabel()
        status.addWidget(self.elapsed)
        row.addLayout(status)
        self.action = None
        if action:
            self.action = ActionButton(action)
            self.action.clicked.connect(opened)
            row.addWidget(self.action)
        self.elapsed.setVisible(bool(self.start))
        self.tick()

    def tick(self):
        self.elapsed.setText(timecode(time.time() - self.start) if self.start else '—')


class RecordingPanel(QWidget):
    """Reuse paired rows while the same set of sessions is being recorded."""

    def __init__(self, open_source):
        super().__init__()
        self.open_source = open_source
        self.records = ()
        self.rows = []
        self.dialog_rows = []
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('正在录制与监控'))
        self.count = HintLabel('0 项录制 · 0 项监控')
        heading.addWidget(self.count)
        heading.addStretch()
        self.more = ActionButton('查看全部')
        self.more.clicked.connect(self.show_all)
        self.more.hide()
        heading.addWidget(self.more)
        box.addLayout(heading)
        self.cards = QGridLayout()
        self.cards.setColumnStretch(0, 1)
        self.cards.setColumnStretch(1, 1)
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
        return RecordingRow(entry, mode, state, action, opened)

    def set_records(self, records):
        if records != self.records:
            self.records = records
            for row in self.rows:
                self.cards.removeWidget(row)
                row.hide()
                row.deleteLater()
            recording = [row for row in records if row[3]]
            monitored = [row for row in records if not row[3]]
            visible = recording[:3 if monitored else 4]
            visible.extend(monitored[:4-len(visible)])
            self.rows = [self.make_row(row) for row in visible]
            for index, row in enumerate(self.rows):
                self.cards.addWidget(row, index // 2, index % 2, 1, 2 if len(records) == 1 else 1)
            self.count.setText(f'{len(recording)} 项录制 · {len(monitored)} 项监控')
            self.more.setVisible(len(records) > 4)
            self.empty.setVisible(not records)
            if self.dialog.isVisible():
                self.fill_dialog()
        for row in self.rows + self.dialog_rows:
            row.tick()

    def fill_dialog(self):
        for row in self.dialog_rows:
            self.all_cards.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.dialog_rows = [self.make_row(row, from_dialog=True) for row in self.records]
        for index, row in enumerate(self.dialog_rows):
            self.all_cards.insertWidget(index, row)

    def show_all(self):
        self.fill_dialog()
        self.dialog.open()
