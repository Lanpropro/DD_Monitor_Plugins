"""Project media sources and built-in graphic choices."""
from pathlib import Path

from PySide6.QtCore import QDir, QFileInfo, QMimeData, QRectF, QSortFilterProxyModel, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDrag, QFont, QIcon, QImage, QPainter, QPixmap, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QFileSystemModel, QGridLayout,
                               QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy, QTabBar, QTreeView, QVBoxLayout, QWidget)
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton, AnimatedMenu, HintLabel, SelectControl, TitleLabel
from .emoji_stickers import EMOJI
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
            name = str(room.get('uname') or info.get('username') or info.get('name') or Path(key).parent.name)
            label = {'video': '视频', 'audio': '音频', 'image': '图片'}[info['type']]
            length = timecode(info['duration']) if info.get('duration') else ''
            used = timecode(usage.get(key), milliseconds=True).removeprefix('00:')
            stamp = '缺失 · 请重新定位' if missing else ('已用 ' + used if key in usage else '未使用')
            item = QListWidgetItem()
            item.setData(Qt.UserRole, key)
            item.setData(Qt.UserRole + 1, missing)
            details = ' · '.join(filter(None, (info['title'], name, label, length, stamp)))
            item.setData(Qt.AccessibleTextRole, details)
            item.setToolTip(details + '\n' + key)
            card = ReviewMaterialCard(info['title'], name, label, length, info, room, stamp,
                                      live=False, recording=True)
            card.thumbnail.setFixedSize(88, 50)
            self.addItem(item)
            self.setItemWidget(item, card)
            card.ensurePolished()
            item.setSizeHint(QSize(0, max(78, card.sizeHint().height())))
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
        self.stickers = stickers
        self.buttons = []
        self.columns = 0
        self.stretch_row = 0
        if stickers:
            self.mode = SelectControl()
            self.mode.setAccessibleName('Emoji 贴纸类型')
            self.mode.addItem('静态 Emoji', False)
            self.mode.addItem('动态 Emoji', True)
            self.add = self.mode
        else:
            self.add = ActionButton('添加文字')
            self.add.clicked.connect(editor.add_text)
        entries = [(value, None) for value in EMOJI] if stickers else TEXT_PRESETS
        for title, preset in entries:
            button = StickerButton(title, self) if stickers else ActionButton('')
            button.setAccessibleName(f'添加 {title}')
            button.setToolTip(f'点击添加 {title}，或拖到画面' if stickers else f'添加 {title}')
            if stickers:
                image = emoji_image(title)
                button.setMinimumHeight(42)
                button.setIconSize(image.size().scaled(32, 32, Qt.KeepAspectRatio))
                button.clicked.connect(lambda _=False, text=title: editor.add_emoji(text, dynamic=self.mode.currentData()))
            else:
                image = QImage(144, 50, QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                painter = QPainter(image)
                values = text_preset_values(preset)
                painter.setRenderHint(QPainter.Antialiasing)
                draw_text(painter, QRectF(0, 8, 144, 42),
                          dict(text=title, font_size=44, color=values['color'], **values['text_style']), .55)
                painter.end()
                button.setMinimumHeight(40)
                button.setIconSize(image.size().scaled(76, 34, Qt.KeepAspectRatio))
                button.clicked.connect(lambda _=False, style=preset: editor.add_styled_text(style))
            button.setIcon(QIcon(QPixmap.fromImage(image)))
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.buttons.append(button)
        self.arrange(0)

    def arrange(self, width):
        cell = 46 if self.stickers else 92
        columns = max(1, min(4 if self.stickers else 2, (width+5)//(cell+5)))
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


class LibraryFileFilter(QSortFilterProxyModel):
    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        return model.fileName(model.index(row, 0, parent)).casefold() != '.bf'


class ExternalMaterialLibrary(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 2, 0, 0)
        choose = ActionButton('连接素材库…')
        choose.setToolTip('选择 Billfish 本地素材库或普通素材文件夹')
        choose.clicked.connect(self.choose)
        box.addWidget(choose)
        self.label = HintLabel('选择 Billfish 本地素材库的根文件夹。')
        self.label.setWordWrap(True)
        box.addWidget(self.label)
        self.tree = LibraryFileView(self)
        self.tree.setAccessibleName('外部素材库文件')
        box.addWidget(self.tree, 1)
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)
        self.model.setNameFilters(['*'+suffix for suffix in sorted(MEDIA_SUFFIXES | {'.lnk'})])
        self.model.setNameFilterDisables(False)
        self.filter = LibraryFileFilter(self)
        self.filter.setSourceModel(self.model)
        self.tree.setModel(self.filter)
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setDragEnabled(True)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for column in range(1, self.model.columnCount()):
            self.tree.hideColumn(column)
        self.tree.doubleClicked.connect(lambda index: self.add_paths([index]))
        add = ActionButton('加入工程')
        add.clicked.connect(lambda: self.add_paths(self.tree.selectionModel().selectedRows()))
        box.addWidget(add)
        self.picker = None
        saved = editor.hub.preferences.get('project_external_library', '')
        self.root = Path(saved) if saved else None
        if self.root and self.root.is_dir():
            self.set_root(self.root)
        else:
            self.tree.hide()

    def choose(self):
        if self.picker is not None:
            self.picker.raise_()
            self.picker.activateWindow()
            return
        picker = QFileDialog(self)
        picker.setOption(QFileDialog.DontUseNativeDialog)
        picker.setOption(QFileDialog.ShowDirsOnly)
        picker.setFileMode(QFileDialog.Directory)
        picker.setWindowTitle('连接 Billfish 或本地素材库')
        picker.setDirectory(str(self.root) if self.root else QDir.homePath())
        picker.setAttribute(Qt.WA_DeleteOnClose)
        picker.fileSelected.connect(self.connect_folder)
        picker.finished.connect(self.picker_finished)
        self.picker = picker
        picker.open()

    def picker_finished(self):
        self.picker = None

    def connect_folder(self, folder):
        path = Path(folder)
        if path.name.casefold() == '.bf':
            self.editor.show_status('请选择素材库的根文件夹。')
            return
        self.set_root(path)
        self.editor.hub.preferences['project_external_library'] = str(path)
        self.editor.guard(self.editor.hub.save)

    def set_root(self, path):
        self.root = path
        index = self.model.setRootPath(str(path))
        self.tree.setRootIndex(self.filter.mapFromSource(index))
        self.label.setText(path.name or str(path))
        self.label.setToolTip(str(path))
        self.tree.show()

    def paths(self, indexes):
        for index in indexes:
            info = self.model.fileInfo(self.filter.mapToSource(index))
            if not info.isFile():
                continue
            file = Path(info.symLinkTarget() or info.filePath())
            if file.is_file() and file.suffix.lower() in MEDIA_SUFFIXES:
                yield str(file.resolve())

    def add_paths(self, indexes):
        paths = list(self.paths(indexes))
        if paths:
            self.editor.import_files(paths)


class LibraryFileView(QTreeView):
    def startDrag(self, _actions):
        paths = list(self.parentWidget().paths(self.selectionModel().selectedRows()))
        if paths:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(path) for path in paths])
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.CopyAction)
