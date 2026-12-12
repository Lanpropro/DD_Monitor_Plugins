"""Keep the original player lettering from PGL's live nameplates, without OCR."""
from .engine import np


def read_players(y, scale, roster, known):
    if scale < 2 / 3 or not roster:
        return ()
    tags = []
    for i in range(10):
        if i + 1 in known or not roster & (1 << i):
            continue
        # Text is aligned to the outside edge. Spectator focus can tint
        # the lettering and move the inner edge closer to the statistics.
        left = 47 if i < 5 else 1786
        top = 566 + 102 * (i % 5)
        tile = y[round(top * scale):round((top + 26) * scale),
                 round(left * scale):round((left + 88) * scale)]
        base = int(max(tile[0].mean(), tile[-1].mean()))
        peak = int(tile.max())
        if base > 115 or peak < 160 or peak - base < 75:
            continue
        yy, xx = np.nonzero(tile > base + .49 * (peak - base))
        if not len(xx):
            continue
        x1, x2 = int(xx.min()), int(xx.max()) + 1
        y1, y2 = int(yy.min()), int(yy.max()) + 1
        w, h = x2 - x1, y2 - y1
        if not x1 or not y1 or x2 == tile.shape[1] or y2 == tile.shape[0]:
            continue
        edge = x1 if i < 5 else tile.shape[1] - x2
        if edge > 9 * scale or not 12 * scale <= h <= 22 * scale or not 13 * scale <= w <= 83 * scale:
            continue
        if not .24 < len(xx) / (w * h) < .85:
            continue
        box = tile[y1 - 1:y2 + 1, x1 - 1:x2 + 1].astype(np.float32)
        alpha = np.clip(((box - base) / (peak - base) - .18) * (255 / .63), 0, 255)
        tags.append((i + 1, w + 2, h + 2, alpha.astype(np.uint8).tobytes()))
    return tuple(tags)
