"""Caption events waiting for the matching audio position in delayed playback."""
import math


class DelayedCaptions:
    def __init__(self):
        self.reset()

    def reset(self):
        self._pending = {}
        self._reset_pts = -1.0
        self._generation = 0

    def add(self, result):
        pts = result.get('speech_pts')
        generation = result.get('caption_generation', 0)
        if pts is None or not math.isfinite(pts) or pts < self._reset_pts or generation < self._generation:
            return
        event = result['event']
        if event in ('caption', 'draft', 'quality_review'):
            key = (generation, 'source', result['segment_id'])
        elif event in ('translation', 'translation_partial'):
            key = (generation, 'translation', result['segment_id'], result['revision'])
        elif event in ('audio_gap', 'caption_reset'):
            key = (generation, event, pts)
        else:
            return
        previous = self._pending.get(key)
        if previous is not None and (previous.get('revision', 0) > result.get('revision', 0)
                                     or previous['event'] == 'translation'):
            return
        self._pending[key] = result
        # A stalled or manually paused player must not retain the whole broadcast.
        if len(self._pending) > 256:
            oldest = min(self._pending, key=lambda k: self._pending[k]['speech_pts'])
            del self._pending[oldest]

    def poll(self, position):
        if position is None or not math.isfinite(position):
            return []
        def order(key):
            row = self._pending[key]
            return row['speech_pts'], key[0], key[1] not in ('caption_reset', 'audio_gap'), key[1] == 'translation'
        ready = sorted((key for key, row in self._pending.items() if row['speech_pts'] <= position), key=order)
        events = []
        for key in ready:
            row = self._pending.pop(key)
            generation = key[0]
            if generation < self._generation or row['speech_pts'] < self._reset_pts:
                continue
            if row['event'] == 'caption_reset' or generation > self._generation:
                self._generation = generation
                self._reset_pts = row['speech_pts']
                if row['event'] != 'caption_reset':
                    # A long player stall may have evicted this generation's marker.
                    events.append(dict(event='caption_reset', text='', speech_pts=self._reset_pts))
            events.append(row)
        return events
