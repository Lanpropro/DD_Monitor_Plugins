"""Offline CS2 broadcast signal checks. No platform connection or real media."""
import argparse
import json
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
        if h == 1080:
            # A two on the inward-shifted right card, with team icon.
            digit = ['11110', '00110', '00110', '00110', '01100', '11110', '11111']
            for row, bits in enumerate(digit):
                for col, bit in enumerate(bits):
                    if bit == '1':
                        patch(y, 1663 + col * 2, 724 + row * 2, 2, 2, 225)
            assert not hud_state(frame).badges
            patch(v, 1662, 704, 12, 14, 160)
            assert hud_state(frame).badges == ((7, 2),)
            patch(v, 1662, 704, 12, 14, 128)
            tracker = KillFeed()
            tracker.scores.fallen[1] = 0
            y[623:642, 181:197] = y[722:741, 1660:1676]
            assert not hud_state(frame, tracker).badges
            patch(u, 170, 626, 12, 12, 180)
            assert hud_state(frame, tracker).badges == ((1, 2),)
            assert not hud_state(frame).badges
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
    assert list(feed.events) == [GameEvent(.375, 'kill', team=2), GameEvent(.625, 'kill', team=1),
                                 GameEvent(.75, 'clutch', 2, .375, slot=1),
                                 GameEvent(.75, 'clutch', 1, .625, slot=1, duel_slots=(1, 6))]
    feed.observe(4, HudState(99, 0))
    feed.observe(4.25, HudState(33, 2))
    feed.observe(4.5, HudState(33, 2))
    assert feed.events[-1] == GameEvent(4.5, 'clutch', 1, 4.25, round_id=1, duel_slots=(1, 6))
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
        assert clutches(direct) == [GameEvent(.5, 'clutch', 1, .25, duel_slots=(1, 6))]
        direct.observe(1.25, HudState(winner=color))
        direct.observe(1.5, HudState(winner=color))
        assert clutches(direct)[1:] == [GameEvent(1.5, 'clutch', 1, .25, result, duel_slots=(1, 6))]

    # Joining mid-duel needs two identical rosters. Never backdate before
    # the first visible pair or add a second marker after the camera returns.
    joined = run_round([(33, 0), (33, 0), (33, 0)])
    joined.observe(.75, None)
    joined.observe(1, HudState(33, 0, 1))
    joined.observe(1.25, HudState(33, 0, 1))
    assert clutches(joined) == [GameEvent(.25, 'clutch', 1, 0., duel_slots=(1, 6))]
    assert not clutches(run_round([(99, 0), (33, 1), (99, 0)]))
    assert not clutches(run_round([(33, 0), (34, 0), (None, 1)]))

    # A later duel still gets its own point when 1v2 was already marked.
    late = run_round([(99, 0)] + [(35, 1)] * 22 + [(33, 1)] * 3)
    assert clutches(late) == [GameEvent(5.25, 'clutch', 2, .25, slot=6),
                              GameEvent(6, 'clutch', 1, 5.75, slot=6, duel_slots=(6, 1))]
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
    assert clutches(fast) == [GameEvent(1.75, 'clutch', 4, .25, slot=1)]
    fast.observe(2.75, HudState(winner=0))
    assert len(clutches(fast)) == 1
    fast.observe(3, HudState(winner=0))
    assert clutches(fast)[-1] == GameEvent(3, 'clutch', 4, .25, 'lost', slot=1)
    # A short win needs neither a kill nor five seconds. One frame of
    # another team colour must not decide the outcome.
    win = run_round(start)
    win.observe(.75, HudState(winner=0))
    win.observe(1, HudState(winner=1))
    assert not clutches(win)
    win.observe(1.25, HudState(winner=1))
    assert clutches(win) == [GameEvent(1.25, 'clutch', 4, .25, 'won', slot=1)]
    # Cross the five-second boundary without a kill. Keep the original time.
    long = run_round(start + [(481, 0)] * 18)
    assert not clutches(long)
    long.observe(5.25, HudState(481, 0, blue_side=1))
    assert clutches(long) == [GameEvent(5.25, 'clutch', 4, .25, slot=1)]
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
    assert clutches(duel) == [GameEvent(1, 'clutch', 2, .25, slot=6), GameEvent(1, 'clutch', 1, .75, slot=6, duel_slots=(6, 1))]
    duel.observe(1.75, HudState(winner=1))
    duel.observe(2, HudState(winner=1))
    assert clutches(duel)[2:] == [GameEvent(2, 'clutch', 2, .25, 'lost', slot=6),
                                  GameEvent(2, 'clutch', 1, .75, 'lost', slot=6, duel_slots=(6, 1))]
    # A mirrored scoreboard reverses the side of the same winning colour.
    mirrored = KillFeed()
    for i, (mask, rows) in enumerate(start):
        mirrored.observe(i * .25, HudState(mask, rows, blue_side=0))
    mirrored.observe(.75, HudState(winner=0))
    mirrored.observe(1, HudState(winner=0))
    assert clutches(mirrored) == [GameEvent(1, 'clutch', 4, .25, 'won', slot=1)]
    # A new round, a seek or an unrelated later banner cannot resolve a
    # previously unfinished clutch.
    for reset in [[(1023, 0)] * 3, []]:
        old = run_round(start + reset)
        stamp = 1.5 if reset else 20
        old.observe(stamp, HudState(winner=1))
        old.observe(stamp + .25, HudState(winner=1))
        assert not clutches(old)

    # A delayed badge can jump from zero to two. Match only unclaimed
    # eliminations on that side, preserving the original group timestamp.
    def replay_masks(steps):
        feed = KillFeed()
        marks = HighlightDetector()
        for tick, step in enumerate(steps):
            state = None if step is None else HudState(*step[:2], badges=step[2])
            feed.observe(tick * .125, state)
            while feed.events:
                event = feed.events.popleft()
                if event.kind == 'kill':
                    marks._kill(event.pts, event, feed)
                elif event.kind == 'credit':
                    marks._credit(event, feed)
        return marks

    opening = [(1023, 0, ())] * 2
    first = [(1022, 1, ((10, 1),))] * 2
    second = [(1016, 3, ((10, 1), (7, 2)))] * 2
    last = [(1008, 3, ((10, 2), (7, 2)))] * 3
    mixed = replay_masks(opening + first + second + last)
    marker, = mixed.markers
    assert (marker.stamp, marker.kill_teams, marker.kills, marker.credits) == (
        .25, 2, 4, ((7, 2, 2), (10, 2, 2)))
    single = replay_masks(opening + first + [(1020, 2, ((10, 2),))] * 2)
    assert single.last_kill.credits == ((10, 2, 2),)
    # A personal double and a trade can occur in the same three seconds.
    trade = replay_masks(opening + first + [(988, 3, ((10, 2), (3, 1)))] * 3)
    assert (trade.last_kill.kill_teams, trade.last_kill.credits) == (3, ((3, 1, 1), (10, 2, 2)))
    # A camera cut, a stale badge and a one-frame misread cannot inflate
    # the group. A later kill in another group keeps its round total.
    later = replay_masks(opening + first + [None, (1022, 0, ((10, 3),))] + first * 13
                         + [(1020, 1, ((10, 2),))] * 2)
    assert [m.credits for m in later.markers] == [((10, 1, 1),), ((10, 1, 2),)]
    reset = replay_masks(opening + first + opening + first)
    assert [m.credits for m in reset.markers] == [((10, 1, 1),), ((10, 1, 1),)]
    # Already visible badges on joining are a baseline. A confirmed
    # increment may precede a delayed loss, but cannot create a kill.
    joined = [(1020, 1, ((9, 2),))] * 2 + [(1020, 1, ((9, 3),))] * 2
    assert not replay_masks(joined).markers
    partial = [(1019, 0, ((6, 1),))] * 2 + [(923, 2, ((2, 2), (6, 1)))] * 2
    assert replay_masks(partial).last_kill.credits == ((2, 2, 2),)
    assert replay_masks(joined + [(1016, 2, ((9, 3),))] * 2).last_kill.credits == ((9, 1, 3),)
    assert not replay_masks(opening + [(1022, 1, ((10, 2),))] * 12).last_kill.credits
    assert not replay_masks(opening + [(1022, 1, ((3, 1),))] * 3).last_kill.credits

    # Backfill cannot cross a three-second boundary, playback history or
    # eviction. The same media time on a new decoder is a separate group.
    marks = HighlightDetector()
    a, b = object(), object()
    marks._kill(30, GameEvent(1, 'kill', team=1), a)
    marks._kill(34, GameEvent(5, 'kill', team=1), a)
    marks._credit(GameEvent(5.1, 'credit', start=1, slot=2, total=1), a)
    marks._kill(34.1, GameEvent(5, 'kill', team=1), b)
    update = GameEvent(5.2, 'credit', start=5, slot=2, total=2)
    marks._credit(update, a)
    assert len(marks.markers) == 3 and not any(m.credits for m in marks.markers)
    marks.markers.clear()
    marks._credit(update, b)
    assert not marks.markers

    # Nameplates carry the broadcast's lettering, including mixed-case IDs.
    # Keep a compact immutable alpha mask, never a reference to the video.
    from plugins.match_sync.player_names import read_players
    for scale in (1., 2 / 3):
        y = np.full((round(1080 * scale), round(1920 * scale)), 45, dtype=np.uint8)
        for x in (52, 1832):
            for offset in (0, 11, 22, 33):
                left = round((x + offset) * scale)
                y[round(571 * scale):round(587 * scale), left:left + round(5 * scale)] = 224
        tags = read_players(y, scale, 33, {})
        assert [tag[0] for tag in tags] == [1, 6]
        assert read_players(y, scale, 33, {1: tags[0]}) == tags[1:]
        y[:] = 160
        assert not read_players(y, scale, 33, {})
        for slot, width, height, mask in tags:
            assert len(mask) == width * height and min(mask) == 0 and max(mask) == 255

    # The right-side solo player comes first. Preserve each starting lineup
    # through a camera cut, a late result and a subsequent round reset.
    tags = tuple((slot, 2, 2, bytes([slot]) * 4) for slot in (1, 2, 6, 7))
    feed = KillFeed()
    for i, state in enumerate([HudState(99, blue_side=1, players=tags)] * 2
                              + [HudState(35, 1)] * 2 + [HudState(34, 2)] * 2
                              + [HudState(None, 2), HudState(None, 3)]
                              + [HudState(winner=1, badges=((2, 1),))] * 2):
        feed.observe(i * .125, state)
    attempts = clutches(feed)
    assert [(m.opponents, [tag[0] for tag in m.players], m.outcome) for m in attempts] == [
        (2, [6, 1, 2], ''), (1, [6, 2], ''), (2, [6, 1, 2], 'lost'), (1, [6, 2], 'lost')]
    feed.observe(1.25, HudState(1023))
    assert not feed.players and not feed.scores.fallen and not feed.scores.duel

    # Distinguish the last duel kill from the winner banner. Only a new
    # counter for a known participant can claim it. Names stay out of MCP.
    feed = KillFeed()
    marks = HighlightDetector()
    for i, state in enumerate([HudState(99, blue_side=1, badges=((2, 1),), players=tags)] * 2
                              + [HudState(34, 2)] * 2 + [HudState(None, 2)] * 23
                              + [HudState(None, 3)] + [HudState(winner=1, badges=((2, 2),))] * 2):
        feed.observe(i * .125, state)
        while feed.events:
            event = feed.events.popleft()
            if event.kind == 'kill':
                marks._kill(event.pts, event, feed)
            elif event.kind == 'credit':
                marks._credit(event, feed)
            else:
                marks._clutch(event, feed, event.pts, 0)
    assert marks.last_kill.credits == ((2, 1, 2),) and marks.last_kill.players == (tags[1],)
    assert next(m for m in marks.markers if m.kind == 'clutch').players == (tags[1], tags[2])
    assert 'players' not in json.dumps(marks.snapshot())

    # A late grey-card counter may claim an earlier trade but cannot claim
    # another teammate's later kill. One transient plate is never enough.
    late = KillFeed()
    for i, state in enumerate([HudState(1023, players=tags), HudState(1023)]
                              + [HudState(991, 1)] * 2 + [HudState(989, 2)] * 7
                              + [HudState(989, 2, badges=((2, 1),))] * 2):
        late.observe(i * .125, state)
    assert not late.players
    assert [(m.start, m.slot) for m in late.events if m.kind == 'credit'] == [(.25, 2)]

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
    # A 1v4 is already marked after two replies. Keep crediting the third
    # kill that starts the duel and score only the original failed attempt.
    detector = HighlightDetector()
    frames.kills = KillFeed()
    for i, (mask, total) in enumerate([(1023, 0), (207, 0), (79, 0), (78, 1),
                                       (76, 2), (72, 3), (8, 3), (None, 0)]):
        state = (HudState(mask, 2, blue_side=1, badges=((7, total),) if total else ())
                 if mask else HudState(winner=1))
        for step in (0., .125):
            frames.kills.observe(i * .25 + step, state)
        detector.update(viewer, 300 + i * .25, 100 + i * .25 + .125, {'A': 0})
    assert [m.opponents for m in detector.markers if m.kind == 'clutch'] == [4, 1]
    loss, = [m for m in detector.markers if m.kind == 'match']
    assert (loss.reason, loss.outcome, loss.kills, loss.score) == ('1v4 惜败', 'lost', 3, 82)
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
