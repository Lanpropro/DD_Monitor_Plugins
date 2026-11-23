"""Plugin preferences for the recording workspace."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from ddm.settings_layout import SettingsSection
from ddm.ui import ActionButton, SettingsSlider, SettingsValueLabel, ToggleSwitch, page_header

from .review_layout_settings import ReviewLayoutSettings


class PluginSettings(QDialog):
    def __init__(self, view):
        super().__init__(view, objectName='replayPluginSettings')
        self.setWindowTitle('录制与切片 · 插件设置')
        self.setMinimumWidth(500)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addLayout(page_header('插件设置', ''))
        self.review_layout = ReviewLayoutSettings(view.review_layout)
        box.addWidget(self.review_layout)
        section = SettingsSection('快捷回看')
        box.addWidget(section)
        grid = section.grid
        self.visible = ToggleSwitch('在首页显示快捷回看')
        self.visible.setChecked(view.home.watch_visible)
        self.visible.toggled.connect(view.set_home_watch_visible)
        grid.addWidget(QLabel('在首页显示快捷回看'), 0, 0)
        grid.addWidget(self.visible, 0, 1, Qt.AlignRight)
        self.super_chat = ToggleSwitch('显示醒目留言（SC）')
        self.super_chat.setChecked(view.hub.preferences.get('home_sc_enabled', True))
        self.super_chat.toggled.connect(view.set_home_sc_enabled)
        grid.addWidget(QLabel('显示醒目留言（SC）'), 1, 0)
        grid.addWidget(self.super_chat, 1, 1, Qt.AlignRight)
        audio = QHBoxLayout()
        caption = QLabel('回看音量')
        grid.addWidget(caption, 2, 0)
        self.volume = SettingsSlider(fixed_width=False)
        self.volume.setRange(0, 100)
        self.volume.setValue(view.home_volume())
        self.volume.setAccessibleName('默认快捷回看音量')
        caption.setBuddy(self.volume)
        audio.addWidget(self.volume, 1)
        value = SettingsValueLabel(f'{self.volume.value()}%')
        audio.addWidget(value)
        self.volume.valueChanged.connect(lambda level: value.setText(f'{level}%'))
        self.volume.valueChanged.connect(lambda level: view.set_home_volume(level, unmute=False))
        grid.addLayout(audio, 2, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        done = ActionButton('完成')
        done.clicked.connect(self.accept)
        buttons.addWidget(done)
        box.addLayout(buttons)
