"""Settings for the recording workspace overview and quick playback."""
from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QBoxLayout, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QSpinBox, QVBoxLayout, QWidget)

from ddm import theme
from ddm.motion import SettingsStack
from ddm.settings_navigation import ICONS
from ddm.settings_window import SettingsWindow
from ddm.sidebar_navigation import PATHS
from ddm.ui import ActionButton, HintLabel, SettingsSlider, SettingsValueLabel

from .chat_render import CHAT_SPEEDS
from .highlights import SC_DEFAULT_WEIGHTS
from .home_appearance import MATERIALS, POSITIONS, OverviewCard, overview_appearance
from .review_layout_settings import PaneOrderThumbnail
from .review_chat_settings import ReviewChatSliders
from .settings_groups import SettingsGroups, SettingsStepper, settings_choice, settings_row, settings_toggle
from .settings_island_follow import NativeIslandFollow
from .settings_navigation import SettingsIndex, SettingsIsland, SettingsRail
from .shortcut_settings import ShortcutSettings


class HomeSettings(SettingsWindow):
    ISLAND_OVERHANG = 64

    def __init__(self, view):
        super().__init__(view)
        self.setObjectName('replayPluginSettings')
        self.setProperty('skinPart', 'settings')
        self.view = view
        self.setWindowTitle('录制与切片 · 插件设置')
        self.setMinimumSize(646, 470)
        self.resize(960, 740)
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
        self.shortcut_options = None

        window, window_rows = self.make_page('独立窗口')
        self.independent_window = settings_toggle('启用独立窗口', view.owner.independent_window_enabled())
        self.independent_window.toggled.connect(self.set_independent_window)
        settings_row(window_rows, '启用独立窗口', '在独立窗口使用插件，主窗口继续显示画面墙。', self.independent_window)
        backdrop = SettingsGroups('外观')
        _, appearance = backdrop.group('插件背景', '')
        material, opacity, placement = overview_appearance(view.hub.preferences)
        self.material = settings_choice(MATERIALS, material)
        settings_row(appearance, '背景材质', '应用于总览的各块卡片和插件设置窗口。', self.material)
        self.opacity_row, self.opacity = self.slider(opacity)
        settings_row(appearance, '毛玻璃不透明度', '调低时会透出更多背景。选择毛玻璃后可调。', self.opacity_row)
        _, workspace_layout = backdrop.group('工作区', '')
        title = '打开插件时收起关注栏'
        self.collapse_follow = settings_toggle(title, view.hub.preferences.get('auto_collapse_follow', True))
        self.collapse_follow.toggled.connect(self.set_collapse_follow)
        settings_row(workspace_layout, title, '在主窗口打开插件时，将关注栏收起为头像栏。', self.collapse_follow)
        backdrop.body.addStretch(1)
        self.settings_pages.addWidget(backdrop)

        quick_review = SettingsGroups('快捷回看')
        _, playback = quick_review.group('显示与布局', '')
        self.visible = settings_toggle('显示快捷回看', view.home.watch_visible)
        self.visible.toggled.connect(view.set_home_watch_visible)
        settings_row(playback, '显示快捷回看', '关闭后，素材库使用总览下方的空间。', self.visible)
        self.placement = settings_choice(POSITIONS, placement)
        settings_row(playback, '录制动态与快捷回看', '换位后保留当前素材和回看进度。', self.placement)
        self.sample = QWidget()
        self.sample.setStyleSheet('#replayHomeSection {background: transparent;}')
        sample_box = QVBoxLayout(self.sample)
        sample_box.setContentsMargins(10, 7, 10, 8)
        sample_box.addWidget(QLabel('总览预览', objectName='SectionLabel'))
        self.sample_columns = QHBoxLayout()
        sample_box.addLayout(self.sample_columns)
        self.sample_library = OverviewCard(view.home.card_material, canvas=self.sample)
        self.sample_watch = OverviewCard(view.home.card_material, canvas=self.sample)
        for card, title, width in ((self.sample_library, '录制动态', 4), (self.sample_watch, '快捷回看', 7)):
            card_box = QVBoxLayout(card)
            card_box.setContentsMargins(8, 8, 8, 8)
            card_box.addWidget(HintLabel(title))
            self.sample_columns.addWidget(card, width)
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
        _, pane_rows = review.group('面板排布', '拖动缩略图中的面板换位。时间轴固定在下方。')
        self.pane_thumbnail = PaneOrderThumbnail(view.review_layout)
        pane_rows.addWidget(self.pane_thumbnail)
        self.preview_chat_heading, preview = review.group('预览弹幕', '')
        preferences = view.hub.preferences
        self.review_super_chat = settings_toggle('显示醒目留言（SC）', preferences.get('review_sc_enabled', True))
        self.review_super_chat.toggled.connect(view.set_review_sc)
        view.review_sc_changed.connect(self.sync_review_sc)
        settings_row(preview, '显示醒目留言（SC）', '随素材预览的弹幕开关一起关闭。', self.review_super_chat)
        self.preview_chat_sliders = ReviewChatSliders()
        self.preview_chat_sliders.setContentsMargins(0, 6, 0, 8)
        self.preview_chat_sliders.set_values(view.review_chat_style())
        self.preview_chat_sliders.changed.connect(view.set_review_chat_style)
        view.review_chat_style_changed.connect(self.preview_chat_sliders.set_values)
        preview.addWidget(self.preview_chat_sliders)
        reset = ActionButton('恢复默认')
        reset.setToolTip('字号、速度和透明度恢复跟随素材，显示区域恢复为 65%。')
        reset.clicked.connect(view.reset_review_chat_style)
        preview.addWidget(reset, 0, Qt.AlignRight)
        follow = settings_toggle('列表跟随播放', preferences.get('review_chat_follow', True))
        follow.toggled.connect(self.set_review_chat_follow)
        settings_row(preview, '列表跟随播放', '在弹幕列表中跟踪当前播放位置。', follow)

        _, material = review.group('当前素材弹幕', '这些参数保存在当前素材中，也用于弹幕导出。')
        self.material_chat = {}
        offset = self.number_option(-120, 120, decimals=1, suffix=' 秒')
        size = self.number_option(18, 72, suffix=' px')
        opacity = self.number_option(10, 100, suffix='%')
        speed = settings_choice([(f'{value:g}×', value) for value in CHAT_SPEEDS], 1)
        for key, title, description, control in (
            ('danmaku_offset', '时间偏移', '正值延后，负值提前。影响预览、亮点和导出。', offset),
            ('chat_size', '素材字号', '用于导出和未覆盖的预览样式。', size),
            ('chat_opacity', '素材不透明度', '用于导出和未覆盖的预览样式。', opacity),
            ('chat_speed', '素材速度', '用于烧录和未覆盖的预览样式。', speed),
        ):
            self.material_chat[key] = control
            if control is speed:
                speed.currentIndexChanged.connect(lambda _index: view.set_material_chat_option('chat_speed', speed.currentData()))
                settings_row(material, title, description, control)
            else:
                stepper = self.number_row(material, title, description, control)
                stepper.edited.connect(lambda value, key=key: view.set_material_chat_option(key, value))

        _, highlights = review.group('亮点推荐', '按 30 秒窗口评分，普通弹幕每条 1 分。')
        self.sc_weight = settings_toggle('SC 参与排序', preferences.get('highlight_sc_enabled', True))
        self.sc_weight.toggled.connect(self.set_sc_weight_enabled)
        settings_row(highlights, 'SC 参与排序', '把条数与金额计入亮点推荐分数。', self.sc_weight)
        self.sc_scores = {}
        for key, title, default, maximum in (
            ('highlight_sc_count', '每条 SC', SC_DEFAULT_WEIGHTS[0], 50),
            ('highlight_sc_amount', '每 ¥10', SC_DEFAULT_WEIGHTS[1], 30),
        ):
            control = self.number_option(0, maximum, decimals=1, suffix=' 分')
            control.setValue(preferences.get(key, default))
            control.valueChanged.connect(lambda value, key=key: view.set_highlight_weight(key, value))
            self.sc_scores[key] = control
            self.number_row(highlights, title, '加到所在统计窗口的亮点分数。', control)
            control.parentWidget().setEnabled(self.sc_weight.isChecked())
        self.heat_threshold = self.number_option(50, 100, suffix='%')
        threshold = self.number_row(highlights, '当前素材峰值阈值', '相对最高分的百分比。', self.heat_threshold)
        threshold.edited.connect(lambda value: view.set_material_heat_option('heat_threshold', value))
        self.heat_keywords = QLineEdit()
        self.heat_keywords.setPlaceholderText('全部弹幕')
        self.heat_keywords.setClearButtonEnabled(True)
        self.heat_keywords.editingFinished.connect(
            lambda: view.set_material_heat_option('heat_keywords', self.heat_keywords.text()))
        settings_row(highlights, '当前素材关键词', '可用逗号分隔。', self.heat_keywords, stacked=True)
        view.review_source_changed.connect(self.sync_material_options)
        self.sync_material_options()

        review.body.addStretch(1)
        self.settings_pages.addWidget(review)
        project = self.make_workflow_page('剪辑工程', '画幅、轨道和导出参数在各自的工程中调整。', view.open_recent_project)
        cover = self.make_workflow_page('封面制作', '画布、图层和导出格式在封面制作中调整。', view.open_cover)

        self.catalog = (
            ('录制', ICONS['recording'], (('本体录制', ICONS['recording'], None),
                                       ('切片录制', PATHS['open_folder'], None))),
            ('总览', PATHS['functions'], (('快捷回看', PATHS['filter_all'], quick_review),)),
            ('创作', PATHS['layout'], (('素材预览', PATHS['filter_all'], review),
                                     ('剪辑工程', PATHS['layout'], project),
                                     ('封面制作', ICONS['appearance'], cover))),
            ('通用', PATHS['settings'], (('独立窗口', PATHS['pip'], window),
                                       ('外观', ICONS['appearance'], backdrop),
                                       ('快捷键', ICONS['shortcuts'], None))),
        )
        self.last_subpage = [0] * len(self.catalog)
        self.directory = SettingsIndex(self.catalog)
        pages.insertWidget(0, self.directory)
        self.directory.currentItemChanged.connect(self.select_page)
        self.navigation.fill(self.catalog)
        self.navigation_island.sync_size()
        self.navigation.currentRowChanged.connect(self.show_category)
        self.subnavigation.currentRowChanged.connect(self.show_subpage)
        self.navigation.setCurrentRow(1)
        self.sync_navigation_layout()
        (self.directory if self.grouped else self.subnavigation).setFocus()
        self.material.currentIndexChanged.connect(self.save_appearance)
        self.opacity.valueChanged.connect(self.save_appearance)
        self.placement.currentIndexChanged.connect(self.save_appearance)
        self.visible.toggled.connect(self.refresh_sample)
        theme.signals().changed.connect(self.apply_theme)
        self.apply_theme()
        self.sync_host_presentation()

    def sync_host_presentation(self):
        read = getattr(self.view.owner.context, 'settings_presentation', None)
        presentation = dict(read()) if read is not None else {}
        material, opacity, _ = overview_appearance(self.view.hub.preferences)
        if material != 'follow':
            presentation['settings_glass_enabled'] = material == 'glass'
        if material == 'glass':
            presentation['settings_glass_opacity'] = opacity
        was_glass = self.property('settings_glass_enabled')
        self.set_material(presentation)
        if was_glass != self.property('settings_glass_enabled'):
            self.directory.apply_theme()
        if read is not None:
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

    def select_page(self, item):
        if item is not None and item.data(Qt.UserRole) is not None:
            category, section = item.data(Qt.UserRole)
            self.last_subpage[category] = section
            self.navigation.setCurrentRow(category)
            self.subnavigation.setCurrentRow(section)

    @property
    def grouped(self):
        return self.width() >= 810

    def sync_navigation_layout(self):
        self.subnavigation.setVisible(not self.grouped)
        self.directory.setVisible(self.grouped)
        self.sync_title()

    def sync_title(self):
        category = self.navigation.currentRow()
        section = self.subnavigation.currentRow()
        if min(section, category) >= 0:
            title, _, entries = self.catalog[category]
            text = '插件设置' if self.grouped else f'插件设置  ›  {title}  ›  {entries[section][0]}'
            self.window_header.breadcrumb.setText(text)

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
        subpage, _, widget = self.catalog[category][2][index]
        self.last_subpage[category] = index
        if category == 0:
            if self.recording_options is None:
                self.recording_options = self.view.owner.create_recording_settings_panel(self.settings_pages)
                self.settings_pages.addWidget(self.recording_options)
            widget = self.recording_options
            widget.select_section(index)
        elif widget is None and subpage == '快捷键':
            if self.shortcut_options is None:
                self.shortcut_options = ShortcutSettings(self.view.keyboard, self.view.timeline)
                self.shortcut_options.body.addStretch(1)
                self.settings_pages.addWidget(self.shortcut_options)
            widget = self.shortcut_options
        # A reveal snapshot can capture lazy pages before the scroll area has laid
        # out its contents and show a dimmed copy away from the actual controls.
        self.settings_pages.setCurrentWidget(widget)
        with QSignalBlocker(self.directory):
            self.directory.setCurrentItem(self.directory.pages[category, index])
        self.sync_title()

    def show_shortcuts(self, section):
        self.navigation.setCurrentRow(3)
        self.subnavigation.setCurrentRow(2)
        group = '封面制作' if section == 'cover' else '剪辑工程'
        page = self.shortcut_options
        heading = page.headings[group]

        def reveal():
            page.verticalScrollBar().setValue(heading.mapTo(page.widget(), QPoint()).y() - 10)
        QTimer.singleShot(0, page, reveal)

    def show_preview_layout(self):
        self.navigation.setCurrentRow(2)
        self.subnavigation.setCurrentRow(0)
        self.settings_pages.currentWidget().verticalScrollBar().setValue(0)

    def show_preview_chat(self):
        self.show_preview_layout()
        page = self.settings_pages.currentWidget()
        top = self.preview_chat_heading.mapTo(page.widget(), QPoint()).y()
        page.verticalScrollBar().setValue(top - 8)

    def sync_review_sc(self, enabled):
        with QSignalBlocker(self.review_super_chat):
            self.review_super_chat.setChecked(enabled)

    @staticmethod
    def number_option(low, high, *, decimals=0, suffix=''):
        control = QDoubleSpinBox() if decimals else QSpinBox()
        if decimals:
            control.setDecimals(decimals)
        control.setRange(low, high)
        control.setSuffix(suffix)
        control.setKeyboardTracking(False)
        return control

    @staticmethod
    def number_row(rows, title, description, control):
        control.setAccessibleName(title)
        stepper = SettingsStepper(control)
        settings_row(rows, title, description, stepper)
        return stepper

    def sync_material_options(self):
        current = self.view.current or {}
        for key, control in self.material_chat.items():
            value = self.view.material_chat_option(key)
            if key == 'chat_speed':
                with QSignalBlocker(control):
                    control.setCurrentIndex(max(0, control.findData(value)))
                control.setEnabled(bool(current))
            else:
                stepper = control.parentWidget()
                stepper.load_value(value)
                stepper.setEnabled(bool(current))
        with QSignalBlocker(self.heat_keywords):
            self.heat_keywords.setText(current.get('heat_keywords', ''))
            self.heat_keywords.setEnabled(bool(current))
        threshold = self.heat_threshold.parentWidget()
        threshold.load_value(current.get('heat_threshold', 80))
        threshold.setEnabled(bool(current))

    def set_review_chat_follow(self, enabled):
        self.view.hub.preferences['review_chat_follow'] = enabled
        self.view.guard(self.view.hub.save)

    def set_sc_weight_enabled(self, enabled):
        for control in self.sc_scores.values():
            control.parentWidget().setEnabled(enabled)
        self.view.set_highlight_weight('highlight_sc_enabled', enabled)

    def show_recording_settings(self):
        self.navigation.setCurrentRow(0)
        self.subnavigation.setCurrentRow(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'directory'):
            self.sync_navigation_layout()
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
        visible = not self.grouped and self.isVisible() and not self.isMinimized()
        if visible != island.isVisible():
            island.setVisible(visible)

    def set_independent_window(self, enabled):
        try:
            self.view.owner.set_independent_window(enabled)
        except OSError as error:
            with QSignalBlocker(self.independent_window):
                self.independent_window.setChecked(self.view.owner.independent_window_enabled())
            QMessageBox.warning(self, '保存失败', str(error))

    def set_collapse_follow(self, enabled):
        try:
            self.view.owner.save_presentation_preference('auto_collapse_follow', enabled)
        except OSError as error:
            with QSignalBlocker(self.collapse_follow):
                self.collapse_follow.setChecked(self.view.hub.preferences.get('auto_collapse_follow', True))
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
        self.sync_host_presentation()
        self.refresh_sample()
        self.view.guard(self.view.hub.save)

    def refresh_sample(self):
        material = self.material.currentData()
        self.opacity_row.setEnabled(material == 'glass')
        self.placement.setEnabled(self.visible.isChecked())
        self.sample_watch.setVisible(self.visible.isChecked())
        self.sample_columns.setDirection(QBoxLayout.RightToLeft if self.placement.currentData() == 'watch' else QBoxLayout.LeftToRight)

    def apply_theme(self, *_):
        self.setProperty('appearanceLight', theme.is_light())
        self.directory.apply_theme()
        self.navigation.refresh_icons()
        self.subnavigation.refresh_icons()
        self.navigation_island.update()
        self.refresh_sample()
