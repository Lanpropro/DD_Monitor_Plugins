"""Independent material navigation inside the recording review page."""
from datetime import datetime

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget

from ddm.search import matches_query
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import SelectControl, ElidedLabel, HintLabel, SegmentedControl, TitleLabel, circular_pixmap

from .library_widgets import MediaCover, date_range, media_type, picture
from .timeline import timecode


class ReviewAvatar(QLabel):
    def __init__(self, size, parent):
        super().__init__(parent, objectName='replayReviewAvatar')
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)

    def set_author(self, artwork, room):
        name = str(room.get('uname') or '')
        face = picture(artwork, 'avatar_path', room) if name else None
        self.setVisible(bool(name))
        if face and not face.isNull():
            self.setPixmap(circular_pixmap(face, self.width()))
        else:
            self.setText(name[:1])
        self.setProperty('placeholder', bool(name and not face))
        self.style().unpolish(self)
        self.style().polish(self)


class ReviewMaterialCard(QFrame):
    def __init__(self, title, name, status, duration, artwork, room, stamp, *, live, recording=False):
        super().__init__(objectName='replayMaterialCard')
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(7)
        self.thumbnail = MediaCover(picture(artwork, 'cover_path', room), '', duration)
        self.thumbnail.setFixedSize(72, 41)
        self.thumbnail.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        preview = QVBoxLayout()
        preview.setSpacing(3)
        preview.addWidget(self.thumbnail)
        row.addLayout(preview)
        details = QWidget()
        details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        labels = QGridLayout(details)
        labels.setContentsMargins(0, 0, 0, 0)
        labels.setHorizontalSpacing(6)
        labels.setVerticalSpacing(3)
        labels.setColumnStretch(0, 1)
        self.title = ElidedLabel(title)
        self.title.setObjectName('replayMaterialTitle')
        self.title.setTextFormat(Qt.PlainText)
        labels.addWidget(self.title, 0, 0)
        author = QWidget()
        author_row = QHBoxLayout(author)
        author_row.setContentsMargins(0, 0, 0, 0)
        author_row.setSpacing(4)
        self.avatar = ReviewAvatar(16, author)
        self.avatar.set_author(artwork, room)
        author_row.addWidget(self.avatar)
        self.author_name = ElidedLabel(name)
        self.author_name.setObjectName('replayMaterialAuthor')
        self.author_name.setTextFormat(Qt.PlainText)
        author_row.addWidget(self.author_name, 1)
        labels.addWidget(author, 1, 0)
        author.setVisible(bool(name))
        self.kind = QLabel(status, objectName='replayMaterialKind')
        self.kind.setProperty('live', live)
        self.recorded_at = QLabel(stamp)
        self.recorded_at.setObjectName('replayMaterialRecordedAt')
        if recording:
            preview.addWidget(self.kind, 0, Qt.AlignHCenter)
            labels.addWidget(self.recorded_at, 2, 0)
        else:
            labels.addWidget(self.kind, 0, 1, Qt.AlignRight)
            labels.addWidget(self.recorded_at, 1, 1, Qt.AlignRight)
        row.addWidget(details, 1)

    def set_active(self, active):
        if self.property('active') == active:
            return
        self.setProperty('active', active)
        self.style().unpolish(self)
        self.style().polish(self)


class ReviewLibrary(QFrame):
    openRequested = Signal(str, str)
    menuRequested = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setObjectName('replayLibrarySidebar')
        self.setMinimumWidth(230)
        self.entries = {'archive': (), 'live': ()}
        self.scroll = {}
        self.shown_kind = 'archive'
        self.playing = ('', '')
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 6, 10, 10)
        box.setSpacing(7)
        self.heading = heading = QHBoxLayout()
        heading.setSpacing(3)
        heading.addWidget(TitleLabel('素材列表'), 1)
        self.count = HintLabel()
        heading.addWidget(self.count)
        self.minimize = NavigationButton('最小化素材列表', 'collapse')
        heading.addWidget(self.minimize)
        box.addLayout(heading)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索标题、主播或文件名')
        self.search.setAccessibleName('搜索回看素材')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        box.addWidget(self.search)
        self.category = SegmentedControl([('archive', '历史记录'), ('live', '正在录制')], 'archive')
        self.category.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.category.setAccessibleName('回看素材分类')
        self.category.valueChanged.connect(self.render)
        self.filters = filters = QHBoxLayout()
        filters.setSpacing(5)
        filters.addWidget(self.category, 1)
        self.kind = SelectControl()
        self.kind.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.kind.setAccessibleName('素材类型')
        for label in ('全部类型', '原版录像', '切片素材', '即时重放', '本地视频'):
            self.kind.addItem(label, label if label != '全部类型' else '')
        self.kind.currentIndexChanged.connect(self.filter)
        filters.addWidget(self.kind)
        box.addLayout(filters)
        self.list = QListWidget()
        self.list.setObjectName('replayMaterialList')
        self.list.setAccessibleName('回看素材')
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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.filters.setDirection(QHBoxLayout.TopToBottom if self.width() < 296 else QHBoxLayout.LeftToRight)
        self.count.setVisible(self.width() >= 250)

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
        artwork = {key: entry[key] for key in ('cover_path', 'avatar_path') if key in entry}
        created = entry.get('created_at')
        stamp = datetime.fromtimestamp(created).strftime('%m-%d %H:%M') if created else '时间未知'
        return (identity, title, name, status, duration, query, artwork, room, stamp, date_range(entry))

    def render(self, *_):
        bar = self.list.verticalScrollBar()
        self.scroll[self.shown_kind] = bar.value()
        self.shown_kind = self.category.value()
        self.kind.setEnabled(self.shown_kind == 'archive')
        self.list.clear()
        for identity, title, name, status, duration, query, artwork, room, stamp, date in self.entries[self.shown_kind]:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, identity)
            item.setData(Qt.UserRole + 1, query)
            item.setData(Qt.UserRole + 2, status)
            details = tuple(filter(None, (title, name, status, duration, date)))
            item.setData(Qt.AccessibleTextRole, ' · '.join(details))
            item.setToolTip('\n'.join(details))
            self.list.addItem(item)
            card = ReviewMaterialCard(title, name, status, duration, artwork, room, stamp,
                                      live=self.shown_kind == 'live', recording=True)
            item.setSizeHint(QSize(0, max(78, card.sizeHint().height())))
            self.list.setItemWidget(item, card)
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
            self.list.itemWidget(item).set_active(current)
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
