"""Grouped settings rows shared by the workspace preferences and recording page."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ddm import theme
from ddm.ui import HintLabel, SelectControl, SettingsSurface, TitleLabel, ToggleSwitch


class SettingsGroups(QScrollArea):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(0, 0, 6, 2)
        self.body.setSpacing(12)
        self.title = TitleLabel(title)
        self.body.addWidget(self.title)
        self.setStyleSheet(f'QFrame[ddcutSettingsDivider="true"] {{background: {theme.BORDER}; border: none;}}')

    def group(self, title, hint, *, body=None):
        if body is None:
            body = self.body
        heading = QLabel(title, objectName='SectionLabel') if title else None
        if heading is not None:
            body.addWidget(heading)
        if hint:
            body.addWidget(HintLabel(hint))
        card = SettingsSurface()
        rows = QVBoxLayout(card)
        rows.setContentsMargins(18, 0, 18, 0)
        rows.setSpacing(0)
        body.addWidget(card)
        return heading, rows


def settings_row(rows, title, description, control, unit=''):
    if rows.count():
        divider = QFrame()
        divider.setProperty('ddcutSettingsDivider', True)
        divider.setFixedHeight(1)
        rows.addWidget(divider)
    line = QHBoxLayout()
    line.setContentsMargins(0, 12, 0, 12)
    line.setSpacing(14)
    labels = QVBoxLayout()
    labels.setSpacing(3)
    label = QLabel(title)
    label.setWordWrap(True)
    label.setBuddy(control)
    control.setAccessibleName(title)
    labels.addWidget(label)
    labels.addWidget(HintLabel(description))
    line.addLayout(labels, 1)
    line.addWidget(control, 0, Qt.AlignVCenter)
    if unit:
        line.addWidget(HintLabel(unit), 0, Qt.AlignVCenter)
    rows.addLayout(line)


def settings_choice(options, value):
    control = SelectControl()
    for label, key in options:
        control.addItem(label, key)
    control.setCurrentIndex(max(0, control.findData(value)))
    return control


def settings_toggle(title, value):
    control = ToggleSwitch(title)
    control.setChecked(value)
    return control
