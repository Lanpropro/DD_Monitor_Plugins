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
        ('project_play', '播放／暂停', 'Space'),
        ('project_back', '后退 5 秒', 'J'), ('project_forward', '前进 5 秒', 'L'),
        ('project_split', '在播放头处分割', 'S'),
        ('project_knife', '切换剃刀工具', 'C'), ('project_select', '返回选择工具', 'V'),
        ('project_track', '打开添加轨道菜单', 'T'), ('project_snap', '切换吸附', 'N'),
        ('project_zoom_in', '放大时间轴', '='), ('project_zoom_out', '缩小时间轴', '-'),
        ('project_zoom_fit', '显示完整工程', '0'),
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

NEW_PROJECT_DEFAULTS = frozenset(('project_back', 'project_forward', 'project_knife', 'project_select', 'project_track',
                                  'project_snap', 'project_zoom_in', 'project_zoom_out', 'project_zoom_fit'))


def sequence(preferences, key):
    saved = preferences.get('keyboard_shortcuts', {})
    saved = saved if isinstance(saved, dict) else {}
    value = saved.get(key)
    if isinstance(value, str):
        return QKeySequence.fromString(value, QKeySequence.PortableText)
    default = QKeySequence.fromString(DEFAULTS[key], QKeySequence.PortableText)
    if key in NEW_PROJECT_DEFAULTS and any(
            other in LABELS and LABELS[other][0] in ('插件入口', LABELS[key][0])
            and isinstance(custom, str) and QKeySequence.fromString(custom, QKeySequence.PortableText) == default
            for other, custom in saved.items()):
        return QKeySequence()
    return default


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
        self.hints = {}
        self.revision = 0

    def sequence(self, key):
        return sequence(self.preferences, key)

    def tooltip(self, key, label):
        keys = self.sequence(key).toString(QKeySequence.NativeText)
        return f'{label}（{keys}）' if keys else label

    def bind(self, key, widget, callback, *, context=Qt.WidgetWithChildrenShortcut, repeat=True, hint=None):
        shortcut = QShortcut(self.sequence(key), widget)
        shortcut.setContext(context)
        shortcut.setAutoRepeat(repeat)
        shortcut.activated.connect(callback)
        self.targets.setdefault(key, []).append(shortcut)
        if hint is not None:
            label = hint.toolTip()
            self.hints.setdefault(key, []).append((hint, label))
            hint.setToolTip(self.tooltip(key, label))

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
        for action in self.targets.keys() & (NEW_PROJECT_DEFAULTS | {key}):
            current = self.sequence(action)
            for shortcut in self.targets[action]:
                shortcut.setKey(current)
            for control, label in self.hints.get(action, ()):
                control.setToolTip(self.tooltip(action, label))
        self.revision += 1
