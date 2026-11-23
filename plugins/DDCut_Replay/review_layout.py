"""Resizable material review panes and their saved proportions."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QScrollArea, QSplitter, QVBoxLayout, QWidget

from ddm.playback_badges import PauseIndicator

PRESETS = {
    'standard': ('标准', .19, .20, .27),
    'timeline': ('时间轴优先', .19, .20, .43),
    'video': ('画面优先', 0, 0, .25),
}
WIDE_REVIEW = 990


class ReviewSurface(QWidget):
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


class ReviewScreen(QWidget):
    def __init__(self, preview):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(preview)
        self.pause = PauseIndicator(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.pause.move((self.width() - self.pause.width()) // 2, (self.height() - self.pause.height()) // 2)

    def set_paused(self, paused):
        if paused and self.pause.isHidden():
            self.pause.start()
        elif not paused and not self.pause.isHidden():
            self.pause.stop()


def inspector_page(content):
    scroll = QScrollArea(objectName='PluginScroll')
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidget(content)
    return scroll


class ReviewPlaybackBar(QWidget):
    def __init__(self):
        super().__init__()
        self.row = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.transport = QHBoxLayout()
        self.options = QHBoxLayout()
        self.row.addLayout(self.transport, 1)
        self.row.addLayout(self.options)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.LeftToRight if self.width() >= 660 else QBoxLayout.TopToBottom
        if self.row.direction() != direction:
            self.row.setDirection(direction)


class ReviewLayout(QSplitter):
    def __init__(self, preferences, save):
        super().__init__(Qt.Vertical)
        self.setObjectName('replayReviewLayout')
        self.prefs = preferences
        self.state = preferences.get('review_layout', {})
        self.profile = self.state.get('preset', 'standard')
        if self.profile not in PRESETS:
            self.profile = 'standard'
        self.panels = [None, None]
        self.applied = None
        self.upper = QSplitter(Qt.Horizontal)
        self.upper.setObjectName('replayReviewPanes')
        for splitter in (self, self.upper):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(7)
        self.upper.setOpaqueResize(True)
        self.addWidget(self.upper)
        self.upper.splitterMoved.connect(self.remember_widths)
        self.splitterMoved.connect(self.remember_height)
        self.save_timer = QTimer(self, singleShot=True, interval=300)
        self.save_timer.timeout.connect(save)

    def finish(self, timeline):
        self.addWidget(timeline)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 0)
        self.upper.setStretchFactor(1, 1)

    def proportions(self):
        _, left, right, bottom = PRESETS[self.profile]
        saved = self.state.get(self.profile, {})
        return saved.get('left', left), saved.get('right', right), saved.get('bottom', bottom)

    def set_preset(self, profile):
        self.profile = profile
        self.panels = [None, None]
        self.applied = None
        self._remember()

    def _remember(self, **ratios):
        self.state.setdefault(self.profile, {}).update(ratios)
        self.state['preset'] = self.profile
        self.prefs['review_layout'] = self.state
        self.save_timer.start()

    def remember_widths(self, *_):
        left, middle, right = self.upper.sizes()
        total = left + middle + right
        if total:
            self._remember(**{side: size / total for side, size in (('left', left), ('right', right)) if size})

    def remember_height(self, *_):
        top, bottom = self.sizes()
        if top and bottom:
            self._remember(bottom=bottom / (top + bottom))

    def set_panel(self, index, visible, width):
        self.panels[index] = visible
        if visible and width < WIDE_REVIEW:
            self.panels[1-index] = False

    def fit(self, width, task_visible):
        wide = width >= WIDE_REVIEW
        left, right = self.panels
        if left is None:
            left = wide and self.profile != 'video'
        if right is None:
            right = width >= 690 and self.profile != 'video'
        right = right and not task_visible and (wide or not left)
        player = width >= 690 or not (left or right)
        arrangement = left, player, right
        signature = width, arrangement
        previous = self.applied
        self.applied = signature
        if signature != previous:
            for index, visible in enumerate(arrangement):
                self.upper.widget(index).setVisible(visible)
            lr, rr, br = self.proportions()
            left_width = max(270, round(width * lr)) if left else 0
            right_width = max(300, round(width * rr)) if right else 0
            middle = max(1, width - left_width - right_width) if player else 0
            self.upper.setSizes([left_width, middle, right_width])
            if previous is None:
                height = max(self.height(), self.parentWidget().height() - 40)
                self.setSizes([round(height * (1-br)), round(height * br)])
        return arrangement
