"""Fixed public event-feed routes from the CCTV sports schedule."""
import re
from urllib.parse import parse_qs, urlsplit

from .playlist import Channel, http_url


# https://sports.cctv.com/epg/?channel=tiyuip
CLEAR_FEEDS = (*range(1, 16), *range(19, 29))
OLYMPIC_FEEDS = (1, 2, 3, 8, 9, 10)
SPORTS_PAGE = re.compile(r'/live/waicai([1-9][0-9]?)/index\.shtml')
OLYMPIC_CHANNEL = re.compile(r'tiyuip([1-9][0-9]?)')
CLEAR_FEED_PREFIX = 'm3u:preset:cctv-sports-live-'

CLEAR_PRESETS = {
    f'{CLEAR_FEED_PREFIX}{number}': Channel(
        f'https://sportswbcdks.v.kcdnvip.com/sportswbcd/cdrmtiyuip{number}_1/index.m3u8',
        f'央视清流 {number} 路', '央视清流')
    for number in CLEAR_FEEDS
}
CLEAR_PAGES = {
    f'{CLEAR_FEED_PREFIX}{number}': (
        f'https://www.olympicchannelchina.cn/live/index.shtml?channelid=tiyuip{number}'
        if number in OLYMPIC_FEEDS
        else f'https://sports.cctv.com/live/waicai{number}/index.shtml')
    for number in CLEAR_FEEDS
}


def room_id_for_cctv_page(value):
    if not http_url(value):
        return ''
    parts = urlsplit(value)
    match = None
    if parts.netloc.lower() == 'sports.cctv.com':
        match = SPORTS_PAGE.fullmatch(parts.path)
    elif (parts.netloc.lower() == 'www.olympicchannelchina.cn'
          and parts.path == '/live/index.shtml'):
        channels = parse_qs(parts.query, keep_blank_values=True).get('channelid', ())
        if len(channels) == 1:
            match = OLYMPIC_CHANNEL.fullmatch(channels[0])
    if match:
        room_id = f'{CLEAR_FEED_PREFIX}{match[1]}'
        if room_id in CLEAR_PRESETS:
            return room_id
    return ''
