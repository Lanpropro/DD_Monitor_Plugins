"""Overview, recent recordings and quick playback for the recording workspace."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm.ui import ActionButton, ElidedLabel, HintLabel, TitleLabel
from ddm.ui.progress import SettingsProgressBar

from .library_data import human_size
from .library_widgets import MediaCard, MediaCover, media_kind, media_type, picture
from .recording_home import RecordingPanel
from .timeline import timecode
from .workspace_shortcuts import ShortcutIcon, WorkspaceShortcuts


def section(name='replayHomeSection'):
    frame = QFrame(objectName=name)
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 12, 16, 14)
    box.setSpacing(12)
    return frame, box


def action(text, callback, box, *, primary=False):
    button = ActionButton(text)
    if primary:
        button.setObjectName('PrimaryButton')
    button.clicked.connect(callback)
    box.addWidget(button)
    return button


class OverviewMetric(QFrame):
    def __init__(self, title, icon, tone):
        super().__init__(objectName='replayHomeSection')
        self.setMinimumHeight(70)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(12)
        row.addWidget(ShortcutIcon(icon, tone))
        labels = QVBoxLayout()
        labels.setSpacing(1)
        caption = ElidedLabel(title)
        caption.setObjectName('SettingsHint')
        labels.addWidget(caption)
        self.value = QLabel('—', objectName='replayOverviewValue')
        labels.addWidget(self.value)
        row.addLayout(labels, 1)
        self.capacity = None
        if icon == 'disk':
            detail = QVBoxLayout()
            detail.setSpacing(6)
            self.capacity = ElidedLabel()
            self.capacity.setObjectName('SettingsHint')
            self.capacity.setAlignment(Qt.AlignRight)
            detail.addWidget(self.capacity)
            self.progress = SettingsProgressBar()
            self.progress.setAccessibleName('录制磁盘已使用比例')
            detail.addWidget(self.progress)
            row.addLayout(detail, 1)
            self.progress.hide()

    def set_disk(self, disk):
        self.value.setText(human_size(disk['free']) if disk else '—')
        self.capacity.setText('总容量 ' + human_size(disk['total']) if disk else '')
        self.progress.setVisible(bool(disk and disk['total']))
        if disk and disk['total']:
            self.progress.setValue(round(100 * (disk['total'] - disk['free']) / disk['total']))
            self.progress.setToolTip(f"{self.progress.value()}% 已用 · {self.capacity.text()}")


class QuickWatch(QFrame):
    def __init__(self, load):
        super().__init__(objectName='replayHomeSection')
        self.load = load
        self.entry, self.position = None, 0
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 12, 16, 14)
        box.setSpacing(12)
        heading = QHBoxLayout()
        title = TitleLabel('快捷回看')
        title.setMinimumHeight(44)
        heading.addWidget(title)
        self.hint = HintLabel()
        heading.addWidget(self.hint)
        heading.addStretch()
        box.addLayout(heading)
        self.cover = None
        self.title = ElidedLabel()
        self.title.setObjectName('replayHomeVideoTitle')
        box.addWidget(self.title)
        self.description = HintLabel('暂无可回看的录像')
        box.addWidget(self.description)
        self.progress = SettingsProgressBar()
        self.progress.setAccessibleName('上次回看进度')
        box.addWidget(self.progress)
        row = QHBoxLayout()
        self.resume = action('继续回看', self.open, row, primary=True)
        self.restart = action('从头播放', self.start_over, row)
        row.addStretch()
        box.addLayout(row)
        box.addStretch()
        self.set_entry(None, 0)

    def open(self):
        if self.entry:
            self.load(self.entry, start=self.position)

    def start_over(self):
        if self.entry:
            self.load(self.entry)

    def set_entry(self, entry, position):
        if entry and entry != self.entry:
            if self.cover is not None:
                self.layout().removeWidget(self.cover)
                self.cover.hide()
                self.cover.deleteLater()
            room = entry.get('room') or {}
            duration = entry.get('duration') or 0
            self.cover = MediaCover(picture(entry, 'cover_path', room), media_type(entry),
                                    timecode(duration) if duration else '待探测')
            self.layout().insertWidget(1, self.cover)
            self.fit_cover()
            title = room.get('title') or entry['title']
            self.title.setText(title)
            self.title.setToolTip(title)
        self.entry, self.position = dict(entry) if entry else None, position
        duration = (entry.get('duration') or 0) if entry else 0
        self.title.setVisible(bool(entry))
        if self.cover:
            self.cover.setVisible(bool(entry))
        self.hint.setText('上次打开' if position else '最近可播放' if entry else '')
        self.description.setText(f'上次看到 {timecode(position, milliseconds=position < 1)}'
                                 if position else '暂无可回看的录像')
        self.description.setVisible(bool(position) or not entry)
        self.progress.setVisible(bool(position and duration))
        self.progress.setValue(round(100 * position / duration) if position and duration else 0)
        self.resume.setText('继续回看' if position else '播放录像')
        self.resume.setVisible(bool(entry))
        self.restart.setVisible(bool(position))

    def fit_cover(self):
        if self.cover:
            self.cover.setFixedHeight(min(258, max(90, round((self.width() - 32) * 9 / 16))))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_cover()


class RecordingHome(QScrollArea):
    def __init__(self, view):
        super().__init__()
        self.setObjectName('replayRecordingHome')
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view = view
        dashboard = QWidget(objectName='replayDashboard')
        self.setWidget(dashboard)
        box = QVBoxLayout(dashboard)
        box.setContentsMargins(0, 0, 4, 4)
        box.setSpacing(14)
        box.addWidget(TitleLabel('总览'))
        self.metrics = QGridLayout()
        self.metrics.setSpacing(12)
        self.tiles = [OverviewMetric(*item) for item in (
            ('正在录制', 'record', 'ERROR'), ('正在监控', 'monitor', 'SUCCESS'),
            ('录制磁盘剩余', 'disk', 'WARNING'), ('已索引素材占用', 'archive', 'ACCENT'),
            ('录像已知时长', 'clock', 'ACCENT'), ('已生成切片', 'cut', 'ACCENT'),
        )]
        box.addLayout(self.metrics)

        activities = QWidget()
        activities.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        activities.setMinimumHeight(126)
        self.middle = QBoxLayout(QBoxLayout.LeftToRight, activities)
        self.middle.setContentsMargins(0, 0, 0, 0)
        box.addWidget(activities)
        sources, source_box = section()
        self.recording_panel = RecordingPanel(view.open_recording_task)
        source_box.addWidget(self.recording_panel)
        source_box.addStretch()
        self.middle.addWidget(sources, 3)
        shortcuts, shortcuts_box = section()
        shortcuts_box.addWidget(TitleLabel('常用功能'))
        self.shortcuts = WorkspaceShortcuts([
            ('剪辑工程', 'cut', view.show_projects), ('封面制作', 'image', view.open_cover),
            ('外部输入', 'input', view.show_inputs), ('录制设置', 'settings', view.settings),
            ('后台任务', 'tasks', lambda checked=False: view.toggle_tasks()),
        ])
        shortcuts_box.addWidget(self.shortcuts)
        shortcuts_box.addStretch()
        self.middle.addWidget(shortcuts, 5)

        self.lower = QBoxLayout(QBoxLayout.LeftToRight)
        box.addLayout(self.lower)
        recent, recent_box = section()
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('最近素材'))
        heading.addStretch()
        action('导入录像', view.import_media, heading)
        recent_box.addLayout(heading)
        self.cards = QGridLayout()
        self.cards.setSpacing(12)
        recent_box.addLayout(self.cards)
        self.empty = HintLabel('暂无录像素材')
        recent_box.addWidget(self.empty)
        recent_box.addStretch()
        footer = QHBoxLayout()
        self.archive = action('全部录像', lambda: view.browse_library('archive'), footer, primary=True)
        action('录播日历', lambda: view.browse_library('archive', calendar=True), footer)
        action('已生成切片', lambda: view.browse_library('clip'), footer)
        footer.addStretch()
        recent_box.addLayout(footer)
        self.lower.addWidget(recent, 5)
        self.quick_watch = QuickWatch(view.load_entry)
        self.lower.addWidget(self.quick_watch, 3)
        box.addStretch()
        self.recent = None
        self.recent_cards = []
        self.placement = None
        self.fit()

    def fit(self):
        width = self.viewport().width()
        recent_columns = 3 if width >= 650 else 2 if width >= 470 else 1
        placement = (3 if width >= 650 else 2, width >= 1160, width >= 1080, recent_columns)
        if placement == self.placement:
            return
        self.placement = placement
        columns, side_tools, side_watch, recent_columns = placement
        for index, tile in enumerate(self.tiles):
            self.metrics.removeWidget(tile)
            self.metrics.addWidget(tile, index // columns, index % columns)
        for index in range(3):
            self.metrics.setColumnStretch(index, int(index < columns))
        self.middle.setDirection(QBoxLayout.LeftToRight if side_tools else QBoxLayout.TopToBottom)
        self.lower.setDirection(QBoxLayout.LeftToRight if side_watch else QBoxLayout.TopToBottom)
        self.place_recent(recent_columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def place_recent(self, columns):
        for index, card in enumerate(self.recent_cards):
            self.cards.removeWidget(card)
            self.cards.addWidget(card, index // columns, index % columns)
        for index in range(3):
            self.cards.setColumnStretch(index, int(index < columns))

    def set_sources(self, records):
        self.recording_panel.set_records(records)
        recordings = sum(bool(row[3]) for row in records)
        self.tiles[0].value.setText(f'{recordings} 项')
        self.tiles[1].value.setText(f'{len(records) - recordings} 项')

    def set_entries(self, entries, active_paths, last_review):
        ordered = sorted((entry for entry in entries if entry['path'] not in active_paths),
                         key=lambda entry: entry.get('created_at') or 0, reverse=True)
        sources = [entry for entry in ordered if media_kind(entry) != 'clip']
        self.archive.setText(f'全部录像 {len(sources)} 项')
        self.tiles[5].value.setText(f'{len(ordered) - len(sources)} 项')
        recent = sources[:3]
        if recent != self.recent:
            self.recent = [dict(entry) for entry in recent]
            for card in self.recent_cards:
                self.cards.removeWidget(card)
                card.hide()
                card.deleteLater()
            self.recent_cards = [MediaCard(entry, lambda _, item=entry: self.view.load_entry(item))
                                 for entry in recent]
            self.place_recent(self.placement[-1])
            self.empty.setVisible(not recent)
        previous = next((entry for entry in sources if entry['path'] == last_review.get('path')), None)
        position = last_review.get('position', 0)
        if previous and 0 < position < (previous.get('duration') or 0) and Path(previous['path']).is_file():
            self.quick_watch.set_entry(previous, position)
        else:
            candidate = next((entry for entry in sources if Path(entry['path']).is_file()), None)
            self.quick_watch.set_entry(candidate, 0)

    def set_stats(self, stats):
        groups = stats['categories']
        size = sum(group['bytes'] for key, group in groups.items() if key != 'buffer')
        duration = sum(groups.get(key, {}).get('duration', 0) for key in ('recording', 'cache'))
        self.tiles[2].set_disk(stats['disk'])
        self.tiles[3].value.setText(human_size(size))
        self.tiles[4].value.setText(timecode(duration))
