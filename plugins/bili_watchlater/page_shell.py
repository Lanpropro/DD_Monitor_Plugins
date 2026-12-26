"""One frameless browser window with embedded, disposable detail pages."""
from PySide6.QtCore import QEvent, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from ddm import theme
from ddm.ui import HintLabel, SettingsSurface, TitleLabel, continuous_path
from .button_feedback import StableActionButton as ActionButton
from .entry_icon import GalleryIcon
from .page_panels import GalleryToolButton


def background_color():
    # Match the current host settings' flat light/dark foundation.
    return '#eeedf4' if theme.is_light() else '#33373b'


def card_color():
    return '#ffffff' if theme.is_light() else '#3c4044'


class InlinePanel(QWidget):
    finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._finished = False

    def accept(self):
        self._finish(1)

    def reject(self):
        self._finish(0)

    def _finish(self, result):
        if self._finished:
            return
        self._finished = True
        self.hide()
        self.finished.emit(result)


class InlineConfirmation(InlinePanel):
    def __init__(self, title, message, action, parent):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 12, 28, 18)
        outer.addStretch()
        card = SettingsSurface(self)
        body = QVBoxLayout(card)
        body.setContentsMargins(24, 24, 24, 24)
        body.setSpacing(18)
        body.addWidget(TitleLabel(title, card))
        detail = HintLabel(message, card)
        detail.setTextFormat(Qt.PlainText)
        body.addWidget(detail)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = ActionButton('取消', card)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.confirm_button = ActionButton(action, card)
        self.confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self.confirm_button)
        body.addLayout(buttons)
        outer.addWidget(card)
        outer.addStretch()
        self.setFocusProxy(self.cancel_button)


class BrowserTitleBar(QWidget):
    back_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumHeight(48)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 4, 12, 4)
        row.setSpacing(10)
        self.back = GalleryToolButton(self)
        self.back.setIcon(QIcon(GalleryIcon('back')))
        self.back.setToolTip('返回视频列表（Esc）')
        self.back.setAccessibleName('返回视频列表')
        self.back.clicked.connect(self.back_requested)
        row.addWidget(self.back)
        self.back.hide()
        self.breadcrumb = QLabel('', self)
        self.breadcrumb.setObjectName('SettingsBreadcrumb')
        self.breadcrumb.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.breadcrumb)
        self.breadcrumb.hide()
        self.compact_bar = QWidget(self)
        self.compact_tools = QHBoxLayout(self.compact_bar)
        self.compact_tools.setContentsMargins(6, 0, 0, 0)
        self.compact_tools.setSpacing(8)
        self.compact_tools.addStretch()
        row.addWidget(self.compact_bar, 1)
        row.addStretch()
        self.fold = GalleryToolButton(self)
        self.fold.setCheckable(True)
        self.fold.toggled.connect(self._sync_fold)
        self._sync_fold(False)
        row.addWidget(self.fold)
        self.maximize = GalleryToolButton(self)
        self.maximize.setIcon(QIcon(GalleryIcon('maximize')))
        self.maximize.setAccessibleName('最大化或还原')
        self.maximize.setToolTip('最大化 / 还原')
        self.maximize.clicked.connect(self.toggle_maximize)
        row.addWidget(self.maximize)
        self.close_button = GalleryToolButton(self)
        self.close_button.setIcon(QIcon(GalleryIcon('close')))
        self.close_button.setAccessibleName('关闭稍后再看')
        self.close_button.setToolTip('关闭稍后再看')
        self.close_button.clicked.connect(parent.close)
        row.addWidget(self.close_button)

    def _sync_fold(self, folded):
        self.fold.setIcon(QIcon(GalleryIcon('collapse' if folded else 'expand')))
        self.fold.setAccessibleName('展开工具栏' if folded else '收起工具栏')
        self.fold.setToolTip(self.fold.accessibleName())
        self.set_page()

    def set_page(self, title=''):
        self.back.setVisible(bool(title))
        self.fold.setVisible(not title)
        self.compact_bar.setVisible(not title and self.fold.isChecked())
        self.breadcrumb.setText('稍后再看  ›  ' + title if title else '稍后再看')
        self.breadcrumb.setVisible(bool(title) or self.fold.isChecked())

    def toggle_maximize(self):
        window = self.window()
        if window.isMaximized():
            window.showNormal()
        else:
            window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle() is not None:
            if self.window().windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ResizeHandle(QWidget):
    def __init__(self, window, edges, cursor):
        super().__init__(window)
        self.edges = edges
        self.setCursor(cursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName('调整稍后再看窗口大小')
        self.setProperty('customControlSurface', True)

    def mousePressEvent(self, event):
        window = self.window()
        if (event.button() == Qt.LeftButton and not window.isMaximized()
                and window.windowHandle() is not None
                and window.windowHandle().startSystemResize(self.edges)):
            event.accept()
            return
        super().mousePressEvent(event)


class BrowserWindow(QWidget):
    def __init__(self, parent=None, *, popup=False):
        standalone = popup or parent is None
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint if standalone else Qt.Widget)
        self.setFocusPolicy(Qt.StrongFocus)
        if standalone:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.setProperty('settingsGlassContent', True)
        self.setProperty('appearanceLight', theme.is_light())
        self.setProperty('customControlSurface', True)
        self._resize_handles = [ResizeHandle(self, edges, cursor) for edges, cursor in (
            (Qt.LeftEdge, Qt.SizeHorCursor), (Qt.RightEdge, Qt.SizeHorCursor),
            (Qt.TopEdge, Qt.SizeVerCursor), (Qt.BottomEdge, Qt.SizeVerCursor),
            (Qt.TopEdge | Qt.LeftEdge, Qt.SizeFDiagCursor),
            (Qt.TopEdge | Qt.RightEdge, Qt.SizeBDiagCursor),
            (Qt.BottomEdge | Qt.LeftEdge, Qt.SizeBDiagCursor),
            (Qt.BottomEdge | Qt.RightEdge, Qt.SizeFDiagCursor))]

    def _sync_resize_handles(self):
        # Overlay the perimeter so child pages and the draggable header cannot eat presses.
        width, height, edge, corner = self.width(), self.height(), 8, 16
        rects = ((0,corner,edge,height-2*corner), (width-edge,corner,edge,height-2*corner),
                 (corner,0,width-2*corner,edge), (corner,height-edge,width-2*corner,edge),
                 (0,0,corner,corner), (width-corner,0,corner,corner),
                 (0,height-corner,corner,corner), (width-corner,height-corner,corner,corner))
        enabled = self.isWindow() and not (self.isMaximized() or self.isFullScreen())
        for handle, rect in zip(self._resize_handles, rects):
            handle.setGeometry(QRect(*rect))
            handle.setVisible(enabled)
            handle.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_resize_handles()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_resize_handles()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._sync_resize_handles()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        painter.setBrush(theme.qcolor(background_color()))
        painter.setPen(QPen(theme.qcolor(theme.BORDER), 1))
        painter.drawPath(continuous_path(rect, 0 if self.isMaximized() else 18))
