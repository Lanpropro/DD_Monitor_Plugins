"""Overview, recent recordings and quick playback for the recording workspace."""
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QModelIndex, Qt
from PySide6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidgetItem, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ddm import theme
from ddm.search import matches_query
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import SelectControl, ActionButton, ElidedLabel, HintLabel, TitleLabel
from ddm.ui.progress import SettingsProgressBar

from .library_data import human_size
from .library_widgets import MediaCard, MediaTool, RecentMediaGrid, media_kind, size_header_action, view_buttons
from .home_calendar import CalendarPanel
from .home_review import HomeReview
from .recent_preview import RecentPreview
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


def action(text, callback, box):
    button = ActionButton(text)
    if text.endswith('›'):
        button.setProperty('homeLink', True)
    button.clicked.connect(callback)
    box.addWidget(button)
    return button


def metric_row(card, title, icon):
    card.setAccessibleName(title)
    card.setMinimumHeight(59)
    card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    row = QHBoxLayout(card)
    row.setContentsMargins(12, 5, 12, 5)
    row.setSpacing(12)
    row.addWidget(ShortcutIcon(icon))
    labels = QVBoxLayout()
    labels.setSpacing(1)
    caption = ElidedLabel(title)
    caption.setObjectName('SettingsHint')
    labels.addWidget(caption)
    value = QLabel('—', objectName='replayOverviewValue')
    labels.addWidget(value)
    row.addLayout(labels, 1)
    return row, value


class OverviewMetric(ActionButton):
    def __init__(self, material, title, icon, opened):
        super().__init__()
        self.material = material
        material.changed.connect(self.update)
        self.setObjectName('replayOverviewMetric')
        self.clicked.connect(opened)
        row, self.value = metric_row(self, title, icon)
        row.addWidget(HintLabel('›'))
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        self.material.paint(self, highlighted=self.underMouse() or self.hasFocus())
        super().paintEvent(event)


class DiskMetric(OverviewCard):
    def __init__(self, material):
        super().__init__(material)
        row, self.value = metric_row(self, '录制磁盘剩余', 'disk')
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
        box.setContentsMargins(8, 6, 8, 4)
        box.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(10)
        self.title = QLabel('录制与切片', objectName='replayWorkspaceTitle')
        header.addWidget(self.title, 1)
        self.task_button = view.add_page_actions(header)
        self.plugin_settings = self.task_button.settings_button
        self.import_button = ActionButton()
        self.import_button.setObjectName('replayOverviewUpload')
        self.import_button.setAccessibleName('导入素材')
        self.import_button.setToolTip('导入本地录像')
        size_header_action(self.import_button)
        upload = QHBoxLayout(self.import_button)
        upload.setContentsMargins(5, 0, 10, 0)
        upload.setSpacing(1)
        upload.addWidget(ShortcutIcon('upload', surface=False))
        caption = QLabel('导入素材')
        caption.setAttribute(Qt.WA_TransparentForMouseEvents)
        upload.addWidget(caption)
        self.import_button.clicked.connect(view.import_media)
        header.addWidget(self.import_button)
        box.addLayout(header)

        self.stats_panel = QWidget()
        self.metrics = QGridLayout(self.stats_panel)
        self.metrics.setContentsMargins(0, 0, 0, 0)
        self.metrics.setSpacing(8)
        self.recording_panel = RecordingPanel(view.open_recording_task)
        self.recording_panel.recording_settings.clicked.connect(lambda: view.open_plugin_settings(recording=True))
        self.tiles = [
            OverviewMetric(self.card_material, '正在录制', 'record', lambda: self.recording_panel.scroll_to('recording')),
            OverviewMetric(self.card_material, '正在监控', 'monitor', lambda: self.recording_panel.scroll_to('monitoring')),
            DiskMetric(self.card_material),
            OverviewMetric(self.card_material, '已索引素材占用', 'archive', lambda: view.browse_library('archive')),
            OverviewMetric(self.card_material, '录像已知时长', 'clock', lambda: view.browse_library('archive')),
            OverviewMetric(self.card_material, '已生成切片', 'cut', lambda: view.browse_library('clip')),
        ]
        self.stats_panel.hide()
        box.addWidget(self.stats_panel)

        self.lower = QBoxLayout(QBoxLayout.RightToLeft)
        self.lower.setSpacing(16)
        box.addLayout(self.lower, 5)
        self.activities = QWidget()
        self.middle = QBoxLayout(QBoxLayout.TopToBottom, self.activities)
        self.middle.setContentsMargins(0, 0, 0, 0)
        self.middle.setSpacing(14)
        sources, source_box = section(self.card_material)
        source_box.addWidget(self.recording_panel, 1)
        self.disk_status = QFrame(objectName='replayHomeDisk')
        self.disk_status.setAccessibleName('录制磁盘容量')
        self.disk_status.setFixedHeight(34)
        disk_row = QHBoxLayout(self.disk_status)
        disk_row.setContentsMargins(0, 0, 4, 0)
        disk_row.setSpacing(7)
        disk_row.addWidget(ShortcutIcon('disk', surface=False))
        disk_row.addWidget(HintLabel('录制磁盘'))
        self.disk_bar = SettingsProgressBar()
        self.disk_bar.setAccessibleName('录制磁盘已使用比例')
        self.disk_bar.setValue(0)
        disk_row.addWidget(self.disk_bar, 1)
        self.remaining = HintLabel('正在统计')
        disk_row.addWidget(self.remaining)
        source_box.addWidget(self.disk_status)
        self.middle.addWidget(sources, 1)
        shortcuts, shortcuts_box = section(self.card_material)
        function_header = QHBoxLayout()
        function_header.addWidget(TitleLabel('常用功能'), 1)
        self.projects = action('工程列表  ›', view.show_projects, function_header)
        self.projects.setAccessibleName('工程列表')
        shortcuts_box.addLayout(function_header)
        self.shortcuts = WorkspaceShortcuts([
            ('素材预览', 'play', view.open_full_from_home),
            ('剪辑工程', 'cut', view.open_recent_project), ('封面制作', 'image', view.open_cover),
            ('外部输入', 'input', view.show_inputs),
        ])
        shortcuts_box.addWidget(self.shortcuts)
        self.middle.addWidget(shortcuts)
        self.lower.addWidget(self.activities, 1)
        self.watch = HomeReview(view, preview, self.card_material)
        self.watch_visible = bool(view.hub.preferences.get('home_watch_visible', True))
        for key, control in (('play', self.watch.play), ('mark', self.watch.marks),
                             ('in', self.watch.in_point), ('out', self.watch.out_point)):
            view.keyboard.bind(key, self, lambda button=control: self.use_watch_shortcut(button),
                               hint=control if key != 'play' else None)
        self.watch.timeline.bind_seek_shortcuts(view.keyboard)
        self.lower.addWidget(self.watch, 2)

        heading = self.recent_heading = QHBoxLayout()
        self.recent_title = TitleLabel('最近素材')
        heading.addWidget(self.recent_title)
        heading.addStretch()
        self.filters = QWidget()
        filters = QHBoxLayout(self.filters)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(4)
        filters.addStretch()
        self.kind = SelectControl()
        self.kind.setAccessibleName('最近素材类型')
        for key, label in (('', '全部类型'), ('original', '原版录像'), ('material', '切片素材'),
                           ('replay', '即时重放'), ('local', '本地视频')):
            self.kind.addItem(label, key)
        filters.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setAccessibleName('搜索最近素材')
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(theme.CONTROL_HEIGHT)
        self.search.setMaximumWidth(260)
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        filters.addWidget(self.search, 1)
        self.filters.hide()
        heading.addWidget(self.filters, 1)
        self.search_toggle = MediaTool('搜索和筛选最近素材', 'search')
        self.search_toggle.setCheckable(True)
        self.search_toggle.toggled.connect(self.toggle_filters)
        heading.addWidget(self.search_toggle)
        self.calendar = MediaTool('录播日历', 'calendar')
        self.calendar.setCheckable(True)
        self.calendar_panel = CalendarPanel(self)
        self.calendar.clicked.connect(self.calendar_panel.present)
        heading.addWidget(self.calendar)
        self.show_watch = NavigationButton('显示快捷回看', 'layout')
        self.show_watch.clicked.connect(lambda: view.set_home_watch_visible(True))
        heading.addWidget(self.show_watch)
        self.stats_toggle = NavigationButton('录制统计', 'monitor')
        self.stats_toggle.setCheckable(True)
        self.stats_toggle.toggled.connect(self.stats_panel.setVisible)
        heading.addWidget(self.stats_toggle)
        self.assets = RecentMediaGrid(max_columns=5)
        self.hover_preview = RecentPreview(self, preview.source_url)
        self.grid_button, self.list_button = view_buttons(heading, self.assets)
        for control in (self.grid_button, self.list_button):
            control.clicked.connect(self.hover_preview.stop)
        self.archive = action('全部素材  ›', lambda: view.browse_library('archive'), heading)
        self.archive.setAccessibleName('全部素材')
        box.addLayout(heading)
        self.assets.setAccessibleName('最近素材，单击载入到快捷回看')
        self.assets.setMinimumSize(0, 195)
        self.assets.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.assets.itemClicked.connect(self.open_item)
        self.assets.itemActivated.connect(self.open_item)
        box.addWidget(self.assets, 4)
        self.empty = HintLabel('暂无录像素材')
        self.empty.setAlignment(Qt.AlignCenter)
        box.addWidget(self.empty, 4)
        self.assets_by_path = {}
        self.signature = []
        self.placement = None
        self.apply_overview_appearance()
        self.set_watch_visible(self.watch_visible)
        theme.signals().changed.connect(self.apply_overview_appearance)
        self.search.textChanged.connect(self.filter_assets)
        self.kind.currentIndexChanged.connect(self.filter_assets)
        self.search.textChanged.connect(self.hover_preview.stop)
        self.kind.currentIndexChanged.connect(self.hover_preview.stop)

    def toggle_filters(self, visible):
        self.filters.setVisible(visible)
        self.fit_search()
        if visible:
            self.search.setFocus()
        else:
            self.search.clear()
            self.kind.setCurrentIndex(0)

    def fit_search(self):
        width = self.viewport().width()
        self.recent_title.setVisible(width >= 680 or not self.search_toggle.isChecked())
        compact, tiny = width < 560, width < 430
        self.recent_heading.setSpacing(2 if tiny else 4 if compact else 8)
        self.archive.setText('›' if tiny else '全部' if compact else '全部素材  ›')
        self.kind.setMaximumWidth(84 if tiny else self.kind.sizeHint().width())
        self.search.setPlaceholderText('搜索' if width < 750 else '搜索标题、主播或文件名')
        for button in (self.search_toggle, self.calendar, self.show_watch, self.stats_toggle,
                       self.grid_button, self.list_button):
            button.setFixedWidth(24 if tiny else 26 if compact else 34)

    def apply_overview_appearance(self, *_):
        material, opacity, self.position = overview_appearance(self.view.hub.preferences)
        self.card_material.set_material(material, opacity)
        control_style = overview_controls_style(material) + f"""
            QFrame#replayHomeDisk {{
                background: transparent; border: none; border-top: 1px solid {theme.BORDER};
                border-radius: 0; padding: 0;
            }}
            #replayDashboard QPushButton[homeLink="true"] {{
                background: transparent; color: {theme.TEXT2}; padding: 0 4px; border: none;
            }}
            #replayDashboard QPushButton[homeLink="true"]:hover {{color: {theme.ACCENT};}}
        """
        if control_style != self.styleSheet():
            self.setStyleSheet(control_style)
        self.fit()

    def fit(self):
        self.fit_search()
        width = self.viewport().width()
        wide = width >= 810
        placement = (3 if width >= 650 else 2, wide, self.position, self.watch_visible)
        if placement == self.placement:
            return
        self.placement = placement
        columns = placement[0]
        for index, tile in enumerate(self.tiles):
            self.metrics.removeWidget(tile)
            self.metrics.addWidget(tile, index // columns, index % columns)
        for index in range(3):
            self.metrics.setColumnStretch(index, int(index < columns))
        if wide:
            self.lower.setDirection(QBoxLayout.RightToLeft if self.position == 'watch' else QBoxLayout.LeftToRight)
        else:
            self.lower.setDirection(QBoxLayout.BottomToTop)
        side_by_side = width >= 740 and not (wide and self.watch_visible)
        self.middle.setDirection(QBoxLayout.LeftToRight if side_by_side else QBoxLayout.TopToBottom)
        self.middle.setStretch(1, 1 if side_by_side else 0)
        self.activities.setMinimumWidth(354 if wide and self.watch_visible else 0)
        self.watch.setMinimumHeight(360 if wide else 335)
        self.dashboard.layout().activate()

    def hideEvent(self, event):
        self.calendar_panel.hide()
        super().hideEvent(event)

    def resizeEvent(self, event):
        self.calendar_panel.hide()
        self.fit()
        super().resizeEvent(event)
        for widget in (self.shortcuts, self.shortcuts.parentWidget(), self.activities, self.watch, self.dashboard):
            widget.layout().activate()
        QCoreApplication.sendPostedEvents(self, QEvent.LayoutRequest)

    def set_sources(self, records):
        self.recording_panel.set_records(records)
        recordings = sum(bool(row[3]) for row in records)
        self.tiles[0].value.setText(f'{recordings} 项')
        self.tiles[1].value.setText(f'{len(records) - recordings} 项')

    def update_recent_cards(self, recent, signature):
        self.hover_preview.stop()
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
                card.set_list_mode(grid.list_mode)
                card.setAttribute(Qt.WA_TransparentForMouseEvents)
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
        if self.calendar_panel.isVisible():
            self.calendar_panel.refresh()
        self.archive.setToolTip(f'全部录像 {len(sources)} 项')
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
        self.dashboard.layout().setStretchFactor(self.lower, 5 if visible else 0)
        self.fit()

    def use_watch_shortcut(self, button):
        if self.watch_visible and not self.search.hasFocus():
            button.click()

    def open_item(self, item):
        self.hover_preview.stop()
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
        disk = stats['disk']
        self.tiles[2].set_disk(disk)
        self.remaining.setText('剩余 ' + self.tiles[2].value.text())
        self.disk_bar.setValue(self.tiles[2].progress.value() if disk and disk['total'] else 0)
        self.tiles[3].value.setText(human_size(size))
        self.tiles[4].value.setText(timecode(duration))
