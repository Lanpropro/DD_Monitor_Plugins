"""A coarse seed may truncate the better side of a regional timing comparison."""
import argparse
from pathlib import Path
import sys
from unittest.mock import patch


def check_regional_mismatch(engine, np):
    rng = np.random.default_rng(42)
    frames = np.full((160, 24, 64), 128, dtype=np.uint8)
    other = frames.copy()
    # A large animated overlay can dominate the old whole-crop error.
    for feed in (frames, other):
        feed[:, 2:9, 3:19] = rng.integers(0, 2, (160, 7, 16), dtype=np.uint8) * 255
    game = rng.integers(0, 2, (160, 3, 4), dtype=np.uint8) * 255
    unrelated = rng.integers(0, 2, game.shape, dtype=np.uint8) * 255
    cached = engine.Match(0., .9, 'cached region')

    def samples(images):
        return [engine.Sample(i / 10, 0, 30., image.tobytes()) for i, image in enumerate(images)]

    for label, second_motion, should_vote in (
            ('only the overlay moves', None, False),
            ('other motion agrees', game, False),
            ('other motion agrees one frame later', np.roll(game, 1, axis=0), False),
            ('both regions disagree', unrelated, True)):
        if second_motion is not None:
            frames[:, 16:19, 44:48] = game
            other[:, 16:19, 44:48] = second_motion
        a, b = samples(frames), samples(other)
        for end in (80, 120, 160):
            result = engine.refine_match(cached, a[:end], b[:end], focused=True, verify_edges=True)
            assert result.lag is None, (label, end, result)
            assert result.mismatch_end == (a[end - 1].time if should_vote else None), (label, end, result)


def check_relocated_crops(regions, engine):
    frames = list(range(50))
    cached = ((0., 0., .8, .8), (.1, .1, .8, .8))
    changed = (cached[0], (.1, .1, .7, .8))
    mismatch = engine.Match(None, 0, 'mismatch', mismatch_end=32.)
    good = engine.Match(.8, .9, 'matched', refined=True)
    for located, expected_passes in ((cached, 1), (changed, 2)):
        # Each pass checks the established offset first, then a new coarse candidate.
        outcomes = [mismatch, engine.Match(None, 0, 'no candidate')]
        if located != cached:
            outcomes.append(good)
        with patch.object(regions, 'locate_regions', return_value=located) as find, \
                patch.object(regions, 'region_samples', return_value=frames) as samples, \
                patch.object(regions, 'match_scenes', return_value=engine.Match(None, 0, 'coarse')), \
                patch.object(regions, 'refine_match', side_effect=outcomes), \
                patch.object(regions, 'match_region_motion', return_value=None):
            result = regions.match_regions(frames, frames, cached, expected=.8)
        find.assert_called_once()
        assert samples.call_count == expected_passes * 2
        if located == cached:
            assert result.lag is None and result.mismatch_end == 32.
        else:
            assert result.lag == .8 and result.regions == changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    import numpy as np
    from plugins.match_sync import engine, regions

    check_relocated_crops(regions, engine)
    check_regional_mismatch(engine, np)
    phase = np.arange(48) * .41
    reference, delayed = [], []
    for index in range(180):
        t = index / 10
        motion = 1.2 * t + .35 * np.sin(t * 1.4)
        image = np.uint8(128 + 55 * np.sin(phase + motion * (1 + .18 * np.sin(phase))))
        feature = np.tile(image, 32).tobytes()  # Actual auto-region descriptor length.
        reference.append(engine.Sample(t, 0, 30., feature))
        delayed.append(engine.Sample(t + .092, 0, 30., feature))

    crops = ((0., 0., 1., 1.),) * 2
    # These fixtures provide descriptors only and isolate the coarse/refine path.
    with patch.object(regions, 'region_samples', side_effect=lambda samples, crop: samples), \
            patch.object(regions, 'match_region_motion', return_value=None), \
            patch.object(regions, 'locate_regions', return_value=None):
        for first, second, sign in ((reference, delayed, 1), (delayed, reference, -1)):
            actual = sign * .092
            bad_seed = actual + sign * 1.4
            true_edge = actual + sign
            for seeds, expected in (((bad_seed,), None), ((true_edge,), actual), ((bad_seed, actual), actual)):
                coarse = engine.Match(None, 0, 'coarse candidates', candidates=seeds)
                with patch.object(regions, 'match_scenes', return_value=coarse):
                    result = regions.match_regions(first, second, crops)
                if expected is None:
                    assert result.lag is None and result.mismatch_end is None, (seeds, result)
                else:
                    assert result.refined and result.confidence >= .65 and abs(result.lag - expected) < .01, (seeds, result)
            # Isolate direct verification of the cached region and applied offset.
            no_new_seed = engine.Match(None, 0, 'no coarse match')
            with patch.object(regions, 'match_scenes', return_value=no_new_seed):
                ambiguous = regions.match_regions(first, second, crops, expected=bad_seed)
                assert ambiguous.lag is None and ambiguous.mismatch_end is None, ambiguous
                supported = regions.match_regions(first, second, crops, expected=true_edge)
                assert supported.refined and abs(supported.lag - actual) < .01, supported
                different = [engine.Sample(s.time, 0, 30., (255 - np.frombuffer(s.feature, np.uint8)).tobytes())
                             for s in second]
                mismatch = regions.match_regions(first, different, crops, expected=actual)
                assert mismatch.lag is None and mismatch.mismatch_end is not None, mismatch
    print('PASS: regional timing boundaries, competing seeds and spatial mismatch evidence')


if __name__ == '__main__':
    main()
