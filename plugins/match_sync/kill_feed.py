"""Read the two five-player rosters and event feed in the PGL CS2 broadcast."""
from collections import deque
from dataclasses import dataclass
from typing import NamedTuple

from .engine import np
from .round_kills import RoundKills, extra_badges, read_badges
from .player_names import read_players


class HudState(NamedTuple):
    roster: int | None = None
    rows: int = 0
    blue_side: int | None = None  # 0 left, 1 right
    winner: int | None = None  # 0 blue, 1 orange
    badges: tuple = ()  # (1-based player slot, round total)
    players: tuple = ()  # (slot, width, height, alpha mask)


def hud_state(frame, tracker=None):
    if (np is None or frame.format.name not in ('yuv420p', 'yuvj420p')
            or frame.width < 640 or abs(frame.width / frame.height - 16 / 9) > .03):
        return None

    def plane(p):
        return np.frombuffer(p, np.uint8, count=p.height * p.line_size).reshape(p.height, p.line_size)

    if any(p.line_size < p.width for p in frame.planes):
        return None
    y, u, v = map(plane, frame.planes)
    scale = frame.height / 1080

    def colors(left, top, right, bottom, threshold=32):
        rows = slice(round(top * scale / 2), round(bottom * scale / 2))
        cols = slice(round(left * scale / 2), round(right * scale / 2))
        delta = u[rows, cols].astype(np.int16) - v[rows, cols]
        return (delta > threshold).mean(), (delta < -threshold).mean()

    extra = extra_badges(y, scale, colors, tracker.scores if tracker else None)
    # The round announcement temporarily replaces both scores with a red
    # banner. Require its neutral lower edge to reject full-screen red cuts.
    a, b = colors(822, 46, 908, 114), colors(1012, 46, 1098, 114)
    blue_side = None
    if max(min(a[0], b[1]), min(a[1], b[0])) >= .055:
        blue_side = 0 if a[0] > b[0] else 1
    elif min(a[1], b[1]) < .4 or colors(822, 126, 1098, 132)[1] > .2:
        # PGL's WINS banner replaces the scoreboard. Check the bright
        # lettering and the team-coloured cross. The similar PLANTS cross
        # is red, with higher U than the orange winning team.
        if max(*a, *b) > .05:
            return None
        blue, orange = colors(660, 28, 710, 80)
        if max(blue, orange) < .35:
            return None
        title = y[round(50 * scale):round(102 * scale), round(795 * scale):round(1125 * scale)]
        if (title > 160).mean() < .35 or (title < 75).mean() < .25:
            return None
        if blue > orange:
            return HudState(winner=0, badges=extra)
        cross = np.s_[round(14 * scale):round(40 * scale), round(330 * scale):round(355 * scale)]
        if ((u[cross] < 109) & (v[cross].astype(np.int16) - u[cross] > 32)).mean() > .1:
            return HudState(winner=1, badges=extra)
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
    badges = read_badges(y, scale, colors, roster)
    if extra:
        badges += tuple(item for item in extra if not (roster or 0) & (1 << (item[0] - 1)))
    players = read_players(y, scale, roster, tracker.players if tracker else ())
    return HudState(roster, feed, blue_side, badges=badges, players=players)


class GameEvent(NamedTuple):
    pts: float
    kind: str
    opponents: int = 0
    start: float | None = None
    outcome: str = ''
    team: int = 0  # attacking side, 1 left or 2 right
    slot: int = 0
    total: int = 0
    round_id: int = 0
    players: tuple = ()
    duel_slots: tuple = ()


@dataclass
class _Clutch:
    start: float
    side: int | None
    opponents: int
    replies: int = 0
    marked: bool = False
    ended: bool = False
    duel_start: float | None = None
    slots: tuple = ()
    duel_slots: tuple = ()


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
        self.clutch = self.blue_side = self.winner = None
        self.last_hud = float('-inf')
        self.round_id = -1
        self._new_round()

    def _new_round(self):
        self.round_id += 1
        self.round_ended = False
        self.scores = RoundKills()
        self.players = {}
        self.candidates = {}

    def _lineup(self, side):
        # Keep the original solo player first even when the duel is on
        # the opposite side of the scoreboard. Neutral duels read left first.
        slots = [i + 1 for i in range(10) if self.roster & (1 << i)]
        if side == 1:
            slots = slots[-1:] + slots[:-1]
        return tuple(slots)

    def _names(self, slots):
        if not any(slot in self.players for slot in slots):
            return ()
        return tuple(self.players.get(slot, (slot, 0, 0, b'')) for slot in slots)

    def _mark(self, pts, outcome=''):
        clutch = self.clutch
        solo = clutch.slots[0] if clutch.side is not None else 0
        if not clutch.marked or outcome:
            self.events.append(GameEvent(pts, 'clutch', clutch.opponents, clutch.start, outcome,
                                         slot=solo, round_id=self.round_id, players=self._names(clutch.slots),
                                         duel_slots=clutch.slots if clutch.opponents == 1 else ()))
            clutch.marked = True
        if clutch.duel_start is not None:
            self.events.append(GameEvent(pts, 'clutch', 1, clutch.duel_start, outcome,
                                         slot=solo, round_id=self.round_id, players=self._names(clutch.duel_slots),
                                         duel_slots=clutch.duel_slots))

    def _duel(self, pts, start, before):
        if self.clutch is None:
            side = before.index(1) if min(before) == 1 and max(before) > 1 else None
            self.clutch = _Clutch(start, side, 1, slots=self._lineup(side))
        elif self.clutch.ended or self.clutch.opponents == 1 or self.clutch.duel_start is not None:
            return
        else:
            self.clutch.duel_start = start
            self.clutch.duel_slots = self._lineup(self.clutch.side)
        self.scores.duel = self._lineup(None)
        self._mark(pts)

    def _advance(self, pts, replies=0, ended_at=None):
        clutch = self.clutch
        if clutch is None or clutch.marked or clutch.ended:
            return
        clutch.replies += replies
        remaining = _counts(self.roster)
        clutch.ended = ended_at is not None or min(remaining) == 0
        if ended_at is None and not clutch.ended and not self.pending:
            elapsed = pts - clutch.start
        else:
            elapsed = 0 if ended_at is None else ended_at - clutch.start
        # A single reply in a brief 1v4 is still a 1v3. Duels qualify separately.
        if clutch.replies >= 2 or elapsed >= 5:
            self._mark(pts)

    def observe(self, pts, state):
        gap = self.last is None or not 0 < pts - self.last <= .75
        if gap or (state is not None and pts - self.last_hud > 6):
            if self.last is not None:
                self._new_round()
            self.clutch = self.blue_side = self.winner = None
        elif self.round_ended and state is not None and state.winner is None:
            self._new_round()
        # Store only stable, tightly cropped lettering. Once captured, it
        # survives red elimination animations and the two-camera 1v1 view.
        current = {}
        for tag in state.players if state is not None else ():
            slot = tag[0]
            if slot in self.players:
                continue
            if self.candidates.get(slot) == tag[1:3]:
                self.players[slot] = tag
                self.scores.visible_since[slot] = pts
            else:
                current[slot] = tag[1:3]
        self.candidates = current
        self._observe_roster(pts, state, gap)
        badges = state.badges if state is not None else ()
        for start, slot, total in self.scores.observe(pts, badges):
            self.events.append(GameEvent(pts, 'credit', start=start, slot=slot, total=total,
                                         round_id=self.round_id, players=self._names((slot,))))

    def _observe_roster(self, pts, state, gap):
        previous_pts = self.last
        self.last = pts
        if gap or state is None or state.winner is not None:
            self.previous = self.duel_rows = None
            self.pending.clear()
        if state is None:
            self.winner = None
            return
        if state.winner is not None:
            # Keep the previous round through the banner for late grey cards.
            self.round_ended = True
            # The last elimination need not win the round. Require two
            # consecutive result frames before settling a side's attempt.
            if self.winner == state.winner and self.clutch:
                if self.blue_side is not None:
                    winning_side = self.blue_side if state.winner == 0 else 1 - self.blue_side
                    if self.clutch.side is None:
                        self._mark(pts, 'left' if winning_side == 0 else 'right')
                    elif self.clutch.side == winning_side:
                        self._mark(pts, 'won')
                    elif self.clutch.marked:
                        self._mark(pts, 'lost')
                self.clutch = None
            self.winner = state.winner
            return
        self.last_hud = pts
        self.winner = None
        if state.blue_side is not None:
            self.blue_side = state.blue_side
        alive, feed = state.roster, state.rows
        # The broadcast replaces both rosters with two cameras in a 1v1.
        # Require a known 1v1 and a new feed row. The previous elimination
        # may still be displayed when the last player goes down.
        if self.duel_rows is not None:
            # The animated camera transition briefly looks like fresh cards.
            if feed > self.duel_rows:
                self.events.append(GameEvent(pts, 'kill', round_id=self.round_id))
                self.scores.deaths.append((pts, 0))
                self.previous = self.duel_rows = None
                self._advance(pts, ended_at=pts)
            else:
                self.duel_rows = feed
                self._advance(pts)
            return
        if alive is None:
            if self.previous is not None and _counts(self.roster) == (1, 1):
                self.duel_rows = feed
            return
        if self.previous is None:
            self.previous = self.roster = alive
            if min(_counts(alive)) > 1:
                self.clutch = None
            return
        if alive == self.previous == 0b11111_11111:
            if self.roster != alive or any(self.scores.totals.values()):
                self._new_round()
            self.roster = alive
            self.clutch = None
        self.scores.baseline(alive & self.previous)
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
                team = 2 if i < 5 else 1
                self.events.append(GameEvent(first, 'kill', team=team, round_id=self.round_id))
                self.scores.deaths.append((first, team))
                self.scores.fallen[i + 1] = first
                self.roster &= ~bit
                last_kill = first if last_kill is None else max(first, last_kill)
        # Keep the original 1vN when it reaches a duel. Joining mid-duel
        # requires a stable pair of cards on a recognised scoreboard.
        previous_counts = _counts(before)
        remaining = _counts(self.roster)
        if remaining == (1, 1) and last_kill is not None:
            self._duel(pts, last_kill, previous_counts)
        elif (remaining == (1, 1) and alive == self.previous == self.roster
              and state.blue_side is not None and not self.pending):
            self._duel(pts, previous_pts, previous_counts)
        elif last_kill is not None and min(previous_counts) > 1 and min(remaining) == 1:
            side = remaining.index(1)
            self.clutch = _Clutch(last_kill, side, max(remaining), slots=self._lineup(side))
        elif self.clutch:
            replies = 0
            if self.clutch.side is not None:
                opponent = 1 - self.clutch.side
                replies = previous_counts[opponent] - remaining[opponent]
            self._advance(pts, replies, ended_at=last_kill if min(remaining) == 0 else None)
        self.previous = alive
