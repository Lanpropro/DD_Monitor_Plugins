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
    from plugins.match_sync.kill_feed import KillFeed, hud_state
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

    feed = KillFeed()
    for i, state in enumerate([(1023, False), (1022, False), (1023, False),
                               (1020, False), (1020, True), (1020, True), None, (1000, True)]):
        feed.observe(i * .125, state)
    assert list(feed.events) == [.375, .375]
    feed.observe(5, (33, True))
    feed.observe(5.2, (None, True))
    feed.observe(5.4, (None, False))
    feed.observe(5.6, (None, True))
    feed.observe(5.8, (None, True))
    assert list(feed.events) == [.375, .375, 5.6]

    # The second feed entry can arrive before the first one disappears.
    feed.observe(8, (72, 1))
    feed.observe(8.3, (None, 1))
    feed.observe(8.5, (192, 1))
    feed.observe(8.7, (192, 1))
    feed.observe(8.9, (None, 2))
    feed.observe(9.1, (None, 2))
    assert list(feed.events)[-2:] == [5.6, 8.9]

    history = SimpleNamespace(origin=100)
    frames = PreviewFrames()
    frames.select(SimpleNamespace(history=history))
    frames.kills.events.extend([2., 6., 7.])
    assert frames.take_kills(history, 105) == []
    assert frames.take_kills(history, 106.25) == [.25]
    assert frames.take_kills(history, 106.25) == []
    frames.select(None)
    assert not frames.take_kills(history, 107)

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
