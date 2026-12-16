"""Connect Tencent Video event rooms to the host's existing room controls."""
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from ddm import plugins as api
from ddm.bili import Cancelled

from .guest_live import get_guest_stream
from .guest_quality import GuestQuality
from .playback_sessions import PlaybackSessions
from .room_page import RoomEndedError, RoomPageError, get_room_page


_ROOM_PATH = re.compile(r"/live/p/newtopic/([0-9]{1,20})/index(?:_h5)?\.html")
_ROOM_ID = re.compile(r"[0-9]{1,20}")
_ICON = str(Path(__file__).resolve().with_name("icon.png"))


class TencentVideoPlatform(api.Platform):
    kind = "tencent_video"
    label = "腾讯视频"
    room_input_hint = "腾讯视频单场直播间链接"
    playback_mode = "stream"
    quality_options_are_exact = True

    def __init__(self, account=None):
        self._account = account
        self._sessions = PlaybackSessions()
        self._ended = {}
        self._menus = {}
        self._menu_lock = Lock()

    @property
    def playback_account(self):
        return self._account

    def _event_menu(self, url, room, live, generation):
        event = (generation, room.title, room.starts_at)
        with self._menu_lock:
            if self._account and not self._account.is_current(generation):
                return []  # A superseded request cannot publish into the current account's menu.
            if not live:
                self._menus.pop(url, None)
                return []
            current = self._menus.get(url)
            if current is None or current[0] != event:
                current = self._menus[url] = (event, [])
            return current[1]

    def _ended_at(self, url, room):
        confirmed = self._ended.get(url)
        if confirmed and (room.phase == "preview" or confirmed[:2] != (room.title, room.starts_at)):
            self._ended.pop(url, None)
            return None
        return confirmed[2] if confirmed else None

    def matches(self, room_id):
        try:
            self.normalize(room_id)
            return True
        except ValueError:
            return False

    def normalize(self, room_id):
        text = str(room_id or "").strip()
        prefix = self.kind + ":"
        if text.startswith(prefix):
            number = text[len(prefix):]
            if _ROOM_ID.fullmatch(number):
                return prefix + number
        else:
            url = urlsplit(text)
            if url.scheme in ("http", "https") and url.netloc.lower() == "v.qq.com":
                match = _ROOM_PATH.fullmatch(url.path)
                if match:
                    return prefix + match[1]
        raise ValueError("请填写腾讯视频官方单场直播间链接。")

    def room_url(self, room_id):
        number = self.normalize(room_id).split(":", 1)[1]
        return f"https://v.qq.com/live/p/newtopic/{number}/index.html"

    def room_card_branding(self, _room_id):
        return {"avatar_path": _ICON, "badge_path": _ICON, "label": self.label}

    def room_info(self, room_id):
        canonical = self.normalize(room_id)
        url = self.room_url(canonical)
        room = get_room_page(url)
        ended_at = self._ended_at(url, room)
        generation = self._account.snapshot()[0] if self._account else ''
        self._event_menu(url, room, room.phase == "live" and ended_at is None, generation)
        return api.RoomInfo(
            room_id=canonical,
            uname=self.label,
            title=room.title,
            live=room.phase == "live" and ended_at is None,
            cover_url=room.cover_url,
            platform=self.kind,
            extra={
                "live_known": room.phase in ("live", "preview", "review"),
                "playback_mode": self.playback_mode,
            },
        )

    def rooms_status(self, room_ids):
        results = {}
        for room_id in room_ids:
            try:
                results[room_id] = self.room_info(room_id).as_dict()
            except RoomPageError:
                continue  # Retain the last good room data after a transient failure.
        return results

    def room_quality_options(self, room_id):
        generation = self._account.snapshot()[0] if self._account else ''
        with self._menu_lock:
            menu = self._menus.get(self.room_url(room_id))
            return [item.copy() for item in menu[1]] if menu and menu[0][0] == generation else []

    def release_playback_session(self, owner):
        self._sessions.release(owner)

    def close_playback_sessions(self):
        self._sessions.close()
        with self._menu_lock:
            self._menus.clear()

    def preview_url(self, _room_id):
        raise RoomPageError("请将腾讯视频直播拖入画面墙观看。")

    def play_url(self, room_id, quality=250, *, cancelled=None, on_ad_wait=None, on_ad_remaining=None,
                 on_ad_media=None, playback_session=None):
        if cancelled is not None and cancelled():
            raise Cancelled()
        page_url = self.room_url(room_id)
        generation, profile_dir = self._account.snapshot() if self._account else ('', None)
        room = get_room_page(page_url)
        ended_at = self._ended_at(page_url, room)
        # Polls keep the confirmed event offline. A subsequent explicit play can
        # verify it again in the real guest player, independently of stale SSR.
        if room.phase == "review" or ended_at is not None and monotonic() - ended_at < 30:
            self._event_menu(page_url, room, False, generation)
            raise RoomEndedError("腾讯视频本场直播已结束。")
        if room.phase != "live":
            self._event_menu(page_url, room, False, generation)
            raise RoomPageError("腾讯视频房间当前未开播，请确认官网节目状态。")
        menu = self._event_menu(page_url, room, True, generation)

        def publish(options):
            with self._menu_lock:
                menu[:] = options

        selection = GuestQuality(quality, publish)
        def expired():
            return bool(cancelled and cancelled() or self._account and not self._account.is_current(generation))

        try:
            if playback_session or self._account:
                def verified(value, display):
                    self._account.mark_verified(generation, value, display)
                source = self._sessions.resolve(playback_session, (page_url, room.title, room.starts_at),
                                                generation, profile_dir, page_url, expired,
                                                on_ad_wait, on_ad_remaining, on_ad_media, selection,
                                                verified if profile_dir else None)
            else:
                source = get_guest_stream(page_url, cancelled, on_ad_wait, on_ad_remaining, on_ad_media,
                                          quality=selection)
            if expired():
                raise Cancelled()
        except Cancelled:
            if (profile_dir and not (cancelled and cancelled()) and not self._account.is_current(generation)
                    and self._account.status() == 'expired'):
                raise RoomPageError('腾讯视频登录已过期，可重新登录或以访客身份重试。') from None
            raise
        except RoomEndedError:
            self._ended[page_url] = room.title, room.starts_at, monotonic()
            with self._menu_lock:
                if self._menus.get(page_url, (None, None))[1] is menu:
                    self._menus.pop(page_url)
            raise
        self._ended.pop(page_url, None)
        return source, selection.actual, self.kind, {}
