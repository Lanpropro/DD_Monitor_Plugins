"""Twitch channel links and public GraphQL metadata."""
import re
import ssl
from urllib.parse import parse_qs

import requests
from streamlink.plugins.twitch import TwitchAPI

from ddm import plugins as api
from ddm.live_danmaku import USER_AGENT
from .public_http import configure_twitch_tls, image_url, official_url

GQL_URL = "https://gql.twitch.tv/gql"


def normalize(room_id, hosts):
    text = str(room_id or "").strip()
    raw = text[7:] if text.startswith("twitch:") else text
    if "://" in raw:
        parts = official_url(raw, hosts)
        if parts.hostname == "player.twitch.tv":
            query = parse_qs(parts.query)
            channels = query.get("channel", [])
            if len(channels) != 1 or "video" in query:
                raise ValueError("请使用 Twitch 频道直播链接")
            raw = channels[0]
        else:
            raw = parts.path.strip("/")
    if (not re.fullmatch(r"[A-Za-z0-9_]{1,25}", raw) or
            raw.lower() in ("directory", "videos", "downloads", "settings", "subscriptions", "inventory", "search")):
        raise ValueError("请填写 twitch:频道名，或 Twitch 官方频道链接")
    return "twitch:" + raw.lower()


class TwitchRoomError(RuntimeError):
    def __init__(self, route, code, message):
        self.user_message = f"[T1-{route}-{code}] Twitch {message}"
        super().__init__(self.user_message)


def _query(login):
    query = """query($login:String!){user(login:$login){id login displayName
            profileImageURL(width:300) lastBroadcast{title}
            stream{id type previewImageURL(width:640,height:360)}}}"""
    for attempt in range(2):
        # Record the selection for this attempt. Never include the address in diagnostics.
        try:
            proxies = requests.utils.get_environ_proxies(GQL_URL)
            route = "P" if requests.utils.select_proxy(GQL_URL, proxies) else "N"
        except (OSError, ValueError):
            raise TwitchRoomError("?", "PROXY", "无法读取代理配置，请检查代理设置") from None
        try:
            with requests.Session() as session:
                configure_twitch_tls(session)
                with session.post(GQL_URL, proxies=proxies, timeout=(4, 8),
                        headers={"Client-ID": TwitchAPI.CLIENT_ID, "User-Agent": USER_AGENT},
                        json={"query": query, "variables": {"login": login}}) as response:
                    response.raise_for_status()
                    try:
                        return response.json(), route
                    except ValueError:
                        raise TwitchRoomError(route, "JSON", "接口未返回有效数据，请检查网络或代理") from None
        except (requests.exceptions.ProxyError, requests.exceptions.InvalidURL, requests.exceptions.InvalidSchema):
            raise TwitchRoomError(route, "PROXY", "代理连接失败，请检查代理设置") from None
        except (requests.exceptions.SSLError, ssl.SSLError):
            raise TwitchRoomError(route, "TLS", "安全连接失败，请检查证书和系统时间") from None
        except requests.HTTPError as error:
            status = getattr(error.response, "status_code", None)
            if not isinstance(status, int) or not 100 <= status <= 599:
                status = "HTTP"
            if not attempt and status in (502, 503, 504):
                continue
            hint = {403: "请求被拒绝，请检查网络或代理", 407: "代理需要认证，请检查代理设置",
                    429: "请求过于频繁，请稍后重试"}.get(status, "频道请求失败，请稍后重试")
            raise TwitchRoomError(route, status, hint) from None
        except (requests.Timeout, requests.ConnectionError) as error:
            if not attempt:
                continue
            if isinstance(error, requests.Timeout):
                raise TwitchRoomError(route, "TIME", "频道查询超时，请检查网络或代理") from None
            raise TwitchRoomError(route, "NET", "连接失败，请检查网络或代理") from None
        except requests.RequestException:
            raise TwitchRoomError(route, "REQ", "频道请求失败，请检查网络或代理") from None


def _channel(payload, route):
    data = payload.get("data") if isinstance(payload, dict) else None
    user = data.get("user") if isinstance(data, dict) else None
    errors = payload.get("errors") if isinstance(payload, dict) else None
    # Partial results are usable only when failures are confined to optional fields.
    if errors:
        optional = [["user", "profileImageURL"], ["user", "lastBroadcast"], ["user", "lastBroadcast", "title"]]
        if isinstance(user, dict) and isinstance(user.get("stream"), dict):
            optional.append(["user", "stream", "previewImageURL"])
        if not isinstance(user, dict) or not isinstance(errors, list) or any(
                not isinstance(e, dict) or e.get("path") not in optional for e in errors):
            raise TwitchRoomError(route, "GQL", "接口查询出错，请稍后重试")
    if isinstance(data, dict) and "user" in data and user is None:
        raise TwitchRoomError(route, "USER", "频道不存在或不可访问，请核对频道名")
    if isinstance(user, dict) and "stream" in user:
        name, stream = user.get("displayName"), user["stream"]
        if isinstance(name, str) and name.strip():
            if stream is None:
                return user, False
            kind = stream.get("type") if isinstance(stream, dict) else None
            kind = kind.strip().lower() if isinstance(kind, str) else ""
            if kind in ("live", "rerun"):
                return user, kind == "live"
    raise TwitchRoomError(route, "DATA", "频道资料不完整，请稍后重试")


def _image(value):
    try:
        return image_url(value, ("jtvnw.net",))
    except ValueError:
        return ""


def room_info(platform, room_id):
    canonical = platform.normalize(room_id)
    payload, route = _query(canonical.split(":", 1)[1])
    user, live = _channel(payload, route)
    stream = user["stream"] or {}
    broadcast = user.get("lastBroadcast")
    title = broadcast.get("title") if isinstance(broadcast, dict) else None
    return api.RoomInfo(room_id=canonical, uname=user["displayName"],
        title=title if isinstance(title, str) else "Twitch 直播",
        live=live, platform=platform.kind,
        face=_image(user.get("profileImageURL")), cover_url=_image(stream.get("previewImageURL")),
        extra={"playback_mode": platform.playback_mode, "live_known": True})
