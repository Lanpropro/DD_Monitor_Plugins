"""Check the F1 secondary presentation timestamps without starting a player."""
from pathlib import Path
from math import isclose
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins'))
from f1_play.match_provider import MatchTelemetry
from f1_play.match_presentation import NativePresentationClock


def check_repeated_pts():
    # Stock 2.1 interpolates up to 100 ms after a poll, then resets the
    # interpolation even if that poll reads the same position.
    native = SimpleNamespace(player=object(), row=SimpleNamespace(paused=False),
                             epoch=1, delay=0., origin=0., observe=Mock())
    native.advancing = lambda now: not native.row.paused and now - native.progress_at < .4
    native.scene_time = lambda now: native.origin + native.position + (
        min(.1, now - native.sampled_at) if native.advancing(now) else 0.)
    NativePresentationClock(native)
    native.position = 37.90383333333334
    native.sampled_at = native.progress_at = 167468.053
    native.observe()
    first = native.scene_time(native.sampled_at + .016) - 6.
    assert abs(first - 167462.069) < 1e-6
    native.sampled_at += .11
    native.observe()
    assert native.scene_time(native.sampled_at) - 6. == first
    # Freezing or pausing also ends extrapolation. Neither should redisplay an
    # earlier frame, even after repeated and irregular polling intervals.
    native.row.paused = True
    native.sampled_at += .469
    native.observe()
    assert native.scene_time(native.sampled_at) - 6. == first
    native.row.paused = False
    native.position += .04
    native.sampled_at += .11
    native.progress_at = native.sampled_at
    native.observe()
    assert native.scene_time(native.sampled_at) - 6. > first


def check_native_clock():
    native = SimpleNamespace(player=object(), row=SimpleNamespace(paused=False),
                             epoch=1, delay=0., origin=166334.859, observe=Mock())
    native.scene_time = lambda now: native.origin + native.position
    native.advancing = lambda stamp: not native.row.paused and native.state == 'playing' and native.progress_at == stamp
    NativePresentationClock(native)

    def observe(at, raw, state='playing', progress=True):
        native.sampled_at, native.position, native.state = at, raw, state
        if progress:
            native.progress_at = at
        native.observe()
        return native.scene_time(at) + native.delay

    # Recorded first-epoch values: the IPTV source started at a non-zero
    # playlist timestamp. Both streams use a local monotonic display clock.
    observe(166334.859, 0., 'connecting')
    scene = observe(166379.906, 60.731833)
    assert isclose(scene, 166379.906)
    assert 166336.479 < scene - 6 < 166381.312  # actual peer bounds, zero trim
    observe(166381., 61.82)
    native.row.paused = True
    held = observe(166391., 61.82, progress=False)
    native.row.paused = False
    assert isclose(observe(166391.1, 61.92) - held, .1)
    assert isclose(observe(166395., 61.92, 'buffering', False), held+.1)
    # Change only the main delay. Exclude the late pre-seek PTS observation
    # from calibration and resume without changing the secondary playhead.
    native.delay = 3.
    assert isclose(observe(166395.1, 58.92, progress=False), held+.1)
    assert isclose(observe(166395.2, 62.02), held+.1)
    after_seek = observe(166395.3, 59.12)
    assert isclose(after_seek, held+.3)
    assert isclose(after_seek - (native.origin + native.position), 3.)
    native.delay = 0.
    assert isclose(observe(166395.4, 62.22), held+.4)

    # Non-user PTS jumps must not strand normal linked rows ahead of their
    # caches, and a backwards reset must not rewind the secondary.
    assert observe(166395.5, 90.) <= 166395.5
    scene = observe(166395.6, 90.1)
    assert isclose(observe(166395.7, 1.), scene)
    assert isclose(observe(166395.8, 1.1), scene+.1)
    for i in range(1, 250):
        at = 166395.8 + i*.1
        assert observe(at, 1.1+i*.101) <= at + 1e-8
    native.player, native.epoch = object(), 2
    observe(166430., 0., 'connecting')
    assert isclose(observe(166431., 17.3), 166431.)
    native.delay = 2.
    assert isclose(observe(166431.1, 15.4), 166431.1)
    native.row.paused = True
    held = observe(166450., 15.4, progress=False)
    native.delay = 0.
    assert isclose(observe(166450.1, 17.4, progress=False), held)
    assert isclose(observe(166455., 15.4), held)
    native.row.paused = False
    assert isclose(observe(166455.1, 17.5), held+.1)


def check_telemetry_clock():
    match = SimpleNamespace(generation=2, replay=SimpleNamespace(delay=0.), independent_playback={},
                            main=SimpleNamespace(currentData=lambda: 'main'),
                            native_picture=SimpleNamespace(epoch=1, row=object()),
                            render_floating_crops=Mock(), monitor_bridge=SimpleNamespace(presentation=None))
    decoder = SimpleNamespace(history=object(), picture_at=Mock(return_value=(55., 'image')))
    row = SimpleNamespace(decoder=decoder, paused=False)
    match.rows = {'side': row}
    telemetry = MatchTelemetry.__new__(MatchTelemetry)
    telemetry.match, telemetry.render_crops = match, match.render_floating_crops
    telemetry.native_crops = SimpleNamespace(render=Mock())
    telemetry.position, telemetry.epoch, telemetry.owner = None, 0, ('side', decoder)
    telemetry.clear()
    with patch('f1_play.match_provider.monotonic', return_value=20.):
        shifts = {'side': 5.}
        telemetry.render(50., shifts)
        assert match.monitor_bridge.presentation == (2, 20., 50., shifts)
        decoder.picture_at.assert_called_once_with(55., exact=True)
        assert telemetry.sample == (55., 'image')
        row.paused = True
        telemetry.render(51., shifts)
        assert telemetry.sample == (55., 'image') and decoder.picture_at.call_count == 1
        match.replay.seek_revision = 1
        telemetry.render(51., shifts)
        row.paused = False
        telemetry.render(51., shifts)
        before = telemetry.epoch
        match.replay.delay += .25
        telemetry.render(51., shifts)
        assert telemetry.epoch == before and telemetry.sample is not None
        for change in (lambda: match.independent_playback.update(side=True),
                       lambda: setattr(match.replay, 'seek_revision', 2),
                       lambda: setattr(match.native_picture, 'epoch', 2),
                       lambda: setattr(decoder, 'history', object())):
            row.paused = False
            decoder.picture_at.return_value = (56., 'new')
            telemetry.next_sample = 0.
            telemetry.render(51., shifts)
            before = telemetry.epoch
            row.paused = True
            change()
            telemetry.render(51., shifts)
            assert telemetry.epoch == before+1 and telemetry.sample is None
    telemetry.select(None)
    assert telemetry.position is None and telemetry.sample is None


if __name__ == '__main__':
    check_repeated_pts()
    check_native_clock()
    check_telemetry_clock()
    print('PASS: F1 secondary presentation clock and telemetry source changes')
