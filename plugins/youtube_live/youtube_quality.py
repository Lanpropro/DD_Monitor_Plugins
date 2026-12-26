"""Independent YouTube adaptive formats and HLS fallback quality mapping."""
import re
import zlib

from .youtube_adaptive import media_url
from .youtube_tools import YouTubeMediaError


def _quality_id(label):
    return 5000000 + (zlib.crc32(label.encode()) & 0xFFFFFF)


def quality_formats(info):
    formats = []
    for item in info.get('formats', []):
        if not isinstance(item, dict):
            continue
        try:
            media_url(item.get('url'))
        except (ValueError, TypeError, YouTubeMediaError):
            continue
        if item.get('protocol') in ('https', 'http_dash_segments', 'http_dash_segments_generator'):
            formats.append(item)
    audio = sorted((f for f in formats if f.get('vcodec') == 'none'
                    and re.match(r'^(mp4a|aac)', str(f.get('acodec')))),
                   key=lambda f: (f.get('format_id') == '140', f.get('tbr') or 0), reverse=True)
    if not audio:
        return []
    options, seen = [], set()
    videos = [f for f in formats if f.get('acodec') == 'none'
              and re.match(r'^(vp0?9|avc1|avc3)(\.|$)', str(f.get('vcodec')))
              and isinstance(f.get('height'), (int, float)) and f['height'] > 0]
    videos.sort(key=lambda f: (f['height'], f.get('fps') or 0,
        str(f.get('vcodec')).startswith('avc' if f['height'] <= 1080 else 'vp'),
        f.get('tbr') or 0), reverse=True)
    for video in videos:
        height, fps = int(video['height']), video.get('fps') or 0
        key = f'{height}p' + (f'{fps:g}' if fps > 30 else '')
        if key in seen:
            continue
        seen.add(key)
        options.append({'qn': _quality_id(key),
            'desc': key + ' · ' + str(video['vcodec']).split('.')[0].upper(), 'label': key,
            'bandwidth': int(((video.get('tbr') or 0) + (audio[0].get('tbr') or 128)) * 1000),
            'video': video['url'], 'audio': audio[0]['url'],
            'duration': max(.5, min(10, video.get('target_duration') or 2))})
    if options:
        options[0]['qn'] = 10000
    return options


def fallback_quality(known, options, selected_qn):
    """Return the actual quality ID and catalogue without modifying cached metadata."""
    if not any('video' in item for item in known):
        return selected_qn, options
    selected = next((item for item in options if item['qn'] == selected_qn), None)
    if selected is None:
        raise YouTubeMediaError('YouTube 回退未返回实际画质信息')
    label = selected['label']
    actual = next((item['qn'] for item in known if item['label'] == label), None)
    if actual is not None:
        return actual, known
    actual = _quality_id(label)
    return actual, [*known, dict(selected, qn=actual)]
