"""Google OAuth profile and YouTube Data API subscription pages."""
import re

from ddm import plugins as api
from .public_http import image_url


def account_info(platform, session, cancelled):
    if cancelled():
        return {}
    with session.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=(4, 8)) as response:
        if response.status_code == 401:
            raise RuntimeError("Google 登录已过期，请重新授权")
        response.raise_for_status()
        user = response.json()
    uid = str(user.get("sub") or "")
    if not uid or not user.get("name"):
        raise RuntimeError("Google 未返回有效用户身份，请重新授权")
    return {"uid": uid, "uname": user["name"],
            "face": image_url(user.get("picture"), platform.image_hosts)}


def follow_rooms(platform, session, cancelled):
    rooms, cursors = {}, set()
    params = {"part": "snippet", "mine": "true", "maxResults": 50}
    while not cancelled():
        with session.get("https://www.googleapis.com/youtube/v3/subscriptions", params=params,
                timeout=(4, 8)) as response:
            if response.status_code in (401, 403):
                from .youtube_account_errors import subscription_error
                raise RuntimeError(subscription_error(response))
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload.get("items"), list):
            raise RuntimeError("YouTube 订阅列表响应异常，请稍后重试")
        for item in payload["items"]:
            if cancelled():
                return []
            snippet = item.get("snippet") or {}
            channel = snippet.get("resourceId", {}).get("channelId", "")
            if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
                raise RuntimeError("YouTube 订阅缺少有效频道 ID，请稍后重试")
            rid = platform.normalize("youtube:" + channel)
            images = snippet.get("thumbnails") or {}
            face = next((url for key in ("high", "medium", "default") if (
                url := image_url((images.get(key) or {}).get("url"), platform.image_hosts))), "")
            rooms[rid] = api.RoomInfo(room_id=rid, platform=platform.kind,
                uname=snippet.get("title") or channel, face=face,
                extra={"live_known": False, "playback_mode": "stream"}).as_dict()
        cursor = payload.get("nextPageToken")
        if not cursor:
            return list(rooms.values())
        if not isinstance(cursor, str) or cursor in cursors:
            raise RuntimeError("YouTube 订阅分页没有前进，请稍后重试")
        cursors.add(cursor)
        params["pageToken"] = cursor
    return []
