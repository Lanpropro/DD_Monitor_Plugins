"""Short and long visual searches, signed endpoints, repeats and working-set bounds."""
from dataclasses import replace
from pathlib import Path
import random
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.match_sync import engine


def check():
    rng = random.Random(20261204)
    # 10-Hz detail histories with only 30 seconds of common material at
    # the five-minute boundary. Both streams have the same time origin.
    scenes = [engine.Sample(i / 10, rng.getrandbits(512), 20, rng.randbytes(256))
              for i in range(6310)]
    main = scenes[3000:6300]
    peer = [replace(s, time=s.time + 300) for s in scenes[:3300]]
    shapes = []
    distances = engine.feature_distances

    def measure(a, b):
        shapes.append((len(a), len(b)))
        return distances(a, b)

    for a, b, lag in ((main, peer, 300), (peer, main, -300)):
        with patch.object(engine, 'feature_distances', side_effect=measure):
            coarse = engine.match_scenes(a[::2], b[::2], max_lag=300)
        assert coarse.lag is not None and abs(coarse.lag - lag) < .01, coarse
        refined = engine.refine_match(coarse, a, b)
        assert refined.refined and abs(refined.lag - lag) < .01, refined
    assert shapes and max(min(shape) for shape in shapes) <= 46, shapes

    tail = scenes[:100]
    for lag in (58, 70, 299.9):
        shifted = [replace(s, time=s.time + lag) for s in tail]
        assert engine.match_scenes(tail, shifted).lag is None
        assert abs(engine.match_scenes(tail, shifted, max_lag=300).lag - lag) < .001
    outside = [replace(s, time=s.time + 301) for s in tail]
    assert engine.match_scenes(tail, outside, max_lag=300).lag is None
    repeated = [replace(s, time=s.time+lag) for lag in (70, 200) for s in tail]
    ambiguous = engine.match_scenes(tail, repeated, max_lag=300)
    assert ambiguous.lag is None
    assert engine.refine_match(ambiguous, tail, repeated).lag is None
    print('PASS long scene search: signed 300s, legacy 55s, out-of-range rejection, ambiguity, bounded matrices')


if __name__ == '__main__':
    check()
