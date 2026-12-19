"""Local chat density analysis; no network or model calls."""
import math
from bisect import bisect_left
from .chat import ChatReader, align_events

WINDOW = 30
STEP = 5
SC_DEFAULT_WEIGHTS = (3.0, 1.0)


def sc_weights(preferences):
    if not preferences.get('highlight_sc_enabled', True):
        return (0, 0)
    return tuple(preferences.get(key, default) for key, default in
                 zip(('highlight_sc_count', 'highlight_sc_amount'), SC_DEFAULT_WEIGHTS))


def media_records(records, segments):
    """Map receive times through HLS program dates, excluding reconnect gaps."""
    return [(row['time'], row.get('text', '')) for row in align_events(records, segments) if row['kind'] == 'danmaku']


def detect_peaks(records, duration, percent=80, keywords=(), *, super_chats=(), weights=(0, 0)):
    """30-second windows every 5 seconds; merge expanded above-threshold runs."""
    words = [word.casefold() for word in keywords if word]
    def matches(stamp, text):
        return 0 <= stamp < duration and (not words or any(word in text.casefold() for word in words))

    matched = [(stamp, text) for stamp, text in records if matches(stamp, text)]
    paid = [(stamp, text, amount) for stamp, text, amount in super_chats
            if matches(stamp, text) and (weights[0] or amount * weights[1])]
    result = {'total': len(records), 'matched': len(matched), 'points': [], 'peaks': [], 'threshold': 0}
    if (not matched and not paid) or (duration < WINDOW and not paid):
        return result
    size = max(WINDOW // STEP, math.ceil(duration / STEP) + 1)
    buckets, sc_counts, sc_amounts = ([0] * size for _ in range(3))
    for stamp, _text in matched:
        buckets[int(stamp // STEP)] += 1
    for stamp, _text, amount in paid:
        index = int(stamp // STEP)
        sc_counts[index] += 1
        sc_amounts[index] += amount
    width = WINDOW // STEP
    channels = (buckets, sc_counts, sc_amounts)
    totals = [sum(values[:width]) for values in channels]
    points = []
    for index in range(max(1, math.ceil((duration - WINDOW) / STEP) + 1)):
        if index:
            for channel, values in enumerate(channels):
                totals[channel] += values[index + width - 1] - values[index - 1]
        count, sc_count, sc_amount = totals
        points.append({'time': index * STEP + min(duration, WINDOW) / 2, 'count': count,
                       'sc_count': sc_count, 'sc_amount': sc_amount,
                       'score': count + sc_count * weights[0] + sc_amount * weights[1] / 10,
                       'level': 'normal'})
    ratio = max(0, min(100, percent)) / 100
    raw_threshold = max(point['count'] for point in points) * ratio
    threshold = max(point['score'] for point in points) * ratio
    mean = sum(point['score'] for point in points) / len(points)
    variance = sum((point['score'] - mean) ** 2 for point in points) / len(points)
    baseline = min(mean + .5 * math.sqrt(variance), threshold * .8)
    runs = []
    index = 0
    while index < len(points):
        if not points[index]['score'] or points[index]['score'] < threshold:
            index += 1
            continue
        start = end = index
        while end + 1 < len(points) and points[end + 1]['score'] > 0 and points[end + 1]['score'] >= threshold:
            end += 1
        index = end + 1
        while start > 0 and points[start - 1]['score'] > baseline:
            start -= 1
        while end + 1 < len(points) and points[end + 1]['score'] > baseline:
            end += 1
        if runs and start <= runs[-1][1] + 1:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    for point in points:
        if point['count']:
            point['level'] = 'core' if point['count'] >= raw_threshold else 'extension'
    captions = sorted(matched + [(stamp, text) for stamp, text, _amount in paid])
    stamps = [stamp for stamp, _text in captions]
    peaks = []
    for start, end in runs:
        strongest = max(points[start:end + 1], key=lambda point: point['score'])
        left = max(0, points[start]['time'] - STEP / 2)
        right = min(duration, points[end]['time'] + STEP / 2)
        index = bisect_left(stamps, left)
        if index == len(stamps) or stamps[index] >= right:
            # A window near either edge may score an event outside its center band.
            index = bisect_left(stamps, max(0, strongest['time'] - WINDOW / 2))
            if index < len(stamps):
                left = max(0, min(left, stamps[index] - STEP / 2))
                right = min(duration, max(right, stamps[index] + STEP / 2))
        peaks.append({**strongest, 'start': left, 'end': right,
                      'text': captions[index][1] if index < len(captions) else ''})
    result.update(points=points, threshold=raw_threshold,
                  peaks=sorted(peaks, key=lambda peak: (-peak['score'], peak['start'])))
    return result


class HighlightReader(ChatReader):
    """Each review has one reader; workers only read newly appended JSONL rows."""
    def analyze(self, path, segments, duration, percent, keywords, shift=0, weights=(0, 0)):
        records = self.read(path)
        events = align_events(records, segments)
        ordinary, paid = [], []
        for row in events:
            stamp, text = row['time'] + shift, str(row.get('text') or '')
            if row['kind'] == 'danmaku':
                ordinary.append((stamp, text))
            elif row['kind'] == 'super_chat':
                try:
                    amount = float(row.get('price') or 0)
                except (TypeError, ValueError):
                    amount = 0
                paid.append((stamp, text, max(0, amount) if math.isfinite(amount) else 0))
        result = detect_peaks(ordinary, duration, percent, keywords, super_chats=paid, weights=weights)
        result['events'] = events
        result['video_burned'] = self.video_burned
        return result
