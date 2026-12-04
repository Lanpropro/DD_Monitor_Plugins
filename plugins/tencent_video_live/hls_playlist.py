"""Inspect HLS text already received by the guest player."""
from dataclasses import dataclass
import re
from urllib.parse import urljoin, urlsplit


@dataclass(frozen=True)
class Playlist:
    kind: str
    end_sequence: int | None = None  # Exclusive, in full media segments.
    variants: tuple[str, ...] = ()
    variant_sizes: tuple[tuple[str, int], ...] = ()
    external_renditions: bool = False


def parse_playlist(text, url):
    lines = [line.strip() for line in text.lstrip('\ufeff').splitlines() if line.strip()]
    unknown = Playlist('unknown')
    if not lines or lines[0] != '#EXTM3U':
        return unknown
    if '#EXT-X-ENDLIST' in lines or '#EXT-X-PLAYLIST-TYPE:VOD' in lines:
        return Playlist('ended')

    sequence = None
    segments = 0
    variants = []
    sizes = []
    variant_size = 0
    external_renditions = False
    master = False
    pending = None
    for line in lines[1:]:
        if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
            value = line.partition(':')[2]
            if sequence is not None or master or pending or segments or not re.fullmatch(r'[0-9]{1,20}', value):
                return unknown
            sequence = int(value)
        elif line.startswith('#EXT-X-SKIP:'):
            # Delta updates omit earlier segment entries; their count cannot be read from EXTINF.
            return unknown
        elif line.startswith('#EXTINF:'):
            if pending or master or not re.fullmatch(r'#EXTINF:[0-9]+(?:\.[0-9]+)?(?:,.*)?', line):
                return unknown
            pending = 'segment'
        elif line.startswith('#EXT-X-MEDIA:'):
            attributes = dict(re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.partition(':')[2]))
            if attributes.get('TYPE') in ('AUDIO', 'SUBTITLES', 'VIDEO') and attributes.get('URI'):
                external_renditions = True
        elif line.startswith('#EXT-X-STREAM-INF:'):
            if pending or segments or sequence is not None:
                return unknown
            master = True
            pending = 'variant'
            attributes = dict(re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.partition(':')[2]))
            size = re.fullmatch(r'(\d{1,5})x(\d{1,5})', attributes.get('RESOLUTION', ''))
            variant_size = min(map(int, size.groups())) if size else 0
        elif not line.startswith('#'):
            if pending == 'segment':
                segments += 1
            elif pending == 'variant':
                try:
                    variant = urljoin(url, line)
                    parts = urlsplit(variant)
                    if parts.scheme == 'https' and parts.hostname and parts.username is None and parts.password is None:
                        variants.append(variant)
                        sizes.append((variant, variant_size))
                except ValueError:
                    return unknown
            else:
                return unknown
            pending = None
    if pending:
        return unknown
    if variants:
        return Playlist('master', variants=tuple(dict.fromkeys(variants)), variant_sizes=tuple(dict.fromkeys(sizes)),
                        external_renditions=external_renditions)
    if segments:
        return Playlist('media', end_sequence=(sequence or 0) + segments)
    return unknown
