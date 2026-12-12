"""Audio/video pairing and time edits for the free-track project format."""
from .project_track_state import track_key

TIMING = ('at', 'in', 'duration', 'speed')


def _range(item):
    return (item['source'], *(item[key] for key in TIMING))


def pair_layers(first, second):
    first['av_link'], second['av_link'] = second['id'], first['id']


def migrate_links(project):
    # Missing keys are old projects. An empty link is an explicit independent edit.
    groups = {}
    for item in project['layers']:
        if item['kind'] in ('video', 'audio') and 'av_link' not in item:
            item['av_link'] = ''
            groups.setdefault(_range(item), []).append(item)
    for rows in groups.values():
        if len(rows) == 2 and rows[0]['kind'] != rows[1]['kind']:
            pair_layers(*rows)


def set_project_linking(project, enabled):
    """Explicitly pair matching clips or release all pairs, including the insertion default."""
    project['link_new_media'] = enabled
    for row in project['layers']:
        if row['kind'] in ('video', 'audio'):
            if enabled:
                row.pop('av_link', None)
            else:
                row['av_link'] = ''
    if enabled:
        migrate_links(project)


def _partner(rows, item):
    link = item.get('av_link')
    other = rows.get(link) if isinstance(link, str) and link else None
    if (other and other.get('av_link') == item['id']
            and {item['kind'], other['kind']} == {'audio', 'video'} and _range(other) == _range(item)):
        return other


def linked_partner(project, item_id):
    rows = {row['id']: row for row in project['layers']}
    if item_id in rows:
        return _partner(rows, rows[item_id])


def _candidate(project, item_id):
    item = next((row for row in project['layers'] if row['id'] == item_id), None)
    if item and item['kind'] in ('video', 'audio') and 'at' in item and not item.get('av_link'):
        matches = [row for row in project['layers'] if row['kind'] in ('video', 'audio')
                   and not row.get('av_link') and _range(row) == _range(item)]
        if len(matches) == 2 and matches[0]['kind'] != matches[1]['kind']:
            return matches


def can_link(project, item_id):
    return bool(linked_partner(project, item_id) or _candidate(project, item_id))


def set_linked(project, item_id, enabled):
    other = linked_partner(project, item_id)
    if enabled and not other:
        pair = _candidate(project, item_id)
        if not pair:
            raise ValueError('请选择同一来源且时间完全一致的音画片段。')
        pair_layers(*pair)
    elif other and not enabled:
        item = next(row for row in project['layers'] if row['id'] == item_id)
        item['av_link'] = other['av_link'] = ''


def update_layer(project, item_id, values):
    item = next(row for row in project['layers'] if row['id'] == item_id)
    other = linked_partner(project, item_id)
    draft = dict(item, **values)
    edits = [(item, draft)]
    if other and _range(draft) != _range(item):
        edits.append((other, dict(other, **{key: draft[key] for key in TIMING})))
    for original, edit in edits:
        if any(row is not original and track_key(row) == track_key(edit)
               and edit['at'] < row['at'] + row['duration'] - 1e-6
               and row['at'] < edit['at'] + edit['duration'] - 1e-6 for row in project['layers']):
            raise ValueError('目标轨道的这段时间已有片段。')
    for original, edit in edits:
        for key in ('fade_in', 'fade_out'):
            edit[key] = min(edit[key], edit['duration'])
        original.update(edit)


def prepare_removal(project, ids, close_gap):
    rows = {row['id']: row for row in project['layers']}
    removed = set(ids)
    for item_id in ids:
        if item_id in rows and (other := _partner(rows, rows[item_id])):
            removed.add(other['id'])
    if not close_gap:
        return removed

    # Close only the removed spans on each selected track, retaining existing gaps.
    shifts, totals = {}, {}
    for row in sorted(rows.values(), key=lambda item: item['at']):
        track = track_key(row)
        if row['id'] in removed:
            totals[track] = totals.get(track, 0) + row['duration']
        else:
            shifts[row['id']] = totals.get(track, 0)
    for item_id, shift in shifts.items():
        other = _partner(rows, rows[item_id])
        if other:
            if abs(shifts[other['id']] - shift) > 1e-6:
                raise ValueError('闭合空隙会使后续音画错位，请先解除联动或使用普通删除。')
            shifts[other['id']] = shift  # Keep both sides identical despite floating-point summation.
    for item_id, shift in shifts.items():
        if shift:
            rows[item_id]['at'] = max(0, rows[item_id]['at'] - shift)
    return removed
