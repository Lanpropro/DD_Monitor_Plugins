"""Resizable material review panes and their saved proportions."""
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QSlider, QSplitter, QTabBar, QVBoxLayout, QWidget

from ddm import theme
from ddm.playback_badges import PauseIndicator
from ddm.sidebar_navigation import NavigationButton

PRESETS = {
    'standard': ('标准', .19, .20, .27),
    'timeline': ('长素材', .19, .20, .43),
    'video': ('画面优先', 0, 0, .25),
}
WIDE_REVIEW = 990
PANE_NAMES = {'materials': '素材列表', 'player': '画面', 'inspector': '片段检查器'}
DEFAULT_ORDER = tuple(PANE_NAMES)


def dock_control(row, widget, index):
    """Move one live control between the side panel and preview toolbar."""
    if row.indexOf(widget) < 0:
        row.insertWidget(index, widget)
        widget.show()


def install_review_navigation(view, inspector_header):
    assets = view.review_assets
    view.review_back = view.add_page_back(assets.heading, view.return_from_review)
    assets.heading.insertWidget(0, view.review_back)
    view.review_library_button = NavigationButton('打开素材库', 'open_folder')
    view.review_library_button.clicked.connect(view.show_library)
    assets.heading.insertWidget(assets.heading.indexOf(assets.minimize), view.review_library_button)
    view.review_page_actions = QWidget()
    actions = QHBoxLayout(view.review_page_actions)
    actions.setContentsMargins(0, 0, 0, 0)
    actions.setSpacing(2)
    view.review_tasks = view.add_page_actions(actions, section='preview')
    view.review_settings = view.review_tasks.settings_button
    view.review_inspector_header = inspector_header
    inspector_header.setSpacing(3)
    inspector_header.insertWidget(inspector_header.indexOf(view.inspector_minimize), view.review_page_actions)
    view.review_identity.setSpacing(4)


def fit_review_navigation(view, materials, player, inspector):
    left, right = view.review_assets.heading, view.review_inspector_header
    # On very small hosts a single panel can replace the player entirely.
    header = view.review_identity if player else left if materials else right
    dock_control(left if materials else header, view.review_back, 0)
    back_label = '返回素材库' if view.review_origin is view.listing else '返回总览'
    view.review_back.setAccessibleName(back_label)
    view.review_back.setToolTip(back_label)
    for key, expanded in (('materials', materials), ('inspector', inspector)):
        control = view.review_restore[key]
        if not expanded:
            dock_control(header, control, 1 if key == 'materials' else header.count())
        control.setVisible(not expanded)
    target = right if inspector else header
    end = view.inspector_minimize if inspector else view.review_restore['inspector']
    dock_control(target, view.review_page_actions, target.indexOf(end))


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


class ReviewInspectorTabs(QTabBar):
    def __init__(self):
        super().__init__()
        self.setExpanding(True)
        self.setUsesScrollButtons(False)

    def sizeHint(self):
        size = super().sizeHint()
        owner = self.parentWidget()
        if owner is not None:
            size.setWidth(owner.contentsRect().width())
        return size

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        if self.count():
            owner = self.parentWidget()
            width = owner.contentsRect().width() if owner is not None else self.width()
            base, remainder = divmod(width, self.count())
            size.setWidth(max(size.width(), base + (index < remainder)))
        return size


class PlaybackRateSlider(QSlider):
    RATES = (.5, 1, 1.5, 2, 5)
    PADDING = 14

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setProperty('customControlSurface', True)
        self.setRange(0, len(self.RATES) - 1)
        self.setPageStep(1)
        self.setValue(self.RATES.index(1))
        self.setFixedSize(176, 34)
        self.setAccessibleName('回看播放速度')
        self.setCursor(Qt.PointingHandCursor)
        self.valueChanged.connect(self.describe_rate)
        self.describe_rate()
        theme.signals().changed.connect(self.update)

    def rate(self):
        return self.RATES[self.value()]

    def describe_rate(self):
        label = f'{self.rate():g}×'
        self.setAccessibleDescription(label)
        self.setToolTip(f'播放速度 {label}')

    def set_from_x(self, x):
        self.setValue(round((x - self.PADDING) * self.maximum() / (self.width() - 2 * self.PADDING)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.set_from_x(event.position().x())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.set_from_x(event.position().x())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(.5)
        width = self.width() - 2 * self.PADDING
        painter.fillRect(QRectF(self.PADDING, 9, width, 5), theme.qcolor(theme.BORDER_STRONG))
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for index, rate in enumerate(self.RATES):
            x = self.PADDING + width * index / self.maximum()
            active = self.value() == index
            color = theme.qcolor(theme.TEXT1 if active else theme.TEXT3)
            painter.fillRect(QRectF(x - .5, 15, 1, 4), color)
            painter.setPen(color)
            painter.drawText(QRectF(x - self.PADDING, 20, 2 * self.PADDING, 14), Qt.AlignCenter, f'{rate:g}×')
            if active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.qcolor(theme.ACCENT if self.hasFocus() else theme.TEXT1))
                painter.drawRoundedRect(QRectF(x - 5, 6, 10, 11), 2, 2)


class ReviewPlaybackBar(QWidget):
    def __init__(self, picture):
        super().__init__()
        self.setObjectName('replayPlaybackBar')
        self.picture = picture
        self.clock = QWidget(self)
        self.audio = QWidget(self)
        self.controls = QWidget(self)
        self.speed = QWidget(self)
        self.annotations = QWidget(self)
        self.zoom = QWidget(self)
        self.overlays = QWidget(self)
        self.time = QHBoxLayout(self.clock)
        self.audio_tools = QHBoxLayout(self.audio)
        self.transport = QHBoxLayout(self.controls)
        self.rate_tools = QHBoxLayout(self.speed)
        self.annotation_tools = QHBoxLayout(self.annotations)
        self.zoom_tools = QHBoxLayout(self.zoom)
        self.options = QHBoxLayout(self.overlays)
        for row in (self.time, self.audio_tools, self.transport, self.rate_tools,
                    self.annotation_tools, self.zoom_tools, self.options):
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
        self.alignment_timer = QTimer(self, singleShot=True, interval=0)
        self.alignment_timer.timeout.connect(self.arrange)
        for widget in (picture, picture.parentWidget()):
            widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.alignment_timer.start()
        return super().eventFilter(watched, event)

    def event(self, event):
        if event.type() in (QEvent.LayoutRequest, QEvent.Move, QEvent.Show) and hasattr(self, 'alignment_timer'):
            self.alignment_timer.start()
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        gap = 4
        groups = (self.clock, self.audio, self.controls, self.speed, self.annotations, self.zoom, self.overlays)
        sizes = {group: group.sizeHint() for group in groups}
        width = self.width()
        height = max(34, *(size.height() for size in sizes.values()))
        step = height + gap
        center = width // 2
        if not self.picture.parentWidget().isHidden():
            picture_center = self.picture.mapToGlobal(QPoint(self.picture.width() // 2, 0))
            center = self.mapFromGlobal(picture_center).x()
        play_width = sizes[self.controls].width()
        left = max(0, min(width - play_width, center - play_width // 2))
        right = left + play_width
        options_x = max(0, width - sizes[self.overlays].width())
        zoom_x = max(0, options_x - gap - sizes[self.zoom].width())
        clock_min = max(84, sizes[self.clock].width() + 64)

        def place(group, x, y, span=None):
            group.setGeometry(x, y, sizes[group].width() if span is None else span, height)

        place(self.controls, left, 0)
        audio_x = left - gap - sizes[self.audio].width()
        speed_x = right + gap
        annotations_x = speed_x + sizes[self.speed].width() + gap
        if audio_x >= clock_min + gap and annotations_x + sizes[self.annotations].width() + gap <= zoom_x:
            place(self.clock, 0, 0, audio_x - gap)
            place(self.audio, audio_x, 0)
            place(self.speed, speed_x, 0)
            place(self.annotations, annotations_x, 0)
            last_row = 0
            rail_row = 0
        else:
            rail_row = 0 if right + gap <= zoom_x else step
            x, y = 0, step
            if left >= clock_min:
                place(self.clock, 0, 0, left - gap)
            else:
                if y == rail_row and clock_min + gap > zoom_x:
                    y += step
                place(self.clock, 0, y, clock_min)
                x = clock_min + gap
            for group in (self.audio, self.speed, self.annotations):
                limit = zoom_x - gap if y == rail_row else width
                if x + sizes[group].width() > limit:
                    x, y = 0, y + step
                place(group, x, y)
                x += sizes[group].width() + gap
            last_row = max(y, rail_row)
        place(self.zoom, zoom_x, rail_row)
        place(self.overlays, options_x, rail_row)
        target = last_row + height
        if self.minimumHeight() != target:
            self.setFixedHeight(target)


class ReviewLayout(QSplitter):
    configurationChanged = Signal()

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
        self.widgets = {'materials': materials, 'player': player, 'inspector': inspector}
        for key in DEFAULT_ORDER:
            self.upper.addWidget(self.widgets[key])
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
                              if key != 'player' and size and not self.widgets[key].isHidden()})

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
            self.widgets['materials'].setVisible(media)
            self.widgets['inspector'].setVisible(inspector)
            self.widgets['player'].setVisible(player)
            lr, rr, br = self.proportions()
            widths = {'materials': max(self.widgets['materials'].minimumWidth(), round(width * lr)) if media else 0,
                      'inspector': max(self.widgets['inspector'].minimumWidth(), round(width * rr)) if inspector else 0}
            widths['player'] = max(1, width - sum(widths.values())) if player else 0
            self.upper.setSizes([widths[key] for key in order])
            if previous is None:
                height = max(self.height(), self.parentWidget().height() - 40)
                self.setSizes([round(height * (1-br)), round(height * br)])
        return media, player, inspector
