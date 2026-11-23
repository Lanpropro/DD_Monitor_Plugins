"""Independent material navigation inside the recording review page."""
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QBrush, QIcon
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ddm import theme
from ddm.search import matches_query
from ddm.ui import HintLabel, SegmentedControl, TitleLabel

from .library_widgets import media_type, picture
from .timeline import timecode


class ReviewSurface(QWidget):
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


class ReviewLibrary(QFrame):
    openRequested = Signal(str, str)
    menuRequested = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setObjectName('replayLibrarySidebar')
        self.setMinimumWidth(245)
        self.entries = {'archive': (), 'live': ()}
        self.scroll = {}
        self.shown_kind = 'archive'
        self.playing = ('', '')
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 10, 10, 10)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('素材列表'), 1)
        self.count = HintLabel()
        heading.addWidget(self.count)
        box.addLayout(heading)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索标题、主播或文件名')
        self.search.setAccessibleName('搜索回看素材')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        box.addWidget(self.search)
        self.category = SegmentedControl([('archive', '历史记录'), ('live', '正在录制')], 'archive')
        self.category.setAccessibleName('回看素材分类')
        self.category.valueChanged.connect(self.render)
        box.addWidget(self.category)
        self.kind = QComboBox()
        self.kind.setAccessibleName('素材类型')
        for label in ('全部类型', '原版录像', '切片素材', '即时重放', '本地视频'):
            self.kind.addItem(label, label if label != '全部类型' else '')
        self.kind.currentIndexChanged.connect(self.filter)
        box.addWidget(self.kind)
        self.list = QListWidget()
        self.list.setObjectName('replayMaterialList')
        self.list.setAccessibleName('回看素材')
        self.list.setIconSize(QSize(84, 48))
        self.list.setSpacing(3)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self.open_item)
        self.list.itemActivated.connect(self.open_item)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.open_menu)
        box.addWidget(self.list, 1)
        self.empty = HintLabel('暂无素材')
        self.empty.setAlignment(Qt.AlignCenter)
        box.addWidget(self.empty, 1)
        self.filter()
        theme.signals().changed.connect(self.filter)

    def set_entries(self, archive, live):
        entries = {'archive': tuple(self.describe(row['path'], row, False) for row in archive),
                   'live': tuple(self.describe(row['source_id'], row, True) for row in live)}
        current = self.category.value()
        changed = entries[current] != self.entries[current]
        self.entries = entries
        if changed:
            self.render()

    @staticmethod
    def describe(identity, entry, live):
        room = entry.get('room') or {}
        title = str(room.get('title') or entry.get('title') or room.get('uname') or '未命名录像')
        name = str(room.get('uname') or '')
        status = entry.get('state_label', '正在录制') if live else media_type(entry)
        duration = timecode(entry['duration']) if not live and entry.get('duration') else ''
        query = ' '.join(str(value) for value in (title, name, entry.get('path', ''), room.get('room_id', '')))
        artwork = {key: entry[key] for key in ('cover_path',) if key in entry}
        return (identity, title, name, status, duration, query, artwork, room)

    def render(self, *_):
        bar = self.list.verticalScrollBar()
        self.scroll[self.shown_kind] = bar.value()
        self.shown_kind = self.category.value()
        self.kind.setVisible(self.shown_kind == 'archive')
        self.list.clear()
        for identity, title, name, status, duration, query, artwork, room in self.entries[self.shown_kind]:
            item = QListWidgetItem(title + '\n' + ' · '.join(filter(None, (name, status, duration))))
            item.setData(Qt.UserRole, identity)
            item.setData(Qt.UserRole + 1, query)
            item.setData(Qt.UserRole + 2, status)
            item.setSizeHint(QSize(0, 60))
            item.setToolTip('\n'.join(filter(None, (title, name, status, duration))))
            cover = picture(artwork, 'cover_path', room)
            if cover and not cover.isNull():
                item.setIcon(QIcon(cover))
            self.list.addItem(item)
        self.filter()
        self.list.doItemsLayout()
        bar.setValue(self.scroll.get(self.shown_kind, 0))

    def filter(self, *_):
        query = self.search.text().strip()
        count = 0
        for index in range(self.list.count()):
            item = self.list.item(index)
            current = self.playing == (self.shown_kind, item.data(Qt.UserRole))
            kind = self.kind.currentData() if self.shown_kind == 'archive' else ''
            visible = current or ((not kind or kind == item.data(Qt.UserRole + 2))
                                  and matches_query(item.data(Qt.UserRole + 1), query))
            item.setHidden(not visible)
            item.setBackground(QBrush(theme.qcolor(theme.ACCENT_SOFT)) if current else QBrush())
            count += visible
            if current:
                self.list.setCurrentItem(item)
        self.count.setText(f'{count} 项')
        self.list.setVisible(bool(count))
        self.empty.setText('没有找到匹配的素材' if query else '暂无素材')
        self.empty.setVisible(not count)

    def select(self, kind, identity):
        self.playing = (kind, identity)
        if self.category.value() != kind:
            self.category.setValue(kind)
        else:
            self.filter()
        item = self.list.currentItem()
        if item and item.data(Qt.UserRole) == identity:
            self.list.scrollToItem(item, QListWidget.EnsureVisible)
        else:
            self.list.setCurrentItem(None)
            self.list.clearSelection()

    def open_item(self, item):
        identity = item.data(Qt.UserRole)
        if self.playing != (self.shown_kind, identity):
            self.openRequested.emit(self.shown_kind, identity)

    def open_menu(self, position):
        item = self.list.itemAt(position)
        if item is not None and self.shown_kind == 'archive':
            self.menuRequested.emit(item.data(Qt.UserRole), self.list.viewport().mapToGlobal(position))
