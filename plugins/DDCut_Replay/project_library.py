"""Use Billfish original files or local media folders without changing the library."""
from pathlib import Path

from PySide6.QtCore import QDir, QMimeData, QSignalBlocker, QSortFilterProxyModel, Qt, QTimer, QUrl
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFileSystemModel, QHBoxLayout,
                               QLineEdit, QTreeView, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, HintLabel, SelectControl

from .home_review import HomeReview
from .project_assets import MEDIA_SUFFIXES, accept_file_reference
from .project_library_grid import LibraryGallery


def library_root(path):
    """A file dragged from Billfish can identify the library without a folder picker."""
    path = Path(path)
    if path.name.lower() == '.bf':
        path = path.parent
    if path.is_dir():
        return path
    if path.is_file():
        for folder in path.parents:
            if (folder/'.bf').is_dir():
                return folder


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
        self.setAcceptDrops(True)
        self.root = self.picker = None
        self.stores = SelectControl()
        self.stores.setMinimumWidth(0)
        self.stores.setMinimumContentsLength(4)
        self.stores.setSizeAdjustPolicy(SelectControl.AdjustToMinimumContentsLengthWithIcon)
        self.stores.setAccessibleName('已连接的素材库')
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self.stores, 1)
        self.connect_button = HomeReview.add_button(row, '连接 Billfish 或本地素材库', 'plus', self.choose)
        self.reload = HomeReview.add_button(row, '刷新素材', 'reset', self.refresh)
        self.disconnect_button = HomeReview.add_button(row, '断开当前素材库，不删除文件', 'close', self.disconnect_root)
        self.connect_button.setToolTip('选择目录，或拖入 Billfish 库内的一份原文件连接素材库')
        box.addLayout(row)
        self.choose_button = ActionButton('连接本地素材库')
        self.choose_button.clicked.connect(self.choose)
        box.addWidget(self.choose_button)
        self.label = HintLabel('')
        self.label.setWordWrap(True)
        box.addWidget(self.label)
        self.tools = QWidget()
        row = QHBoxLayout(self.tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.search = QLineEdit()
        self.search.setAccessibleName('搜索整个素材库')
        self.search.setPlaceholderText('搜索素材')
        self.search.setToolTip('按文件名或文件夹搜索整个素材库')
        self.search.setClearButtonEnabled(True)
        row.addWidget(self.search, 1)
        self.kind = SelectControl()
        self.kind.setAccessibleName('筛选素材类型')
        for kind in ('全部', '视频', '图片', '音频'):
            self.kind.addItem(kind, '' if kind == '全部' else kind)
        row.addWidget(self.kind)
        self.browse = HomeReview.add_button(row, '展开文件夹树', 'open_folder', self.toggle_tree)
        self.browse.setCheckable(True)
        box.addWidget(self.tools)
        self.gallery = LibraryGallery(self)
        box.addWidget(self.gallery, 1)
        self.tree = LibraryFileView(self)
        self.tree.setAccessibleName('外部素材库文件')
        box.addWidget(self.tree, 1)
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setOption(QFileSystemModel.DontUseCustomDirectoryIcons, True)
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
        self.tree.setDragDropMode(QAbstractItemView.DragOnly)
        self.tree.doubleClicked.connect(lambda index: self.add_paths([index]))
        footer = QHBoxLayout()
        self.count = HintLabel('')
        footer.addWidget(self.count, 1)
        self.add = HomeReview.add_button(footer, '将所选素材加入工程', 'plus', self.add_selected)
        box.addLayout(footer)
        self.gallery.doubleClicked.connect(lambda i: self.editor.import_files([i.data(Qt.UserRole)]))
        self.search.textChanged.connect(self.gallery.model().filter)
        self.kind.currentIndexChanged.connect(self.gallery.model().filter)
        self.stores.currentIndexChanged.connect(self.switch_root)
        prefs = editor.hub.preferences
        saved = prefs.get('project_external_library', '')
        roots = prefs.get('project_library_roots', [])
        self.roots = list(dict.fromkeys(p for p in [saved, *roots] if p))
        box.addStretch(0)
        self.select_root(saved, save=False)

    def toggle_tree(self, tree):
        self.search.setEnabled(not tree)
        self.kind.setEnabled(not tree)
        self.gallery.setVisible(not tree)
        if tree and self.root and self.root.is_dir():
            index = self.model.setRootPath(str(self.root))
            self.tree.setRootIndex(self.filter.mapFromSource(index))
        self.tree.setVisible(tree)
        self.browse.setToolTip('返回缩略图' if tree else '展开文件夹树')
        self.count.setVisible(not tree)

    def add_selected(self):
        if self.browse.isChecked():
            self.add_paths(self.tree.selectionModel().selectedRows())
        else:
            self.editor.import_files([i.data(Qt.UserRole) for i in self.gallery.selectedIndexes()])

    def dragEnterEvent(self, event):
        if not accept_file_reference(event):
            event.ignore()

    def dropEvent(self, event):
        if not accept_file_reference(event):
            return
        for url in event.mimeData().urls():
            if url.isLocalFile() and (root := library_root(url.toLocalFile())):
                # Finish the Windows drop before replacing the widgets under the cursor.
                QTimer.singleShot(0, self, lambda path=str(root): self.connect_folder(path))
                return
        self.editor.show_status('无法定位 Billfish 库，请直接拖入素材文件夹。')
        event.ignore()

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
        path = library_root(folder)
        if not path:
            self.editor.show_status('素材库路径不可用。')
            return
        try:
            root = str(path.resolve(strict=True))
        except (OSError, RuntimeError):
            self.editor.show_status('无法读取素材库，请检查路径和访问权限。')
            return
        if root not in self.roots:
            self.roots.append(root)
        self.select_root(root)

    def disconnect_root(self):
        self.roots.remove(str(self.root))
        self.select_root(self.roots[0] if self.roots else '')

    def switch_root(self):
        self.select_root(self.stores.currentData() or '')

    def select_root(self, root, *, save=True):
        self.root = Path(root) if root else None
        with QSignalBlocker(self.stores):
            self.stores.clear()
            for name in self.roots:
                index = self.stores.count()
                self.stores.addItem(Path(name).name or name, name)
                self.stores.setItemData(index, name, Qt.ToolTipRole)
            self.stores.setCurrentIndex(self.stores.findData(root))
        self.stores.setToolTip(root)
        for control in (self.stores, self.disconnect_button, self.reload, self.connect_button):
            control.setVisible(bool(root))
        with QSignalBlocker(self.search), QSignalBlocker(self.kind):
            self.search.clear()
            self.kind.setCurrentIndex(0)
        self.browse.setChecked(False)
        self.refresh()
        if save:
            self.editor.hub.preferences.update(project_external_library=root, project_library_roots=self.roots.copy())
            self.editor.guard(self.editor.hub.save)

    def refresh(self):
        active = bool(self.root and self.root.is_dir())
        self.label.setVisible(not active)
        self.choose_button.setVisible(not self.root)
        self.label.setText('素材库不可用，请检查路径或重新连接。' if self.root else
                           '从 Billfish 拖入一份库内原文件，或将素材文件夹拖到这里。')
        self.tools.setVisible(active)
        self.add.setVisible(active)
        self.toggle_tree(self.browse.isChecked())
        if not active:
            self.tree.hide()
            self.gallery.hide()
            self.count.hide()
        self.layout().setStretch(self.layout().count()-1, 0 if active else 1)
        self.gallery.model().scan(self.root if active and self.isVisible() else None)

    def showEvent(self, event):
        super().showEvent(event)
        if self.root and not self.gallery.model().indexed:
            self.refresh()

    def hideEvent(self, event):
        self.gallery.model().stop()
        super().hideEvent(event)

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
