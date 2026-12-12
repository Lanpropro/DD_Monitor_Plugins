"""Read the two five-player rosters and event feed in the PGL CS2 broadcast."""
from collections import deque
from typing import NamedTuple

from .engine import np


def hud_state(frame):
    if (np is None or frame.format.name not in ('yuv420p', 'yuvj420p')
            or frame.width < 640 or abs(frame.width / frame.height - 16 / 9) > .03):
        return None

    def plane(p):
        return np.frombuffer(p, np.uint8, count=p.height * p.line_size).reshape(p.height, p.line_size)

    if any(p.line_size < p.width for p in frame.planes):
        return None
    y, u, v = map(plane, frame.planes)
    scale = frame.height / 1080

    def colors(left, top, right, bottom):
        rows = slice(round(top * scale / 2), round(bottom * scale / 2))
        cols = slice(round(left * scale / 2), round(right * scale / 2))
        delta = u[rows, cols].astype(np.int16) - v[rows, cols]
        return (delta > 32).mean(), (delta < -32).mean()

    # The round announcement temporarily replaces both scores with a red
    # banner. Require its neutral lower edge to reject full-screen red cuts.
    a, b = colors(822, 46, 908, 114), colors(1012, 46, 1098, 114)
    if max(min(a[0], b[1]), min(a[1], b[0])) < .055:
        if min(a[1], b[1]) < .4 or colors(822, 126, 1098, 132)[1] > .2:
            return None
    # Require the full-width name cards. The director's replay uses compact
    # portraits, and a low-HP player can have red instead of white digits.
    alive = names = 0
    for i in range(10):
        left = 44 if i < 5 else 1700
        top = 562 + 102 * (i % 5)
        card = y[round(top * scale):round((top + 48) * scale),
                 round(left * scale):round((left + 170) * scale)]
        if (card < 100).mean() > .65 and (card > 210).mean() > .007:
            names |= 1 << i
        x = 68 if i < 5 else 1852
        cy = 632 + 102 * (i % 5)
        digits = y[round((cy - 9) * scale):round((cy + 9) * scale),
                   round((x - 23) * scale):round((x + 23) * scale)]
        if (digits > 205).mean() > .045:
            alive |= 1 << i
    feed = 0
    for top in (142, 181, 220):
        blue, orange = colors(1510, top + 7, 1880, top + 29)
        panel = y[round(top * scale):round((top + 35) * scale), round(1750 * scale):round(1875 * scale)]
        if min(blue, orange) > .005 and (panel < 88).mean() > .48:
            feed += 1
    roster = alive | names if names.bit_count() >= 2 else None
    return roster, feed


class GameEvent(NamedTuple):
    pts: float
    kind: str
    opponents: int = 0


def _counts(roster):
    return (roster & 31).bit_count(), (roster >> 5).bit_count()


class KillFeed:
    """Track new eliminations in media time, independent of live playback delay."""

    def __init__(self):
        self.events = deque(maxlen=512)
        self.previous = None
        self.pending = {}
        self.last = None
        self.duel_rows = None

    def observe(self, pts, state):
        if state is None or self.last is None or not 0 < pts - self.last <= .75:
            self.previous = None
            self.duel_rows = None
            self.pending.clear()
        self.last = pts
        if state is None:
            return
        alive, feed = state
        # The broadcast replaces both rosters with two cameras in a 1v1.
        # Require a known 1v1 and a new feed row. The previous elimination
        # may still be displayed when the last player goes down.
        if self.duel_rows is not None:
            # The animated camera transition briefly looks like fresh cards.
            if feed > self.duel_rows:
                self.events.append(GameEvent(pts, 'kill'))
                self.previous = self.duel_rows = None
            else:
                self.duel_rows = feed
            return
        if alive is None:
            if self.previous is not None and _counts(self.roster) == (1, 1):
                self.duel_rows = feed
            return
        if self.previous is None:
            self.previous = self.roster = alive
            return
        if alive == self.previous == 0b11111_11111:
            self.roster = alive
        before = self.roster
        last_kill = None
        lost = self.roster & ~alive
        for i in range(10):
            bit = 1 << i
            if not (lost & bit):
                self.pending.pop(bit, None)
                continue
            first = self.pending.setdefault(bit, pts)
            if pts - first > 1.25:
                self.roster &= ~bit
                before &= ~bit
            elif feed and not (self.previous & bit):
                self.events.append(GameEvent(first, 'kill'))
                self.roster &= ~bit
                last_kill = first if last_kill is None else max(first, last_kill)
        # Start once, on the confirmed elimination that leaves a lone player.
        # A cut back into an existing 1vN or its later 1v1 is not a new clutch.
        if last_kill is not None and min(_counts(before)) > 1:
            remaining = _counts(self.roster)
            if min(remaining) == 1:
                self.events.append(GameEvent(last_kill, 'clutch', max(remaining)))
        self.previous = alive
