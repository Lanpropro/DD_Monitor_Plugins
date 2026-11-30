"""Align live marker timestamps and import them into editable material markers."""
import json
from pathlib import Path


def write_marker_times(archive, timestamps):
    path = archive / 'live-markers.json'
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(timestamps), encoding='utf-8')
    temporary.replace(path)


def align_markers(timestamps, segments, started_at, *, complete=True):
    duration = 0.
    spans = []
    for segment in segments:
        length = segment['duration']
        start = segment.get('wall_start', started_at + duration)
        spans.append((start, length, duration))
        duration += length
    markers = []
    for index, timestamp in enumerate(timestamps, 1):
        # Gaps have no video. Use the start of the next playable segment, or the archive end.
        position = next((offset + max(0., timestamp - start) for start, length, offset in spans
                         if timestamp <= start + length), duration if complete else None)
        if position is None:
            break  # The segment containing this click has not been sealed yet.
        markers.append({'time': round(position, 3), 'title': f'直播标记 {index}'})
    return markers


def recover_recorded_markers(entry):
    if entry.get('complete') or not entry.get('segments'):
        return
    path = Path(entry['path']).with_name('live-markers.json')
    try:
        timestamps = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(timestamps, list) and all(type(value) in (int, float) for value in timestamps):
            recorded = align_markers(timestamps, entry['segments'], entry['created_at'], complete=False)
            if len(recorded) > len(entry.get('recorded_markers', ())):
                entry['recorded_markers'] = recorded
    except (OSError, ValueError):
        pass  # An unavailable sidecar must not hide the media or its saved markers.


def import_recorded_markers(entry):
    markers = entry.pop('recorded_markers', ())
    imported = entry.get('recorded_markers_count', len(markers) if entry.get('recorded_markers_imported') else 0)
    if len(markers) <= imported:
        return False
    entry.setdefault('markers', []).extend(markers[imported:])
    entry['markers'].sort(key=lambda marker: marker['time'])
    entry['recorded_markers_imported'] = True
    entry['recorded_markers_count'] = len(markers)
    return True
