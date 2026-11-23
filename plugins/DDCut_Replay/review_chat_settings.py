"""Playback popover and shared preview danmaku controls."""
from PySide6.QtCore import QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QMenu, QWidget, QWidgetAction

from ddm.playback_material import style_menu
from ddm.ui import SettingsSlider, SettingsValueLabel, ToggleSwitch


STYLE_ROWS = (
    ('review_chat_area', '显示区域', 10, 100, '%'),
    ('review_chat_opacity', '不透明度', 10, 100, '%'),
    ('review_chat_size', '弹幕字号', 18, 72, ' px'),
    ('review_chat_speed', '滚动速度', 50, 200, '%'),
)
MATERIAL_CHAT_DEFAULTS = {'danmaku_offset': 0, 'chat_size': 36, 'chat_opacity': 80, 'chat_speed': 1}


class ReviewChatSliders(QWidget):
    changed = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self.controls = {}
        for row, (key, title, low, high, unit) in enumerate(STYLE_ROWS):
            slider = SettingsSlider(self, fixed_width=False)
            slider.setRange(low, high)
            slider.setMinimumWidth(112)
            slider.setObjectName(key)
            slider.setAccessibleName(title)
            label = QLabel(title)
            label.setBuddy(slider)
            value = SettingsValueLabel()
            value.setMinimumWidth(44)
            self.controls[key] = (slider, value, unit)
            slider.valueChanged.connect(lambda level, key=key: self.change(key, level))
            grid.addWidget(label, row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(value, row, 2, Qt.AlignRight)

    def change(self, key, level):
        _, label, unit = self.controls[key]
        label.setText(f'{level}{unit}')
        self.changed.emit(key, level / 100 if key == 'review_chat_speed' else level)

    def set_values(self, values):
        for key, (slider, label, unit) in self.controls.items():
            level = round(values[key] * (100 if key == 'review_chat_speed' else 1))
            with QSignalBlocker(slider):
                slider.setValue(level)
            label.setText(f'{slider.value()}{unit}')


class ReviewChatPopup(QMenu):
    def __init__(self, view):
        super().__init__(view)
        self.setAccessibleName('弹幕快捷设置')
        self.controls = ReviewChatSliders(self)
        action = QWidgetAction(self)
        holder = QWidget(self)
        layout = QGridLayout(holder)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(QLabel('画面弹幕', objectName='SectionLabel'), 0, 0, 1, 2)
        layout.addWidget(self.controls, 1, 0, 1, 2)
        sc_label = QLabel('显示醒目留言（SC）')
        self.sc_toggle = ToggleSwitch('显示醒目留言（SC）')
        self.sc_toggle.setAccessibleName('显示醒目留言（SC）')
        sc_label.setBuddy(self.sc_toggle)
        layout.addWidget(sc_label, 2, 0)
        layout.addWidget(self.sc_toggle, 2, 1, Qt.AlignRight)
        layout.setColumnStretch(0, 1)
        action.setDefaultWidget(holder)
        self.addAction(action)
        self.addSeparator()
        self.more_settings = self.addAction('更多弹幕设置')
        self.more_settings.triggered.connect(self.open_settings)
        self.controls.changed.connect(view.set_review_chat_style)
        self.sc_toggle.toggled.connect(view.set_review_sc)
        view.review_chat_style_changed.connect(self.controls.set_values)
        view.review_sc_changed.connect(self.sync_sc)
        self.view = view

    def sync_sc(self, enabled):
        with QSignalBlocker(self.sc_toggle):
            self.sc_toggle.setChecked(enabled)

    def open_settings(self):
        self.close()
        self.view.open_plugin_settings(preview_chat=True)

    def open_at(self, button):
        self.controls.set_values(self.view.review_chat_style())
        self.sync_sc(self.view.hub.preferences.get('review_sc_enabled', True))
        style_menu(self, None)
        self.ensurePolished()
        bounds = button.screen().availableGeometry()
        anchor = button.mapToGlobal(QPoint(button.width(), 0))
        size = self.sizeHint()
        x = max(bounds.left(), min(anchor.x() - size.width(), bounds.right() - size.width() + 1))
        y = anchor.y() - size.height() - 5
        if y < bounds.top():
            y = min(bounds.bottom() - size.height() + 1, anchor.y() + button.height() + 5)
        self.popup(QPoint(x, max(bounds.top(), y)))
