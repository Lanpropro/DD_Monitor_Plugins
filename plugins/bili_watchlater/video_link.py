"""Parse a single Bilibili video reference. Only follow known short-link hosts."""
from dataclasses import dataclass
import re
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from .bili_api import BASE_HEADERS, video_stat

_VIDEO = re.compile(r'/video/(BV[A-Za-z0-9]{10})/?', re.I)
_SHORT = ('b23.tv', 'www.b23.tv')
_WEB = ('bilibili.com', 'www.bilibili.com', 'm.bilibili.com')


@dataclass(frozen=True)
class VideoLink:
    bvid: str = ''
    short: str = ''
    part: int | None = None
    seconds: int | None = None


def parse_link(text):
    """Pure recognition for drag-move, paste and the search box. No network."""
    if not isinstance(text, str) or len(text) > 8192:
        return None
    text = text.strip()
    if re.fullmatch(r'BV[A-Za-z0-9]{10}', text, re.I):
        return VideoLink('BV' + text[2:])
    urls = re.findall(r'https?://[^\s<>"\'【】“”‘’]+', text, re.I)
    if len(urls) > 1:
        return None
    url = urls[0].rstrip('.,;:!?)]}，。；：！？、）') if urls else 'https://' + text
    try:
        u = urlsplit(url)
        if u.scheme not in ('http', 'https') or u.netloc.lower() != u.hostname:
            return None
        query = parse_qs(u.query, keep_blank_values=True, max_num_fields=100)
    except ValueError:
        return None
    for name in ('p', 't'):
        if name in query and (len(query[name]) != 1 or not re.fullmatch('[0-9]{1,9}', query[name][0])):
            return None
    part = int(query['p'][0]) - 1 if 'p' in query else None
    seconds = int(query['t'][0]) if 't' in query else None
    if part is not None and part < 0:
        return None
    if u.hostname in _SHORT and re.fullmatch(r'/[a-zA-Z0-9]+/?', u.path):
        return VideoLink(short='https://b23.tv' + u.path, part=part, seconds=seconds)
    match = _VIDEO.fullmatch(u.path) if u.hostname in _WEB else None
    if match:
        return VideoLink('BV' + match[1][2:], part=part, seconds=seconds)
    return None


def resolve_link(link):
    """Run off the UI thread. Return a live redirect to the host without fetching it."""
    for _ in range(3):
        if not link.short:
            break
        with requests.get(link.short, headers=dict(BASE_HEADERS), allow_redirects=False,
                          stream=True, timeout=(3, 5)) as response:
            if response.status_code not in (301, 302, 303, 307, 308):
                raise ValueError
            url = urljoin(link.short, response.headers.get('Location', ''))
        u = urlsplit(url)
        if u.scheme in ('https', 'http') and (
                (u.netloc == 'live.bilibili.com' and re.fullmatch(r'/(?:blanc/)?[0-9]+/?', u.path))
                or (u.netloc == 'space.bilibili.com' and re.fullmatch(r'/[0-9]+/?', u.path))):
            return url, None, None
        if u.netloc.lower() not in _SHORT + _WEB:
            raise ValueError
        target = parse_link(url)
        if target is None or target.short == link.short:
            raise ValueError
        link = VideoLink(target.bvid, target.short,
                         target.part if link.part is None else link.part,
                         target.seconds if link.seconds is None else link.seconds)
    if not link.bvid:
        raise ValueError
    item = video_stat(link.bvid, with_view=True).item
    if item is None or item.bvid != link.bvid or item.aid <= 0:
        raise ValueError
    if link.part is None and link.seconds is None:
        return item, None, None
    part, start = link.part or 0, link.seconds or 0
    if part >= item.parts:
        raise IndexError
    duration = item.pages[part].duration if part < len(item.pages) else item.duration
    if duration and start >= duration:
        raise IndexError
    return item, part, start
