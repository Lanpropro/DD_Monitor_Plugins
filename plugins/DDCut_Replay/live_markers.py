"""Align live marker timestamps and import them into editable material markers."""


def align_markers(timestamps, segments, started_at):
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
                         if timestamp <= start + length), duration)
        markers.append({'time': round(position, 3), 'title': f'直播标记 {index}'})
    return markers


def import_recorded_markers(entry):
    markers = entry.pop('recorded_markers', ())
    if markers and not entry.get('recorded_markers_imported'):
        entry.setdefault('markers', []).extend(markers)
        entry['markers'].sort(key=lambda marker: marker['time'])
        entry['recorded_markers_imported'] = True
        return True
    return False
