"""Douyin account identity, follows, room lookup and playback adapter."""
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl, urlsplit

import requests
from streamlink.plugin.api import useragents
from ddm import plugins as api
from .platform_base import NumericLivePlatform

from .douyin_errors import DouyinLookupError, DouyinVerificationRequired
from . import douyin_accounts, douyin_rooms, douyin_playback


class DouyinPlatform(NumericLivePlatform):
    kind = "douyin"
    interaction_user_agent = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/130.0.0.0 Safari/537.36")
    share_hosts = ("v.douyin.com", "webcast.amemv.com")
    label = "抖音"
    room_input_hint = "抖音直播间链接"
    profile_browser_init_script = (Path(__file__).parent / "douyin_profile.js").read_text(encoding="utf-8")
    room_browser_init_script = (Path(__file__).parent / "douyin_room.js").read_text(encoding="utf-8")
    hosts = ("live.douyin.com", "douyin.com", "www.douyin.com")
    image_hosts = ("douyinpic.com", "byteimg.com", "ibytedtos.com", "douyincdn.com")
    account_login_url = "https://www.douyin.com/user/self"
    account_cookie_domain = "douyin.com"
    follow_login_url = "https://www.douyin.com/user/self"
    follow_cookie_domain = "douyin.com"
    follow_browser_url = ("https://www.douyin.com/aweme/v1/web/user/following/list/",
                          "https://www.douyin.com/aweme/v1/web/user/profile/self/")
    follow_browser_init_script = (Path(__file__).parent / "douyin_follows.js").read_text(encoding="utf-8")
    follow_browser_script = """async (url) => {
        const endpoint = new URL(url);
        if (endpoint.pathname === '/aweme/v1/web/user/following/list/') {
            return await window.__ddmDouyinFollows.read(endpoint.searchParams);
        }
        const deadline = Date.now() + 15000;
        while (Date.now() < deadline) {
            const chunks = window.webpackChunkdouyin_web;
            let require;
            if (chunks) chunks.push([['ddm-follow-' + Date.now()], {}, r => { require = r; }]);
            if (require && require.m) {
                const modules = Object.entries(require.m);
                const common = modules.find(([, fn]) => fn.toString().includes('CHANNEL_PC_WEB:function') &&
                    fn.toString().includes('COMMON_SEARCH_PARAMS:function'));
                const client = modules.find(([, fn]) => fn.toString().includes('skipCheckCode') &&
                    fn.toString().includes('securitySdkInitWeb') && fn.toString().includes('withCredentials'));
                if (common && client) {
                    if (endpoint.origin !== location.origin ||
                        endpoint.pathname !== '/aweme/v1/web/user/profile/self/') throw new Error('Invalid endpoint');
                    const params = {...require(common[0]).COMMON_SEARCH_PARAMS,
                        ...Object.fromEntries(endpoint.searchParams)};
                    // 官网客户端负责设备参数、签名初始化和验证弹窗。
                    return await require(client[0]).U2(endpoint.pathname, params, {timeout: 12000});
                }
            }
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        throw new Error('Official request client not ready');
    }"""

    def __init__(self):
        super().__init__()
        from .douyin_interaction import BroadcastReceipts
        self._chat_delivery = BroadcastReceipts()
        self._anchor_uids = {}
        self._follow_profiles = {}
        self._follow_faces = {}
        self._profile_additions = {}
        self._context = None

    restore_follow_rooms = douyin_accounts.restore_follow_rooms
    _follow_reference_uid = staticmethod(douyin_accounts._follow_reference_uid)
    follow_account_reference = douyin_accounts.follow_account_reference

    def normalize(self, room_id):
        text = str(room_id or "").strip()
        uid = self._follow_reference_uid(text)
        if uid:
            return next((rid for rid, owner in list(self._anchor_uids.items()) if owner == uid), text)
        return super().normalize(text)

    def room_url(self, room_id):
        canonical = self.normalize(room_id)
        uid = self._follow_reference_uid(canonical)
        if uid:
            sec_uid = self._follow_profiles.get(uid)
            if not sec_uid:
                raise ValueError("账号主页资料尚未读取，请重新读取关注")
            return "https://www.douyin.com/user/" + sec_uid
        return super().room_url(canonical)

    follow_accounts = douyin_accounts.follow_accounts
    _follow_avatar = douyin_accounts._follow_avatar
    resolve_follow_account = douyin_accounts.resolve_follow_account
    profile_sec_uid = douyin_accounts.profile_sec_uid
    profile_room = douyin_accounts.profile_room
    profile_room_from_page = douyin_accounts.profile_room_from_page
    follow_rooms = douyin_accounts.follow_rooms
    _follow_room = douyin_accounts._follow_room
    _share_room = douyin_accounts._share_room
    _share_identity = staticmethod(douyin_accounts._share_identity)
    _sdk_stream_data = staticmethod(douyin_playback._sdk_stream_data)
    _share_info = staticmethod(douyin_playback._share_info)

    def danmaku_client(self, room_id, parent=None):
        from .douyin_danmaku import DouyinDanmakuClient
        return DouyinDanmakuClient(room_id, self, parent)

    def _playback_cookies(self):
        from .douyin_interaction import playback_cookies
        return playback_cookies(self)

    account_info = douyin_accounts.account_info

    def _room_id_from_url(self, parts) -> str:
        path = super()._room_id_from_url(parts)
        if re.fullmatch(r"categorynew/[0-9]+_[0-9]+", path):
            room_ids = [value for key, value in parse_qsl(parts.query, keep_blank_values=True)
                        if key == "live_web_rid"]
            if len(room_ids) != 1:
                raise ValueError("抖音分类页链接需包含唯一的 live_web_rid 直播间号")
            return room_ids[0]
        return path

    def _share_page_room(self, url, response):
        parts = urlsplit(url)
        match = re.fullmatch(r"/(?:douyin/)?webcast/reflow/([1-9][0-9]{0,19})/?", parts.path)
        if parts.hostname != "webcast.amemv.com" or match is None:
            return super()._share_page_room(url, response)
        # 复用官网分享页解析，并核对当场直播 ID；返回的是主播固定 webRid。
        response.encoding = "utf-8"
        room = self._share_info(response.text, match[1], "", response.cookies.get("ttwid"))
        canonical = self.normalize("douyin:" + room["owner"]["web_rid"])
        self._anchor_uids[canonical] = room["owner"]["id_str"]
        return canonical, room

    room_info = douyin_rooms.room_info
    _lookup_error = staticmethod(douyin_rooms._lookup_error)
    room_data = douyin_rooms.room_data
    _room_page = douyin_rooms._room_page
    _room_enter = douyin_rooms._room_enter
    room_data_async = douyin_rooms.room_data_async
    _page_info = staticmethod(douyin_rooms._page_info)
    _streams = douyin_playback._streams
