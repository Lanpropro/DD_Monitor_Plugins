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
    from plugins.match_sync.kill_feed import GameEvent, KillFeed, hud_state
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
        assert hud_state(frame) == (None, True)
        for x in (50, 1710):
            for i in range(5):
                patch(y, x, 570 + 102*i, 34, 10, 235)
        assert hud_state(frame) == (1023, True)
        patch(y, 50, 570, 34, 10, 48)
        assert hud_state(frame) == (1022, True)
        # The red announcement covers both score panels but stops at its border.
        patch(v, 822, 46, 276, 68, 240)
        assert hud_state(frame) == (1022, True)
        patch(v, 822, 120, 276, 20, 240)
        assert hud_state(frame) is None

    feed = KillFeed()
    for i, state in enumerate([(1023, False), (1022, False), (1023, False),
                               (1020, False), (1020, True), (1020, True), None, (1000, True)]):
        feed.observe(i * .125, state)
    assert [e.pts for e in feed.events] == [.375, .375]
    feed.observe(5, (33, True))
    feed.observe(5.2, (None, True))
    feed.observe(5.4, (None, False))
    feed.observe(5.6, (None, True))
    feed.observe(5.8, (None, True))
    assert [e.pts for e in feed.events] == [.375, .375, 5.6]

    # The second feed entry can arrive before the first one disappears.
    feed.observe(8, (72, 1))
    feed.observe(8.3, (None, 1))
    feed.observe(8.5, (192, 1))
    feed.observe(8.7, (192, 1))
    feed.observe(8.9, (None, 2))
    feed.observe(9.1, (None, 2))
    assert [e.pts for e in feed.events][-2:] == [5.6, 8.9]
    assert all(e.kind == 'kill' for e in feed.events)

    # Only a confirmed change into 1vN starts a clutch. 1v2 -> 1v1,
    # temporary card loss and resuming an existing duel cannot start one.
    feed = KillFeed()
    for i, state in enumerate([(99, 0), (97, 0), (99, 0), (97, 1), (97, 1),
                               (33, 2), (33, 2), None, (33, 2), (None, 2)]):
        feed.observe(i * .125, state)
    assert list(feed.events) == [GameEvent(.375, 'kill'), GameEvent(.375, 'clutch', 2),
                                 GameEvent(.625, 'kill')]
    feed.observe(4, (99, 0))
    feed.observe(4.25, (33, 2))
    feed.observe(4.5, (33, 2))
    assert list(feed.events)[-1] == GameEvent(4.25, 'clutch', 1)
    # No clutch on round end, missing feed or a long gap.
    feed = KillFeed()
    for i, state in enumerate([(99, 0), (96, 2), (96, 2), None, (99, 0)] + [(35, 0)] * 14):
        feed.observe(i * .125, state)
    feed.observe(5, (35, 1))
    assert not any(e.kind == 'clutch' for e in feed.events)

    history = SimpleNamespace(origin=100)
    frames = PreviewFrames()
    frames.select(SimpleNamespace(history=history))
    frames.kills.events.extend([GameEvent(2., 'kill'), GameEvent(6., 'kill'),
                                GameEvent(6., 'clutch', 3), GameEvent(7., 'kill')])
    assert frames.take_events(history, 105) == []
    history.pcm_at = lambda stamp, frames: bytes(frames * 4)
    decoder = SimpleNamespace(history=history, preview_frames=frames)
    row = SimpleNamespace(decoder=decoder, paused=False, sync_state='已同步')
    viewer = SimpleNamespace(rows={'A': row}, alignment=SimpleNamespace(reference='A'),
                             replay=SimpleNamespace(seconds=60), independent_playback={}, sync_waiting=False)
    detector = HighlightDetector()
    detector.update(viewer, 200, 105.25, {'A': 1})
    assert [(m.stamp, m.kind, m.opponents) for m in detector.markers] == [
        (199.75, 'kill', 0), (199.75, 'clutch', 3)]
    assert frames.take_events(history, 106.25) == []
    frames.select(None)
    assert not frames.take_events(history, 107)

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
