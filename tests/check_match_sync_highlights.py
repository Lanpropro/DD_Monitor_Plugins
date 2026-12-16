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


def event_scoring():
    from plugins.match_sync.kill_feed import GameEvent

    a, b = object(), object()
    voice = SimpleNamespace(levels=[0, 1, 3, 2, 1, 0, 3, 0])
    other = SimpleNamespace(levels=[0, 3, 2, 1, 2, 3, 0, 1])
    cheers = [(voice, True, 0, False, False, 4.6), (other, True, 0, False, False, 3.2)]
    players = tuple((slot, 1, 1, bytes([slot])) for slot in (7, 1, 4))

    def hit(t, slot, total, rnd=1, history=a):
        team = 1 if slot <= 5 else 2
        d._kill(t, GameEvent(t, 'kill', team=team, round_id=rnd), history)
        event = GameEvent(t + .2, 'credit', start=t, slot=slot, total=total, round_id=rnd,
                          players=((slot, 1, 1, bytes([slot])),))
        d._credit(event, history)
        d._credit(event, history)  # A duplicate must not inflate the score.

    def finish(n, outcome, start=10, end=24, solo=7, rnd=1):
        event = GameEvent(end, 'clutch', n, start, outcome, slot=solo,
                          round_id=rnd, players=players[:n + 1], duel_slots=(7, 1) if n == 1 else ())
        d._clutch(event, a, end, d.cutoff)

    def matches():
        return [m for m in d.markers if m.kind == 'match']

    # 01: four eliminations by two different players. 02 and 07: one
    # voice with chat activity, or one voice alone. No match promotion.
    d = HighlightDetector()
    for args in [(1, 7, 1), (2, 10, 1), (3, 10, 2), (3.8, 7, 2)]:
        hit(*args)
    d._detect(5, cheers[:1])
    d._detect(7, [(voice, True, 0, False, False, 4.), (None, False, 4, False, False, 0.)])
    assert not matches() and d.last_kill.kills == 4
    d._detect(8, cheers)
    assert not matches() and d.markers[-1].kind == 'reaction'

    # Do not label a round total of three spread across separate groups.
    d = HighlightDetector()
    hit(1, 1, 1)
    hit(9, 1, 2)
    hit(14, 1, 3)
    assert not matches()
    hit(21, 1, 4)
    fourth, = matches()
    assert fourth.featured and fourth.reason == '回合四杀' and fourth.stamp == 21
    hit(31, 1, 5)
    fifth, = matches()
    assert fifth.featured and fifth.reason == '回合五杀' and fifth.stamp == 31
    assert len([m for m in d.markers if m.kind == 'kill']) == 5

    d = HighlightDetector()
    for i in range(3):
        hit(1 + i, 1, i + 1)
    triple, = matches()
    assert triple.reason == '个人三杀' and not triple.featured and triple.credits == ((1, 3, 3),)
    d._detect(4, cheers)
    boosted, = matches()
    assert boosted.featured and boosted.voices == 2 and boosted.stamp == 1
    assert len([m for m in d.markers if m.kind == 'reaction']) == 1

    # Fast 1v4 to 1v1, then a loss. The triple and the original attempt
    # share a single highlight, but both clutch start points stay selectable.
    d = HighlightDetector()
    finish(4, '', end=11)
    for i in range(3):
        hit(11 + i, 7, i + 1)
    finish(1, '', start=13, end=13.25)
    finish(4, 'lost', end=15)
    finish(1, 'lost', start=13, end=15)
    loss, = matches()
    assert loss.reason == '1v4 惜败' and not loss.featured and loss.stamp == 10
    assert [(m.stamp, m.outcome) for m in d.markers if m.kind == 'clutch'] == [(10, 'lost'), (13, 'lost')]

    # 06: the first duel kill and the last are more than three seconds
    # apart. Retain the failed attempt, anchored near the actual exchange.
    d = HighlightDetector()
    finish(2, '', start=24.73, end=29.8)
    d._detect(66.31, cheers)
    hit(66.73, 7, 1)
    finish(1, '', start=66.73, end=66.87)
    hit(70.87, 7, 2)
    finish(2, 'lost', start=24.73, end=75.67)
    finish(1, 'lost', start=66.73, end=75.67)
    loss, = matches()
    assert loss.featured and loss.score == 94 and loss.reason == '1v2 惜败'
    assert loss.stamp == 66.73 and loss.outcome == 'lost'
    assert [m.stamp for m in d.markers if m.kind == 'kill'] == [66.73, 70.87]
    for n in (1, 2, 3, 4, 5):
        d = HighlightDetector()
        finish(n, 'won')
        if n == 1:
            assert not matches()
        else:
            win, = matches()
            assert win.reason == f'1v{n} 翻盘' and win.featured == (n >= 3)
    # The duel decision uses the two competitors, even when neither
    # nameplate was readable. No double count for a late confirmed result.
    d = HighlightDetector()
    hit(5, 1, 2)
    hit(10, 7, 3)
    hit(15, 1, 3)
    event = GameEvent(19, 'clutch', 1, 10, 'right', round_id=1, duel_slots=(1, 7))
    d._clutch(event, a, 19, 0)
    duel, = matches()
    assert duel.reason == '1v1 决胜' and not duel.featured
    d._detect(20, cheers)
    assert len(matches()) == 1 and matches()[0].featured
    # Echoes, switches and previous rounds cannot promote new plays.
    d = HighlightDetector()
    finish(2, '')
    d._detect(24.25, [cheers[0], cheers[0]])
    finish(2, 'won', end=25)
    assert not matches()[0].featured
    d._detect(35, cheers)
    assert not matches()[0].featured
    hit(37, 7, 1, 2)
    hit(38, 7, 2, 2)
    hit(39, 7, 3, 2, b)
    assert len(matches()) == 1
    d.cutoff = 42
    d.markers.clear()
    finish(4, 'won', start=11, end=44)
    assert not d.markers


def main():
    event_scoring()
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
