"""Huya account, follow, room and playback adapter; state belongs to each platform."""
import base64
import hashlib
from html import unescape
import json
import re
import threading
import time
from urllib.parse import parse_qsl, unquote, urlsplit

import requests
from streamlink import Streamlink
from streamlink.plugins.huya import Huya
from streamlink.stream.http import HTTPStream
from ddm import plugins as api
from ddm.live_danmaku import tars_int
from .huya_protocol import huya_string, huya_user, huya_wup_request
from .platform_base import LiveQualityPlatform
from . import huya_accounts, huya_playback


class HuyaPlatform(LiveQualityPlatform):
    kind = "huya"
    share_hosts = ("hy.fan",)
    hosts = ("www.huya.com", "huya.com", "m.huya.com")
    label = "虎牙"
    room_input_hint = "虎牙直播间链接"
    playback_mode = "stream"
    account_login_url = "https://www.huya.com/?evt_fe=login"
    account_cookie_domain = "huya.com"
    follow_login_url = "https://www.huya.com/?evt_fe=login"
    follow_cookie_domain = "huya.com"

    def __init__(self):
        super().__init__()
        self._failed_cdns = {}
        self._cdn_lock = threading.Lock()

    report_playback_failure = huya_playback.report_playback_failure
    _playback_cookies = huya_playback._playback_cookies

    def _authorize_4k(self, session, data, rate):
        try:
            uid = self.account_info(session, lambda: False)["uid"]
        except RuntimeError as error:
            raise getattr(api, "LoginRequiredError", RuntimeError)(
                "虎牙 4K 需要有效登录，请重新登录具备对应 VIP 权益的账号") from error
        pid = int(data["data"][0]["gameLiveInfo"]["uid"])
        user, _base = huya_user(session, uid)
        request = b"\x0a\x0a" + user + b"\x0b" + tars_int(1, pid) + b"\x0b"
        vip = huya_wup_request(session, "wupui", "getPlatformVIPUserInfo", uid, request)
        # 与官网 isPlatformVip 一致：账号有效会员，并且该房间开放会员权益。
        if vip.get(0) != 1 or vip.get(3) != 1:
            raise RuntimeError("虎牙账号没有该直播间的 4K VIP 权益，请选择 2K 或更低画质")
        tiers = huya_wup_request(session, "huyaliveui", "getLivingMultiStreamInfo", uid, request)
        tier = next((item for item in tiers.get(1, []) if item.get(1) == rate), None)
        if tier is None or not (tier.get(5) == 1 or tier.get(6) == 5):
            raise RuntimeError("虎牙官方未授权所选 4K 档位，请选择其他画质")
        return uid

    @staticmethod
    def _account_stream_params(session, uid, info, bitrate, parser):
        user, _base = huya_user(session, uid)
        request = (b"\x0a" + huya_string(0, info["sFlvUrl"]) + huya_string(1, info["sStreamName"]) +
                   tars_int(2, 0) + b"\x3a" + user + b"\x0b" + tars_int(4, 66) + b"\x0b")
        token = huya_wup_request(session, "liveui", "getCdnTokenInfoEx", uid, request)
        params = dict(parse_qsl(unescape(token.get(0, ""))))
        # 官网 rotUid 保留高 32 位，只对低 32 位左旋 8 位；不能沿用匿名随机 UID。
        uid = int(uid)
        low = uid & 0xFFFFFFFF
        converted = (uid & ~0xFFFFFFFF) | ((low << 8 | low >> 24) & 0xFFFFFFFF)
        timestamp = int(time.time() * 1000)
        seqid = uid + timestamp
        template = base64.b64decode(unquote(params.pop("fm")), validate=True).decode("utf-8")
        if not all(value in template for value in ("$0", "$1", "$2", "$3")):
            raise RuntimeError("虎牙授权签名格式异常，请稍后重试")
        digest = hashlib.md5(f"{seqid}|{params['ctype']}|100".encode()).hexdigest()
        signed = template.replace("$0", str(converted)).replace("$1", info["sStreamName"])
        signed = signed.replace("$2", digest).replace("$3", params["wsTime"])
        params.update(parser._CONSTANTS)
        params.update(wsSecret=hashlib.md5(signed.encode()).hexdigest(), seqid=seqid, u=converted,
                      sdk_sid=timestamp, ratio=bitrate)
        return params

    def _select_quality(self, room_id, quality, preview):
        options = self._qualities[room_id]
        if preview:
            return min(options, key=lambda item: (item["rate"] == 0, item["rate"]))
        if quality in (250, 10000):
            # Auto starts with a public tier; gated HDR tiers must be selected explicitly.
            public = [item for item in options if 0 < item["rate"] <= 4000 and not item.get("restricted")]
            return max(public, key=lambda item: item["rate"]) if public else options[0]
        return super()._select_quality(room_id, quality, preview)

    follow_rooms = huya_accounts.follow_rooms
    account_info = huya_accounts.account_info

    def matches(self, room_id: str) -> bool:
        text = str(room_id or "").strip()
        if text.startswith("huya:"):
            return True
        try:
            parts = urlsplit(text)
            return parts.scheme in ("http", "https") and parts.hostname in (*self.hosts, *self.share_hosts)
        except ValueError:
            return False

    def normalize(self, room_id: str) -> str:
        text = str(room_id or "").strip()
        if share := self._share_url(text):
            return share
        raw = text[5:] if text.startswith("huya:") else text
        if "://" in raw:
            parts = urlsplit(raw)
            if (parts.scheme not in ("http", "https") or
                    parts.hostname not in self.hosts or
                    parts.username or parts.password or parts.port not in (None, 80, 443)):
                raise ValueError("请使用虎牙官方直播间链接")
            raw = parts.path.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", raw):
            raise ValueError("请填写 huya:房间号，或虎牙官方直播间链接")
        return f"huya:{raw}"

    def _streams(self, room_id: str, quality: int = 250, *, preview=False):
        session = Streamlink({"http-timeout": 8})
        parser = Huya(session, self.room_url(room_id))
        return huya_playback.resolve_streams(self, session, parser, HTTPStream, room_id, quality, preview)

    def room_info(self, room_id: str) -> api.RoomInfo:
        room_id, _share = self._resolve_share_input(room_id)
        canonical = self.normalize(room_id)
        raw = canonical.split(":", 1)[1]
        try:
            with requests.get(self.room_url(canonical), headers={
                    "User-Agent": "Mozilla/5.0", "Referer": "https://www.huya.com/"},
                    timeout=(4, 8)) as response:
                response.raise_for_status()
                page = response.text
            def page_data(name):
                match = re.search(r"\b" + name + r"\s*=\s*", page)
                if match is None:
                    raise ValueError("Missing room data")
                data, _end = json.JSONDecoder().raw_decode(page[match.end():].lstrip())
                if not isinstance(data, dict):
                    raise ValueError("Invalid room data")
                return data

            room = page_data("TT_ROOM_DATA")
            profile = page_data("TT_PROFILE_INFO")
            if not isinstance(room.get("isOn"), bool):
                raise ValueError("Missing live status")

            def image_url(value):
                url = str(value or "")
                if url.startswith("//"):
                    url = "https:" + url
                parts = urlsplit(url)
                host = parts.hostname or ""
                if (parts.scheme in ("http", "https") and not parts.username and
                        not parts.password and (host == "msstatic.com" or host.endswith(".msstatic.com"))):
                    return url
                return ""

            return api.RoomInfo(
                room_id=canonical, uname=profile.get("nick") or f"虎牙 · {raw}",
                title=room.get("introduction") or "虎牙直播间", live=room["isOn"], platform=self.kind,
                face=image_url(profile.get("avatar")), cover_url=image_url(room.get("screenshot")),
                extra={"playback_mode": self.playback_mode, "live_known": True},
            )
        except (requests.RequestException, ValueError) as error:
            raise RuntimeError("虎牙房间信息获取失败，请稍后重试") from error

    def rooms_status(self, room_ids: list) -> dict:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        result = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(self.room_info, rid): rid for rid in room_ids}
            for future in as_completed(futures):
                try:
                    result[futures[future]] = future.result().as_dict()
                except Exception:  # noqa: BLE001
                    continue                    # 请求失败保留旧状态，不误报下播
        if room_ids and not result:
            raise RuntimeError("虎牙状态获取失败")
        return result

    _verify_4k = staticmethod(huya_playback._verify_4k)
    play_url = huya_playback.play_url
    _probe_flv = staticmethod(huya_playback._probe_flv)
    _probe_hls = staticmethod(huya_playback._probe_hls)

    def room_url(self, room_id: str) -> str:
        canonical = self.normalize(room_id)
        return f"https://www.huya.com/{canonical.split(':', 1)[1]}"
