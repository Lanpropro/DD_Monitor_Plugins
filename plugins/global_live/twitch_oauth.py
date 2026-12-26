"""Twitch OAuth identity validation and Helix follow pagination."""
import re

from ddm import plugins as api
from .public_http import image_url


def authorization(session):
    token = next((cookie.value for cookie in session.cookies if cookie.name == "auth-token"
                  and (cookie.domain.lstrip(".") == "twitch.tv"
                       or cookie.domain.lstrip(".").endswith(".twitch.tv"))), "")
    if not token:
        raise RuntimeError("Twitch 未登录，请在官方页面完成登录")
    with session.get("https://id.twitch.tv/oauth2/validate",
            headers={"Authorization": "OAuth " + token}, timeout=(4, 8)) as response:
        if response.status_code == 401:
            raise RuntimeError("Twitch 登录已过期，请在官方页面重新登录")
        response.raise_for_status()
        identity = response.json()
    uid = str(identity.get("user_id") or "")
    client = identity.get("client_id")
    expected = getattr(session, "ddm_oauth_client_id", "")
    if expected and client != expected:
        raise RuntimeError("Twitch 授权客户端不匹配，请重新授权")
    if not uid.isdigit() or int(uid) <= 0 or not client or not identity.get("login"):
        raise RuntimeError("Twitch 未返回有效用户账号，请重新登录")
    return identity, token


def account_info(platform, session, cancelled) -> dict:
    if cancelled():
        return {}
    identity, token = platform._authorization(session)
    uid, client = str(identity["user_id"]), identity["client_id"]
    if cancelled():
        return {}
    with session.get("https://api.twitch.tv/helix/users", params={"id": uid},
            headers={"Authorization": "Bearer " + token, "Client-ID": client},
            timeout=(4, 8)) as response:
        if response.status_code == 401:
            raise RuntimeError("Twitch 登录已过期，请在官方页面重新登录")
        response.raise_for_status()
        users = response.json().get("data", [])
    if len(users) != 1 or str(users[0].get("id")) != uid:
        raise RuntimeError("Twitch 账号信息不匹配，请重新登录")
    user = users[0]
    return {"uid": uid, "uname": user.get("display_name") or identity["login"],
            "face": image_url(user.get("profile_image_url"), ("jtvnw.net",))}


def follow_rooms(platform, session, cancelled) -> list:
    if cancelled():
        return []
    identity, token = platform._authorization(session)
    if "user:read:follows" not in identity.get("scopes", []):
        raise RuntimeError("Twitch 账号已登录，但当前授权缺少 user:read:follows 权限，无法读取关注列表。"
                           "普通网页登录不保证包含此权限，需要另行接入 Twitch OAuth 授权。")
    rooms, seen, cursors = [], set(), set()
    cursor = ""
    while not cancelled():
        params = {"user_id": str(identity["user_id"]), "first": 100}
        if cursor:
            params["after"] = cursor
        with session.get("https://api.twitch.tv/helix/channels/followed", params=params,
                headers={"Authorization": "Bearer " + token, "Client-ID": identity["client_id"]},
                timeout=(4, 8)) as response:
            if response.status_code in (401, 403):
                raise RuntimeError("Twitch 关注读取未获授权，请重新授权 user:read:follows 权限")
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload.get("data"), list):
            raise RuntimeError("Twitch 关注列表返回异常，请稍后重试")
        for item in payload["data"]:
            login = str(item.get("broadcaster_login") or "")
            if not re.fullmatch(r"[A-Za-z0-9_]{1,25}", login):
                raise RuntimeError("Twitch 关注列表缺少有效频道名，请稍后重试")
            rid = platform.normalize("twitch:" + login)
            if rid not in seen:
                seen.add(rid)
                rooms.append(api.RoomInfo(room_id=rid, uname=item.get("broadcaster_name") or login,
                              platform=platform.kind, extra={"live_known": False,
                              "playback_mode": platform.playback_mode}).as_dict())
        cursor = payload.get("pagination", {}).get("cursor", "")
        if not cursor:
            return rooms
        if cursor in cursors:
            raise RuntimeError("Twitch 关注分页没有前进，请稍后重试")
        cursors.add(cursor)
    return []
