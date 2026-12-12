"""Offline CS2 broadcast signal checks. No platform connection or real media."""
import argparse
from pathlib import Path
import sys
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(args.host.resolve())]
    import av
    import numpy as np
    from plugins.match_sync.highlights import HighlightDetector
    from plugins.match_sync.kill_feed import GameEvent, HudState, KillFeed, hud_state
    from plugins.match_sync.preview_frames import PreviewFrames

    # Synthetic colour patches exercise geometry, including padded AV planes.
    for w, h in [(1920, 1080), (1280, 720)]:
        frame = av.VideoFrame(w, h, 'yuv420p')
        y, u, v = [np.frombuffer(p, np.uint8).reshape(p.height, p.line_size) for p in frame.planes]
        y[:] = 45
        u[:] = v[:] = 128
        assert hud_state(frame) is None

        def patch(plane, x, top, width, height, value):
            s = plane.shape[0] / 1080
            plane[round(top*s):round((top+height)*s), round(x*s):round((x+width)*s)] = value

        patch(u, 832, 50, 50, 50, 192)
        patch(v, 1020, 50, 50, 50, 192)
        patch(u, 1630, 151, 70, 15, 192)
        patch(v, 1780, 151, 70, 15, 192)
        assert hud_state(frame) == HudState(None, 1, 0)
        for x in (50, 1710):
            for i in range(5):
                patch(y, x, 570 + 102*i, 34, 10, 235)
        assert hud_state(frame) == HudState(1023, 1, 0)
        patch(y, 50, 570, 34, 10, 48)
        assert hud_state(frame) == HudState(1022, 1, 0)
        # The red announcement covers both score panels but stops at its border.
        patch(v, 822, 46, 276, 68, 240)
        assert hud_state(frame) == HudState(1022, 1)
        patch(v, 822, 120, 276, 20, 240)
        assert hud_state(frame) is None

        # Orange win announcement and a similar red in-round announcement.
        y[:] = 45
        u[:] = v[:] = 128
        patch(y, 795, 50, 150, 52, 195)
        patch(v, 660, 28, 40, 48, 195)
        patch(u, 660, 28, 40, 48, 116)
        assert hud_state(frame) is None
        patch(u, 660, 28, 40, 48, 98)
        assert hud_state(frame) == HudState(winner=1)
        patch(v, 660, 28, 40, 48, 75)
        patch(u, 660, 28, 40, 48, 166)
        assert hud_state(frame) == HudState(winner=0)

    feed = KillFeed()
    for i, state in enumerate([(1023, False), (1022, False), (1023, False),
                               (1020, False), (1020, True), (1020, True), None, (1000, True)]):
        feed.observe(i * .125, HudState(*state) if state else None)
    assert [e.pts for e in feed.events] == [.375, .375]
    feed.observe(5, HudState(33, True))
    feed.observe(5.2, HudState(None, True))
    feed.observe(5.4, HudState(None, False))
    feed.observe(5.6, HudState(None, True))
    feed.observe(5.8, HudState(None, True))
    assert [e.pts for e in feed.events] == [.375, .375, 5.6]

    # The second feed entry can arrive before the first one disappears.
    feed.observe(8, HudState(72, 1))
    feed.observe(8.3, HudState(None, 1))
    feed.observe(8.5, HudState(192, 1))
    feed.observe(8.7, HudState(192, 1))
    feed.observe(8.9, HudState(None, 2))
    feed.observe(9.1, HudState(None, 2))
    assert [e.pts for e in feed.events][-2:] == [5.6, 8.9]
    assert all(e.kind == 'kill' for e in feed.events)

    # Keep both beginnings. A cut away and back cannot repeat the duel.
    feed = KillFeed()
    for i, state in enumerate([(99, 0), (97, 0), (99, 0), (97, 1), (97, 1),
                               (33, 2), (33, 2), None, (33, 2), (None, 2)]):
        feed.observe(i * .125, HudState(*state) if state else None)
    assert list(feed.events) == [GameEvent(.375, 'kill'), GameEvent(.625, 'kill'),
                                 GameEvent(.75, 'clutch', 2, .375),
                                 GameEvent(.75, 'clutch', 1, .625)]
    feed.observe(4, HudState(99, 0))
    feed.observe(4.25, HudState(33, 2))
    feed.observe(4.5, HudState(33, 2))
    assert feed.events[-1] == GameEvent(4.5, 'clutch', 1, 4.25)
    # No clutch on round end, missing feed or a long gap.
    feed = KillFeed()
    for i, state in enumerate([(99, 0), (96, 2), (96, 2), None, (99, 0)] + [(35, 0)] * 14):
        feed.observe(i * .125, HudState(*state) if state else None)
    feed.observe(5, HudState(35, 1))
    assert not any(e.kind == 'clutch' for e in feed.events)

    # A single reply in a brief 1v4 still leaves three opponents.
    def run_round(states):
        test = KillFeed()
        for i, (mask, rows) in enumerate(states):
            test.observe(i * .25, HudState(mask, rows, blue_side=1))
        return test

    def clutches(test):
        return [e for e in test.events if e.kind == 'clutch']

    # Direct 2v2 -> 1v1 has no lone-player perspective. Attribute the
    # winner to the displayed team, even for a duel lasting under five seconds.
    for color, result in [(0, 'right'), (1, 'left')]:
        direct = run_round([(99, 0), (33, 2), (33, 2), (None, 2), (None, 3)])
        assert clutches(direct) == [GameEvent(.5, 'clutch', 1, .25)]
        direct.observe(1.25, HudState(winner=color))
        direct.observe(1.5, HudState(winner=color))
        assert clutches(direct)[1:] == [GameEvent(1.5, 'clutch', 1, .25, result)]

    # Joining mid-duel needs two identical rosters. Never backdate before
    # the first visible pair or add a second marker after the camera returns.
    joined = run_round([(33, 0), (33, 0), (33, 0)])
    joined.observe(.75, None)
    joined.observe(1, HudState(33, 0, 1))
    joined.observe(1.25, HudState(33, 0, 1))
    assert clutches(joined) == [GameEvent(.25, 'clutch', 1, 0.)]
    assert not clutches(run_round([(99, 0), (33, 1), (99, 0)]))
    assert not clutches(run_round([(33, 0), (34, 0), (None, 1)]))

    # A later duel still gets its own point when 1v2 was already marked.
    late = run_round([(99, 0)] + [(35, 1)] * 22 + [(33, 1)] * 3)
    assert clutches(late) == [GameEvent(5.25, 'clutch', 2, .25),
                              GameEvent(6, 'clutch', 1, 5.75)]
    late.observe(6.5, HudState(winner=0))
    late.observe(6.75, HudState(winner=0))
    assert [(e.start, e.outcome) for e in clutches(late)[2:]] == [(.25, 'won'), (5.75, 'won')]

    start = [(483, 0), (481, 1), (481, 1)]
    short = run_round(start + [(225, 2)] * 4 + [(224, 3)] * 18)
    assert not clutches(short)
    assert len(short.events) == 3
    # Two replies in under five seconds qualify even if the lone player
    # subsequently falls. The banner, not the last elimination, settles it.
    fast = run_round(start + [(225, 2)] * 3 + [(97, 3)] * 3 + [(96, 3)] * 2)
    assert clutches(fast) == [GameEvent(1.75, 'clutch', 4, .25)]
    fast.observe(2.75, HudState(winner=0))
    assert len(clutches(fast)) == 1
    fast.observe(3, HudState(winner=0))
    assert clutches(fast)[-1] == GameEvent(3, 'clutch', 4, .25, 'lost')
    # A short win needs neither a kill nor five seconds. One frame of
    # another team colour must not decide the outcome.
    win = run_round(start)
    win.observe(.75, HudState(winner=0))
    win.observe(1, HudState(winner=1))
    assert not clutches(win)
    win.observe(1.25, HudState(winner=1))
    assert clutches(win) == [GameEvent(1.25, 'clutch', 4, .25, 'won')]
    # Cross the five-second boundary without a kill. Keep the original time.
    long = run_round(start + [(481, 0)] * 18)
    assert not clutches(long)
    long.observe(5.25, HudState(481, 0, blue_side=1))
    assert clutches(long) == [GameEvent(5.25, 'clutch', 4, .25)]
    for i in range(3):
        long.observe(5.5 + i * .25, HudState(winner=0))
    assert len(clutches(long)) == 2 and clutches(long)[1].outcome == 'lost'
    # Confirmation comes one frame later. Use the actual elimination time.
    for frames, expected in ((17, 0), (18, 1)):
        edge = run_round(start + [(481, 0)] * frames + [(480, 1)] * 2)
        assert len(clutches(edge)) == expected
    # The right side reaches a duel and the final feed row appears.
    # Even eliminating the other team would not guarantee a win.
    duel = run_round([(99, 0), (35, 1), (35, 1), (33, 2), (33, 2),
                      (None, 2), (None, 3)])
    assert clutches(duel) == [GameEvent(1, 'clutch', 2, .25), GameEvent(1, 'clutch', 1, .75)]
    duel.observe(1.75, HudState(winner=1))
    duel.observe(2, HudState(winner=1))
    assert clutches(duel)[2:] == [GameEvent(2, 'clutch', 2, .25, 'lost'),
                                  GameEvent(2, 'clutch', 1, .75, 'lost')]
    # A mirrored scoreboard reverses the side of the same winning colour.
    mirrored = KillFeed()
    for i, (mask, rows) in enumerate(start):
        mirrored.observe(i * .25, HudState(mask, rows, blue_side=0))
    mirrored.observe(.75, HudState(winner=0))
    mirrored.observe(1, HudState(winner=0))
    assert clutches(mirrored) == [GameEvent(1, 'clutch', 4, .25, 'won')]
    # A new round, a seek or an unrelated later banner cannot resolve a
    # previously unfinished clutch.
    for reset in [[(1023, 0)] * 3, []]:
        old = run_round(start + reset)
        stamp = 1.5 if reset else 20
        old.observe(stamp, HudState(winner=1))
        old.observe(stamp + .25, HudState(winner=1))
        assert not clutches(old)

    history = SimpleNamespace(origin=100)
    frames = PreviewFrames()
    frames.select(SimpleNamespace(history=history))
    # A delayed decision is due by confirmation time. Backdate only the
    # marker and update its result in place even when viewer delay changes.
    frames.kills.events.extend([GameEvent(2., 'kill'), GameEvent(6., 'kill'),
                                GameEvent(11., 'clutch', 3, 6.), GameEvent(13., 'clutch', 1, 12.75),
                                GameEvent(19., 'clutch', 3, 6., 'lost'),
                                GameEvent(19., 'clutch', 1, 12.75, 'lost')])
    assert frames.take_events(history, 105) == []
    history.pcm_at = lambda stamp, frames: bytes(frames * 4)
    decoder = SimpleNamespace(history=history, preview_frames=frames)
    row = SimpleNamespace(decoder=decoder, paused=False, sync_state='已同步')
    viewer = SimpleNamespace(rows={'A': row}, alignment=SimpleNamespace(reference='A'),
                             replay=SimpleNamespace(seconds=60), independent_playback={}, sync_waiting=False)
    detector = HighlightDetector()
    detector.update(viewer, 200, 105.25, {'A': 1})
    assert [m.kind for m in detector.markers] == ['kill']
    detector.update(viewer, 205, 110.25, {'A': 1})
    assert [(m.stamp, m.kind, m.opponents) for m in detector.markers] == [
        (199.75, 'kill', 0), (199.75, 'clutch', 3)]
    detector.update(viewer, 207, 112.25, {'A': 1})
    assert [(m.stamp, m.opponents) for m in detector.markers if m.kind == 'clutch'] == [
        (199.75, 3), (206.5, 1)]
    detector.update(viewer, 214, 118.25, {'A': 1})
    assert [(m.stamp, m.kind, m.outcome) for m in detector.markers] == [
        (199.75, 'kill', ''), (199.75, 'clutch', 'lost'), (206.5, 'clutch', 'lost')]
    assert frames.take_events(history, 119.25) == []
    # Results from another media history must not overwrite an older round.
    detector._clutch(GameEvent(11, 'clutch', 3, 6.), object(), 220, 160)
    assert [m.outcome for m in detector.markers if m.kind == 'clutch'] == ['lost', 'lost', '']
    detector._clutch(GameEvent(91, 'clutch', 3, 1., 'won'), history, 221, 161)
    assert len(detector.markers) == 4
    frames.select(None)
    assert not frames.take_events(history, 120)

    detector = HighlightDetector()
    detector._detect(20, [(None, False, 6, True, False, 0)])
    detector._kill(19)
    detector._detect(21, [(None, False, 8, True, True, 0)])
    detector._kill(20.2)
    detector._kill(22.2)
    assert [(m.stamp, m.kind, m.kills) for m in detector.markers] == [
        (17, 'match', 0), (19, 'kill', 2), (22.2, 'kill', 1)]
    print('PASS: CS2 roster + feed, cutaways, duel, media clock, grouping, independent marks')


if __name__ == '__main__':
    main()
