"""Responsive media cards using the host artwork cache and platform assets."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QSize
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from ddm import images
from ddm.dock_feedback import icon_color
from ddm.follow_folders import PLATFORM_NAMES
from ddm.room_artwork import add_platform_logos, room_platform
from ddm.sidebar_navigation import NavigationButton
from ddm import theme
from ddm.ui import ActionButton, ElidedLabel, HintLabel, SegmentedControl, TitleLabel, circular_pixmap, continuous_path
from .timeline import timecode
from .library_data import human_size


RECENT_LIST_COVER = QSize(128, 72)


class MediaTool(NavigationButton):
    def _paint_icon(self, painter):
        painter.setPen(QPen(icon_color(self), 1.6, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        if self.kind == 'search':
            painter.drawEllipse(-7, -7, 11, 11)
            painter.drawLine(3, 3, 7, 7)
        elif self.kind == 'calendar':
            painter.drawRoundedRect(QRectF(-7, -6, 14, 13), 2, 2)
            painter.drawLine(-7, -2, 7, -2)
            for x in (-3, 3):
                painter.drawLine(x, -8, x, -4)
            for x in (-3, 0, 3):
                painter.drawPoint(x, 2)
        elif self.kind in ('previous', 'next'):
            x = 3 if self.kind == 'previous' else -3
            painter.drawLine(x, -6, -x, 0)
            painter.drawLine(-x, 0, x, 6)
        elif self.kind == 'play':
            painter.drawLine(-4, -6, 6, 0)
            painter.drawLine(6, 0, -4, 6)
            painter.drawLine(-4, 6, -4, -6)
        else:
            for y in (-5, 0, 5):
                painter.drawLine(-7, y, -6, y)
                painter.drawLine(-2, y, 7, y)


def view_buttons(layout, grid):
    cards = NavigationButton('网格视图', 'functions')
    rows = MediaTool('列表视图', 'list')
    for control in (cards, rows):
        control.setCheckable(True)
        layout.addWidget(control)
    cards.setChecked(True)

    def switch(list_mode):
        cards.setChecked(not list_mode)
        rows.setChecked(list_mode)
        grid.list_mode = list_mode
        grid.reflow()
        grid.doItemsLayout()

    cards.clicked.connect(lambda: switch(False))
    rows.clicked.connect(lambda: switch(True))
    return cards, rows


def size_header_action(button, width=110):
    # Host button rules otherwise add their vertical padding to the fixed height.
    button.setFixedWidth(width)
    button.setStyleSheet('QPushButton {padding:0; border-radius:7px; border:1px solid transparent;'
                         ' min-height:34px; max-height:34px;}')


class LibraryHeader(QWidget):
    def __init__(self, import_media, refresh):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        self.heading = heading
        heading.addWidget(QLabel('素材库', objectName='replayPageTitle'))
        self.count = HintLabel()
        heading.addWidget(self.count)
        heading.addStretch()
        self.import_button = ActionButton('导入素材')
        self.import_button.setProperty('workflowAction', True)
        size_header_action(self.import_button, 100)
        self.import_button.clicked.connect(import_media)
        layout.addLayout(heading)
        self.filters = QBoxLayout(QBoxLayout.LeftToRight)
        self.filters.setSpacing(8)
        self.category = SegmentedControl([('archive', '全部录像'), ('original', '原版录像'), ('material', '切片素材'),
                                          ('replay', '即时重放'), ('local', '本地视频'), ('clip', '已生成切片')],
                                         'archive', item_padding=8)
        self.category.setAccessibleName('录像分类')
        self.filters.addWidget(self.category)
        self.tools = QHBoxLayout()
        self.tools.setSpacing(6)
        self.search = QLineEdit()
        self.search.setAccessibleName('搜索历史录像')
        self.search.setPlaceholderText('搜索主播、标题或文件名')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(142)
        self.search.setMaximumWidth(360)
        self.tools.addStretch()
        self.tools.addWidget(self.search, 3)
        self.refresh = ActionButton('刷新')
        self.refresh.setProperty('workflowAction', True)
        self.refresh.clicked.connect(refresh)
        self.tools.addWidget(self.refresh)
        self.filters.addLayout(self.tools, 1)
        layout.addLayout(self.filters)

    def install_navigation(self, view):
        self.back = view.add_page_back(self.heading, view.show_home)
        self.heading.insertWidget(0, self.back)
        self.task_button = view.add_page_actions(self.heading, section='library')
        self.heading.addWidget(self.import_button)
        self.new_project = ActionButton('＋  新建工程')
        self.new_project.setObjectName('PrimaryButton')
        self.new_project.setAccessibleName('新建工程')
        size_header_action(self.new_project)
        self.new_project.clicked.connect(view.new_project)
        self.heading.addWidget(self.new_project)

    def install_tools(self, grid, sort):
        self.tools.insertWidget(2, sort)
        self.grid_button, self.list_button = view_buttons(self.tools, grid)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        minimum = self.category.sizeHint().width() + self.tools.minimumSize().width() + 16
        narrow = self.width() < minimum
        self.filters.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self.search.setMaximumWidth(16777215 if narrow else 360)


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
        if caption.width() > self.fontMetrics().horizontalAdvance(self.kind + '  ' + self.duration):
            painter.drawText(caption, Qt.AlignBottom | Qt.AlignLeft, self.kind)
        painter.drawText(caption, Qt.AlignBottom | Qt.AlignRight, self.duration)


class MediaCard(QWidget):
    def __init__(self, entry, opened, folder=None, menu=None):
        super().__init__()
        self.preview_only = folder is None
        self.list_mode = False
        self.active = False
        room = entry.get('room') or {}
        box = QVBoxLayout(self)
        inset = 5 if self.preview_only else 10
        box.setContentsMargins(inset, inset, inset, inset)
        box.setSpacing(6)
        kind = media_type(entry)
        duration = timecode(entry['duration']) if entry.get('duration') else ''
        self.image = MediaCover(picture(entry, 'cover_path', room), '' if self.preview_only else kind,
                                duration if self.preview_only else duration or '待探测')
        box.addWidget(self.image)
        self.title = ElidedLabel(str(room.get('title') or entry.get('title') or '未命名录像'))
        self.title.setObjectName('replayMediaTitle')
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        author = QHBoxLayout()
        if self.preview_only:
            caption = QVBoxLayout()
            caption.setSpacing(3)
            self.title_row = QHBoxLayout()
            self.title_row.addWidget(self.title, 1)
            caption.addLayout(self.title_row)
            self.author_row = author
            caption.addLayout(author)
            box.addLayout(caption)
            author.setSpacing(6)
        else:
            box.addWidget(self.title)
        face = picture(entry, 'avatar_path', room)
        if face is not None:
            avatar = QLabel()
            size = 20 if self.preview_only else 22
            avatar.setFixedSize(size, size)
            avatar.setPixmap(circular_pixmap(face, size))
            author.addWidget(avatar)
        if room and not self.preview_only:
            add_platform_logos(author, [room], self)
        platform = room_platform(room) if room else ''
        name = ' · '.join(filter(None, [PLATFORM_NAMES.get(platform, platform), str(room.get('uname') or '本地视频')]))
        label = ElidedLabel(name)
        if self.preview_only:
            label.setText(str(room.get('uname') or ''))
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label.setObjectName('SettingsHint')
        self.stamp = datetime.fromtimestamp(entry['created_at']).strftime('%m-%d %H:%M') if entry.get('created_at') else '时间未知'
        self.file_info = ElidedLabel(self.stamp)
        self.file_info.setObjectName('SettingsHint')
        if self.preview_only:
            self.file_info.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
            self.file_info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.file_info.setAccessibleName('录制时间 ' + self.stamp)
            author.addWidget(label, 1)
            # Reserve the active row's transport between the author and timestamp.
            self.list_controls = QWidget()
            self.list_controls.setFixedHeight(30)
            self.list_controls.setMinimumWidth(128)
            self.list_controls.setMaximumWidth(224)
            self.list_controls.hide()
            author.addWidget(self.list_controls, 3)
            author.addWidget(self.file_info)
        else:
            info = QVBoxLayout()
            info.setSpacing(1)
            info.addWidget(label)
            info.addWidget(self.file_info)
            author.addLayout(info, 1)
        self.actions = QWidget(self)
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        for text, icon, callback in [('回看', 'play', opened), ('打开所在位置', 'open_folder', folder),
                                     ('更多操作', 'more', menu)]:
            if callback is None:
                continue
            if self.preview_only:
                action = ActionButton(text)
            elif icon == 'play':
                action = MediaTool(text, icon)
            else:
                action = NavigationButton(text, icon)
            if not self.preview_only:
                action.setObjectName('replayCardAction')
                action.setFixedSize(26, 26)
            action.setAccessibleName(text)
            action.setToolTip(text)
            action.clicked.connect(lambda checked=False, slot=callback, widget=action: slot(widget))
            actions.addWidget(action)
        if not self.preview_only or opened is not None:
            author.addWidget(self.actions)
        else:
            self.actions.hide()
        if not self.preview_only:
            box.addLayout(author)
            extension = Path(entry.get('path', '')).suffix.upper().lstrip('.')
            self.setToolTip('\n'.join([self.title.text(), name, kind + (' · ' + extension if extension else ''),
                                      date_range(entry), str(entry.get('path') or '')]))
        self.setAccessibleName(self.title.text() + ' · ' + name + ' · ' + kind)

    def set_file_info(self, info):
        state = '文件缺失或不完整' if info.get('missing') else human_size(info.get('bytes', 0))
        self.file_info.setText(f'{self.stamp} · {state}')
        self.file_info.setToolTip(self.file_info.text())

    def paintEvent(self, _event):
        if self.preview_only and not self.active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outline = continuous_path(QRectF(self.rect()).adjusted(1, 1, -1, -1), theme.RADIUS_MD)
        painter.fillPath(outline, theme.qcolor(theme.CONTENT))
        if self.preview_only:
            painter.setPen(theme.qcolor(theme.ACCENT if self.active else theme.BORDER_STRONG))
            painter.drawPath(outline)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.list_mode:
            if self.preview_only:
                self.place_timestamp()
            return
        width = max(1, self.width() - 2 * self.layout().contentsMargins().left())
        height = round(width * 9 / 16)
        if self.image.height() != height:
            self.image.setFixedHeight(height)
            self.layout().activate()

    def place_timestamp(self):
        # Narrow list rows need the second line for the author and hover controls.
        row = self.title_row if self.list_mode and self.width() < 465 else self.author_row
        if row.indexOf(self.file_info) < 0:
            row.addWidget(self.file_info)

    def set_list_mode(self, enabled):
        if self.list_mode == enabled:
            return
        self.list_mode = enabled
        self.layout().setDirection(QBoxLayout.LeftToRight if enabled else QBoxLayout.TopToBottom)
        self.image.setSizePolicy(QSizePolicy.Fixed if enabled else QSizePolicy.Ignored, QSizePolicy.Fixed)
        if enabled:
            self.image.setFixedSize(RECENT_LIST_COVER if self.preview_only else QSize(96, 54))
        else:
            self.image.setMinimumWidth(0)
            self.image.setMaximumWidth(16777215)
            self.image.setFixedHeight(round((self.width() - 10) * 9 / 16))
        self.layout().setStretch(1, int(enabled))
        if self.preview_only:
            self.list_controls.setVisible(enabled)
            self.place_timestamp()
        else:
            self.layout().setStretch(2, int(enabled))


class MediaGrid(QListWidget):
    def __init__(self, max_columns=5):
        super().__init__()
        self.max_columns = max_columns
        self.list_mode = False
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
        # In IconMode a cell ending exactly on the viewport edge wraps to a new row.
        available = self.contentsRect().width() - self.verticalScrollBar().sizeHint().width() - 1
        target = self.list_column_width if self.list_mode else self.column_width
        columns = min(self.max_columns, max(1, available // target)) if target else 1
        gap = QSize(10, 8) if self.list_mode else self.card_gap
        width = max(24, available // columns - gap.width())
        size = QSize(width, self.card_height(width))
        if self.gridSize() != size + gap:
            self.setGridSize(size + gap)
        for index in range(self.count()):
            item = self.item(index)
            if item.sizeHint() != size:
                item.setSizeHint(size)
            card = self.itemWidget(item)
            if card is not None:
                card.set_list_mode(self.list_mode)

    column_width = 246
    list_column_width = None
    card_gap = QSize(10, 8)

    def card_height(self, width):
        label = self.fontMetrics().height()
        return 76 if self.list_mode else round((width - 20) * 9 / 16) + 35 + label + max(40, 2 * label)


class RecentMediaGrid(MediaGrid):
    column_width = 244
    list_column_width = 550
    card_gap = QSize(22, 22)

    def __init__(self, max_columns=5):
        super().__init__(max_columns)
        # Qt otherwise schedules a reveal of a partially visible current item.
        # It can run after the pointer has already moved to another preview.
        self.setAutoScroll(False)

    def keyPressEvent(self, event):
        previous = self.currentRow()
        super().keyPressEvent(event)
        if self.currentRow() != previous and self.currentItem() is not None:
            self.scrollToItem(self.currentItem())

    def card_height(self, width):
        label = self.fontMetrics().height()
        if self.list_mode:
            return max(RECENT_LIST_COVER.height() + 12, label + 45)
        return round((width - 10) * 9 / 16) + 22 + 2 * max(20, label)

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
