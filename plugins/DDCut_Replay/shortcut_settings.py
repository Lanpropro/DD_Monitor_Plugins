"""Shortcut editors using the host's settings controls and styling."""
from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QPushButton

from ddm import theme
from ddm.settings_material import base_color
from ddm.ui import HintLabel

from .review_timeline import WHEEL_DEFAULTS
from .settings_groups import SettingsGroups
from .shortcut_bindings import GROUPS


def wheel_label(modifier):
    return f'{modifier} + 滚轮' if modifier else ''


class WheelShortcutEdit(QLineEdit):
    modifierChanged = Signal(str)
    KEYS = {Qt.Key_Alt: 'Alt', Qt.Key_Shift: 'Shift', Qt.Key_Control: 'Ctrl',
            Qt.Key_Backspace: '', Qt.Key_Delete: ''}

    def __init__(self, modifier):
        super().__init__(wheel_label(modifier))
        self.setProperty('mouseShortcut', True)
        self.setPlaceholderText('未设置')
        self.setAcceptDrops(False)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.textEdited.connect(self._clear_binding)

    def _clear_binding(self, text):
        if not text:
            self.modifierChanged.emit('')

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() in self.KEYS:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() in self.KEYS:
            self.modifierChanged.emit(self.KEYS[event.key()])
            event.accept()
        else:
            event.ignore()


class ShortcutSettings(SettingsGroups):
    def __init__(self, bindings, timeline):
        super().__init__('快捷键')
        self.bindings = bindings
        self.timeline = timeline
        self.feedback = HintLabel('')
        self.body.addWidget(self.feedback)
        self.feedback.hide()
        self.edits = {}
        self.headings = {}
        for group, keys in GROUPS:
            self.headings[group], rows = self.group(group, '')
            for key, title, default in keys:
                edit = QKeySequenceEdit(bindings.sequence(key))
                edit.setMaximumSequenceLength(1)
                edit.setToolTip('点击后按下新的按键组合')
                edit.keySequenceChanged.connect(lambda value, key=key: self.set_binding(key, value))
                self.edits[key] = edit
                self.add_row(rows, group, title, edit, default,
                             lambda key=key, default=default: self.set_binding(key, QKeySequence(default)))
        group = '时间轴'
        _, rows = self.group(group, '点击输入框后按 Alt、Shift 或 Ctrl。适用于素材预览和剪辑工程的时间轴。')
        self.wheel_edits = {}
        for action, title, description in (
            ('zoom', '时间轴缩放', '以鼠标指向的时间为中心缩放。'),
            ('pan', '时间轴横移', '向左或向右滚动时间轴。'),
        ):
            default = WHEEL_DEFAULTS[action]
            edit = WheelShortcutEdit(timeline.wheel_modifier(action))
            edit.setToolTip(description + ' 点击后按 Alt、Shift 或 Ctrl。')
            edit.modifierChanged.connect(lambda value, action=action: self.set_wheel_binding(action, value))
            self.wheel_edits[action] = edit
            self.add_row(rows, group, title, edit, wheel_label(default),
                         lambda action=action, default=default: self.set_wheel_binding(action, default))
        theme.signals().changed.connect(self.sync_wheel_edit_style)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_wheel_edit_style()

    def sync_wheel_edit_style(self, *_):
        height = self.edits['open'].sizeHint().height()
        color = base_color(self, 'control', theme.CONTENT)
        for edit in self.wheel_edits.values():
            edit.setFixedHeight(height)
            edit.setStyleSheet(f'QLineEdit#ShortcutEdit {{background: {color};}}')

    @staticmethod
    def add_row(rows, group, title, edit, default, restore):
        edit.setObjectName('ShortcutEdit')
        edit.setClearButtonEnabled(True)
        edit.setFixedWidth(150)
        edit.setAccessibleName(f'{group} · {title}快捷键')
        label = QLabel(title, objectName='ShortcutRowTitle')
        label.setWordWrap(True)
        label.setBuddy(edit)
        reset = QPushButton('恢复', objectName='ShortcutAction')
        reset.setCursor(Qt.PointingHandCursor)
        reset.setAccessibleName(f'恢复{group}的{title}快捷键')
        reset.setToolTip(f'恢复默认快捷键：{default}')
        reset.clicked.connect(lambda _checked=False: restore())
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
        self.show_feedback(error)

    def set_wheel_binding(self, action, value):
        preferences = self.timeline.preferences
        previous = preferences.get('review_timeline_wheel')
        self.timeline.set_wheel_modifier(action, value)
        error = ''
        try:
            self.bindings.save()
        except OSError as exc:
            if previous is None:
                preferences.pop('review_timeline_wheel', None)
            else:
                preferences['review_timeline_wheel'] = previous
            error = str(exc)
        for key, edit in self.wheel_edits.items():
            edit.setText(wheel_label(self.timeline.wheel_modifier(key)))
        self.show_feedback(error)

    def show_feedback(self, error):
        self.feedback.setText(error)
        self.feedback.setVisible(bool(error))
        if error:
            self.ensureWidgetVisible(self.feedback)
