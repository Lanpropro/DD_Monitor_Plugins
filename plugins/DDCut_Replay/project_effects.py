"""Shared timing and colour transforms for video layers in the preview and export."""
TRANSITIONS = {'none': '无', 'black': '淡入黑场', 'white': '闪白'}
EFFECTS = {'none': '原画', 'mono': '黑白', 'sepia': '复古', 'cool': '冷调', 'warm': '暖调'}

# Each row maps RGB to one output channel. Interpolate from the identity at zero strength.
_COLOURS = {
    'mono': ((.299, .587, .114),) * 3,
    'sepia': ((.393, .769, .189), (.349, .686, .168), (.272, .534, .131)),
    'cool': ((.84, 0, 0), (0, 1, .03), (0, .08, 1.1)),
    'warm': ((1.1, .08, 0), (.03, 1, 0), (0, 0, .84)),
}


def validate_effects(item):
    for field, options in (('effect', EFFECTS), ('transition', TRANSITIONS)):
        if field in item and (item['kind'] != 'video' or not isinstance(item[field], str) or item[field] not in options):
            raise ValueError('画面特效或转场无效')
    for field, low, high in (('effect_strength', 0, 1), ('transition_duration', .1, 3)):
        if field in item and (item['kind'] != 'video' or type(item[field]) not in (int, float)
                              or not low <= item[field] <= high):
            raise ValueError('特效强度或转场时长超出范围')


def transition_map(layers):
    """A cut belongs to the outgoing clip. Gaps and track ends get a one-sided fade."""
    videos = [(item, start, end) for item, start, end in layers if item['kind'] == 'video']
    if not any(item.get('transition', 'none') != 'none' for item, _, _ in videos):
        return {}
    starts = {(item['track'], round(start, 6)): item for item, start, _ in videos}
    pending = {}
    for item, _, end in videos:
        colour = item.get('transition', 'none')
        if colour == 'none':
            continue
        span = item.get('transition_duration', .6)
        following = starts.get((item['track'], round(end, 6)))
        if following:
            span /= 2
            pending.setdefault(following['id'], []).append(('in', colour, span))
        pending.setdefault(item['id'], []).append(('out', colour, span))
    # Never overlap fades on a very short clip between two cuts.
    result = {}
    for item, _, _ in videos:
        if fades := pending.get(item['id']):
            scale = min(1, item['duration'] / sum(span for _, _, span in fades))
            result[item['id']] = [(direction, colour, span * scale) for direction, colour, span in fades]
    return result


def _matrix(item):
    matrix = _COLOURS.get(item.get('effect'))
    strength = item.get('effect_strength', 1)
    if matrix and strength:
        return [[value * strength + (1 - strength if i == j else 0)
                 for j, value in enumerate(row)] for i, row in enumerate(matrix)]


def effect_frame(video, item, elapsed, transitions, chat=None):
    """Never paint into a cached decoder frame, even if the playhead is stationary."""
    from PySide6.QtGui import QColor, QImage, QPainter
    matrix = _matrix(item)
    fade = None
    for direction, colour, span in transitions.get(item['id'], ()):
        distance = elapsed if direction == 'in' else item['duration'] - elapsed
        if distance < span:
            fade = QColor(colour)
            fade.setAlphaF(min(1, 1 - distance / span))
            break
    if not matrix and not fade and chat is None:
        return video
    image = video.convertToFormat(QImage.Format_RGBA8888) if matrix else QImage(video)
    if chat is not None:
        painter = QPainter(image)
        painter.drawImage(0, 0, chat)
        painter.end()
    if matrix:
        import numpy as np
        pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        transform = np.eye(4, dtype=np.float32)
        transform[:3, :3] = matrix
        adjusted = pixels @ transform.T
        np.clip(adjusted, 0, 255, out=pixels, casting='unsafe')
    if fade:
        painter = QPainter(image)
        painter.fillRect(image.rect(), fade)
        painter.end()
    return image


def effect_filters(item, transitions, elapsed, fps, offset):
    """Build filters operating in clip-local time, including exports starting mid-fade."""
    filters = []
    matrix = _matrix(item)
    if matrix:
        gains = [f'{a}{b}={value:.8f}' for a, row in zip('rgb', matrix) for b, value in zip('rgb', row)]
        filters.append('colorchannelmixer=' + ':'.join(gains))
    fades = transitions.get(item['id'])
    if fades:
        # Fade RGB only. Fading alpha as well would darken black transitions twice.
        filters += ['format=rgb24', 'setpts=PTS-STARTPTS', f'fps={fps}', 'settb=AVTB',
                    f'setpts=PTS-STARTPTS+round({elapsed:.6f}/TB)']
        for direction, colour, span in fades:
            start = 0 if direction == 'in' else item['duration'] - span
            filters.append(f'fade=t={direction}:st={start:.6f}:d={span:.6f}:c={colour}')
        filters += ['format=rgba', f'setpts=PTS-STARTPTS+round({offset:.6f}/TB)']
    return ''.join(f + ',' for f in filters)
