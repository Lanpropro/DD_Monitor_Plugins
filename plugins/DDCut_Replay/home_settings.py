"""Plugin preferences for the recording workspace."""
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QVBoxLayout

from ddm.ui import ActionButton, HintLabel, SettingsSlider, SettingsValueLabel, TitleLabel


class HomeSettings(QDialog):
    def __init__(self, view):
        super().__init__(view, objectName='replayPluginSettings')
        self.setWindowTitle('录制与切片 · 插件设置')
        self.setMinimumWidth(375)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addWidget(TitleLabel('快捷回看'))
        self.visible = QCheckBox('在首页显示快捷回看')
        self.visible.setChecked(view.home.watch_visible)
        self.visible.toggled.connect(view.set_home_watch_visible)
        box.addWidget(self.visible)
        self.super_chat = QCheckBox('显示醒目留言（SC）')
        self.super_chat.setChecked(view.hub.preferences.get('home_sc_enabled', True))
        self.super_chat.toggled.connect(view.set_home_sc_enabled)
        box.addWidget(self.super_chat)
        audio = QHBoxLayout()
        audio.addWidget(HintLabel('回看音量'))
        self.volume = SettingsSlider(fixed_width=False)
        self.volume.setRange(0, 100)
        self.volume.setValue(view.home_volume())
        self.volume.setAccessibleName('默认快捷回看音量')
        audio.addWidget(self.volume, 1)
        value = SettingsValueLabel(f'{self.volume.value()}%')
        audio.addWidget(value)
        self.volume.valueChanged.connect(lambda level: value.setText(f'{level}%'))
        self.volume.valueChanged.connect(lambda level: view.set_home_volume(level, unmute=False))
        box.addLayout(audio)
        buttons = QHBoxLayout()
        buttons.addStretch()
        done = ActionButton('完成')
        done.clicked.connect(self.accept)
        buttons.addWidget(done)
        box.addLayout(buttons)
