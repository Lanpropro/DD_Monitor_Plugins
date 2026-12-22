"""Route explicit link gestures to the existing VOD player on the GUI thread."""
from dataclasses import replace
from functools import partial

from PySide6.QtCore import QEvent, QObject, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QInputDialog

from .video_link import parse_link, resolve_link


def _lookup(controller, request, link):
    try:
        result = resolve_link(link)
    except IndexError:
        result = '链接中的分 P 或起播时间超出了视频范围。'
    except Exception:
        result = '无法读取视频，请检查链接或稍后重试。'
    controller.completed.emit(request, result)


class LinkPlayback(QObject):
    completed = Signal(int, object)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.pending = {}
        self.serial = 0
        self.completed.connect(self.complete, Qt.QueuedConnection)

    def prompt(self, tile):
        text, ok = QInputDialog.getText(tile, '通过链接播放', '粘贴 B 站视频链接、分享短链或 BV 号')
        if ok and text.strip():
            link = parse_link(text)
            if link:
                self.submit(tile, link)
            else:
                self.owner._notify_warning('请输入单个 B 站视频链接或 BV 号。')

    def search(self):
        page = self.owner.page
        link = parse_link(page.search.text())
        if link:
            self.submit(self.owner._pick_target_tile, link, from_page=True)

    def paste(self, event, watched):
        if not self.owner.input.key_window_ok(watched):
            return False
        tile = self.owner.input.any_tile_under_cursor()
        if tile is None:
            wall = self.owner._host_window().wall
            grid = getattr(wall, 'snap_grid', None)
            if grid is not None and grid.interactive():
                unit = grid.vacant_unit_at(wall.mapFromGlobal(QCursor.pos()))
                if unit is not None:
                    from .custom_grid import CustomGridEvents
                    tile = CustomGridEvents.tile_at_unit(wall, unit)
        if tile not in self.owner._playback_tiles():
            return False
        link = parse_link(QApplication.clipboard().text())
        if not link:
            return False
        event.accept()
        if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
            self.submit(tile, link)
        return True

    def _available(self, tile):
        host = self.owner._host_window()
        if (not host or tile not in self.owner._playback_tiles()
                or getattr(host.wall, 'picture_in_picture_tiles', None) is not None
                or tile.property('roomDropOnly')):
            return False
        session = getattr(getattr(host, 'recorder', None), 'sessions', {}).get(tile)
        return not (getattr(host, '_pending_capture', {}).get(tile)
                    or getattr(session, 'recording', False))

    def drag(self, tile, event):
        mime = event.mimeData()
        if (not event.possibleActions() & Qt.CopyAction
                or any(mime.hasFormat('application/x-ddm-' + kind) for kind in ('tile', 'room', 'danmaku'))):
            return False
        if mime.hasUrls():
            urls = mime.urls()
            if len(urls) != 1 or not urls[0].isValid():
                return False
            text = urls[0].toString()
        else:
            text = mime.text()
        link = parse_link(text)
        if not link:
            return False
        guide = self.owner.presentation._grid_events
        drop = event.type() == QEvent.Drop
        if not self._available(tile):
            if guide:
                guide.clear_guide()
            event.ignore()
            return True
        event.setDropAction(Qt.CopyAction)
        event.accept()
        if guide:
            if drop:
                guide.clear_guide()
            else:
                guide.show_guide(tile)
        if drop:
            self.submit(tile, link, from_drop=True)
        return True

    def submit(self, tile, link, *, from_page=False, from_drop=False):
        owner = self.owner
        if owner._shutting_down:
            return
        if tile is None:
            tiles = owner._playback_tiles()
            playing = owner._bindings.get(link.bvid)
            tile = playing.tile if playing else next(
                (t for t in tiles if not (t.room or {}).get('room_id') and self._available(t)), None)
            if tile is None:
                owner._notify_warning('没有空格子，请将链接拖到要替换的画面上。')
                return
        if not self._available(tile):
            owner._notify_warning('目标格不可用或正在录制，请选择其他位置。')
            return
        wall = owner._host_window().wall
        self.serial += 1
        # Share the host's drop token when available, so a later live drop wins too.
        slot = wall.tiles.index(tile)
        token = object()
        if hasattr(wall, 'link_requests'):
            wall.link_requests[slot] = token
        self.pending[tile] = (self.serial, wall.layout_id, slot, tile.room, token, from_page, from_drop)
        self._start(self.serial, link)

    def _start(self, request, link):
        QThreadPool.globalInstance().start(partial(_lookup, self, request, link))

    @Slot(int, object)
    def complete(self, request, result):
        owner = self.owner
        tile = next((t for t, v in self.pending.items() if v[0] == request), None)
        if tile is None or owner._shutting_down:
            return
        _, layout, slot, room, token, from_page, from_drop = self.pending.pop(tile)
        wall = owner._host_window().wall
        if (not self._available(tile) or wall.layout_id != layout or wall.tiles.index(tile) != slot
                or tile.room is not room or getattr(wall, 'link_requests', {}).get(slot, token) is not token):
            return
        if isinstance(result, str):
            owner._notify_warning(result)
            return
        item, part, start = result
        if isinstance(item, str):
            if from_drop and hasattr(wall, 'link_requests'):
                from ddm.wall_room_link import RoomLinkTarget
                RoomLinkTarget(wall, tile, None).resolve(owner._host_window(), item)
            else:
                owner._notify_warning('这是直播分享链接，请使用本体添加直播间。')
            return
        page = owner._ensure_page()
        if page is None:
            return
        if not any(entry.bvid == item.bvid for entry in page.items_snapshot()):
            item = replace(item, link_only=True)
        position = (part, start) if part is not None else None
        owner.playback.start_vod_for_tile(tile, item, link_position=position)
        binding = owner._bindings.get(item.bvid)
        if binding is None or binding.tile is not tile:
            return
        owner._sync_watch_order(linked=item)
        if from_page and page.isVisible():
            page.search.clear()
            owner._pick_target_tile = None
            page.set_pick_target(None)
            page.close()
