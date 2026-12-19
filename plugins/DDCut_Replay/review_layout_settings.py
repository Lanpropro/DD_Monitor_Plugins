"""Draggable panel order for the material preview workspace."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from ddm import theme

from .review_layout import PANE_NAMES


class PaneOrderThumbnail(QWidget):
    """Reorder the current panels using the same panel swap as the live workspace."""

    def __init__(self, layout):
        super().__init__()
        self.layout_model = layout
        self.setMinimumSize(216, 132)
        self.setFixedHeight(154)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleName('素材预览面板排布')
        self.setToolTip('拖动换位。键盘用左右键选择面板，Ctrl + 左右键换位。')
        self.active_key = layout.order()[0]
        self.press_point = None
        self.drag_point = None
        self.layout_model.configurationChanged.connect(self.sync)
        self.sync()

    def sync(self):
        order = '、'.join(PANE_NAMES[key] for key in self.layout_model.order())
        self.setAccessibleDescription(f'从左到右：{order}。当前选择：{PANE_NAMES[self.active_key]}。{self.toolTip()}')
        self.update()

    def pane_bounds(self):
        left, right, _ = self.layout_model.proportions()
        widths = {'materials': max(.24, min(.33, left)), 'inspector': max(.24, min(.33, right))}
        widths['player'] = 1 - sum(widths.values())
        x, available = 9, self.width() - 34
        bounds = {}
        for key in self.layout_model.order():
            width = available * widths[key]
            bounds[key] = QRectF(x, 9, width, self.height() - 54)
            x += width + 8
        return bounds

    def pane_at(self, point):
        return next((key for key, rect in self.pane_bounds().items() if rect.contains(point)), None)

    def mousePressEvent(self, event):
        key = self.pane_at(event.position())
        if event.button() == Qt.LeftButton and key is not None:
            self.active_key = key
            self.press_point = event.position()
            self.setFocus(Qt.MouseFocusReason)
            self.sync()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.press_point is not None:
            if self.drag_point is not None or (event.position() - self.press_point).manhattanLength() >= QApplication.startDragDistance():
                self.drag_point = event.position()
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.press_point is not None:
            target = self.pane_at(event.position()) if self.drag_point is not None else None
            self.press_point = self.drag_point = None
            self.setCursor(Qt.OpenHandCursor)
            if target is not None:
                self.layout_model.swap_pane(self.layout_model.order().index(target), self.active_key)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() not in (Qt.Key_Left, Qt.Key_Right):
            super().keyPressEvent(event)
            return
        order = self.layout_model.order()
        index = order.index(self.active_key)
        step = -1 if event.key() == Qt.Key_Left else 1
        target = max(0, min(len(order) - 1, index + step))
        if event.modifiers() & Qt.ControlModifier:
            self.layout_model.swap_pane(target, self.active_key)
        else:
            self.active_key = order[target]
            self.sync()
        event.accept()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(theme.qcolor(theme.BORDER_STRONG), 1))
        painter.setBrush(theme.qcolor(theme.BG))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        on_target = self.pane_at(self.drag_point) if self.drag_point is not None else None
        panels = self.pane_bounds()
        for key, panel in panels.items():
            painter.setOpacity(.43 if self.drag_point is not None and key == self.active_key else 1)
            self.draw_panel(painter, panel, key, key == on_target or (self.hasFocus() and key == self.active_key))
        painter.setOpacity(1)
        timeline = QRectF(9, self.height() - 37, self.width() - 18, 28)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.qcolor(theme.CONTENT_HOVER))
        painter.drawRoundedRect(timeline, 4, 4)
        painter.setPen(theme.qcolor(theme.TEXT2))
        painter.drawText(timeline, Qt.AlignCenter, '时间轴')
        if self.drag_point is not None:
            offset = self.drag_point - self.press_point
            painter.setOpacity(.85)
            self.draw_panel(painter, panels[self.active_key].translated(offset), self.active_key, True)

    @staticmethod
    def draw_panel(painter, rect, key, highlight):
        painter.setPen(QPen(theme.qcolor(theme.ACCENT if highlight else theme.BORDER_STRONG),
                            2 if highlight else 1))
        painter.setBrush(theme.qcolor(theme.ACCENT_SOFT if key == 'player' else theme.CONTENT_HOVER))
        painter.drawRoundedRect(rect, 5, 5)
        painter.setPen(theme.qcolor(theme.TEXT3))
        x, y = rect.center().x(), rect.top() + 12
        for offset in (-4, 0, 4):
            painter.drawPoint(int(x + offset), int(y))
        painter.setPen(theme.qcolor(theme.TEXT1))
        painter.drawText(rect.adjusted(4, 12, -4, 0), Qt.AlignCenter | Qt.TextWordWrap, PANE_NAMES[key])
