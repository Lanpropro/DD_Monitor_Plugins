"""Opt-in replay timing capture. No media paths or message contents are recorded."""
import json
import os
from pathlib import Path
import time

from ddm import config


def replay_trace(surface):
    if surface and os.environ.get('DDCUT_REPLAY_TRACE') == '1':
        return ReplayDanmakuTrace(Path(config.data_root()) / 'ddcut_replay' / 'danmaku-capture.jsonl', surface)
    return None


class ReplayDanmakuTrace:
    def __init__(self, path, surface):
        self.path = path
        self.surface = surface
        self.failed = False
        self.reset()

    def reset(self):
        self.previous_tick = self.previous_position = None
        self.window_start = None
        self.frames = self.repeated_positions = 0
        self.max_gap = self.max_media_step = 0
        self.worst = {}

    def begin(self):
        started = time.perf_counter()
        self.started = self.last_mark = started
        self.stages = {}
        if self.window_start is None:
            self.window_start = started
        if self.previous_tick is not None:
            self.max_gap = max(self.max_gap, (started - self.previous_tick) * 1000)
        self.previous_tick = started

    def mark(self, stage):
        now = time.perf_counter()
        self.stages[stage] = self.stages.get(stage, 0) + (now - self.last_mark) * 1000
        self.last_mark = now

    def finish(self, position, *, enabled, events, overlays, error, layers=0):
        if self.failed:
            return
        now = time.perf_counter()
        self.frames += 1
        if position is not None and self.previous_position is not None:
            step = abs(position - self.previous_position)
            self.repeated_positions += step < .001
            self.max_media_step = max(self.max_media_step, step)
        self.previous_position = position
        duration = round((now - self.started) * 1000, 3)
        if duration >= self.worst.get('tick_ms', 0):
            self.worst = {'tick_ms': duration, 'media_s': position, 'enabled': enabled, 'events': events,
                          'overlays': overlays, 'layers': layers, 'error': error,
                          'stage_ms': {key: round(value, 3) for key, value in self.stages.items()}}
        if now - self.window_start < 1:
            return
        record = {'time': time.time(), 'surface': self.surface, 'media_s': position,
                  'frames': self.frames, 'repeated_positions': self.repeated_positions,
                  'max_gap_ms': round(self.max_gap, 3), 'max_media_step_s': round(self.max_media_step, 3),
                  'worst': self.worst}
        try:
            with self.path.open('a', encoding='utf-8') as output:
                output.write(json.dumps(record, ensure_ascii=False) + '\n')
        except OSError:
            self.failed = True
        self.window_start = now
        self.frames = self.repeated_positions = 0
        self.max_gap = self.max_media_step = 0
        self.worst = {}
