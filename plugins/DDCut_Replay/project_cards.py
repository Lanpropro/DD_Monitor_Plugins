"""Project thumbnails share the list's model, selection and activation actions."""
from PySide6.QtCore import Qt, QSize, QRect, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QListView, QStyledItemDelegate, QStyle
from ddm import theme


class ProjectCard(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = option.rect.adjusted(2, 3, -14, -12)
        thumb = QRect(rect.x(), rect.y(), rect.width(), rect.width() * 9 // 16)
        mask = QPainterPath()
        mask.addRoundedRect(QRectF(thumb), 8, 8)
        painter.fillPath(mask, theme.qcolor(theme.CONTENT))
        icon = index.data(Qt.DecorationRole)
        if icon:
            picture = icon.pixmap(thumb.size(), painter.device().devicePixelRatioF())
            painter.setClipPath(mask)
            source = picture.rect()
            crop = thumb.size().scaled(source.size(), Qt.KeepAspectRatio)
            source = QRect(source.center().x()-crop.width()//2, source.center().y()-crop.height()//2,
                           crop.width(), crop.height())
            painter.drawPixmap(thumb, picture, source)
            painter.setClipping(False)
        else:
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawText(thumb, Qt.AlignCenter, index.data(Qt.UserRole+2) or '剪辑工程')
        if option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setPen(QPen(theme.qcolor(theme.ACCENT), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(mask)
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        stamp = index.siblingAtColumn(2).data() or ''
        stamp = stamp[3:] if stamp.startswith('00:') else stamp
        width = painter.fontMetrics().horizontalAdvance(stamp)+12
        badge = QRect(thumb.right()-width-6, thumb.bottom()-28, width, 22)
        painter.setBrush(QColor(0, 0, 0, 185))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(Qt.white)
        painter.drawText(badge, Qt.AlignCenter, stamp)
        name = QRect(rect.left(), thumb.bottom()+6, rect.width(), 23)
        font.setPixelSize(14)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(theme.qcolor(theme.TEXT1))
        painter.drawText(name, Qt.AlignVCenter, painter.fontMetrics().elidedText(index.data() or '', Qt.ElideRight, name.width()))
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(theme.qcolor(theme.TEXT3))
        meta = name.translated(0, 23)
        resolution = index.data(Qt.UserRole+1) or ''
        painter.drawText(meta, Qt.AlignVCenter | Qt.AlignRight, resolution)
        available = meta.width()-painter.fontMetrics().horizontalAdvance(resolution)-8
        updated = (index.siblingAtColumn(1).data() or '')[5:]
        painter.drawText(meta, Qt.AlignVCenter, painter.fontMetrics().elidedText(updated, Qt.ElideRight, available))
        painter.restore()


class ProjectGrid(QListView):
    def __init__(self, table):
        super().__init__()
        self.setAccessibleName('剪辑工程网格')
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setEditTriggers(QListView.NoEditTriggers)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setStyleSheet('QListView {background:transparent;border:0;outline:none;}')
        self.setModel(table.model())
        self.setSelectionModel(table.selectionModel())
        self.setItemDelegate(ProjectCard(self))

    def resizeEvent(self, event):
        width = max(130, self.viewport().width()-1)
        cell = min(340, width // max(1, round(width/260)))
        self.setGridSize(QSize(cell, (cell-16)*9//16 + 70))
        super().resizeEvent(event)
