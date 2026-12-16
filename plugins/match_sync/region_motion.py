"""Verify a shared game region using spatially separated changes over time."""
from .engine import HISTORY_SECONDS, Match, np


def _motion_history(frames, crop, cv2):
    # The decoder retains region frames at 10 Hz. Start a new sequence at a gap.
    times = np.asarray([frame[0] for frame in frames])
    gaps = np.flatnonzero(np.diff(times) > .16)
    start = int(gaps[-1] + 1) if len(gaps) else 0
    times = times[start:]
    if len(times) < 120:
        return None
    ticks = np.arange(times[0], times[-1] + .045, .1)
    right = np.searchsorted(times, ticks).clip(1, len(times) - 1)
    left = right - 1
    indices = np.where(abs(times[left] - ticks) <= abs(times[right] - ticks), left, right)
    if np.any(abs(times[indices] - ticks) > .055) or np.any(np.diff(indices) <= 0):
        return None
    x, y, w, h = crop
    image = frames[start][1]
    left, top = round(x * image.width()), round(y * image.height())
    width, height = round(w * image.width()), round(h * image.height())
    cells = []
    for index in indices:
        image = frames[start + index][1]
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
        cells.append(cv2.resize(pixels[top:top + height, left:left + width], (16, 8), interpolation=cv2.INTER_AREA))
    cells = np.asarray(cells, dtype=np.float32)
    # Leave space between the four patches. A single badge straddling the centre
    # and uniform whole-screen flashes cannot supply distributed motion.
    patches = np.stack([cells[:, y:y + 3, x:x + 6].reshape(len(cells), -1)
                        for y in (0, 5) for x in (0, 10)])
    changes = patches[:, 2:] - patches[:, :-2]
    changes -= np.median(changes, axis=2, keepdims=True)
    return times[indices][2:], patches[:, 2:], changes


def _scan(tail, history, cv2):
    at, appearance, motion = tail
    bt, peer_appearance, peer_motion = history
    count = 118  # twelve seconds, less the two-frame difference
    if min(len(at), len(bt)) < count:
        return []
    starts = np.arange(len(bt) - count + 1)
    support = np.ones((4, len(starts)), dtype=np.float32)
    for block in range(4):
        for begin, end in ((0, 57), (60, count)):
            template = motion[block, -count:][begin:end]
            series = peer_motion[block, begin:len(bt) - count + end]
            # Both separated time segments need visible changes on both streams.
            # Require moving content in several corresponding cells. A badge
            # touching one corner of two patches cannot provide both votes.
            active = np.mean(template ** 2, axis=0) >= .25
            if np.count_nonzero(active) < 4:
                support[block] = 0
                break
            energy = np.cumsum(series ** 2, axis=0, dtype=np.float64)
            energy = np.vstack([np.zeros(energy.shape[1]), energy])
            duration = end - begin
            scores = cv2.matchTemplate(series, template, cv2.TM_CCORR_NORMED).ravel()
            shared = (energy[duration:] - energy[:-duration] >= .25 * duration) & active
            scores[shared.sum(axis=1) < 4] = 0
            np.minimum(support[block], scores, out=support[block])
    # Require two separate patches to agree, plus similar recent appearance there.
    # Evaluate the latest pictures individually so a cutaway cannot be averaged out.
    for index in np.flatnonzero(np.partition(support, 2, axis=0)[2] > .3):
        other = peer_appearance[:, index + count - 10:index + count]
        errors = abs(appearance[:, -10:] - other).mean(axis=2)
        support[errors.max(axis=1) > 26, index] = 0
    scores = np.partition(support, 2, axis=0)[2]
    return [(float(np.median(bt[index:index + count] - at[-count:])), float(scores[index]))
            for index in np.flatnonzero(scores > .3)]


def match_region_motion(reference, other, crops, cv2, *, max_lag=HISTORY_SECONDS - 5):
    a, b = (_motion_history(frames, crop, cv2) for frames, crop in zip((reference, other), crops))
    if a is None or b is None:
        return None
    # Comparing each recent tail against all of its peer's history evaluates all
    # offsets with enough overlap, including repeated sequences far from a coarse guess.
    scores = _scan(a, b, cv2) + [(-lag, score) for lag, score in _scan(b, a, cv2)]
    ranked = sorted(((score, lag) for lag, score in scores if abs(lag) <= max_lag), reverse=True)
    if not ranked or ranked[0][0] < .45:
        return None
    score, lag = ranked[0]
    if any(other_score >= score - .12 and abs(other_lag - lag) >= .18 for other_score, other_lag in ranked):
        return None
    return Match(lag, .5 + score / 2, '已验证共同区域中多处画面的连续变化', refined=True,
                 evidence_end=min(a[0][-1], b[0][-1] - lag), regions=crops)
