"""Visual presets and position selectors for the material preview workspace."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from ddm import theme
from ddm.ui import ActionButton, HintLabel, SelectControl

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
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 12, 0, 12)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        grid.addLayout(cards, 0, 0, 1, 3)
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

        self.positions = []
        for position, title in enumerate(('左侧', '中间', '右侧')):
            grid.addWidget(HintLabel(title), 1, position)
            control = SelectControl()
            control.setAccessibleName(title + '面板')
            for key, name in PANE_NAMES.items():
                control.addItem(name, key)
            control.currentIndexChanged.connect(lambda _, position=position, control=control:
                                                layout.swap_pane(position, control.currentData()))
            grid.addWidget(control, 2, position)
            grid.setColumnStretch(position, 1)
            self.positions.append(control)
        layout.configurationChanged.connect(self.sync)
        self.sync()

    def choose(self, profile):
        self.layout_model.set_preset(profile)
        self.sync()

    def sync(self):
        for key, button in self.choices.items():
            button.setChecked(self.layout_model.profile == key)
        for position, key in zip(self.positions, self.layout_model.order()):
            previous = position.blockSignals(True)
            position.setCurrentIndex(position.findData(key))
            position.blockSignals(previous)
        for thumbnail in self.thumbnails:
            thumbnail.update()
