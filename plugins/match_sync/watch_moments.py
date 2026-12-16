"""Translate shared watch-room time into each viewer's own replay timeline."""
import time

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu


def _choices(viewer, since, now):
    if now - since >= 10:
        yield now - 5, 'clip', '刚才的精彩瞬间', '分享刚才 10 秒'
    count = 0
    for marker in reversed(viewer.replay.highlights.markers):
        if marker.stamp < since or count >= 8:
            break
        if marker.kind == 'clutch':
            title = f'残局 · 1v{marker.opponents}'
        elif marker.kind == 'kill':
            title = f'击杀 · {marker.kills} 次'
        else:
            title = '比赛高光' if marker.kind == 'match' else '主播反应'
        age = int(now - marker.stamp)
        yield marker.stamp, marker.kind, title, f'{title}    {age // 60:02d}:{age % 60:02d} 前'
        count += 1


class SharedMoments:
    def __init__(self, viewer):
        self.viewer = viewer
        self.since = None
        self.reference = None

    def lock(self, locked):
        self.since = time.monotonic() if locked else None
        self.reference = self.viewer.alignment.reference if locked else None

    def ready(self):
        room = self.viewer.watch_room
        link = room.link
        return (self.since is not None and self.reference == self.viewer.alignment.reference
                and link is not None and link.locked and link.offset is not None
                and not room.progress.recovering and not self.viewer.sync_waiting)

    def local_time(self, moment):
        if not self.ready():
            return None
        # The local server and Cloudflare use different clock origins. RoomLink
        # measures each client's offset to whichever server hosted this room.
        stamp = (moment['at_ms'] - self.viewer.watch_room.link.offset) / 1000
        now = time.monotonic()
        if stamp < max(self.since, now - self.viewer.replay.seconds) or stamp > now + .2:
            return None
        return stamp

    def share_menu(self, anchor, send, notice):
        if not self.ready():
            notice('画面对齐并锁定后可分享精彩片段')
            return
        menu = QMenu(anchor)
        for stamp, kind, title, label in _choices(self.viewer, self.since, time.monotonic()):
            menu.addAction(label).setData((stamp, kind, title))
        if not menu.actions():
            menu.deleteLater()
            notice('锁定满 10 秒或出现新热点后即可分享')
            return
        selected = menu.exec(anchor.mapToGlobal(QPoint(0, -menu.sizeHint().height())))
        menu.deleteLater()
        if selected is None:
            return
        stamp, kind, title = selected.data()
        if not self.ready() or stamp < self.since:
            notice('同看状态已变化，请重新选择片段')
            return
        link = self.viewer.watch_room.link
        send(title, dict(kind=kind, at_ms=round(stamp * 1000 + link.offset)))
