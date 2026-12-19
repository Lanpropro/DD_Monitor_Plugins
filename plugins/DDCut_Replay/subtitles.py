"""Source-anchored manual caption data and validation."""
import math
import re


def default_style():
    return dict(font='', size=48, spacing=0, weight=400, bold=False, italic=False, underline=False,
                fill=True, color='#ffffff', fill_opacity=100, stroke=True, outline_color='#000000', outline=2,
                background=False, background_color='#000000', background_opacity=67,
                shadow=False, shadow_color='#000000', shadow_opacity=48,
                margin=6, position='bottom', animation='none', animation_seconds=.25)


ASR_STYLE = dict(size=56, weight=800, bold=True, fill=True, color='#ffffff', fill_opacity=100,
                 stroke=True, outline_color='#000000', outline=4, background=False,
                 shadow=True, shadow_color='#000000', shadow_opacity=48)


def caption_style(project, cue=None):
    style = default_style()
    for values in (project.get('subtitle_style', {}), (cue or {}).get('style', {})):
        if not isinstance(values, dict):
            raise ValueError('字幕样式无效')
        style.update(values)
        if 'bold' in values and 'weight' not in values:
            style['weight'] = 700 if values['bold'] else 400
    return style


def set_style(project, changes, selected=None):
    """Apply only touched properties, retaining other local overrides and future project defaults."""
    if selected is None:
        project.setdefault('subtitle_style', {}).update(changes)
    for cue in project.get('subtitles', []):
        if selected is None:
            if 'style' in cue:
                cue['style'] = {key: value for key, value in cue['style'].items() if key not in changes}
                if not cue['style']:
                    del cue['style']
        elif cue['id'] in selected:
            cue['style'] = {**cue.get('style', {}), **changes}


def placed_cues(project):
    if project.get('free_tracks'):
        return [(cue, cue['start'], cue['end']) for cue in sorted(project.get('subtitles', []), key=lambda row: row['start'])]
    from .project import placed_clips
    clips = {clip['id']: (clip, offset) for clip, offset, _ in placed_clips(project)}
    result = []
    for cue in project.get('subtitles', []):
        if cue['anchor'] not in clips:
            continue
        clip, offset = clips[cue['anchor']]
        start, end = max(cue['start'], clip['start']), min(cue['end'], clip['end'])
        if end > start:
            speed = clip['speed']
            result.append((cue, offset+(start-clip['start'])/speed, offset+(end-clip['start'])/speed))
    return sorted(result, key=lambda row: (row[1], row[2]))


def anchor_cues(project, cues):
    from .project import identity, placed_clips
    if project.get('free_tracks'):
        from .project import duration
        end = duration(project)
        return [dict(cue, id=identity(), end=min(cue['end'], end)) for cue in cues
                if 0 <= cue['start'] < min(cue['end'], end)]
    rows = []
    for cue in cues:
        for clip, offset, stop in placed_clips(project):
            start, end = max(cue['start'], offset), min(cue['end'], stop)
            if end > start:
                rows.append(dict(id=identity(), anchor=clip['id'], start=clip['start']+(start-offset)*clip['speed'],
                                 end=clip['start']+(end-offset)*clip['speed'], text=cue['text']))
    return rows


def set_cue(project, identity, start, end, text):
    if not all(math.isfinite(value) for value in (start, end)) or not 0 <= start < end:
        raise ValueError('字幕出点必须晚于入点')
    rows = anchor_cues(project, [dict(start=start, end=end, text=text)])
    if not rows:
        raise ValueError('字幕必须位于工程时间轴范围内')
    if identity:
        rows[0]['id'] = identity
        old = next((cue for cue in project.get('subtitles', []) if cue['id'] == identity), None)
        if old and 'style' in old:
            for row in rows:
                row['style'] = dict(old['style'])
    project['subtitles'] = [cue for cue in project.get('subtitles', []) if cue['id'] != identity]+rows
    return rows[0]['id']


def validate_subtitles(project, anchors, ids):
    for cue in project.get('subtitles', []):
        if cue['id'] in ids or (not project.get('free_tracks') and cue.get('anchor') not in anchors) or not isinstance(cue['text'], str):
            raise ValueError('字幕引用无效')
        if not all(isinstance(cue[key], (int, float)) and math.isfinite(cue[key]) for key in ('start', 'end')) or not 0 <= cue['start'] < cue['end']:
            raise ValueError('字幕时间无效')
        ids.add(cue['id'])
        if 'style' in cue:
            validate_style(caption_style(project, cue))
    validate_style(caption_style(project))


def validate_style(style):
    if style['position'] not in ('top', 'middle', 'bottom') or not isinstance(style['font'], str):
        raise ValueError('字幕样式无效')
    if style['animation'] not in ('none', 'fade', 'slide', 'pop'):
        raise ValueError('字幕动画无效')
    if style['weight'] not in range(100, 901, 100):
        raise ValueError('字幕字重无效')
    if not all(isinstance(style[key], bool) for key in ('bold', 'italic', 'underline', 'fill', 'stroke', 'background', 'shadow')):
        raise ValueError('字幕样式开关无效')
    for key, low, high in [('size', 8, 200), ('outline', 0, 12), ('margin', 0, 40), ('spacing', -5, 40),
                           ('animation_seconds', .05, 2), ('background_opacity', 0, 100),
                           ('fill_opacity', 0, 100), ('shadow_opacity', 0, 100)]:
        if type(style[key]) not in (int, float) or not math.isfinite(style[key]) or not low <= style[key] <= high:
            raise ValueError('字幕样式超出范围：'+key)
    for key in ('color', 'outline_color', 'shadow_color', 'background_color'):
        if not isinstance(style[key], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', style[key]):
            raise ValueError('字幕颜色请使用#RRGGBB格式')
