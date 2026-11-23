"""Resizable material review panes and their saved proportions."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget

from ddm.playback_badges import PauseIndicator
from ddm.ui import ActionButton

PRESETS = {
    'standard': ('标准', .19, .20, .27),
    'timeline': ('长素材', .19, .20, .43),
    'video': ('画面优先', 0, 0, .25),
}
WIDE_REVIEW = 990
PANE_NAMES = {'materials': '素材列表', 'player': '画面', 'inspector': '片段检查器'}
DEFAULT_ORDER = tuple(PANE_NAMES)
RAIL_WIDTH = 34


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


class ReviewPane(QWidget):
    restoreRequested = Signal()

    def __init__(self, content, title):
        super().__init__()
        self.content = content
        self.expanded = True
        self.setMinimumWidth(content.minimumWidth())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(content)
        self.restore = ActionButton('＋\n' + '\n'.join(title))
        self.restore.setObjectName('replayPaneRail')
        self.restore.setAccessibleName('展开' + title)
        self.restore.setToolTip('展开' + title)
        self.restore.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.restore.setFixedWidth(RAIL_WIDTH)
        self.restore.clicked.connect(self.restoreRequested)
        layout.addWidget(self.restore)
        self.restore.hide()

    def set_expanded(self, expanded):
        if self.expanded == expanded:
            return
        self.expanded = expanded
        self.content.setVisible(expanded)
        self.restore.setVisible(not expanded)
        self.setMinimumWidth(self.content.minimumWidth() if expanded else RAIL_WIDTH)
        self.setMaximumWidth(16777215 if expanded else RAIL_WIDTH)


class ReviewLayout(QSplitter):
    configurationChanged = Signal()
    panelRequested = Signal(str)

    def __init__(self, preferences, save):
        super().__init__(Qt.Vertical)
        self.setObjectName('replayReviewLayout')
        self.prefs = preferences
        self.state = preferences.get('review_layout', {})
        self.profile = self.state.get('preset', 'standard')
        if self.profile not in PRESETS:
            self.profile = 'standard'
        self.widgets = {}
        self.narrow_panel = None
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

    def finish(self, timeline, materials, player, inspector):
        self.widgets = {'materials': ReviewPane(materials, PANE_NAMES['materials']),
                        'player': player, 'inspector': ReviewPane(inspector, PANE_NAMES['inspector'])}
        for key in DEFAULT_ORDER:
            pane = self.widgets[key]
            self.upper.addWidget(pane)
            if key != 'player':
                pane.restoreRequested.connect(lambda key=key: self.panelRequested.emit(key))
        self.addWidget(timeline)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 0)

    def order(self, profile=None):
        saved = self.state.get(profile or self.profile, {})
        order = tuple(saved.get('order', DEFAULT_ORDER))
        return order if len(order) == len(DEFAULT_ORDER) and set(order) == set(DEFAULT_ORDER) else DEFAULT_ORDER

    def proportions(self, profile=None):
        profile = profile or self.profile
        _, left, right, bottom = PRESETS[profile]
        saved = self.state.get(profile, {})
        return (saved.get('materials', saved.get('left', left)),
                saved.get('inspector', saved.get('right', right)), saved.get('bottom', bottom))

    def expanded(self, key, profile=None):
        profile = profile or self.profile
        return self.state.get(profile, {}).get('panels', {}).get(key, profile != 'video')

    def set_preset(self, profile):
        if self.profile == profile:
            return
        self.profile = profile
        self.narrow_panel = None
        self.applied = None
        self._remember()
        self.configurationChanged.emit()

    def swap_pane(self, position, key):
        order = list(self.order())
        old_position = order.index(key)
        if position == old_position:
            return
        order[position], order[old_position] = order[old_position], order[position]
        self._remember(order=order)
        self.configurationChanged.emit()

    def _remember(self, **ratios):
        self.state.setdefault(self.profile, {}).update(ratios)
        self.state['preset'] = self.profile
        self.prefs['review_layout'] = self.state
        self.save_timer.start()

    def remember_widths(self, *_):
        sizes = self.upper.sizes()
        total = sum(sizes)
        if total:
            self._remember(**{key: size / total for key, size in zip(self.order(), sizes)
                              if key != 'player' and size and self.widgets[key].expanded})

    def remember_height(self, *_):
        top, bottom = self.sizes()
        if top and bottom:
            self._remember(bottom=bottom / (top + bottom))

    def set_panel(self, key, visible, width):
        if width >= WIDE_REVIEW:
            panels = dict(self.state.get(self.profile, {}).get('panels', {}))
            panels[key] = visible
            self._remember(panels=panels)
        else:
            self.narrow_panel = key if visible else ''
        self.configurationChanged.emit()

    def fit(self, width, task_visible):
        media, inspector = self.expanded('materials'), self.expanded('inspector')
        if width < WIDE_REVIEW:
            media = self.narrow_panel == 'materials'
            inspector = (width >= 690 and inspector if self.narrow_panel is None
                         else self.narrow_panel == 'inspector')
        inspector = inspector and not task_visible
        player = width >= 690 or not (media or inspector)
        order = self.order()
        signature = width, order, media, player, inspector
        previous = self.applied
        self.applied = signature
        if signature != previous:
            for index, key in enumerate(order):
                widget = self.widgets[key]
                if self.upper.indexOf(widget) != index:
                    self.upper.insertWidget(index, widget)
                self.upper.setStretchFactor(index, int(key == 'player'))
            self.widgets['materials'].set_expanded(media)
            self.widgets['inspector'].set_expanded(inspector)
            self.widgets['player'].setVisible(player)
            lr, rr, br = self.proportions()
            widths = {'materials': max(270, round(width * lr)) if media else RAIL_WIDTH,
                      'inspector': max(300, round(width * rr)) if inspector else RAIL_WIDTH}
            widths['player'] = max(1, width - sum(widths.values())) if player else 0
            self.upper.setSizes([widths[key] for key in order])
            if previous is None:
                height = max(self.height(), self.parentWidget().height() - 40)
                self.setSizes([round(height * (1-br)), round(height * br)])
        return media, player, inspector
