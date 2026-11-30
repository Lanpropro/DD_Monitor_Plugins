"""Project media sources and built-in graphic choices."""
from pathlib import Path

from PySide6.QtCore import QMimeData, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QDrag, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QListWidget,
                               QListWidgetItem, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, HintLabel, TitleLabel
from .graphic_style import TEXT_DEFAULTS, TEXT_PRESETS
from .graphic_text import draw_text

MEDIA_SUFFIXES = frozenset('.mp4 .mkv .mov .ts .flv .webm .m3u8 .mp3 .wav .flac .m4a .aac .ogg .opus .png .jpg .jpeg .webp .gif'.split())
EMOJI = '😀 😄 😂 😅 🥰 😎 🤔 😮 😭 😡 👍 👏 🙌 👀 💡 🎉 🔥 ⭐ ❤️ ✨'.split()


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


class ProjectMaterialList(QListWidget):
    filesDropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragEnabled(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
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
            owner = entry.get('name') or entry.get('username') or ''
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


def graphic_choices(editor, *, stickers):
    page = QWidget()
    grid = QGridLayout(page)
    grid.setContentsMargins(0, 2, 0, 2)
    grid.setSpacing(5)
    columns = 4 if stickers else 2
    if not stickers:
        add = ActionButton('添加文字')
        add.clicked.connect(editor.add_text)
        grid.addWidget(add, 0, 0, 1, columns)
    entries = [(value, None) for value in EMOJI] if stickers else TEXT_PRESETS
    for index, (title, preset) in enumerate(entries):
        button = ActionButton('')
        button.setAccessibleName(f'添加 {title}')
        button.setToolTip(f'添加 {title}')
        if stickers:
            image = emoji_image(title)
            button.setMinimumHeight(36)
            button.setIconSize(image.size().scaled(27, 27, Qt.KeepAspectRatio))
            button.clicked.connect(lambda _=False, text=title: editor.add_emoji(text))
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
        button.setMinimumWidth(0)
        grid.addWidget(button, index//columns + (0 if stickers else 1), index%columns)
    grid.setRowStretch(grid.rowCount(), 1)
    return page
