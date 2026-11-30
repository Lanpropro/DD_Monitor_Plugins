"""Icon buttons for actions specific to the project editor."""
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QCursor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ddm.dock_feedback import icon_color
from ddm.sidebar_navigation import NavigationButton


class ProjectToolButton(NavigationButton):
    PATHS = {
        'undo': '<path d="M9 5 4 10l5 5M4 10h10a5 5 0 0 1 0 10h-2"/>',
        'redo': '<path d="m15 5 5 5-5 5m5-5H10a5 5 0 0 0 0 10h2"/>',
        'split': '<circle cx="6" cy="7" r="3"/><circle cx="6" cy="17" r="3"/>'
                 '<path d="m8 9 12 11M8 15 20 4"/>',
        'duplicate': '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M5 16H4V4h12v1"/>',
        'snap': '<path d="M4 4h5v8a3 3 0 0 0 6 0V4h5v8a8 8 0 0 1-16 0Zm0 4h5m6 0h5"/>',
    }

    @classmethod
    def add(cls, row, label, icon, callback=None):
        control = cls(label, icon)
        if callback is not None:
            control.clicked.connect(callback)
        row.addWidget(control)
        return control

    def _paint_icon(self, painter):
        color = icon_color(self)
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-opacity="{color.alphaF()}" stroke-width="1.7" '
               'stroke-linecap="round" stroke-linejoin="round">'
               + self.PATHS[self.kind] + '</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(-9, -9, 18, 18))

    @classmethod
    def cut_cursor(cls):
        pixmap = QPixmap(28, 28)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        for color, width in (('#15171a', 4), ('#ffffff', 1.7)):
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
                   f'stroke="{color}" stroke-width="{width}" stroke-linecap="round">'
                   + cls.PATHS['split'] + '</svg>')
            QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(2, 2, 24, 24))
        painter.end()
        return QCursor(pixmap, 14, 14)
