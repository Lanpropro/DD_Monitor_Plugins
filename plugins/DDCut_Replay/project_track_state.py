"""Non-destructive visibility, mute and edit protection for project tracks."""

def track_key(item):
    lane = 'audio' if item['kind'] == 'audio' else 'visual'
    return f"{lane}:{item['track']}"


def toggle_track(data, lane, number, setting):
    key = f'{lane}:{number}'
    states = data.setdefault('track_states', {})
    flags = states.setdefault(key, {})
    if flags.get(setting):
        del flags[setting]
        if not flags:
            del states[key]
        if not states:
            del data['track_states']
    else:
        flags[setting] = True


def validate_tracks(data):
    states = data.get('track_states', {})
    if not isinstance(states, dict):
        raise ValueError('轨道设置无效')
    for key, flags in states.items():
        lane, _, number = key.partition(':')
        if (lane not in ('audio', 'visual') or not number.isascii() or not number.isdecimal()
                or not 1 <= int(number) <= 999 or not isinstance(flags, dict)
                or flags.keys() - {'locked', 'muted' if lane == 'audio' else 'hidden'}
                or any(type(value) is not bool for value in flags.values())):
            raise ValueError('轨道设置无效')


def protect_locked(before, after):
    locked = {key for key, flags in before.get('track_states', {}).items() if flags.get('locked')}
    if locked:
        def contents(project):
            return {item['id']: item for item in project['layers'] if track_key(item) in locked}
        if contents(before) != contents(after):
            raise ValueError('轨道已锁定，请先解锁后再编辑。')


def enabled_layers(project, draft=None):
    """Filter rendering only. Duration and editable blocks still use all layers."""
    from .project import placed_layers
    states = project.get('track_states', {})
    return [(item, start, end) for item, start, end in placed_layers(project, draft)
            if not states.get(track_key(item), {}).get('muted' if item['kind'] == 'audio' else 'hidden')]
