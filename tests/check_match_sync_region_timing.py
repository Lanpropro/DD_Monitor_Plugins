"""A coarse seed may truncate the better side of a regional timing comparison."""
import argparse
from pathlib import Path
import sys
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    import numpy as np
    from plugins.match_sync import engine, regions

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
    with patch.object(regions, 'region_samples', side_effect=lambda samples, crop: samples), \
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
    print('PASS: ambiguous search edges rejected, supported boundary and competing regional seed preserved')


if __name__ == '__main__':
    main()
