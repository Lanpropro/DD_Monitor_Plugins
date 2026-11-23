"""Settings for the recording workspace overview and quick playback."""
from PySide6.QtCore import QByteArray, QEvent, QPoint, QRectF, QSize, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QBoxLayout, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ddm import theme
from ddm.settings_navigation import ICONS
from ddm.settings_window import SettingsWindow
from ddm.sidebar_navigation import PATHS
from ddm.ui import HintLabel, SettingsSlider, SettingsValueLabel

from .chat_render import CHAT_SPEEDS
from .home_appearance import MATERIALS, POSITIONS, OverviewSurface, overview_appearance, translucent
from .review_layout_settings import ReviewLayoutSettings
from .review_timeline import WHEEL_MODIFIERS
from .settings_groups import SettingsGroups, settings_choice, settings_row, settings_toggle


def category_icon(path, normal, selected):
    icon = QIcon()
    for color, mode in ((normal, QIcon.Normal), (selected, QIcon.Selected)):
        color = theme.qcolor(color)
        pixmap = QPixmap(36, 36)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.transparent)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-opacity="{color.alphaF():.3f}" '
               'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
               f'{path}</svg>')
        painter = QPainter(pixmap)
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(1, 1, 16, 16))
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


class CategoryDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        self.initStyleOption(option, index)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected or hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.ACCENT_SOFT if selected else theme.CONTENT_HOVER))
            painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        icon_rect = QRectF(rect.left() + 13, rect.center().y() - 9, 18, 18).toRect()
        option.icon.paint(painter, icon_rect, mode=QIcon.Selected if selected else QIcon.Normal)
        painter.setFont(option.font)
        painter.setPen(theme.qcolor(theme.ACCENT if selected else theme.TEXT2))
        painter.drawText(rect.adjusted(38, 0, -8, 0), Qt.AlignVCenter, option.text)
        painter.restore()


class HomeSettings(SettingsWindow):
    def __init__(self, view):
        super().__init__(view)
        self.setObjectName('replayPluginSettings')
        self.setProperty('skinPart', 'settings')
        self.view = view
        self.setWindowTitle('录制与切片 · 插件设置')
        self.setMinimumSize(560, 470)
        self.resize(830, 760)
        self.window_header.breadcrumb.setText('录制与切片  ›  设置')
        pages = self.body_layout
        pages.setContentsMargins(12, 6, 12, 12)
        pages.setSpacing(18)
        self.navigation = QListWidget(objectName='ddcutSettingsCategories')
        self.navigation.setFrameShape(QFrame.NoFrame)
        self.navigation.setProperty('customItemSurface', True)
        self.navigation.setStyleSheet('QListWidget {background: transparent; border: none;}')
        self.navigation.setItemDelegate(CategoryDelegate(self.navigation))
        self.navigation.viewport().setAutoFillBackground(False)
        self.navigation.setFixedWidth(136)
        self.navigation.setIconSize(QSize(18, 18))
        self.navigation.setSpacing(3)
        self.navigation.setMouseTracking(True)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.navigation.setAccessibleName('插件设置分类')
        pages.addWidget(self.navigation)
        self.settings_pages = QStackedWidget()
        pages.addWidget(self.settings_pages, 1)
        self.groups = SettingsGroups('录制与总览')
        self.settings_pages.addWidget(self.groups)
        self.recording_options = None
        self.anchors = [None]
        self.add_category('录制', ICONS['recording'])

        appearance = self.group('总览外观', ICONS['appearance'], '设置插件窗口和总览背景。')
        self.independent_window = settings_toggle('启用独立窗口', view.owner.independent_window_enabled())
        self.independent_window.toggled.connect(self.set_independent_window)
        settings_row(appearance, '启用独立窗口', '在独立窗口使用插件，主窗口继续显示画面墙。', self.independent_window)
        material, opacity, placement = overview_appearance(view.hub.preferences)
        self.material = settings_choice(MATERIALS, material)
        settings_row(appearance, '总览背景材质', '用于插件总览。此设置窗口沿用本体设置页的材质。', self.material)
        self.opacity_row, self.opacity = self.slider(opacity)
        settings_row(appearance, '毛玻璃不透明度', '调低时会透出更多背景。选择毛玻璃后可调。', self.opacity_row)

        playback = self.group('快捷回看', PATHS['filter_all'], '设置总览内的回看播放器和素材库布局。')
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
        playback.addSpacing(10)

        self.super_chat = settings_toggle('显示醒目留言（SC）', view.hub.preferences.get('home_sc_enabled', True))
        self.super_chat.toggled.connect(view.set_home_sc_enabled)
        settings_row(playback, '显示醒目留言（SC）', '在快捷回看画面中显示醒目留言，随弹幕开关一起关闭。', self.super_chat)
        volume_row, self.volume = self.slider(view.home_volume())
        self.volume.setAccessibleName('默认快捷回看音量')
        self.volume.valueChanged.connect(lambda level: view.set_home_volume(level, unmute=False))
        self.volume.sliderReleased.connect(self.flush_volume)
        settings_row(playback, '回看音量', '设置快捷回看的默认音量。', volume_row)

        self.preview_category = self.navigation.count()
        preview = self.group('素材预览', PATHS['layout'], '调整工作区布局和预览画面的弹幕。')
        self.review_layout = ReviewLayoutSettings(view.review_layout)
        preview.addWidget(self.review_layout)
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

        shortcuts = self.group('快捷键', ICONS['shortcuts'], '鼠标位于素材预览时间轴上时生效。')
        self.wheel_shortcuts = {}
        for action, title, description in (
            ('zoom', '时间轴缩放', '以鼠标指向的时间为中心缩放。'),
            ('pan', '时间轴横移', '向左或向右滚动时间轴。'),
        ):
            control = settings_choice([(f'{key}＋滚轮', key) for key in WHEEL_MODIFIERS],
                                      view.timeline.wheel_modifier(action))
            control.currentIndexChanged.connect(lambda _index, action=action: self.save_wheel_shortcut(action))
            self.wheel_shortcuts[action] = control
            settings_row(shortcuts, title, description, control)
        self.groups.body.addStretch(1)

        self.navigation.currentRowChanged.connect(self.show_category)
        self.navigation.setCurrentRow(1)
        self.navigation.setFocus()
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
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.sync_host_presentation()
        super().changeEvent(event)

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

    def group(self, title, icon, hint):
        heading, rows = self.groups.group(title, hint)
        self.anchors.append(heading)
        self.add_category(title, icon)
        return rows

    def add_category(self, title, icon):
        item = QListWidgetItem(title, self.navigation)
        item.setData(Qt.UserRole, icon)
        item.setSizeHint(QSize(128, 39))

    def show_category(self, index):
        if index == 0:
            if self.recording_options is None:
                self.recording_options = self.view.owner.create_recording_settings_panel(self.settings_pages)
                self.settings_pages.addWidget(self.recording_options)
            self.settings_pages.setCurrentWidget(self.recording_options)
        elif index > 0:
            self.settings_pages.setCurrentWidget(self.groups)
            self.scroll_to_group(index)

    def scroll_to_group(self, index):
        if 0 < index < len(self.anchors):
            y = self.anchors[index].mapTo(self.groups.widget(), QPoint()).y()
            self.groups.verticalScrollBar().setValue(y - 8)

    def show_preview_layout(self):
        self.navigation.setCurrentRow(self.preview_category)
        QTimer.singleShot(0, self, lambda: self.scroll_to_group(self.preview_category))

    def show_recording_settings(self):
        self.navigation.setCurrentRow(0)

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
        for index in range(self.navigation.count()):
            item = self.navigation.item(index)
            item.setIcon(category_icon(item.data(Qt.UserRole), theme.TEXT2, theme.ACCENT))
        self.refresh_sample()
