"""Icon-led entries on the recording home page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QWidget

from ddm import theme
from ddm.ui import ActionButton


class ShortcutIcon(QWidget):
    def __init__(self, kind, *, surface=True, accent=None):
        super().__init__()
        self.kind = kind
        self.surface = surface
        self.accent = accent
        self.setFixedSize(32, 32)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        color = theme.qcolor(self.accent[theme.is_light()] if self.accent else theme.ACCENT)
        if self.surface:
            color.setAlpha(35)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(self.rect()), 7, 7)
            color.setAlpha(255)
        painter.translate(7, 7)
        painter.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        def lines(*points):
            for start, end in zip(points, points[1:]):
                painter.drawLine(QPointF(*start), QPointF(*end))
        if self.kind == 'cut':
            painter.drawEllipse(QRectF(2, 2, 5, 5))
            painter.drawEllipse(QRectF(2, 11, 5, 5))
            lines((6, 6), (16, 15))
            lines((6, 12), (16, 3))
        elif self.kind == 'play':
            painter.drawRoundedRect(QRectF(1.5, 2.5, 15, 13), 2, 2)
            lines((7, 6), (12, 9), (7, 12), (7, 6))
        elif self.kind == 'image':
            painter.drawRoundedRect(QRectF(1.5, 2.5, 15, 13), 2, 2)
            painter.drawEllipse(QRectF(5, 5, 2, 2))
            lines((3, 14), (8, 10), (10, 12), (13, 8), (16, 11))
        elif self.kind == 'record':
            painter.drawEllipse(QRectF(2, 2, 14, 14))
            painter.setBrush(color)
            painter.drawEllipse(QRectF(6, 6, 6, 6))
        elif self.kind == 'monitor':
            painter.drawRoundedRect(QRectF(1.5, 2.5, 15, 10), 2, 2)
            lines((9, 13), (9, 16))
            lines((5, 16), (13, 16))
        elif self.kind == 'disk':
            painter.drawEllipse(QRectF(2, 2, 14, 5))
            lines((2, 4.5), (2, 14))
            lines((16, 4.5), (16, 14))
            painter.drawArc(QRectF(2, 11.5, 14, 5), 0, -180 * 16)
        elif self.kind == 'clock':
            painter.drawEllipse(QRectF(2, 2, 14, 14))
            lines((9, 5), (9, 9), (12, 11))
        elif self.kind == 'archive':
            painter.drawRoundedRect(QRectF(2, 3, 14, 12), 2, 2)
            lines((2, 7), (16, 7))
            lines((7, 10), (11, 10))
        elif self.kind == 'input':
            painter.drawRoundedRect(QRectF(1.5, 3, 15, 12), 2, 2)
            lines((5, 9), (12, 9), (9, 6))
            lines((12, 9), (9, 12))
        elif self.kind == 'upload':
            lines((4, 8), (9, 3), (14, 8))
            lines((9, 3), (9, 12))
            lines((2, 11), (2, 15), (16, 15), (16, 11))
        elif self.kind == 'settings':
            for y, knob in ((4, 6), (9, 12), (14, 7)):
                lines((2, y), (knob - 2, y))
                lines((knob + 2, y), (16, y))
                painter.drawEllipse(QPointF(knob, y), 2, 2)
        else:
            painter.drawRoundedRect(QRectF(2.5, 2.5, 13, 13), 2, 2)
            lines((6, 7), (12, 7))
            lines((6, 10.5), (12, 10.5))


class WorkspaceShortcut(ActionButton):
    def __init__(self, text, icon, opened):
        super().__init__()
        self.setObjectName('replayWorkspaceShortcut')
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clicked.connect(opened)
        self.content = QHBoxLayout(self)
        self.content.setContentsMargins(10, 8, 10, 8)
        self.content.setSpacing(8)
        accents = {'cut': ('#b59aff', '#7754c6'), 'image': ('#efb762', '#a56314'),
                   'input': ('#56d8b8', '#148064')}
        self.icon = ShortcutIcon(icon, accent=accents.get(icon))
        self.label = QLabel(text, objectName='replayShortcutText')
        self.chevron = QLabel('›', objectName='replayShortcutArrow')
        for widget in (self.icon, self.label, self.chevron):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.content.addWidget(self.icon, 0, Qt.AlignCenter)
        self.content.addWidget(self.label, 1)
        self.content.addWidget(self.chevron, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.setMinimumSize(138, 50)


class WorkspaceShortcuts(QWidget):
    def __init__(self, entries):
        super().__init__()
        box = QGridLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.buttons = [WorkspaceShortcut(*entry) for entry in entries]
        for index, action in enumerate(self.buttons):
            box.addWidget(action, index // 2, index % 2)
