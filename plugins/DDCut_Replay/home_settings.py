"""Settings for the recording workspace overview and quick playback."""
from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt
from PySide6.QtWidgets import (QApplication, QBoxLayout, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout, QWidget)

from ddm import theme
from ddm.motion import SettingsStack
from ddm.settings_navigation import ICONS
from ddm.settings_window import SettingsWindow
from ddm.sidebar_navigation import PATHS
from ddm.ui import ActionButton, HintLabel, SettingsSlider, SettingsValueLabel

from .chat_render import CHAT_SPEEDS
from .home_appearance import MATERIALS, POSITIONS, OverviewSurface, overview_appearance, translucent
from .review_layout_settings import PaneOrderThumbnail, ReviewLayoutSettings
from .review_timeline import WHEEL_MODIFIERS
from .settings_groups import SettingsGroups, settings_choice, settings_row, settings_toggle
from .settings_island_follow import NativeIslandFollow
from .settings_navigation import SettingsIsland, SettingsRail


class HomeSettings(SettingsWindow):
    ISLAND_OVERHANG = 64

    def __init__(self, view):
        super().__init__(view)
        self.setObjectName('replayPluginSettings')
        self.setProperty('skinPart', 'settings')
        self.view = view
        self.setWindowTitle('录制与切片 · 插件设置')
        self.setMinimumSize(646, 470)
        self.resize(866, 740)
        self.layout().setContentsMargins(0, 8, 8, 8)
        self.window_header.row.setContentsMargins(24, 6, 24, 6)
        pages = self.body_layout
        pages.setContentsMargins(14, 12, 16, 14)
        pages.setSpacing(14)
        self.subnavigation = SettingsRail('插件设置子页')
        pages.addWidget(self.subnavigation, 0, Qt.AlignTop)
        self.settings_pages = SettingsStack()
        self.settings_pages.setObjectName('SettingsStack')
        pages.addWidget(self.settings_pages, 1)
        self.navigation_island = SettingsIsland(self)
        self._island_follow = NativeIslandFollow() if QApplication.platformName() == 'windows' else None
        self.navigation = self.navigation_island.rail
        self.recording_options = None

        window, window_rows = self.make_page('独立窗口')
        self.independent_window = settings_toggle('启用独立窗口', view.owner.independent_window_enabled())
        self.independent_window.toggled.connect(self.set_independent_window)
        settings_row(window_rows, '启用独立窗口', '在独立窗口使用插件，主窗口继续显示画面墙。', self.independent_window)
        backdrop, appearance = self.make_page('外观', section='总览背景')
        material, opacity, placement = overview_appearance(view.hub.preferences)
        self.material = settings_choice(MATERIALS, material)
        settings_row(appearance, '总览背景材质', '用于插件总览。此设置窗口沿用本体设置页的材质。', self.material)
        self.opacity_row, self.opacity = self.slider(opacity)
        settings_row(appearance, '毛玻璃不透明度', '调低时会透出更多背景。选择毛玻璃后可调。', self.opacity_row)

        quick_review = SettingsGroups('快捷回看')
        _, playback = quick_review.group('显示与布局', '')
        self.visible = settings_toggle('显示快捷回看', view.home.watch_visible)
        self.visible.toggled.connect(view.set_home_watch_visible)
        settings_row(playback, '显示快捷回看', '关闭后，素材库使用总览下方的空间。', self.visible)
        self.placement = settings_choice(POSITIONS, placement)
        settings_row(playback, '素材库与快捷回看', '换位后保留当前素材和回看进度。', self.placement)
        self.sample = OverviewSurface(view.owner.context)
        sample_box = QVBoxLayout(self.sample)
        sample_box.setContentsMargins(10, 7, 10, 8)
        sample_box.addWidget(QLabel('总览预览', objectName='SectionLabel'))
        self.sample_columns = QHBoxLayout()
        sample_box.addLayout(self.sample_columns)
        self.sample_library = HintLabel('素材库')
        self.sample_watch = HintLabel('快捷回看')
        for label, width in ((self.sample_library, 4), (self.sample_watch, 7)):
            label.setMargin(8)
            self.sample_columns.addWidget(label, width)
        playback.addWidget(self.sample)

        _, audio_rows = quick_review.group('弹幕与音量', '')
        self.super_chat = settings_toggle('显示醒目留言（SC）', view.hub.preferences.get('home_sc_enabled', True))
        self.super_chat.toggled.connect(view.set_home_sc_enabled)
        settings_row(audio_rows, '显示醒目留言（SC）', '在快捷回看画面中显示醒目留言，随弹幕开关一起关闭。', self.super_chat)
        volume_row, self.volume = self.slider(view.home_volume())
        self.volume.setAccessibleName('默认快捷回看音量')
        self.volume.valueChanged.connect(lambda level: view.set_home_volume(level, unmute=False))
        self.volume.sliderReleased.connect(self.flush_volume)
        settings_row(audio_rows, '回看音量', '设置快捷回看的默认音量。', volume_row)
        quick_review.body.addStretch(1)
        self.settings_pages.addWidget(quick_review)

        review = SettingsGroups('素材预览')
        _, preset_rows = review.group('布局预设', '')
        self.review_layout = ReviewLayoutSettings(view.review_layout)
        preset_rows.addWidget(self.review_layout)
        _, pane_rows = review.group('面板排布', '拖动缩略图中的面板换位。时间轴固定在下方。')
        self.pane_thumbnail = PaneOrderThumbnail(view.review_layout)
        pane_rows.addWidget(self.pane_thumbnail)
        self.preview_chat_heading, preview = review.group('预览弹幕', '')
        preferences = view.hub.preferences
        self.review_super_chat = settings_toggle('显示醒目留言（SC）', preferences.get('review_sc_enabled', True))
        self.review_super_chat.toggled.connect(view.set_review_sc)
        settings_row(preview, '显示醒目留言（SC）', '随素材预览的弹幕开关一起关闭。', self.review_super_chat)
        sizes = [(f'{size} px', size) for size in range(18, 73, 6)]
        speeds = [(f'{speed:g}×', speed) for speed in CHAT_SPEEDS]
        for key, title, description, options in (
            ('review_chat_size', '弹幕字号', '以 1080p 画面为基准，随画面缩放。', sizes),
            ('review_chat_speed', '弹幕速度', '调整弹幕在画面中的滚动速度。', speeds),
            ('review_chat_area', '弹幕显示区域', '从画面顶端向下计算所占高度。',
             [(f'{area}%', area) for area in (25, 33, 50, 65, 75, 100)]),
        ):
            if key == 'review_chat_area':
                value = preferences.get(key, 65)
            else:
                value = preferences.get(key)
                options = [('跟随素材', None), *options]
            control = settings_choice(options, value)
            control.setObjectName(key)
            control.currentIndexChanged.connect(
                lambda _index, key=key, control=control: view.set_review_chat_style(key, control.currentData()))
            settings_row(preview, title, description, control)

        _, wheel_rows = review.group('时间轴快捷键', '鼠标位于素材预览时间轴上时生效。')
        self.wheel_shortcuts = {}
        for action, title, description in (
            ('zoom', '时间轴缩放', '以鼠标指向的时间为中心缩放。'),
            ('pan', '时间轴横移', '向左或向右滚动时间轴。'),
        ):
            control = settings_choice([(f'{key}＋滚轮', key) for key in WHEEL_MODIFIERS],
                                      view.timeline.wheel_modifier(action))
            control.currentIndexChanged.connect(lambda _index, action=action: self.save_wheel_shortcut(action))
            self.wheel_shortcuts[action] = control
            settings_row(wheel_rows, title, description, control)
        review.body.addStretch(1)
        self.settings_pages.addWidget(review)
        project = self.make_workflow_page('剪辑工程', '画幅、轨道和导出参数在各自的工程中调整。', view.show_projects)
        cover = self.make_workflow_page('封面制作', '画布、图层和导出格式在封面制作中调整。', view.open_cover)

        self.catalog = (
            ('录制', ICONS['recording'], (('本体录制', PATHS['monitor'], None),
                                       ('切片录制', PATHS['open_folder'], None))),
            ('总览', PATHS['functions'], (('快捷回看', PATHS['filter_all'], quick_review),)),
            ('创作', PATHS['layout'], (('素材预览', PATHS['filter_all'], review),
                                     ('剪辑工程', PATHS['wall_settings'], project),
                                     ('封面制作', ICONS['appearance'], cover))),
            ('通用', PATHS['settings'], (('独立窗口', PATHS['pip'], window),
                                       ('外观', ICONS['appearance'], backdrop))),
        )
        self.last_subpage = [0] * len(self.catalog)
        self.navigation.fill(self.catalog)
        self.navigation_island.sync_size()
        self.navigation.currentRowChanged.connect(self.show_category)
        self.subnavigation.currentRowChanged.connect(self.show_subpage)
        self.navigation.setCurrentRow(1)
        self.subnavigation.setFocus()
        self.material.currentIndexChanged.connect(self.save_appearance)
        self.opacity.valueChanged.connect(self.save_appearance)
        self.placement.currentIndexChanged.connect(self.save_appearance)
        self.visible.toggled.connect(self.refresh_sample)
        theme.signals().changed.connect(self.apply_theme)
        self.apply_theme()
        self.sync_host_presentation()

    def sync_host_presentation(self):
        read = getattr(self.view.owner.context, 'settings_presentation', None)
        if read is not None:
            presentation = read()
            self.set_material(presentation)
            self.input_focus.set_wheel_speed(presentation['settings_wheel_speed'])

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.sync_host_presentation()
        elif event.type() == QEvent.WindowStateChange and hasattr(self, 'navigation_island'):
            self.sync_navigation_island()

    def slider(self, level):
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 0, 0, 0)
        control = SettingsSlider(widget, fixed_width=False)
        control.setFixedWidth(104)
        control.setRange(0, 100)
        control.setValue(level)
        value = SettingsValueLabel(f'{level}%')
        value.setMinimumWidth(36)
        row.addWidget(control)
        row.addWidget(value)
        control.valueChanged.connect(lambda current: value.setText(f'{current}%'))
        widget.setFocusProxy(control)
        return widget, control

    def make_page(self, title, intro='', *, section=''):
        page = SettingsGroups(title)
        _, rows = page.group(section, intro)
        page.body.addStretch(1)
        self.settings_pages.addWidget(page)
        return page, rows

    def make_workflow_page(self, title, intro, open_workspace):
        page, rows = self.make_page(title, intro)
        button = ActionButton('打开' + title)
        rows.addWidget(button, 0, Qt.AlignLeft)

        def open_page():
            self.reject()
            if not self.isVisible():
                open_workspace()

        button.clicked.connect(open_page)
        return page

    def show_category(self, index):
        if index < 0:
            return
        with QSignalBlocker(self.subnavigation):
            self.subnavigation.fill(self.catalog[index][2])
            self.subnavigation.setCurrentRow(self.last_subpage[index])
        self.show_subpage(self.subnavigation.currentRow())

    def show_subpage(self, index):
        if index < 0:
            return
        category = self.navigation.currentRow()
        title, _, entries = self.catalog[category]
        subpage, _, widget = entries[index]
        self.last_subpage[category] = index
        if category == 0:
            if self.recording_options is None:
                self.recording_options = self.view.owner.create_recording_settings_panel(self.settings_pages)
                self.settings_pages.addWidget(self.recording_options)
            widget = self.recording_options
            widget.select_section(index)
        self.settings_pages.show_page(self.settings_pages.indexOf(widget), animate=bool(QApplication.mouseButtons()))
        self.window_header.breadcrumb.setText(f'插件设置  ›  {title}  ›  {subpage}')

    def show_preview_layout(self):
        self.navigation.setCurrentRow(2)
        self.subnavigation.setCurrentRow(0)
        self.settings_pages.currentWidget().verticalScrollBar().setValue(0)

    def show_preview_chat(self):
        self.show_preview_layout()
        page = self.settings_pages.currentWidget()
        top = self.preview_chat_heading.mapTo(page.widget(), QPoint()).y()
        page.verticalScrollBar().setValue(top)

    def show_recording_settings(self):
        self.navigation.setCurrentRow(0)
        self.subnavigation.setCurrentRow(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'navigation_island'):
            self.sync_navigation_island()

    def moveEvent(self, event):
        super().moveEvent(event)
        follower = getattr(self, '_island_follow', None)
        if hasattr(self, 'navigation_island') and not (follower and follower.moved):
            self.sync_navigation_island()

    def nativeEvent(self, event_type, message):
        follower = getattr(self, '_island_follow', None)
        if follower is not None:
            follower.handle(self, int(message))
        return super().nativeEvent(event_type, message)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_navigation_island()

    def hideEvent(self, event):
        if self._island_follow is not None:
            self._island_follow.reset()
        self.navigation_island.hide()
        super().hideEvent(event)

    def focusNextPrevChild(self, next):
        focus = self.focusWidget()
        boundary = self.window_header.close_button if next else self.subnavigation
        if focus is boundary and self.navigation_island.isVisible():
            self.navigation_island.focus_rail(Qt.TabFocusReason if next else Qt.BacktabFocusReason)
            return True
        return super().focusNextPrevChild(next)

    def island_vertical_offset(self):
        return (self.height() - self.navigation.height()) // 2 - 7

    def sync_navigation_island(self):
        island = self.navigation_island
        frame = self.frameGeometry()
        x = frame.left() - self.ISLAND_OVERHANG
        area = self.screen().availableGeometry()
        if frame.intersects(area):
            x = max(x, area.left())
        island.move(x, frame.top() + self.island_vertical_offset())
        visible = self.isVisible() and not self.isMinimized()
        if visible != island.isVisible():
            island.setVisible(visible)

    def save_wheel_shortcut(self, action):
        bindings = self.view.timeline.set_wheel_modifier(action, self.wheel_shortcuts[action].currentData())
        for action, control in self.wheel_shortcuts.items():
            with QSignalBlocker(control):
                control.setCurrentIndex(control.findData(bindings[action]))
        self.view.guard(self.view.hub.save)

    def set_independent_window(self, enabled):
        try:
            self.view.owner.set_independent_window(enabled)
        except OSError as error:
            with QSignalBlocker(self.independent_window):
                self.independent_window.setChecked(self.view.owner.independent_window_enabled())
            QMessageBox.warning(self, '保存失败', str(error))

    def flush_volume(self):
        timer = self.view.home_volume_timer
        if timer.isActive():
            timer.stop()
            self.view.guard(self.view.hub.save)

    def done(self, result):
        if self.recording_options is not None and not self.recording_options.flush():
            self.show_recording_settings()
            return
        self.flush_volume()
        super().done(result)

    def save_appearance(self):
        self.view.hub.preferences.update(home_material=self.material.currentData(),
                                         home_glass_opacity=self.opacity.value(),
                                         home_placement=self.placement.currentData())
        self.view.home.apply_overview_appearance()
        self.refresh_sample()
        self.view.guard(self.view.hub.save)

    def refresh_sample(self):
        material = self.material.currentData()
        opacity = self.opacity.value()
        self.opacity_row.setEnabled(material == 'glass')
        self.placement.setEnabled(self.visible.isChecked())
        self.sample_watch.setVisible(self.visible.isChecked())
        self.sample_columns.setDirection(QBoxLayout.RightToLeft if self.placement.currentData() == 'watch' else QBoxLayout.LeftToRight)
        self.sample.set_material(material, opacity)
        card_color = translucent(theme.CONTENT, max(52, opacity)) if material == 'glass' else theme.CONTENT
        for widget in (self.sample_library, self.sample_watch):
            widget.setStyleSheet(f'background: {card_color}; border: 1px solid {theme.BORDER}; border-radius: 6px;')

    def apply_theme(self, *_):
        self.setProperty('appearanceLight', theme.is_light())
        self.navigation.refresh_icons()
        self.subnavigation.refresh_icons()
        self.navigation_island.update()
        self.refresh_sample()
