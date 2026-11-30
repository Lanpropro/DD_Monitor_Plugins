"""Keyboard bindings shared by the workspace and its shortcut settings."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut


GROUPS = (
    ('插件入口', (('open', '打开或关闭录制与切片', 'Ctrl+Shift+R'),)),
    ('直播录制', (('live_mark', '在鼠标所在的直播格子添加标记', 'P'),)),
    ('快捷回看与素材预览', (
        ('play', '播放／暂停', 'Space'),
        ('mark', '添加标记', 'M'), ('in', '设置入点', 'I'), ('out', '设置出点', 'O'),
        ('back', '后退 1 秒', 'Left'), ('forward', '前进 1 秒', 'Right'),
        ('back_long', '后退 10 秒', 'Shift+Left'), ('forward_long', '前进 10 秒', 'Shift+Right'),
    )),
    ('剪辑工程', (
        ('project_play', '播放／暂停', 'Space'), ('project_split', '分割片段', 'S'),
        ('project_remove', '移除片段', 'Delete'), ('project_duplicate', '复制片段', 'Ctrl+D'),
        ('project_undo', '撤销', 'Ctrl+Z'), ('project_redo', '重做', 'Ctrl+Shift+Z'),
        ('project_save', '保存工程', 'Ctrl+S'),
    )),
    ('封面制作', (
        ('cover_remove', '移除元素', 'Delete'), ('cover_remove_alt', '移除元素（备用）', 'Backspace'),
        ('cover_undo', '撤销', 'Ctrl+Z'), ('cover_redo', '重做', 'Ctrl+Shift+Z'),
    )),
)
DEFAULTS = {key: default for _, rows in GROUPS for key, _, default in rows}
LABELS = {key: (group, title) for group, rows in GROUPS for key, title, _ in rows}


def sequence(preferences, key):
    saved = preferences.get('keyboard_shortcuts', {})
    value = saved.get(key) if isinstance(saved, dict) else None
    return QKeySequence.fromString(value if isinstance(value, str) else DEFAULTS[key], QKeySequence.PortableText)


def set_entry_shortcut(action, key_sequence):
    action.setShortcut(key_sequence)
    keys = key_sequence.toString(QKeySequence.NativeText)
    action.setToolTip('录制切片：回看正在录制的内容、时间轴与快速切片' + (f'（{keys}）' if keys else ''))


class ShortcutBindings:
    def __init__(self, preferences, save, action=None):
        self.preferences = preferences
        self.save = save
        self.action = action
        self.targets = {}
        self.revision = 0

    def sequence(self, key):
        return sequence(self.preferences, key)

    def bind(self, key, widget, callback, *, context=Qt.WidgetWithChildrenShortcut, repeat=True):
        shortcut = QShortcut(self.sequence(key), widget)
        shortcut.setContext(context)
        shortcut.setAutoRepeat(repeat)
        shortcut.activated.connect(callback)
        self.targets.setdefault(key, []).append(shortcut)

    def set_sequence(self, key, keys):
        scope, _ = LABELS[key]
        if not keys.isEmpty():
            for other, (group, title) in LABELS.items():
                if other != key and (key == 'open' or other == 'open' or group == scope) and self.sequence(other) == keys:
                    raise ValueError(f'已用于「{group}」的「{title}」。')
        saved = self.preferences.get('keyboard_shortcuts')
        overrides = dict(saved) if isinstance(saved, dict) else {}
        portable = keys.toString(QKeySequence.PortableText)
        if portable == DEFAULTS[key]:
            overrides.pop(key, None)
        else:
            overrides[key] = portable
        self.preferences['keyboard_shortcuts'] = overrides
        try:
            self.save()
        except OSError:
            if saved is None:
                self.preferences.pop('keyboard_shortcuts', None)
            else:
                self.preferences['keyboard_shortcuts'] = saved
            raise
        if key == 'open' and self.action is not None:
            set_entry_shortcut(self.action, keys)
        for shortcut in self.targets.get(key, ()):
            shortcut.setKey(keys)
        self.revision += 1
