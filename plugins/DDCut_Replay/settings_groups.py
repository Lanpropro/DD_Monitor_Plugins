"""Grouped settings rows shared by the workspace preferences and recording page."""
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ddm.ui import HintLabel, SelectControl, SettingsSurface, StepperControl, TitleLabel, ToggleSwitch


class SettingsStepper(StepperControl):
    edited = Signal(object)

    def __init__(self, spin):
        super().__init__(spin)
        spin.valueChanged.connect(self.edited.emit)

    def load_value(self, value):
        # Keep the host stepper's arrows in sync while suppressing preference writes.
        with QSignalBlocker(self):
            self.spin.setValue(value)


class SettingsGroups(QScrollArea):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setObjectName('SettingsPage')
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(0, 0, 6, 2)
        self.body.setSpacing(16)
        self.title = TitleLabel(title)
        self.body.addWidget(self.title)

    def group(self, title, hint, *, body=None):
        if body is None:
            body = self.body
        card = SettingsSurface()
        card.setObjectName('SettingsSection')
        rows = QVBoxLayout(card)
        rows.setContentsMargins(18, 16, 18, 18)
        rows.setSpacing(12)
        heading = QLabel(title, objectName='SettingsSectionTitle') if title else None
        if heading is not None:
            rows.addWidget(heading)
        if hint:
            rows.addWidget(HintLabel(hint))
        body.addWidget(card)
        return heading, rows


def settings_row(rows, title, description, control, unit='', *, stacked=False):
    labels = QVBoxLayout()
    labels.setSpacing(3)
    label = QLabel(title)
    label.setWordWrap(True)
    label.setBuddy(control)
    control.setAccessibleName(title)
    labels.addWidget(label)
    if description:
        labels.addWidget(HintLabel(description))
    if stacked:
        labels.addWidget(control)
        rows.addLayout(labels)
        return
    line = QHBoxLayout()
    line.setSpacing(12)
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
