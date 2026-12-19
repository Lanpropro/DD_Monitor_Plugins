"""Read-only local media index and lazy, bounded gallery previews."""
from collections import OrderedDict
import os
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QMimeData, QModelIndex, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle

from .media import Job
from .project_assets import MEDIA_SUFFIXES
from .project_timeline_media import read_frame
from .project_thumbnail_cache import cached_preview


def media_type(path):
    suffix = path.suffix.casefold()
    if suffix in ('.png', '.jpg', '.jpeg', '.gif', '.webp'):
        return '图片'
    if suffix in ('.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg', '.opus'):
        return '音频'
    return '视频'


def scan_files(job, root):
    files = []
    for folder, dirs, names in os.walk(root):
        if job.cancel.is_set():
            return []
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not (Path(folder)/d).is_junction()
                          and not (Path(folder)/d).is_symlink())
        for name in sorted(names):
            file = Path(folder)/name
            if file.suffix.casefold() in MEDIA_SUFFIXES and not name.startswith('.'):
                files.append(file)
    return files


def preview(job, file, ffmpeg, work):
    if media_type(file) == '图片':
        def scaled_image():
            reader = QImageReader(str(file))
            reader.setAutoTransform(True)
            if reader.size().isValid():
                reader.setScaledSize(reader.size().scaled(192, 144, Qt.KeepAspectRatio))
            return reader.read()
        return cached_preview(work, file, 'gallery', scaled_image, image=True)
    if ffmpeg and file.suffix.lower() != '.m3u8':
        return QImage.fromData(read_frame(job, ffmpeg, work, str(file), 0))
    return QImage()


class GalleryModel(QAbstractListModel):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.files = []
        self.shown = []
        self.cache = OrderedDict()
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.collect)
        self.job = None
        self.loading = self.indexed = False
        self.icons = {kind: owner.style().standardIcon(icon) for kind, icon in (
            ('视频', QStyle.SP_MediaPlay), ('音频', QStyle.SP_MediaVolume), ('图片', QStyle.SP_FileIcon))}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.shown)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.shown):
            return None
        file = self.shown[index.row()]
        if role == Qt.DisplayRole:
            return file.name
        if role in (Qt.ToolTipRole, Qt.UserRole):
            return str(file)
        if role == Qt.DecorationRole:
            kind = media_type(file)
            if file in self.cache:
                self.cache.move_to_end(file)
                return self.cache[file]
            if kind != '音频' and self.job is None and self.owner.gallery.isVisible():
                editor = self.owner.editor
                self.request('preview', preview, file, editor.workspace.service.options().get('ffmpeg'),
                             editor.hub.root / 'work')
                self.preview_file = file
            return self.icons[kind]

    def flags(self, index):
        return super().flags(index) | Qt.ItemIsDragEnabled if index.isValid() else Qt.NoItemFlags

    def mimeTypes(self):
        return ['text/uri-list']

    def mimeData(self, indexes):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(i.data(Qt.UserRole)) for i in indexes])
        return mime

    def request(self, kind, callback, *args):
        if self.owner.editor.hub.closed:
            return
        job = Job('浏览素材库', kind)
        job.future = self.owner.editor.hub.pool.submit(callback, job, *args)
        self.job = job
        self.timer.start()

    def stop(self):
        self.timer.stop()
        if self.job:
            self.job.cancel.set()
            self.job.future.cancel()
            self.job = None
        self.loading = False

    def scan(self, root):
        self.stop()
        self.files = []
        self.cache.clear()
        self.indexed = False
        self.loading = bool(root)
        self.filter()
        if root:
            self.request('scan', scan_files, root)

    def filter(self):
        owner = self.owner
        query = owner.search.text().casefold().strip()
        kind = owner.kind.currentData()
        self.beginResetModel()
        self.shown = [p for p in self.files if (not kind or media_type(p) == kind)
                      and (not query or query in str(p.relative_to(owner.root)).casefold())]
        self.endResetModel()
        owner.count.setText('正在读取…' if self.loading else f'{len(self.shown)} 项')

    def collect(self):
        if not self.job or not self.job.future.done():
            return
        job, self.job = self.job, None
        self.timer.stop()
        result = None if job.future.cancelled() or job.future.exception() else job.future.result()
        if job.kind == 'scan':
            self.loading = False
            self.indexed = result is not None
            self.files = result or []
            self.filter()
        else:
            file = self.preview_file
            icon = QIcon(QPixmap.fromImage(result)) if result and not result.isNull() else self.icons[media_type(file)]
            self.cache[file] = icon
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
            self.owner.gallery.viewport().update()


class LibraryGallery(QListView):
    def __init__(self, owner):
        super().__init__(owner)
        self.setAccessibleName('素材缩略图，双击加入工程，可拖到轨道')
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(96, 64))
        self.setGridSize(QSize(108, 94))
        self.setWordWrap(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setModel(GalleryModel(owner))
