"""Visual presets and draggable panel order for the material preview workspace."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from ddm import theme
from ddm.ui import ActionButton, HintLabel

from .review_layout import PANE_NAMES, PRESETS


class LayoutThumbnail(QWidget):
    def __init__(self, layout, profile):
        super().__init__()
        self.layout_model = layout
        self.profile = profile
        self.setMinimumSize(96, 64)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(theme.qcolor(theme.BORDER_STRONG), 1))
        p.setBrush(theme.qcolor(theme.BG))
        p.drawRoundedRect(area, 5, 5)
        area = area.adjusted(5, 5, -5, -5)
        left, right, bottom = self.layout_model.proportions(self.profile)
        ratios = {'materials': max(.20, min(.37, left)), 'inspector': max(.20, min(.37, right))}
        for key in ratios:
            if not self.layout_model.expanded(key, self.profile):
                ratios[key] = 0
        ratios['player'] = 1 - sum(ratios.values())
        order = [key for key in self.layout_model.order(self.profile) if ratios[key]]
        height = area.height() * (1 - bottom) - 3
        x = area.left()
        width = area.width() - 3 * (len(order) - 1)
        for key in order:
            panel = QRectF(x, area.top(), width * ratios[key], height)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor(theme.ACCENT_SOFT if key == 'player' else theme.CONTENT_HOVER))
            p.drawRoundedRect(panel, 2, 2)
            if key == 'player':
                p.setPen(QPen(theme.qcolor(theme.ACCENT), 1))
                cx, cy = panel.center().x(), panel.center().y()
                p.drawLine(int(cx-2), int(cy-3), int(cx+3), int(cy))
                p.drawLine(int(cx+3), int(cy), int(cx-2), int(cy+3))
                p.drawLine(int(cx-2), int(cy+3), int(cx-2), int(cy-3))
            elif panel.width() >= 12:
                p.setPen(QPen(theme.qcolor(theme.TEXT3), 1))
                for ratio in (.28, .53, .78):
                    y = panel.top() + panel.height() * ratio
                    p.drawLine(int(panel.left()+3), int(y), int(panel.right()-3), int(y))
                    if key == 'inspector':
                        p.drawEllipse(QRectF(panel.left()+panel.width()*ratio, y-1.5, 3, 3))
            x += panel.width() + 3
        timeline = QRectF(area.left(), area.top()+height+3, area.width(), area.height()-height-3)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor(theme.CONTENT_HOVER))
        p.drawRoundedRect(timeline, 2, 2)
        p.setPen(QPen(theme.qcolor(theme.ACCENT), 1))
        for ratio in (.30, .64):
            y = timeline.top() + ratio * timeline.height()
            p.drawLine(int(timeline.left()+5), int(y), int(timeline.right()-5), int(y))


class ReviewLayoutSettings(QWidget):
    def __init__(self, layout):
        super().__init__()
        self.layout_model = layout
        self.choices = {}
        self.thumbnails = []
        cards = QHBoxLayout(self)
        cards.setContentsMargins(0, 12, 0, 12)
        cards.setSpacing(8)
        for profile, (label, *_ratios) in PRESETS.items():
            card = ActionButton()
            card.setObjectName('replayLayoutChoice')
            card.setCheckable(True)
            card.setMinimumHeight(106)
            card.setAccessibleName(label + '布局')
            if profile == 'timeline':
                card.setToolTip('长素材布局，给下方全宽时间轴更多空间')
            box = QVBoxLayout(card)
            box.setContentsMargins(8, 7, 8, 7)
            box.setSpacing(5)
            thumbnail = LayoutThumbnail(layout, profile)
            box.addWidget(thumbnail)
            self.thumbnails.append(thumbnail)
            title = HintLabel(label)
            title.setAlignment(Qt.AlignCenter)
            title.setAttribute(Qt.WA_TransparentForMouseEvents)
            box.addWidget(title)
            card.clicked.connect(lambda _checked, profile=profile: self.choose(profile))
            cards.addWidget(card, 1)
            self.choices[profile] = card

        layout.configurationChanged.connect(self.sync)
        self.sync()

    def choose(self, profile):
        self.layout_model.set_preset(profile)
        self.sync()

    def sync(self):
        for key, button in self.choices.items():
            button.setChecked(self.layout_model.profile == key)
        for thumbnail in self.thumbnails:
            thumbnail.update()


class PaneOrderThumbnail(QWidget):
    """Reorder the active preset using the same panel swap as the live workspace."""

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
