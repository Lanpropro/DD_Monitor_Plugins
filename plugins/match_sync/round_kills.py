"""Read PGL's per-round counters and match increases to confirmed eliminations."""
from .engine import np


# White-on-black digits on the inner edge of the two player lists.
_DIGITS = (
    '01111 11111 00111 00111 00111 00111 00111',
    '11110 00110 00110 00110 01100 11110 11111',
    '11110 00110 01110 01110 00110 00111 11110',
    '00110 01110 11110 11011 11111 00011 00011',
    '11111 11111 11000 11110 00011 11111 11110',
)
if np is not None:
    _GLYPHS = np.array([list(map(int, d.replace(' ', ''))) for d in _DIGITS], dtype=bool)


def _digit(crop):
    if crop[:, :2].mean() > 85 or crop[:, -2:].mean() > 85:
        return 0
    white = crop > 150
    yy, xx = np.nonzero(white)
    if not len(xx):
        return 0
    x1, x2 = xx.min(), xx.max()
    y1, y2 = yy.min(), yy.max()
    h = y2 - y1 + 1
    if not .58 * len(crop) <= h <= .94 * len(crop) or not .30 * h <= x2 - x1 + 1 <= .92 * h:
        return 0
    rows = np.rint(np.linspace(y1 + .7, y2 - .7, 7)).astype(int)
    cols = np.rint(np.linspace(x1 + .5, x2 - .5, 5)).astype(int)
    errors = (_GLYPHS != white[np.ix_(rows, cols)].ravel()).sum(1)
    best, second = errors.argsort()[:2]
    return int(best) + 1 if errors[best] <= 7 and errors[second] - errors[best] >= 2 else 0


def read_badges(y, scale, colors, roster):
    if scale < 2 / 3 or not roster or roster == 1023:
        return ()
    found = []
    for i in range(10):
        if not roster & (1 << i):
            continue
        top = 564 + 102 * (i % 5)
        # The observed player's card is shifted towards the centre.
        for x in ((240, 252) if i < 5 else (1680, 1668)):
            row = y[round((top + 67) * scale)]
            if row[round((x - 7) * scale)] > 95 or row[round((x + 7) * scale)] > 95:
                continue
            if max(colors(x - 6, top + 38, x + 6, top + 52, threshold=25)) < .46:
                continue
            value = _digit(y[round((top + 56) * scale):round((top + 75) * scale),
                             round((x - 8) * scale):round((x + 8) * scale)])
            if value:
                found.append((i + 1, value))
                break
    return tuple(found)


class RoundKills:
    """An increase can precede the roster change or follow it by a few frames."""

    def __init__(self):
        self.totals = {}
        self.previous = {}
        self.pending = {}
        self.deaths = []

    def baseline(self, stable):
        # Even on a mid-round join, five surviving opponents imply zero
        # earlier eliminations by this side. Never overwrite known totals.
        if stable & 31 == 31:
            for slot in range(6, 11):
                self.totals.setdefault(slot, 0)
        if stable >> 5 == 31:
            for slot in range(1, 6):
                self.totals.setdefault(slot, 0)

    def observe(self, pts, badges):
        self.deaths = [(t, team) for t, team in self.deaths if pts - t <= 1.25]
        for slot, total in badges:
            old = self.totals.get(slot)
            if self.previous.get(slot) != total or (old is not None and total <= old):
                continue
            self.totals[slot] = total
            # Joining mid-round must not turn an existing total into a streak.
            if old is None:
                continue
            start, base = self.pending.get(slot, (pts, old))
            self.pending[slot] = start, base
        self.previous = dict(badges)
        for slot, (start, base) in list(self.pending.items()):
            if pts - start > .75:
                del self.pending[slot]
                continue
            team = 1 if slot <= 5 else 2
            deaths = [t for t, side in self.deaths if side == team]
            count = self.totals[slot] - base
            if len(deaths) < count:
                continue
            del self.pending[slot]
            for number, t in enumerate(deaths[-count:], base + 1):
                self.deaths.remove((t, team))
                yield t, slot, number
