"""Connect Tencent Video event rooms to the host's existing room controls."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from ddm import plugins as api
from ddm.bili import Cancelled

from .guest_live import get_guest_stream
from .room_page import RoomPageError, get_room_page


_ROOM_PATH = re.compile(r"/live/p/newtopic/([0-9]{1,20})/index(?:_h5)?\.html")
_ROOM_ID = re.compile(r"[0-9]{1,20}")
_ICON = str(Path(__file__).resolve().with_name("icon.png"))


class TencentVideoPlatform(api.Platform):
    kind = "tencent_video"
    label = "腾讯视频"
    room_input_hint = "腾讯视频单场直播间链接"
    playback_mode = "stream"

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
        room = get_room_page(self.room_url(canonical))
        return api.RoomInfo(
            room_id=canonical,
            uname=self.label,
            title=room.title,
            live=room.phase == "live",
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

    def room_quality_options(self, _room_id):
        return [{"qn": 0, "desc": "自动"}]

    def preview_url(self, _room_id):
        raise RoomPageError("请将腾讯视频直播拖入画面墙观看。")

    def play_url(self, room_id, quality=250, *, cancelled=None, on_ad_wait=None):
        if cancelled is not None and cancelled():
            raise Cancelled()
        page_url = self.room_url(room_id)
        if get_room_page(page_url).phase != "live":
            raise RoomPageError("腾讯视频房间当前未开播，请确认官网节目状态。")
        return get_guest_stream(page_url, cancelled, on_ad_wait), 0, self.kind, {}
