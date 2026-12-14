"""A bounded, scrollable list shared by the playback bar and tile menu."""
from html import escape

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QListView, QMenu, QWidgetAction
from ddm import theme, ui

from .models import format_duration


class PartMenu(QMenu):
    """Paint the list's rounded background without a rectangular Windows blur layer."""
    def __init__(self, parent):
        super().__init__("选集", parent)
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if hasattr(ui, 'paint_playback_popup'):
            self.setProperty('playbackGlassPopup', True)
            self.setStyleSheet('QMenu { background: transparent; border-color: transparent; }')

    def paintEvent(self, event):
        paint = getattr(ui, 'paint_playback_popup', None)
        if paint is None:
            return super().paintEvent(event)
        # The only action is a child list, which paints its own content.
        with QPainter(self) as painter:
            paint(self, painter, QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), theme.RADIUS_MD)


class PartRows(QAbstractListModel):
    def __init__(self, item, parent):
        super().__init__(parent)
        self.count = item.parts
        self.pages = item.pages

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.count

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return None
        row = index.row()
        label = f"P{row + 1}"
        if row < len(self.pages):
            page = self.pages[row]
            if page.title:
                label += "   " + page.title
            if page.duration > 0:
                label += "   " + format_duration(page.duration)
        return label if role == Qt.DisplayRole else f"<qt>{escape(label)}</qt>"


class PartList(QListView):
    def __init__(self, menu, binding, select):
        super().__init__(menu)
        self.setAccessibleName("选集")
        self.setModel(PartRows(binding.item, self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setTextElideMode(Qt.ElideRight)
        self.viewport().setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QListView {{ background: transparent; border: none; outline: none; color: {theme.TEXT1}; }}
            QListView::item {{ padding: 6px 10px; border-radius: 6px; }}
            QListView::item:hover {{ background: {theme.CONTENT_HOVER}; }}
            QListView::item:selected {{ background: {theme.ACCENT_SOFT}; color: {theme.ACCENT}; }}
        """)
        self.setCurrentIndex(self.model().index(binding.part, 0))
        self.setFixedSize(320 if binding.item.pages else 144,
                          self.sizeHintForRow(0) * min(7, binding.item.parts))

        def choose(index):
            menu.close()
            if isinstance(menu.parentWidget(), QMenu):
                menu.parentWidget().close()
            select(index.row())

        self.clicked.connect(choose)
        self.activated.connect(choose)
        action = QWidgetAction(menu)
        action.setDefaultWidget(self)
        menu.addAction(action)

    def showEvent(self, event):
        super().showEvent(event)
        self.scrollTo(self.currentIndex(), QListView.PositionAtCenter)
        self.setFocus(Qt.PopupFocusReason)
