"""Responsive media cards using the host artwork cache and platform assets."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QSize
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QLineEdit, QListWidget, QSizePolicy, QStyle, QVBoxLayout, QWidget

from ddm import images
from ddm.follow_folders import PLATFORM_NAMES
from ddm.room_artwork import add_platform_logos, room_platform
from ddm import theme
from ddm.ui import ActionButton, ElidedLabel, HintLabel, SegmentedControl, TitleLabel, circular_pixmap, continuous_path
from .timeline import timecode
from .library_data import human_size


class LibraryHeader(QWidget):
    def __init__(self, import_media, refresh):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel('历史记录'))
        self.count = HintLabel()
        heading.addWidget(self.count)
        heading.addStretch()
        self.search = QLineEdit()
        self.search.setAccessibleName('搜索历史录像')
        self.search.setPlaceholderText('搜索主播、标题或文件名')
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(360)
        heading.addWidget(self.search, 1)
        for label, callback in [('导入录像', import_media), ('刷新', refresh)]:
            action = ActionButton(label)
            action.clicked.connect(callback)
            heading.addWidget(action, 0, Qt.AlignTop)
        layout.addLayout(heading)
        self.category = SegmentedControl([('archive', '全部录像'), ('original', '原版录像'), ('material', '切片素材'),
                                          ('replay', '即时重放'), ('clip', '已生成切片')], 'archive')
        self.category.setAccessibleName('录像分类')
        layout.addWidget(self.category)


def picture(entry, key, room):
    path = entry.get(key, '')
    if path and Path(path).is_file():
        pixmap = QPixmap(path)
        if not pixmap.isNull():
            return pixmap
    room_id = str(room.get('room_id') or '')
    if key == 'cover_path':
        return images.load_cached_image(room.get('cover_url', ''), 'covers') or images.load_room_cover(room_id)
    return images.load_cached_avatar(room.get('face', '')) or images.load_room_avatar(room_id)


def media_kind(entry):
    if entry.get('kind') == 'clip':
        return 'clip'
    path = Path(entry.get('path', ''))
    if entry.get('index_format') == 'hls' or path.suffix.lower() in {'.m3u8', '.edl'}:
        return 'material'
    if entry.get('kind') == 'replay' or path.parent.name.casefold() == 'replays':
        return 'replay'
    return 'original' if entry.get('recording_origin') == 'host' else 'local'


def media_type(entry):
    return {'original': '原版录像', 'material': '切片素材', 'replay': '即时重放',
            'clip': '已生成切片', 'local': '本地视频'}[media_kind(entry)]


class MediaCover(QWidget):
    def __init__(self, pixmap, kind, duration):
        super().__init__()
        self._pixmap = pixmap
        self.kind = kind
        self.duration = duration
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def pixmap(self):
        return self._pixmap or QPixmap()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        area = QRectF(self.rect())
        painter.setClipPath(continuous_path(area, theme.RADIUS_MD))
        painter.fillRect(area, theme.qcolor(theme.CONTENT_HOVER))
        if self._pixmap and not self._pixmap.isNull():
            pixmap = self._pixmap
            width = min(pixmap.width(), pixmap.height() * area.width() / max(1, area.height()))
            height = min(pixmap.height(), pixmap.width() * area.height() / max(1, area.width()))
            painter.drawPixmap(area, pixmap, QRectF((pixmap.width()-width)/2, (pixmap.height()-height)/2, width, height))
        else:
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawText(area, Qt.AlignCenter, '暂无封面')
        shadow = QLinearGradient(0, area.bottom() - 44, 0, area.bottom())
        shadow.setColorAt(0, QColor(0, 0, 0, 0))
        shadow.setColorAt(1, QColor(0, 0, 0, 192))
        painter.fillRect(area.adjusted(0, max(0, area.height()-44), 0, 0), shadow)
        caption = area.adjusted(9, 0, -9, -6)
        painter.setPen(Qt.white)
        painter.drawText(caption, Qt.AlignBottom | Qt.AlignLeft, self.kind)
        painter.drawText(caption, Qt.AlignBottom | Qt.AlignRight, self.duration)


class MediaCard(QWidget):
    def __init__(self, entry, opened, folder=None, menu=None):
        super().__init__()
        self.preview_only = folder is None
        self.active = False
        room = entry.get('room') or {}
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 10, 10, 10)
        box.setSpacing(6)
        self.image = MediaCover(picture(entry, 'cover_path', room), media_type(entry),
                                timecode(entry['duration']) if entry.get('duration') else '待探测')
        box.addWidget(self.image)
        self.title = ElidedLabel(str(room.get('title') or entry.get('title') or '未命名录像'))
        self.title.setObjectName('replayMediaTitle')
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box.addWidget(self.title)
        author = QHBoxLayout()
        face = picture(entry, 'avatar_path', room)
        if face is not None:
            avatar = QLabel()
            avatar.setFixedSize(22, 22)
            avatar.setPixmap(circular_pixmap(face, 22))
            author.addWidget(avatar)
        if room:
            add_platform_logos(author, [room], self)
        platform = room_platform(room) if room else ''
        name = ' · '.join(filter(None, [PLATFORM_NAMES.get(platform, platform), str(room.get('uname') or '本地视频')]))
        info = QVBoxLayout()
        info.setSpacing(1)
        label = ElidedLabel(name)
        label.setObjectName('SettingsHint')
        info.addWidget(label)
        self.stamp = datetime.fromtimestamp(entry['created_at']).strftime('%m-%d %H:%M') if entry.get('created_at') else '时间未知'
        self.file_info = ElidedLabel(self.stamp)
        self.file_info.setObjectName('SettingsHint')
        info.addWidget(self.file_info)
        author.addLayout(info, 1)
        self.actions = QWidget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        for text, icon, callback in [('回看', QStyle.SP_MediaPlay, opened),
                                     ('打开所在位置', QStyle.SP_DirOpenIcon, folder), ('更多操作', None, menu)]:
            if callback is None:
                continue
            action = ActionButton(text if self.preview_only else ('…' if icon is None else ''))
            if not self.preview_only:
                action.setObjectName('replayCardAction')
                action.setFixedSize(26, 26)
            action.setAccessibleName(text)
            action.setToolTip(text)
            if not self.preview_only and icon is not None:
                action.setIcon(action.style().standardIcon(icon))
            action.clicked.connect(lambda checked=False, slot=callback, widget=action: slot(widget))
            actions.addWidget(action)
        author.addWidget(self.actions)
        box.addLayout(author)
        extension = Path(entry.get('path', '')).suffix.upper().lstrip('.')
        self.setToolTip('\n'.join([self.title.text(), name, media_type(entry) + (' · ' + extension if extension else ''),
                                  date_range(entry), str(entry.get('path') or '')]))
        self.setAccessibleName(self.title.text() + ' · ' + name + ' · ' + self.image.kind)

    def set_file_info(self, info):
        state = '文件缺失或不完整' if info.get('missing') else human_size(info.get('bytes', 0))
        self.file_info.setText(f'{self.stamp} · {state}')
        self.file_info.setToolTip(self.file_info.text())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outline = continuous_path(QRectF(self.rect()).adjusted(1, 1, -1, -1), theme.RADIUS_MD)
        painter.fillPath(outline, theme.qcolor(theme.CONTENT))
        if self.preview_only:
            painter.setPen(theme.qcolor(theme.ACCENT if self.active else theme.BORDER_STRONG))
            painter.drawPath(outline)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = max(1, self.width() - 20)
        height = round(width * 9 / 16)
        if self.image.height() != height:
            self.image.setFixedHeight(height)
            self.layout().activate()


class MediaGrid(QListWidget):
    def __init__(self, max_columns=4):
        super().__init__()
        self.max_columns = max_columns
        self.setObjectName('replayMediaGrid')
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setWrapping(True)
        self.setSpacing(6)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def reflow(self):
        # Keep card dimensions stable while a refresh clears and repopulates the list.
        available = max(1, self.contentsRect().width() - self.verticalScrollBar().sizeHint().width() - 12)
        columns = min(self.max_columns, max(1, available // 270))
        width = max(1, available // columns - 12)
        if self.max_columns == 4:
            width = max(230, width)
        row_height = max(40, 2 * self.fontMetrics().height())
        size = QSize(width, round((width - 20) * 9 / 16) + 35 + self.fontMetrics().height() + row_height)
        if self.gridSize() != size + QSize(12, 12):
            self.setGridSize(size + QSize(12, 12))
        for index in range(self.count()):
            self.item(index).setSizeHint(size)


class RecentMediaGrid(MediaGrid):
    def reflow(self):
        super().reflow()
        # Icon mode derives its default wheel step from the height of a card.
        self.verticalScrollBar().setSingleStep(self.fontMetrics().lineSpacing())

    def wheelEvent(self, event):
        pixels = event.pixelDelta()
        if event.modifiers() or not pixels.y() or abs(pixels.x()) > abs(pixels.y()):
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        before = bar.value()
        bar.setValue(before - pixels.y())
        event.setAccepted(bar.value() != before)


def date_range(entry):
    start = entry.get('created_at') or 0
    if not start:
        return '时间未知'
    text = datetime.fromtimestamp(start).strftime('%Y-%m-%d %H:%M:%S')
    if entry.get('ended_at'):
        text += '\n至 ' + datetime.fromtimestamp(entry['ended_at']).strftime('%Y-%m-%d %H:%M:%S')
    return text
