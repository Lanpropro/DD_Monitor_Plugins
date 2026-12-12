"""Offline detector regression with aligned PCM and anonymous message events."""
from pathlib import Path
from types import SimpleNamespace
import json
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.match_sync.highlights import HighlightDetector, _level


class Feed:
    def __init__(self):
        self.level = 500

    def pcm_at(self, stamp, frames):
        self.stamp = stamp
        return struct.pack('<hh', self.level, -self.level) * frames


def main():
    detector = HighlightDetector()
    a, b = Feed(), Feed()
    rows = {key: SimpleNamespace(decoder=SimpleNamespace(history=feed), paused=False, sync_state='已同步')
            for key, feed in (('A', a), ('B', b))}
    viewer = SimpleNamespace(rows=rows, independent_playback={}, sync_waiting=False,
                             alignment=SimpleNamespace(reference='A'), replay=SimpleNamespace(seconds=60))
    now = 100

    def tick(count=1):
        nonlocal now
        for _ in range(count):
            now += .25
            detector.update(viewer, now, now - 8, {'A': 0, 'B': -4})

    def burst(text='哈哈', users=6, **kwargs):
        for uid in range(users):
            detector.chat(now, 'A', dict(text=text, uid=str(uid + 1), **kwargs))

    assert _level(struct.pack('<hh', 512, -512) * 100) == 512
    for _ in range(18):
        a.level = 0
        tick(2)
        a.level = 1500
        tick(2)
    a.level = 3800
    tick(1)
    a.level = 500
    tick(70)
    assert a.stamp - b.stamp == 4 and not detector.markers
    for _ in range(15):
        burst(users=1)
    burst(kind='super_chat')
    tick(2)
    assert not detector.markers
    burst(users=9)
    tick()
    assert detector.markers[-1].kind == 'reaction' and detector.markers[-1].chat_ratio >= 5
    tick(64)
    a.level, b.level = 3500, 3500
    tick(3)
    # A single shout (even duplicated on a second channel) is not a highlight.
    assert len(detector.markers) == 1
    a.level = b.level = 500
    tick(64)
    a.level = 2900
    tick(2)
    a.level, b.level = 500, 3300
    tick(2)
    assert len(detector.markers) == 2 and detector.markers[-1].kind == 'match'
    assert detector.markers[-1].voices == 2
    b.level = 500
    burst('绝杀')
    tick(2)
    assert len(detector.markers) == 2
    viewer.independent_playback = {'B': True}
    tick(66)
    assert len(detector.sources) == 1
    burst('五杀')
    tick()
    assert detector.markers[-1].kind == 'match' and detector.markers[-1].voices == 0
    assert '五杀' not in json.dumps(detector.snapshot(), ensure_ascii=False)
    viewer.sync_waiting = True
    tick(250)
    assert not detector.markers and not detector.sources
    # Peaks every few seconds previously promoted a 30-second-old reaction.
    detector = HighlightDetector()
    viewer.sync_waiting = False
    viewer.independent_playback = {}
    tick(70)
    for _ in range(4):
        a.level = 3100
        tick(2)
        a.level = 500
        tick(22)
    a.level = 3200
    tick(2)
    a.level, b.level = 500, 3400
    tick(2)
    assert detector.markers[-1].kind == 'match'
    assert now - detector.markers[-1].stamp < 5
    assert len(detector.markers) == 1

    # A busy chat and one uncorroborated voice are insufficient. A strong
    # shared reaction may be worth a replay even outside an active round.
    detector = HighlightDetector()
    source = SimpleNamespace(levels=[0, 1, 3, 2, 1, 0, 3, 0])
    other = SimpleNamespace(levels=[0, 3, 2, 1, 2, 3, 0, 1])
    detector._detect(20, [(source, True, 0, False, False, 3.7),
                          (None, False, 4, False, False, 1)])
    assert not detector.markers
    detector._detect(21, [(source, True, 0, False, False, 5.2),
                          (None, False, 3, False, False, 1)])
    assert [(m.kind, m.score) for m in detector.markers] == [('reaction', 94)]
    detector._detect(22, [(source, True, 0, False, False, 4.6),
                          (other, True, 0, False, False, 3.2)])
    assert [(m.kind, m.score) for m in detector.markers] == [('match', 83)]
    print('PASS: live offsets, chat/spam, duplicate audio, independent reactions, merge and expiry')


if __name__ == '__main__':
    main()
