"""Account-scoped VOD recovery; host layout and live rooms remain host-owned."""
import hashlib
import math
import re
from PySide6.QtCore import QTimer
from .models import WatchLaterItem, clean_text, normalize_cover_url
from .playback_binding import VodBinding
from .preferences import read_preferences
from .acceptance_trace import record as trace_event

KEY = 'playback_session'


def interrupted_bvid(room):
    # The host autosaves only room_id. A crash can leave a BV ID without
    # watchlater_bvid, rebuilt as a Bilibili offline placeholder on startup.
    if (not room or room.get('live') or room.get('watchlater_bvid')
            or room.get('platform') not in (None, '', 'bilibili') or room.get('playback_mode')):
        return ''
    rid = str(room.get('room_id') or '')
    return rid if re.fullmatch(r'BV[0-9A-Za-z]{10}', rid) else ''


def account_key(cookies):
    uid=str(cookies.get('DedeUserID') or '')
    if uid:
        return uid  # Preserve snapshots from hosts that provide a public UID.
    session=str(cookies.get('SESSDATA') or '')
    if not session:
        return ''
    # The host's credential contract does not include DedeUserID. An opaque
    # login fingerprint scopes recovery without persisting the login secret.
    return 'session:'+hashlib.sha256(('bili_watchlater:'+session).encode()).hexdigest()


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return 0.
    return max(0., float(value))


class PlaybackSession:
    def __init__(self, plugin):
        self.plugin = plugin
        self.finished = False
        self.attempts = 0

    def _read(self):
        reader = getattr(self.plugin.context, 'setting', None)
        return reader(KEY, {}) if callable(reader) else {}

    def _write(self, value):
        setter = getattr(self.plugin.context, 'set_setting', None)
        if callable(setter) and self._read() != value:
            setter(KEY, value)

    def clear(self):
        self.finished = True
        self._write({})

    def capture(self):
        plugin = self.plugin
        if not read_preferences(plugin.context)['resume_session']:
            trace_event('session_capture',reason='disabled',count=0)
            self.clear()
            return
        wall = getattr(plugin._host_window(), 'wall', None)
        panes = getattr(wall, 'pane_danmaku', None)
        account = account_key(plugin._cookie_snapshot())
        if panes is None or not account:
            trace_event('session_capture',reason='no_layout' if panes is None else 'no_login',count=0)
            self.clear()
            return
        videos = []
        tiles = plugin._playback_tiles()
        for binding in plugin._bindings.values():
            tile = next((tile for tile in tiles if (getattr(tile, 'room', None) or {}).get('watchlater_bvid') == binding.bvid), None)
            if tile is None or binding.state in ('ended', 'recoverable'):
                continue
            cell = panes.cell_for_tile(tile)
            if cell is None:
                continue
            position = seconds(binding.progress)
            player = plugin._player_for_binding(binding)
            if player is not None:
                prop = getattr(player, '_prop', None)
                if callable(prop):
                    current = prop('time-pos', None)
                    if (not binding.pending_seek and not prop('seeking', False)
                            and type(current) in (int, float) and math.isfinite(current)):
                        position = seconds(current)
            item = binding.item
            videos.append(dict(cell=cell, bvid=binding.bvid, aid=item.aid, title=item.title,
                owner_name=item.owner_name, owner_mid=item.owner_mid, owner_face=item.owner_face,
                duration=int(binding.duration or item.duration or 0), videos=int(item.parts or 1), cid=binding.first_cid,
                part=binding.part, progress=position, quality=int(binding.quality or 0),
                paused=bool(getattr(tile, 'paused', binding.state == 'paused')),
                expected_room=str((binding.prev_room or {}).get('room_id') or '')))
        self._write(dict(account=account, layout=wall.layout_id, videos=videos) if videos else {})
        trace_event('session_capture',reason='saved' if videos else 'no_active_video',count=len(videos))

    def restore(self):
        plugin = self.plugin
        if self.finished or plugin._shutting_down:
            return
        interrupted = {tile: bv for tile in plugin._playback_tiles()
                       if (bv := interrupted_bvid(getattr(tile, 'room', None)))}
        if any(plugin._resolve_cell_from_tile(tile) is None for tile in interrupted):
            self._retry(interrupted)
            return
        retain = read_preferences(plugin.context)['resume_session']
        saved = self._read() if retain else {}
        if not isinstance(saved, dict) or not saved.get('videos'):
            trace_event('session_restore',reason='no_snapshot',count=0)
            self.clear()
            self._recover_interrupted(interrupted, retain)
            return
        account = account_key(plugin._cookie_snapshot())
        wall = getattr(plugin._host_window(), 'wall', None)
        panes = getattr(wall, 'pane_danmaku', None)
        if not account or panes is None or not plugin._host_tiles():
            self._retry(interrupted)
            return
        if account != saved.get('account') or wall.layout_id != saved.get('layout'):
            trace_event('session_restore',reason='login_changed' if account != saved.get('account') else 'layout_changed',count=0)
            self.clear()
            self._recover_interrupted(interrupted, False)
            plugin._notify_warning('账号或布局已变化，未自动恢复上次视频。')
            return
        cells = panes.cell_tiles()
        candidates = plugin._playback_tiles()
        records = saved.get('videos')
        if not isinstance(records, list):
            self.clear()
            self._recover_interrupted(interrupted, False)
            return
        pending = []
        used_cells, used_videos = set(), set()
        for record in records[:len(cells)]:
            if not isinstance(record, dict):
                continue
            cell, bvid = record.get('cell'), record.get('bvid')
            if type(cell) is not int or not isinstance(bvid, str) or not re.fullmatch(r'BV[0-9A-Za-z]{10}', bvid):
                continue
            tile = cells.get(cell)
            if tile not in candidates or cell in used_cells or bvid in used_videos or bvid in plugin._bindings:
                continue
            expected = bvid if tile in interrupted else record.get('expected_room')
            if str((getattr(tile, 'room', None) or {}).get('room_id') or '') != expected:
                continue  # Do not replace content changed after the snapshot.
            aid, parts, part, cid = (record.get(key, 0) for key in ('aid', 'videos', 'part', 'cid'))
            if any(type(value) is not int for value in (aid, parts, part, cid)) or not (aid > 0 and 1 <= parts <= 10000 and 0 <= part < parts):
                continue
            if plugin._resolve_cell_from_tile(tile) is None:
                self._retry(interrupted)
                return
            title = record.get('title')
            item = WatchLaterItem(aid=aid, bvid=bvid, title=title[:512] if isinstance(title, str) else '稍后再看视频',
                                 duration=int(seconds(record.get('duration'))), videos=parts, cid=max(0, cid))
            item.owner_name = clean_text(record.get('owner_name'), '未知 UP 主')[:128]
            mid = record.get('owner_mid', 0)
            item.owner_mid = max(0, mid) if type(mid) is int else 0
            item.owner_face = normalize_cover_url(record.get('owner_face'))
            quality = record.get('quality', 0)
            resume = dict(part=part, progress=seconds(record.get('progress')),
                          quality=quality if type(quality) is int and 0 <= quality <= 1000 else 0,
                          paused=record.get('paused') is True)
            pending.append((tile, item, resume))
            used_cells.add(cell)
            used_videos.add(bvid)
        self.clear()
        for tile, item, resume in pending:
            if interrupted.pop(tile, None):
                tile.set_room(None)  # Never restore the orphan as a previous live room.
            plugin._start_vod_for_tile(tile, item, resume=resume)
        self._recover_interrupted(interrupted, retain)
        plugin._log(f'playback session restored count={len(pending)} skipped={len(records)-len(pending)}')
        trace_event('session_restore',reason='started',count=len(pending),skipped=len(records)-len(pending))

    def _recover_interrupted(self, interrupted, retain):
        plugin = self.plugin
        for tile, bvid in interrupted.items():
            cell = plugin._resolve_cell_from_tile(tile)
            if cell is None or interrupted_bvid(tile.room) != bvid:
                continue
            plugin._stop_host_tile(tile)
            if bvid in plugin._bindings:
                tile.set_room(None)
                continue
            # Only a matching account's saved progress authorizes automatic
            # recovery. A bare ID can be opened explicitly without a list fetch.
            item = plugin.playback.progress_store.restore_item(bvid, plugin._cookie_snapshot()) if retain else None
            # Reserve the cell like a normal session restore. Until injection
            # a nonempty room ID would make startup show the offline badge.
            tile.set_room(dict(room_id='', watchlater_bvid=bvid, live=False, live_known=True,
                               supports_live_danmaku=False))
            if item is not None:
                plugin._start_vod_for_tile(tile, item)
                continue
            binding = VodBinding(WatchLaterItem(bvid=bvid, title=bvid), cell, tile)
            binding.state = 'recoverable'
            plugin._bindings[bvid] = binding
            tile.set_status('')
            plugin._ensure_tile_widgets(binding)
            if binding.card is not None:
                binding.card.recovery_requested.connect(lambda b=binding: self.reopen(b))
                binding.card.show_recovery(bvid)
            plugin._ensure_tick_timer()

    def on_reload(self, tile, room):
        # Queued after the host's own reload, so check the tile still owns it.
        plugin = self.plugin
        if plugin._shutting_down or tile is None:
            return
        binding = plugin._bindings.get(room.get('watchlater_bvid'))
        if binding is not None and binding.tile is tile:
            self.reopen(binding)
            return
        bvid = interrupted_bvid(room)
        if (bvid and bvid not in plugin._bindings and tile in plugin._playback_tiles()
                and interrupted_bvid(tile.room) == bvid and plugin._resolve_cell_from_tile(tile) is not None):
            plugin._stop_host_tile(tile)
            tile.set_room(None)
            item = plugin.playback.progress_store.restore_item(bvid, plugin._cookie_snapshot())
            plugin._start_vod_for_tile(tile, item or WatchLaterItem(bvid=bvid, title=bvid))

    def reopen(self, binding):
        plugin, tile = self.plugin, binding.tile
        if (plugin._shutting_down or plugin._bindings.get(binding.bvid) is not binding
                or tile not in plugin._playback_tiles() or tile.room.get('watchlater_bvid') != binding.bvid):
            return
        if binding.state == 'recoverable':
            item = plugin.playback.progress_store.restore_item(binding.bvid, plugin._cookie_snapshot())
            plugin._detach_binding(binding)
            plugin._start_vod_for_tile(tile, item or binding.item)
        elif binding.state in ('playing', 'paused', 'error'):
            plugin._retry_binding(binding)

    def _retry(self, interrupted):
        self.attempts += 1
        if self.attempts <= 10:
            trace_event('session_retry',attempt=self.attempts)
            QTimer.singleShot(400, self.restore)
        else:
            self.finished = True
            self._recover_interrupted(interrupted, False)
            self.plugin._notify_warning('启动时账号或格子尚未就绪，未自动恢复上次视频。')
