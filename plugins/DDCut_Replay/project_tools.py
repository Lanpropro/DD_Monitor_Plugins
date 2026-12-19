"""Icon buttons for actions specific to the project editor."""
from PySide6.QtCore import QByteArray, QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QCursor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from PySide6.QtWidgets import QApplication, QToolTip
from ddm.ui import SelectControl
from ddm.dock_feedback import icon_color
from ddm.sidebar_navigation import NavigationButton


class PreviewSelect(SelectControl):
    def showPopup(self):
        # Windows animates an intermediate snapshot over the native video surface.
        effect = Qt.UI_AnimateCombo
        animated = QApplication.isEffectEnabled(effect)
        try:
            if animated:
                QApplication.setEffectEnabled(effect, False)
            super().showPopup()
        finally:
            if animated:
                QApplication.setEffectEnabled(effect, True)


class InspectorHints(QObject):
    def __init__(self, parent, buttons):
        super().__init__(parent)
        self.button = None
        self.timer = QTimer(self, interval=180, singleShot=True)
        self.timer.timeout.connect(self.show_hint)
        for button in buttons:
            button.installEventFilter(self)

    def eventFilter(self, button, event):
        if event.type() == QEvent.Enter:
            self.button = button
            self.timer.start()
        elif button is self.button and event.type() in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress):
            self.timer.stop()
            self.button = None
            QToolTip.hideText()
        return event.type() == QEvent.ToolTip

    def show_hint(self):
        button = self.button
        if button and button.isVisible() and button.toolTip():
            QToolTip.showText(button.mapToGlobal(QPoint(0, button.height())), button.toolTip(), button)


class ProjectToolButton(NavigationButton):
    PATHS = {
        'focus': '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/><rect x="7" y="8" width="10" height="8" rx="1"/>',
        'fit': '<rect x="2" y="4" width="20" height="16" rx="2"/><rect x="6" y="8" width="12" height="8" rx="1"/>',
        'fill': '<path d="M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6M3 3l7 7m11-7-7 7M3 21l7-7m11 7-7-7"/>',
        'left': '<path d="M3 3v18"/><rect x="6" y="5" width="15" height="5" rx="1"/><rect x="6" y="14" width="9" height="5" rx="1"/>',
        'center': '<path d="M12 2v3m0 5v4m0 5v3"/><rect x="3" y="5" width="18" height="5" rx="1"/><rect x="7" y="14" width="10" height="5" rx="1"/>',
        'right': '<path d="M21 3v18"/><rect x="3" y="5" width="15" height="5" rx="1"/><rect x="9" y="14" width="9" height="5" rx="1"/>',
        'link': '<path d="m9 15 6-6M8 10l-3 3a4 4 0 0 0 6 6l3-3m-4-8 3-3a4 4 0 0 1 6 6l-3 3"/>',
        'project': '<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3M7 8h10M7 12h6"/>',
        'close_gap': '<path d="M2 12h7m-4-4 4 4-4 4M22 12h-7m4-4-4 4 4 4M12 4v16"/>',
        'cover': '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8" cy="9" r="1.5"/><path d="m3 17 6-5 4 4 3-4 5 5"/>',
        'pointer': '<path d="m5 3 14 11-7 1-3 6z"/>',
        'transition': '<path d="M2 5h7l6 14h7V5h-7M2 5v14h7M5 9l3 3-3 3m14-6-3 3 3 3"/>',
        'effect': '<path d="m4 21-1-1 12-12 2 2zM11 12l2 2M6 3v6M3 6h6M19 14v6M16 17h6m-3-15v4m-2-2h4"/>',
        'captions': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M6 10h5m3 0h4m-12 4h3m3 0h6"/>',
        'film': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4m-4 6h4m10-6h4m-4 6h4"/>',
        'music': '<path d="M9 18V6l11-2v12m-11-6 11-2"/><ellipse cx="6" cy="18" rx="3" ry="2"/><ellipse cx="17" cy="16" rx="3" ry="2"/>',
        'text': '<path d="M4 6V4h16v2M12 4v16m-4 0h8"/>',
        'smile': '<circle cx="12" cy="12" r="9"/><path d="M8 14q4 5 8 0M9 9h.01M15 9h.01"/>',
        'folder': '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9H3z"/>',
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
        self.draw_icon(painter, self.kind, icon_color(self), QRectF(-9, -9, 18, 18))

    @classmethod
    def draw_icon(cls, painter, kind, color, rect):
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-opacity="{color.alphaF()}" stroke-width="1.7" '
               'stroke-linecap="round" stroke-linejoin="round">'
               + cls.PATHS[kind] + '</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(painter, rect)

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
