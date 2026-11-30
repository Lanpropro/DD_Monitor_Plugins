"""Overview, recent recordings and quick playback for the recording workspace."""
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QModelIndex, Qt
from PySide6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidgetItem, QMessageBox, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm import theme
from ddm.search import matches_query
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import SelectControl, ActionButton, ElidedLabel, HintLabel, TitleLabel
from ddm.ui.progress import SettingsProgressBar

from .library_data import human_size
from .library_widgets import MediaCard, RecentMediaGrid, media_kind
from .home_review import HomeReview
from .home_appearance import OverviewCard, OverviewCardMaterial, overview_appearance, overview_controls_style
from .recording_home import RecordingPanel
from .timeline import timecode
from .workspace_shortcuts import ShortcutIcon, WorkspaceShortcuts


def section(material):
    frame = OverviewCard(material)
    box = QVBoxLayout(frame)
    box.setContentsMargins(14, 10, 14, 12)
    box.setSpacing(7)
    return frame, box


def action(text, callback, box, *, primary=False):
    button = ActionButton(text)
    if primary:
        button.setObjectName('PrimaryButton')
    button.clicked.connect(callback)
    box.addWidget(button)
    return button


class OverviewMetric(ActionButton):
    def __init__(self, material, title, icon, opened):
        super().__init__()
        self.material = material
        material.cards.append(self)
        self.setObjectName('replayOverviewMetric')
        self.setAccessibleName(title)
        self.clicked.connect(opened)
        self.setMinimumHeight(59)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 5, 12, 5)
        row.setSpacing(12)
        row.addWidget(ShortcutIcon(icon))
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
        row.addWidget(HintLabel('›'))
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        self.material.paint(self, highlighted=self.underMouse() or self.hasFocus())
        super().paintEvent(event)

    def set_disk(self, disk):
        self.value.setText(human_size(disk['free']) if disk else '—')
        self.capacity.setText('总容量 ' + human_size(disk['total']) if disk else '')
        self.progress.setVisible(bool(disk and disk['total']))
        if disk and disk['total']:
            self.progress.setValue(round(100 * (disk['total'] - disk['free']) / disk['total']))
            self.progress.setToolTip(f"{self.progress.value()}% 已用 · {self.capacity.text()}")


class RecordingHome(QScrollArea):
    def __init__(self, view, preview):
        super().__init__()
        self.setObjectName('replayRecordingHome')
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view = view
        dashboard = self.dashboard = QWidget()
        dashboard.setObjectName('replayDashboard')
        self.setWidget(dashboard)
        dashboard.setAutoFillBackground(False)
        self.card_material = OverviewCardMaterial(view.owner.context, dashboard)
        box = QVBoxLayout(dashboard)
        box.setContentsMargins(0, 0, 4, 4)
        box.setSpacing(10)
        box.addWidget(TitleLabel('总览'))
        self.metrics = QGridLayout()
        self.metrics.setSpacing(8)
        self.recording_panel = RecordingPanel(view.open_recording_task)
        self.tiles = [OverviewMetric(self.card_material, *item) for item in (
            ('正在录制', 'record', lambda: self.recording_panel.show_all('recording')),
            ('正在监控', 'monitor', lambda: self.recording_panel.show_all('monitoring')),
            ('录制磁盘剩余', 'disk', self.show_disk),
            ('已索引素材占用', 'archive', lambda: view.browse_library('archive')),
            ('录像已知时长', 'clock', lambda: view.browse_library('archive')),
            ('已生成切片', 'cut', lambda: view.browse_library('clip')),
        )]
        box.addLayout(self.metrics)

        activities = QWidget()
        activities.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.middle = QBoxLayout(QBoxLayout.LeftToRight, activities)
        self.middle.setContentsMargins(0, 0, 0, 0)
        box.addWidget(activities)
        sources, source_box = section(self.card_material)
        source_box.addWidget(self.recording_panel)
        source_box.addStretch()
        self.middle.addWidget(sources, 5)
        shortcuts, shortcuts_box = section(self.card_material)
        function_header = QHBoxLayout()
        function_header.addWidget(TitleLabel('常用功能'), 1)
        self.plugin_settings = NavigationButton('插件设置', 'settings')
        self.plugin_settings.clicked.connect(view.open_plugin_settings)
        function_header.addWidget(self.plugin_settings)
        shortcuts_box.addLayout(function_header)
        self.shortcuts = WorkspaceShortcuts([
            ('素材预览', 'play', view.open_full_from_home),
            ('剪辑工程', 'cut', view.open_recent_project), ('封面制作', 'image', view.open_cover),
            ('外部输入', 'input', view.show_inputs),
            ('后台任务', 'tasks', lambda checked=False: view.toggle_tasks()),
        ])
        shortcuts_box.addWidget(self.shortcuts)
        shortcuts_box.addStretch()
        self.middle.addWidget(shortcuts, 6)

        self.lower = QHBoxLayout()
        box.addLayout(self.lower, 1)
        recent, recent_box = section(self.card_material)
        recent.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('最近素材'))
        heading.addStretch()
        self.import_button = ActionButton()
        self.import_button.setObjectName('replayOverviewUpload')
        self.import_button.setAccessibleName('导入录像')
        self.import_button.setToolTip('导入本地录像')
        self.import_button.setFixedSize(max(32, theme.CONTROL_HEIGHT), max(32, theme.CONTROL_HEIGHT))
        upload = QHBoxLayout(self.import_button)
        upload.setContentsMargins(0, 0, 0, 0)
        upload.addWidget(ShortcutIcon('upload', surface=False), 0, Qt.AlignCenter)
        self.import_button.clicked.connect(view.import_media)
        heading.addWidget(self.import_button)
        self.show_watch = NavigationButton('显示快捷回看', 'layout')
        self.show_watch.clicked.connect(lambda: view.set_home_watch_visible(True))
        heading.addWidget(self.show_watch)
        recent_box.addLayout(heading)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索标题、主播或文件名')
        self.search.setAccessibleName('搜索最近素材')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(0)
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        filters.addWidget(self.search, 1)
        self.kind = SelectControl()
        self.kind.setAccessibleName('最近素材类型')
        for key, label in (('', '全部类型'), ('original', '原版录像'), ('material', '切片素材'),
                           ('replay', '即时重放'), ('local', '本地视频')):
            self.kind.addItem(label, key)
        filters.addWidget(self.kind)
        recent_box.addLayout(filters)
        self.assets = RecentMediaGrid(max_columns=2)
        self.assets.setAccessibleName('最近素材，单击载入到快捷回看')
        self.assets.setMinimumWidth(0)
        self.assets.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.assets.itemClicked.connect(self.open_item)
        self.assets.itemActivated.connect(self.open_item)
        recent_box.addWidget(self.assets, 1)
        self.empty = HintLabel('暂无录像素材')
        recent_box.addWidget(self.empty)
        footer = QHBoxLayout()
        self.archive = action('全部录像', lambda: view.browse_library('archive'), footer)
        action('录播日历', lambda: view.browse_library('archive', calendar=True), footer)
        footer.addStretch()
        recent_box.addLayout(footer)
        self.lower.addWidget(recent, 4)
        self.watch = HomeReview(view, preview, self.card_material)
        self.watch_visible = bool(view.hub.preferences.get('home_watch_visible', True))
        for key, control in (('play', self.watch.play), ('mark', self.watch.marks),
                             ('in', self.watch.in_point), ('out', self.watch.out_point)):
            view.keyboard.bind(key, self, lambda button=control: self.use_watch_shortcut(button))
        self.watch.timeline.bind_seek_shortcuts(view.keyboard)
        self.lower.addWidget(self.watch, 7)
        self.assets_by_path = {}
        self.signature = []
        self.placement = None
        self.disk = None
        self.set_watch_visible(self.watch_visible)
        self.apply_overview_appearance()
        theme.signals().changed.connect(self.apply_overview_appearance)
        self.search.textChanged.connect(self.filter_assets)
        self.kind.currentIndexChanged.connect(self.filter_assets)
        self.fit()

    def apply_overview_appearance(self, *_):
        material, opacity, placement = overview_appearance(self.view.hub.preferences)
        self.lower.setDirection(QBoxLayout.RightToLeft if placement == 'watch' else QBoxLayout.LeftToRight)
        self.card_material.set_material(material, opacity)
        control_style = overview_controls_style(material)
        if control_style != self.styleSheet():
            self.setStyleSheet(control_style)

    def fit(self):
        width = self.viewport().width()
        placement = (3 if width >= 650 else 2, width >= 920)
        if placement == self.placement:
            return
        self.placement = placement
        columns, side_tools = placement
        for index, tile in enumerate(self.tiles):
            self.metrics.removeWidget(tile)
            self.metrics.addWidget(tile, index // columns, index % columns)
        for index in range(3):
            self.metrics.setColumnStretch(index, int(index < columns))
        self.middle.setDirection(QBoxLayout.LeftToRight if side_tools else QBoxLayout.TopToBottom)
        self.middle.activate()
        self.dashboard.layout().activate()

    def resizeEvent(self, event):
        self.fit()
        super().resizeEvent(event)
        # The shortcut and playback rows wrap at their own assigned widths.
        # Propagate their new heights before Qt paints the surrounding cards.
        for widget in (self.shortcuts, self.shortcuts.parentWidget(), self.middle.parentWidget(),
                       self.watch, self.dashboard):
            widget.layout().activate()
        QCoreApplication.sendPostedEvents(self, QEvent.LayoutRequest)

    def set_sources(self, records):
        self.recording_panel.set_records(records)
        recordings = sum(bool(row[3]) for row in records)
        self.tiles[0].value.setText(f'{recordings} 项')
        self.tiles[1].value.setText(f'{len(records) - recordings} 项')

    def update_recent_cards(self, recent, signature):
        grid = self.assets
        items = {row[0]: grid.item(i) for i, row in enumerate(self.signature)}
        previous = {row[0]: row for row in self.signature}
        paths = {row[0] for row in signature}
        # Keep the same card at the same height when new recordings arrive above it.
        anchor = None
        if grid.verticalScrollBar().value():
            for path, item in items.items():
                if path in paths and not item.isHidden():
                    rect = grid.visualItemRect(item)
                    if rect.intersects(grid.viewport().rect()):
                        anchor = item, rect.top()
                        break
        for path in items.keys() - paths:
            grid.takeItem(grid.row(items[path]))
        for index, (entry, row) in enumerate(zip(recent, signature)):
            path = row[0]
            item = items.get(path)
            if item is None:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, path)
                grid.insertItem(index, item)
            elif grid.row(item) != index:
                grid.model().moveRow(QModelIndex(), grid.row(item), QModelIndex(), index)
            if row != previous.get(path):
                card = MediaCard(entry, None)
                card.setAttribute(Qt.WA_TransparentForMouseEvents)
                item.setToolTip(card.toolTip())
                item.setData(Qt.AccessibleTextRole, card.accessibleName())
                grid.setItemWidget(item, card)
        self.signature = signature
        if paths - items.keys():
            grid.reflow()
        return anchor

    def set_entries(self, entries, active_paths, last_review):
        sources = sorted((entry for entry in entries if entry['path'] not in active_paths and media_kind(entry) != 'clip'),
                         key=lambda entry: entry.get('created_at') or 0, reverse=True)
        self.assets_by_path = {entry['path']: entry for entry in sources}
        self.archive.setText(f'全部录像 {len(sources)} 项')
        self.tiles[5].value.setText(f"{sum(media_kind(entry) == 'clip' for entry in entries)} 项")
        recent = sources[:24]
        fields = ('title', 'duration', 'created_at', 'ended_at', 'cover_path', 'avatar_path',
                  'kind', 'recording_origin', 'index_format')
        signature = [(entry['path'], tuple(entry.get(key) for key in fields), dict(entry.get('room') or {}))
                     for entry in recent]
        changed = signature != self.signature
        bar = self.assets.verticalScrollBar()
        scroll = bar.value()
        if changed:
            anchor = self.update_recent_cards(recent, signature)
        self.assets.setVisible(bool(recent))
        self.empty.setVisible(not recent)
        selected = self.watch.entry
        if selected and (selected['path'] not in self.assets_by_path
                         or (not self.watch.ready and not self.view.pending_review
                             and not Path(selected['path']).is_file())):
            self.view.stop_home_review()
            self.watch.set_candidate(None)
        if not self.watch.entry:
            previous = self.assets_by_path.get(last_review.get('path'))
            if previous and Path(previous['path']).is_file():
                self.watch.set_candidate(previous)
            else:
                candidate = next((entry for entry in sources if Path(entry['path']).is_file()), None)
                if candidate:
                    self.watch.set_candidate(candidate)
        self.filter_assets()
        if changed and scroll:
            self.assets.doItemsLayout()
            if anchor and not anchor[0].isHidden():
                item, top = anchor
                scroll = bar.value() + self.assets.visualItemRect(item).top() - top
            bar.setValue(scroll)

    def filter_assets(self, *_):
        query = self.search.text().strip()
        kind = self.kind.currentData()
        visible = 0
        for index in range(self.assets.count()):
            item = self.assets.item(index)
            entry = self.assets_by_path[item.data(Qt.UserRole)]
            room = entry.get('room') or {}
            search = ' '.join(str(value or '') for value in
                              (entry.get('title'), Path(entry['path']).name, room.get('uname'), room.get('title')))
            match = (not kind or media_kind(entry) == kind) and matches_query(search, query)
            item.setHidden(not match)
            visible += match
        self.assets.setVisible(bool(visible))
        self.empty.setText('没有匹配的素材' if query or kind else '暂无录像素材')
        self.empty.setVisible(not visible)
        self.highlight_current()

    def set_watch_visible(self, visible):
        self.watch_visible = visible
        self.watch.setVisible(visible)
        self.show_watch.setVisible(not visible)
        self.assets.max_columns = 2 if visible else 4
        self.assets.reflow()

    def use_watch_shortcut(self, button):
        if self.watch_visible and not self.search.hasFocus():
            button.click()

    def open_item(self, item):
        self.view.select_home_entry(self.assets_by_path[item.data(Qt.UserRole)])

    def highlight_current(self):
        path = self.watch.entry['path'] if self.watch.entry else None
        for index in range(self.assets.count()):
            item = self.assets.item(index)
            active = item.data(Qt.UserRole) == path
            card = self.assets.itemWidget(item)
            if card.active != active:
                card.active = active
                card.update()
            if active and not item.isHidden() and self.assets.currentItem() is not item:
                self.assets.setCurrentItem(item)

    def set_stats(self, stats):
        groups = stats['categories']
        size = sum(group['bytes'] for key, group in groups.items() if key != 'buffer')
        duration = sum(groups.get(key, {}).get('duration', 0) for key in ('recording', 'cache'))
        self.disk = stats['disk']
        self.tiles[2].set_disk(self.disk)
        self.tiles[3].value.setText(human_size(size))
        self.tiles[4].value.setText(timecode(duration))

    def show_disk(self):
        disk = self.disk
        text = (f"可用 {human_size(disk['free'])} · 总容量 {human_size(disk['total'])}"
                if disk else '录制磁盘的空间信息暂不可用。')
        QMessageBox.information(self, '录制磁盘', text)
