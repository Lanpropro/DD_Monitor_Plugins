"""Read-only DD CE capability checks. Unknown settings never block an action."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QLabel, QPushButton, QHBoxLayout

PAGES = {'recording':'录制', 'danmaku':'弹幕', 'playback':'播放与声音', 'notifications':'通知'}
LEVELS = ('不可用', '受限', '提示')


def options(host):
    data = getattr(host, 'settings', None)
    return data if hasattr(data, 'get') else {}


def effective(host, key, method):
    fn = getattr(host, method, None)
    if callable(fn):
        try:
            result = fn()
            if result is not None:
                return result
        except (TypeError, AttributeError, RuntimeError, ValueError):
            pass
    return options(host).get('recording_replay_' + key)


def replay_off(host):
    if options(host).get('recording_replay_enabled') is False:
        return '请在 DD 设置 → 录制中开启即时回放'
    if effective(host, 'enabled', '_replay_enabled') is False:
        return '当前录制配置不支持即时回放，请检查 DD 的录制设置'
    return ''


def follow_block(host):
    reason = replay_off(host)
    if reason:
        return reason
    if options(host).get('recording_replay_storage') == 'disk':
        return '回放自动跟随需要内存缓存，请在 DD 设置 → 录制中切换'
    return ''


def replay_scope(host):
    return effective(host, 'scope', '_replay_scope')


def max_tiles(host):
    try:
        return max(0, int(effective(host, 'max_tiles', '_replay_max_tiles') or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def source_exists(host, rid):
    wall = getattr(host, 'wall_replay', None)
    return rid in getattr(wall, 'sources', {}) or rid in getattr(wall, '_reviews', {})


def replay_problem(host, rid):
    # An existing manual source can still be useful with automatic capture off.
    if source_exists(host, rid):
        return ''
    reason = replay_off(host)
    if reason:
        return reason
    if replay_scope(host) == 'recorded':
        return '该房间无回放源。即时回放仅跟随录制，请在录制设置中改为所有格子'
    paused = getattr(host, '_replay_suppressed', None)
    if isinstance(paused, (dict, set, frozenset, list, tuple)) and rid in paused:
        return '该房间的即时回放已暂停，请在直播格里恢复'
    return ''


def wall_rooms(host):
    result = {}
    for tile in getattr(getattr(host, 'wall', None), 'tiles', ()):
        room = getattr(tile, 'room', None) or {}
        rid = str(room.get('room_id') or '')
        if rid and room.get('live') is not False:
            result[rid] = tile
    return result


def hidden_comments(host):
    # A per-tile override takes precedence over a global default.
    tiles = wall_rooms(host)
    count = sum(getattr(t, 'video_danmaku_enabled', None) is False for t in tiles.values())
    if count:
        return f'{count} 格已关闭画面弹幕，需在对应直播格打开才能显示回放弹幕'
    if not tiles and options(host).get('video_danmaku_enabled') is False:
        return '画面弹幕已关闭，回听时可能看不到同步弹幕'
    return ''


class NoticeBar(QWidget):
    """Group inline issues. The secondary details are expanded on demand."""
    def __init__(self, panel, host):
        super().__init__(panel)
        self.host = host
        self.issues = ()
        self.expanded = False
        self.last = None
        self.panel = panel
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 1, 0, 1)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        box.addWidget(self.label, 1)
        self.more = QPushButton()
        self.more.setAutoDefault(False)
        self.more.clicked.connect(self.toggle)
        box.addWidget(self.more)
        self.buttons = {}
        for key, name in PAGES.items():
            button = QPushButton(name+'设置')
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, page=key: self.open(page))
            box.addWidget(button)
            self.buttons[key] = button
        self.hide()

    def open(self, key):
        fn = getattr(self.host, 'open_settings', None)
        try:
            if callable(fn):
                fn(key)
                return
        except (AttributeError, TypeError, RuntimeError):
            pass
        self.label.setText('请手动打开 DD 设置 → ' + PAGES[key])

    def toggle(self):
        self.expanded = not self.expanded
        self.display(self.issues)

    def display(self, issues):
        self.issues = tuple(sorted(set(issues), key=lambda x:(x[0],x[1])))
        if len(self.issues) <= 1:
            self.expanded = False
        light = getattr(self.panel, 'light_mode', False)
        state = self.issues, self.expanded, light
        if state == self.last:
            return
        self.last = state
        self.setVisible(bool(self.issues))
        if not self.issues:
            return
        showing = self.issues if self.expanded else self.issues[:1]
        colors = ('#a22035','#814400','#155987') if light else ('#ff9fa8','#ffca78','#85cfff')
        self.label.setStyleSheet('color:'+colors[showing[0][0]]+';')
        self.label.setText('\n'.join(LEVELS[level]+' · '+msg for level,msg,page in showing))
        self.more.setVisible(len(self.issues)>1)
        self.more.setText('收起' if self.expanded else f'另有 {len(self.issues)-1} 项')
        for key, button in self.buttons.items():
            button.setVisible(any(page==key for _,_,page in showing)
                              and callable(getattr(self.host,'open_settings',None)))
