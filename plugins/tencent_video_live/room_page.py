"""Read the public metadata embedded in a Tencent Video live-room page."""
from dataclasses import dataclass
from html import unescape
import json
import re
from urllib.parse import urlsplit

import requests


class RoomPageError(RuntimeError):
    @property
    def user_message(self):
        return str(self)


class RoomEndedError(RoomPageError):
    live_ended = True


@dataclass(frozen=True)
class RoomPage:
    title: str
    phase: str
    cover_url: str
    starts_at: str = ""


_TITLE = re.compile(r"<title>\s*([^<]+?)\s*</title>", re.IGNORECASE)
_STATE = re.compile(r"<script\b[^>]*>\s*window\.__NUXT__\s*=\s*(.*?)</script\s*>", re.DOTALL)
_PHASE = re.compile(r'\bplayingStatus\s*:\s*"([a-zA-Z]+)"')
_COVER = re.compile(r'\bcover_url\s*:\s*("(?:\\.|[^"\\])*")')
_ROOM_MARKER = re.compile(r"\bbaseInfo\s*=\s*\{")


def parse_room_page(html):
    title_match = _TITLE.search(html)
    state_match = _STATE.search(html)
    state = state_match[1] if state_match else ""
    if not title_match or not _ROOM_MARKER.search(state):
        raise RoomPageError("未能读取腾讯视频直播间资料，请确认链接有效后重试。")

    phase = _PHASE.search(state)
    cover = _COVER.search(state)
    cover_url = ""
    if cover:
        try:
            url = json.loads(cover[1])
            parts = urlsplit(url)
            if (parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                    and parts.hostname.endswith((".gtimg.cn", ".qpic.cn"))):
                cover_url = url
        except ValueError:
            pass
    start = re.search(r'\bstart_timestamp\s*:\s*"(\d+)"', state)
    return RoomPage(unescape(title_match[1]).strip(), phase[1] if phase else "", cover_url,
                    start[1] if start else "")


def get_room_page(url):
    try:
        with requests.get(url, timeout=(4, 8), allow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise RoomPageError("腾讯视频未返回直播间页面，请核对官方房间链接。")
            return parse_room_page(response.content.decode("utf-8", errors="replace"))
    except requests.RequestException as error:
        raise RoomPageError("腾讯视频直播间暂时无法访问，请检查网络后重试。") from error
