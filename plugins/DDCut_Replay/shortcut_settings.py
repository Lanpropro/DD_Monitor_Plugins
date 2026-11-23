"""Shortcut editors using the host's settings controls and styling."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton

from ddm.ui import HintLabel

from .settings_groups import SettingsGroups
from .shortcut_bindings import GROUPS


class ShortcutSettings(SettingsGroups):
    def __init__(self, bindings):
        super().__init__('快捷键')
        self.bindings = bindings
        self.feedback = HintLabel('')
        self.body.addWidget(self.feedback)
        self.feedback.hide()
        self.edits = {}
        for group, keys in GROUPS:
            _, rows = self.group(group, '')
            for key, title, default in keys:
                edit = QKeySequenceEdit(bindings.sequence(key))
                edit.setObjectName('ShortcutEdit')
                edit.setMaximumSequenceLength(1)
                edit.setClearButtonEnabled(True)
                edit.setFixedWidth(150)
                edit.setAccessibleName(f'{group} · {title}快捷键')
                edit.setToolTip('点击后按下新的按键组合')
                edit.keySequenceChanged.connect(lambda value, key=key: self.set_binding(key, value))
                self.edits[key] = edit
                label = QLabel(title, objectName='ShortcutRowTitle')
                label.setWordWrap(True)
                label.setBuddy(edit)
                reset = QPushButton('恢复', objectName='ShortcutAction')
                reset.setCursor(Qt.PointingHandCursor)
                reset.setAccessibleName(f'恢复{group}的{title}快捷键')
                reset.setToolTip(f'恢复默认快捷键：{default}')
                reset.clicked.connect(lambda _checked=False, key=key, default=default:
                                      self.set_binding(key, QKeySequence(default)))
                row = QHBoxLayout()
                row.setSpacing(8)
                row.addWidget(label, 1)
                row.addWidget(edit, 0, Qt.AlignVCenter)
                row.addWidget(reset)
                rows.addLayout(row)

    def set_binding(self, key, value):
        error = ''
        try:
            self.bindings.set_sequence(key, value)
        except (ValueError, OSError) as exc:
            error = str(exc)
        edit = self.edits[key]
        with QSignalBlocker(edit):
            edit.setKeySequence(self.bindings.sequence(key))
        self.feedback.setText(error)
        self.feedback.setVisible(bool(error))
        if error:
            self.ensureWidgetVisible(self.feedback)
