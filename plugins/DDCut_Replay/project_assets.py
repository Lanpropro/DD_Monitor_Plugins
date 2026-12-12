"""Project media sources and built-in graphic choices."""
from pathlib import Path

from PySide6.QtCore import QMimeData, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDrag, QFont, QIcon, QImage, QPainter, QPixmap, QPalette
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QApplication, QHBoxLayout,
                               QListWidget, QListWidgetItem, QSizePolicy, QTabBar, QVBoxLayout, QWidget)
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton, AnimatedMenu, HintLabel, SelectControl, TitleLabel
from .emoji_stickers import EMOJI, EMOJI_GROUPS
from .graphic_style import TEXT_DEFAULTS, TEXT_PRESETS
from .graphic_text import draw_text
from .project import placed_layers
from .review_library import ReviewMaterialCard
from .timeline import timecode

MEDIA_SUFFIXES = frozenset('.mp4 .mkv .mov .ts .flv .webm .m3u8 .mp3 .wav .flac .m4a .aac .ogg .opus .png .jpg .jpeg .webp .gif'.split())
STICKER_MIME = 'application/x-ddcut-emoji-sticker'


def dragged_sticker(mime):
    if not mime.hasFormat(STICKER_MIME):
        return None
    flag, _, text = bytes(mime.data(STICKER_MIME)).decode('utf-8', errors='replace').partition(':')
    return (text, flag == '1') if flag in ('0', '1') and text in EMOJI else None


def media_paths(paths):
    for path in paths:
        path = Path(path)
        files = sorted(path.iterdir()) if path.is_dir() else (path,)
        for file in files:
            if file.is_file() and file.suffix.lower() in MEDIA_SUFFIXES:
                yield str(file.resolve())


def accept_file_reference(event):
    if not any(url.isLocalFile() for url in event.mimeData().urls()):
        return False
    for action in (Qt.CopyAction, Qt.LinkAction):
        if event.possibleActions() & action:
            event.setDropAction(action)
            event.accept()
            return True
    return False


def material_usage(project):
    """Count timeline coverage once per source, including detached audio and repeats."""
    intervals = {}
    for layer, start, end in placed_layers(project):
        if source := layer.get('source'):
            intervals.setdefault(source, []).append((start, end))
    usage = {}
    for source, spans in intervals.items():
        total = covered = 0
        for start, end in sorted(spans):
            total += max(0, end - max(start, covered))
            covered = max(covered, end)
        usage[source] = total
    return usage


class ProjectMaterialCard(ReviewMaterialCard):
    def __init__(self, title, name, label, length, info, room, stamp):
        super().__init__(title, name, label, length, info, room, stamp, live=False)
        self.thumbnail.setFixedSize(88, 50)
        self.stamp = stamp
        self.has_avatar = bool(room.get('uname'))
        # Let the title use all space up to the type badge, independently of the duration below.
        author = self.author_name.parentWidget()
        author.layout().addWidget(self.recorded_at)
        self.title.parentWidget().layout().addWidget(author, 1, 0, 1, 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 290
        self.avatar.setVisible(self.has_avatar and not compact)
        self.recorded_at.setText(self.stamp.split('.')[0] if compact else self.stamp)


class ProjectMaterialList(QListWidget):
    filesDropped = Signal(list)
    appendRequested = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setMouseTracking(True)
        self.actions_menu = AnimatedMenu(self)
        self.itemDoubleClicked.connect(lambda *_: self.appendRequested.emit())
        self.quick_add = NavigationButton('添加到轨道', 'plus', self.viewport())
        self.quick_add.setObjectName('replayCardAction')
        self.quick_add.setFixedSize(26, 26)
        self.quick_add.hide()
        self.quick_add.clicked.connect(self.append_hovered)
        self.verticalScrollBar().valueChanged.connect(self.quick_add.hide)

    def set_project(self, data):
        path = self.currentItem().data(Qt.UserRole) if self.currentItem() else None
        offset = self.verticalScrollBar().value()
        self.quick_add.hide()
        self.clear()
        usage = material_usage(data)
        for key, info in data['media'].items():
            missing = not Path(key).is_file()
            room = info.get('room') or {}
            folder = Path(key).parent.name
            name = str(room.get('uname') or info.get('username') or info.get('name')
                       or ('内置贴纸' if folder == 'project_stickers' else folder or '本地文件'))
            label = {'video': '视频', 'audio': '音频', 'image': '图片'}[info['type']]
            length = timecode(info['duration']) if info.get('duration') else ''
            used = timecode(usage.get(key), milliseconds=True).removeprefix('00:')
            stamp = '文件缺失' if missing else ('已用 ' + used if key in usage else '未使用')
            item = QListWidgetItem()
            item.setData(Qt.UserRole, key)
            item.setData(Qt.UserRole + 1, missing)
            details = ' · '.join(filter(None, (info['title'], name, label, length, stamp)))
            item.setData(Qt.AccessibleTextRole, details)
            item.setToolTip(details + '\n' + key)
            card = ProjectMaterialCard(info['title'], name, label, length, info, room, stamp)
            self.addItem(item)
            self.setItemWidget(item, card)
            card.ensurePolished()
            item.setSizeHint(QSize(0, card.sizeHint().height()))
            if key == path:
                self.setCurrentItem(item)
        self.doItemsLayout()
        self.verticalScrollBar().setValue(offset)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        item = self.itemAt(event.position().toPoint())
        if not item or item.data(Qt.UserRole + 1) or event.buttons():
            self.quick_add.hide()
            return
        thumb = self.itemWidget(item).thumbnail
        self.quick_add.move(thumb.mapTo(self.viewport(), thumb.rect().topLeft()))
        self.quick_add.raise_()
        self.quick_add.show()

    def leaveEvent(self, event):
        self.quick_add.hide()
        super().leaveEvent(event)

    def append_hovered(self):
        item = self.itemAt(self.quick_add.geometry().center())
        if item:
            self.setCurrentItem(item)
            self.appendRequested.emit()

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
        if item:
            self.setCurrentItem(item)
            self.actions_menu.popup(event.globalPos())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.quick_add.hide()
        self.doItemsLayout()

    def startDrag(self, _actions):
        if not self.selectedItems():
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(item.data(Qt.UserRole)) for item in self.selectedItems()])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)

    def dragEnterEvent(self, event):
        if event.source() is not self:
            accept_file_reference(event)

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        if event.source() is not self and accept_file_reference(event):
            self.filesDropped.emit([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])


class RecordingPicker(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle('从录像库引用素材')
        self.resize(490, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(TitleLabel('录像库'))
        self.recordings = QListWidget()
        self.recordings.setAccessibleName('可加入工程的录像')
        self.recordings.setSelectionMode(QListWidget.ExtendedSelection)
        layout.addWidget(self.recordings)
        for entry in editor.workspace.library_tools.sorted_entries():
            if not Path(entry['path']).is_file():
                continue
            name = entry.get('title') or Path(entry['path']).stem
            owner = (entry.get('room') or {}).get('uname') or entry.get('name') or entry.get('username') or ''
            item = QListWidgetItem(' · '.join(filter(None, (name, owner))))
            item.setToolTip(entry['path'])
            item.setData(Qt.UserRole, entry)
            self.recordings.addItem(item)
        if not self.recordings.count():
            layout.addWidget(HintLabel('录像库暂无可用素材。'))
        row = QHBoxLayout()
        row.addStretch()
        cancel = ActionButton('取消')
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        add = ActionButton('加入工程')
        add.setObjectName('PrimaryButton')
        add.setEnabled(False)
        add.clicked.connect(self.accept)
        self.recordings.itemSelectionChanged.connect(lambda: add.setEnabled(bool(self.recordings.selectedItems())))
        self.recordings.itemDoubleClicked.connect(lambda *_: self.accept())
        row.addWidget(add)
        layout.addLayout(row)

    def entries(self):
        return [item.data(Qt.UserRole) for item in self.recordings.selectedItems()]


def choose_folder(parent):
    return QFileDialog.getExistingDirectory(parent, '选择素材文件夹（支持 Billfish 导出目录）')


def emoji_image(text):
    image = QImage(192, 192, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    font = QFont('Segoe UI Emoji')
    font.setPixelSize(140)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.TextAntialiasing)
    painter.setFont(font)
    painter.setPen(Qt.white)
    painter.drawText(image.rect(), Qt.AlignCenter, text)
    painter.end()
    return image


def text_preset_values(preset):
    color, stroke, background, shadow = preset
    return dict(color=color, text_style={**TEXT_DEFAULTS, 'stroke': stroke, 'background': background, 'bold': True, 'shadow': shadow,
                                        'align': 'center', 'outline': 4 if stroke else 0})


class AssetTabs(QTabBar):
    def __init__(self):
        super().__init__()
        self.setExpanding(True)
        self.setUsesScrollButtons(False)
        self.setDrawBase(False)

    def tabSizeHint(self, index):
        return QSize(self.fontMetrics().horizontalAdvance(self.tabText(index)) + 8, 32)

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = self.palette()
        font = self.font()
        font.setPixelSize(13)
        painter.setFont(font)
        for index in range(self.count()):
            rect = QRectF(self.tabRect(index)).adjusted(1, 1, -1, -1)
            selected = index == self.currentIndex()
            color = palette.color(QPalette.Highlight if selected else QPalette.WindowText)
            fill = palette.color(QPalette.Highlight if selected else QPalette.WindowText)
            fill.setAlpha(46 if selected else 11)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 5, 5)
            painter.setPen(color)
            painter.drawText(rect, Qt.AlignCenter, self.tabText(index))
        if self.hasFocus():
            rect = QRectF(self.tabRect(self.currentIndex())).adjusted(2, 2, -2, -2)
            painter.setPen(palette.color(QPalette.Highlight))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 6, 6)


class StickerButton(ActionButton):
    def __init__(self, text, choices):
        super().__init__()
        self.emoji = text
        self.choices = choices
        self.press = None

    def mousePressEvent(self, event):
        self.press = event.position() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.press = None
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if (self.press is None or not event.buttons() & Qt.LeftButton
                or (event.position()-self.press).manhattanLength() < QApplication.startDragDistance()):
            return super().mouseMoveEvent(event)
        self.press = None
        self.setDown(False)
        mime = QMimeData()
        mime.setData(STICKER_MIME, f'{int(self.choices.mode.currentData())}:{self.emoji}'.encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        picture = self.icon().pixmap(56, 56)
        drag.setPixmap(picture)
        drag.setHotSpot(picture.rect().center())
        drag.exec(Qt.CopyAction)


class GraphicChoices(QWidget):
    def __init__(self, editor, *, stickers):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 2, 0, 2)
        self.grid.setSpacing(5)
        self.editor = editor
        self.stickers = stickers
        self.buttons = []
        self.columns = 0
        self.stretch_row = 0
        if stickers:
            self.add = QWidget()
            header = QHBoxLayout(self.add)
            header.setContentsMargins(0, 0, 0, 0)
            header.setSpacing(5)
            self.group = SelectControl()
            self.group.setAccessibleName('贴纸分类')
            self.group.addItems(['全部', *EMOJI_GROUPS])
            self.mode = SelectControl()
            self.mode.setAccessibleName('Emoji 贴纸类型')
            self.mode.addItem('静态 Emoji', False)
            self.mode.addItem('动态 Emoji', True)
            for select in (self.group, self.mode):
                select.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                select.setMinimumWidth(0)
                header.addWidget(select, 1 if select is self.group else 2)
            self.group.currentIndexChanged.connect(self.show_stickers)
            self.show_stickers()
        else:
            self.add = ActionButton('添加文字')
            self.add.clicked.connect(editor.add_text)
            for title, preset in TEXT_PRESETS:
                button = ActionButton('')
                button.setAccessibleName(f'添加 {title}')
                button.setToolTip(f'添加 {title}')
                image = QImage(144, 50, QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                painter = QPainter(image)
                values = text_preset_values(preset)
                painter.setRenderHint(QPainter.Antialiasing)
                draw_text(painter, QRectF(0, 8, 144, 42),
                          dict(text=title, font_size=44, color=values['color'], **values['text_style']), .55)
                painter.end()
                button.setIconSize(image.size().scaled(88, 34, Qt.KeepAspectRatio))
                button.clicked.connect(lambda _=False, style=preset: editor.add_styled_text(style))
                self.add_choice(button, image)
            self.arrange(0)

    def add_choice(self, button, image):
        button.setObjectName('replayCardAction')
        button.setIcon(QIcon(QPixmap.fromImage(image)))
        button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        button.setMinimumHeight(44)
        self.buttons.append(button)

    def show_stickers(self):
        for button in self.buttons:
            self.grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.buttons.clear()
        for text in EMOJI_GROUPS.get(self.group.currentText(), EMOJI):
            button = StickerButton(text, self)
            button.setAccessibleName(f'添加 {text}')
            button.setToolTip(f'点击添加 {text}，或拖到画面')
            button.setIconSize(QSize(32, 32))
            button.clicked.connect(lambda _=False, text=text: self.editor.add_emoji(text, dynamic=self.mode.currentData()))
            self.add_choice(button, emoji_image(text))
        self.columns = 0
        self.arrange(self.width())

    def arrange(self, width):
        cell = 46 if self.stickers else 92
        columns = max(1, min(7 if self.stickers else 3, (width+5)//(cell+5)))
        if columns == self.columns:
            return
        self.columns = columns
        self.grid.setRowStretch(self.stretch_row, 0)
        while self.grid.count():
            self.grid.takeAt(0)
        offset = 1
        self.grid.addWidget(self.add, 0, 0, 1, columns)
        for index, button in enumerate(self.buttons):
            self.grid.addWidget(button, index//columns+offset, index%columns)
        self.stretch_row = offset + (len(self.buttons)+columns-1)//columns
        self.grid.setRowStretch(self.stretch_row, 1)
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange(event.size().width())
