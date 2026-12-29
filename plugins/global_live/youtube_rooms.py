"""YouTube video links, channel handles and public live metadata."""
import re
from urllib.parse import parse_qs, quote, unquote

from ddm import plugins as api
from ddm.global_danmaku import renderers
from ddm.live_danmaku import USER_AGENT
from .public_http import official_url, public_request, thumbnail
from .youtube_accounts import page_objects


def normalize(room_id, hosts):
    text = str(room_id or "").strip()
    raw = text[8:] if text.startswith("youtube:") else text
    if "://" in raw:
        parts = official_url(raw, hosts)
        path = unquote(parts.path).strip("/").split("/")
        if parts.hostname == "youtu.be" and len(path) == 1:
            raw = path[0]
        elif path == ["watch"]:
            values = parse_qs(parts.query).get("v", [])
            raw = values[0] if len(values) == 1 else ""
        elif len(path) == 2 and path[0] in ("live", "embed", "shorts") and re.fullmatch(r"[A-Za-z0-9_-]{11}", path[1]):
            raw = path[1]
        elif path[0] == "channel" and len(path) in (2, 3) and re.fullmatch(r"UC[A-Za-z0-9_-]{22}", path[1]) and (
                len(path) == 2 or path[2] in ("live", "streams")):
            raw = path[1]
        elif path[0].startswith("@") and (len(path) == 1 or (len(path) == 2 and path[1] in ("live", "streams"))):
            raw = path[0]
        else:
            raw = ""
    valid = re.fullmatch(r"[A-Za-z0-9_-]{11}|UC[A-Za-z0-9_-]{22}", raw)
    handle = raw.startswith("@") and 2 <= len(raw) <= 101 and not re.search(r"[\s/:?#%\\]", raw)
    if not valid and not handle:
        raise ValueError("请使用 YouTube 直播视频、@频道或 /channel/ 频道链接")
    return "youtube:" + raw


def room_url(platform, room_id):
    raw = platform.normalize(room_id).split(":", 1)[1]
    if raw.startswith("@"):
        return platform.origin + quote(raw, safe="@") + "/live"
    if raw.startswith("UC") and len(raw) == 24:
        return platform.origin + "channel/" + raw + "/live"
    return platform.origin + "watch?v=" + raw


class RoomPageError(RuntimeError):
    @property
    def user_message(self):
        return str(self)


def _page_data(page, name):
    pattern = rf"""(?:\b{name}|window\[\s*['"]{name}['"]\s*\])\s*="""
    return next((value for value in page_objects(page, pattern) if value), {})


def _title(renderer):
    title = renderer.get("title") or {}
    return title.get("simpleText") or "".join(run.get("text", "") for run in title.get("runs", []))


def _channel_id(owner):
    endpoint = owner.get("navigationEndpoint") or {}
    return (endpoint.get("browseEndpoint") or {}).get("browseId")


def _public_live_details(data, raw):
    # Some public watch pages show the live title and owner even when the player
    # requires sign-in. Never take them from related videos or recommendations.
    video = data.get("currentVideoEndpoint", {}).get("watchEndpoint", {}).get("videoId")
    if not isinstance(video, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return {}
    watch = data.get("contents", {}).get("twoColumnWatchNextResults", {})
    rows = watch.get("results", {}).get("results", {}).get("contents", [])
    primary = next((row["videoPrimaryInfoRenderer"] for row in rows if "videoPrimaryInfoRenderer" in row), {})
    views = primary.get("viewCount", {}).get("videoViewCountRenderer", {})
    if views.get("isLive") is not True:
        return {}
    secondary = next((row["videoSecondaryInfoRenderer"] for row in rows if "videoSecondaryInfoRenderer" in row), {})
    owner = secondary.get("owner", {}).get("videoOwnerRenderer", {})
    channel = _channel_id(owner)
    if not isinstance(channel, str) or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
        return {}
    if not raw.startswith("@") and raw not in (video, channel):
        raise RoomPageError("YouTube 直播信息获取失败，页面与输入的链接不匹配")
    title, author = _title(primary), _title(owner)
    if title and author:
        # YouTube sets isLive for the audience counter in waiting rooms as well.
        counts = views.get("viewCount", {})
        count = counts.get("simpleText") or "".join(run.get("text", "") for run in counts.get("runs", []))
        waiting = count.strip().casefold().endswith("waiting")
        return {"videoId": video, "channelId": channel, "title": title, "author": author,
                "isLiveContent": True, "isUpcoming": waiting, "isLive": not waiting}
    return {}


def _artwork(value, hosts):
    try:
        return thumbnail(value or {}, hosts)
    except (AttributeError, TypeError, ValueError):
        return ""  # Optional artwork must not prevent adding a known broadcast.


def _watch_is_premiere(data):
    overlay = data.get("playerOverlays", {}).get("playerOverlayRenderer", {})
    if overlay.get("liveIndicatorText", {}).get("simpleText") == "Premiere":
        return True
    watch = data.get("contents", {}).get("twoColumnWatchNextResults", {})
    for row in watch.get("results", {}).get("results", {}).get("contents", []):
        date = row.get("videoPrimaryInfoRenderer", {}).get("dateText", {})
        if date.get("simpleText", "").startswith("Premiere in progress"):
            return True
    return False


def _channel_premiere(data, raw):
    """Only the channel's own selected Videos grid, never recommendations or scheduled cards."""
    channel = data.get("metadata", {}).get("channelMetadataRenderer", {})
    if raw.startswith("@"):
        if unquote(channel.get("vanityChannelUrl", "")).rstrip("/").split("/")[-1].casefold() != raw.casefold():
            return None
    elif channel.get("externalId") != raw:
        return None
    tabs = data.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
    for entry in tabs:
        tab = entry.get("tabRenderer", {})
        endpoint = tab.get("endpoint", {}).get("commandMetadata", {}).get("webCommandMetadata", {})
        if tab.get("selected") is not True or not endpoint.get("url", "").rstrip("/").endswith("/videos"):
            continue
        for row in tab.get("content", {}).get("richGridRenderer", {}).get("contents", []):
            card = row.get("richItemRenderer", {}).get("content", {}).get("lockupViewModel", {})
            video = card.get("contentId")
            if card.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO" or not isinstance(video, str) or not re.fullmatch(
                    r"[A-Za-z0-9_-]{11}", video):
                continue
            actions = card.get("rendererContext", {}).get("commandContext", {}).get("onTap", {})
            if actions.get("innertubeCommand", {}).get("watchEndpoint", {}).get("videoId") != video:
                continue
            thumbnail_view = card.get("contentImage", {}).get("thumbnailViewModel", {})
            badges = (item.get("thumbnailBadgeViewModel", {}) for overlay in thumbnail_view.get("overlays", [])
                      for item in overlay.get("thumbnailBottomOverlayViewModel", {}).get("badges", []))
            if not any(b.get("badgeStyle") == "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE" and b.get("text") == "PREMIERE"
                       for b in badges):
                continue
            title = card.get("metadata", {}).get("lockupMetadataViewModel", {}).get("title", {}).get("content")
            if isinstance(title, str) and title.strip():
                images = thumbnail_view.get("image", {}).get("sources", [])
                return video, title, _artwork({"thumbnails": images}, ("ytimg.com",))
    return None


def _get_page(url):
    with public_request("get", url, params={"hl": "en"}, headers={"User-Agent": USER_AGENT}, timeout=(4, 8)) as response:
        return response.text


def room_info(platform, room_id):
    canonical = platform.normalize(room_id)
    raw = canonical.split(":", 1)[1]
    # Always poll /live, even if playback was redirected to a premiere on the last refresh.
    url = room_url(platform, canonical)
    page = _get_page(url)
    try:
        room = _watch_info(platform, canonical, raw, page)
        if url.endswith("/live"):
            premiere = None
            if not room.live:
                videos = _get_page(url.removesuffix("/live") + "/videos")
                premiere = _channel_premiere(_page_data(videos, "ytInitialData"), raw)
            if premiere:
                video, room.title, room.cover_url = premiere
                room.live = True
                room.extra["is_premiere"] = True
                platform._premieres[canonical] = "youtube:" + video
            else:
                platform._premieres.pop(canonical, None)
        return room
    except (AttributeError, ValueError, KeyError, TypeError) as error:
        raise RoomPageError("YouTube 直播信息获取失败，页面资料格式异常") from error


def _watch_info(platform, canonical, raw, page):
    player = _page_data(page, "ytInitialPlayerResponse")
    data = _page_data(page, "ytInitialData")
    offline = player.get("playabilityStatus", {}).get("status") == "LIVE_STREAM_OFFLINE"
    details = player.get("videoDetails") or _public_live_details(data, raw)
    if not details:
        channel = next(renderers(data, "channelMetadataRenderer"), {})
        if channel.get("title") and (raw.startswith("@") or len(raw) == 24):
            return api.RoomInfo(room_id=canonical, uname=channel["title"], platform=platform.kind,
                face=_artwork(channel.get("avatar"), platform.image_hosts),
                extra={"playback_mode": platform.playback_mode, "live_known": True})
        if player.get("playabilityStatus", {}).get("status") == "LOGIN_REQUIRED":
            raise RoomPageError("YouTube 要求登录，公开页面没有足够的直播资料")
        raise RoomPageError("YouTube 直播信息获取失败，页面未提供可识别的直播资料")
    if not raw.startswith("@") and len(raw) == 11 and details.get("videoId") not in (None, raw):
        raise RoomPageError("YouTube 直播信息获取失败，页面与输入的链接不匹配")
    broadcast = player.get("microformat", {}).get("playerMicroformatRenderer", {}).get("liveBroadcastDetails", {})
    if raw.startswith("UC") and len(raw) == 24 and details.get("channelId") not in (None, raw):
        raise RoomPageError("YouTube 直播信息获取失败，页面与输入的链接不匹配")
    live = (not offline and not details.get("isUpcoming") and not broadcast.get("endTimestamp")
            and bool(details.get("isLive") or broadcast.get("isLiveNow")))
    if details.get("isLiveContent") is False or not (
            details.get("isLiveContent") or live or offline or broadcast.get("startTimestamp")):
        raise RoomPageError("YouTube 直播信息获取失败，此链接不是直播视频")
    owner = next((item for item in renderers(data, "videoOwnerRenderer")
                  if details.get("channelId") and _channel_id(item) == details["channelId"]), {})
    return api.RoomInfo(room_id=canonical, uname=details["author"], title=details["title"],
        live=live, platform=platform.kind,
        face=_artwork(owner.get("thumbnail"), platform.image_hosts),
        cover_url=_artwork(details.get("thumbnail"), platform.image_hosts),
        extra={"playback_mode": platform.playback_mode, "live_known": True,
               "is_premiere": live and _watch_is_premiere(data)})
