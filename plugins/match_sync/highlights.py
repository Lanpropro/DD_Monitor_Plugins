"""Live group highlights and local replay markers with broadcast nameplates."""
from bisect import insort
from collections import deque
from dataclasses import dataclass, field, replace
from math import sqrt

from .engine import RATE, audioop
from .event_scoring import RoundScoring


@dataclass(frozen=True)
class Highlight:
    stamp: float
    kind: str
    score: int
    rooms: int
    voices: int
    chat_ratio: float
    kills: int = 0
    opponents: int = 0
    outcome: str = ''
    kill_teams: int = 0
    credits: tuple = ()
    players: tuple = field(default=(), repr=False)
    reason: str = ''

    @property
    def featured(self):
        return self.kind == 'match' and bool(self.reason) and self.score >= 90


def _level(pcm):
    if audioop is not None:
        return audioop.rms(pcm, 2)
    samples = memoryview(pcm).cast('h')[::31]
    return sqrt(sum(x * x for x in samples) / max(1, len(samples)))


def _same_audio(first, second):
    # Compare recent RMS envelopes, including gain-scaled copies of a common feed.
    size = min(len(first), len(second), 12)
    if size < 8:
        return False
    x, y = list(first)[-size:], list(second)[-size:]
    a, b = sum(x) / size, sum(y) / size
    cross = sum((u - a) * (v - b) for u, v in zip(x, y))
    energy = sqrt(sum((u - a) ** 2 for u in x) * sum((v - b) ** 2 for v in y))
    return cross > .97 * energy


class _Source:
    def __init__(self, now):
        self.started = now
        self.levels = deque(maxlen=160)
        self.counts = deque(maxlen=160)
        self.senders = {}
        self.messages = self.keywords = self.match_words = 0
        self.last_target = None

    def chat(self, stamp, event):
        sender = event.get('uid')
        if not sender or sender == '0':
            sender = event.get('uname')
        text = str(event.get('text', ''))[:128]
        token = hash(sender or text)
        if stamp - self.senders.get(token, -10) < 1.5:
            return
        self.senders[token] = stamp
        self.messages += 1
        self.keywords += int(any(word in text for word in ('666', '卧槽', '牛逼', '哈哈', '？？', '??', '😂', '🤣', '啊啊'))
                             or bool(event.get('emoticon')))
        self.match_words += int(any(word in text for word in ('五杀', '四杀', '三杀', '翻盘', '绝杀', '进球', '超车', '残局', '灭队')))

    def sample(self, now, target, level):
        self.last_target = target
        self.levels.append(level)
        if self.senders:
            self.senders = {key: t for key, t in self.senders.items() if now - t < 1.5}
        self.counts.append((now, self.messages, self.keywords, self.match_words))
        self.messages = self.keywords = self.match_words = 0
        if now - self.started < 15 or len(self.levels) < 45:
            return None
        levels = list(self.levels)
        # Commentary alternates speech with pauses. Compare sustained peaks to
        # the upper part of the normal range, not to the quiet pauses.
        baseline_levels = sorted(levels[:-12])
        normal = max(450, baseline_levels[len(baseline_levels) * 7 // 10])
        peak = sorted(levels[-6:])[-2]
        loud = peak >= max(2000, normal * 2.6)
        recent = [item for item in self.counts if item[0] > now - 3]
        count = sum(item[1] for item in recent)
        baseline = sum(item[1] for item in self.counts) - count
        expected = max(1, 3 * baseline / max(1, now - 3 - self.counts[0][0]))
        ratio = count / expected
        burst = count >= 5 and ratio >= 2.5
        hot = sum(item[2] for item in recent) >= 3
        match = sum(item[3] for item in recent) >= 2
        if not loud and not burst:
            return None
        return loud, round(ratio, 1) if burst else 0, hot, match, peak / normal


class HighlightDetector:
    def __init__(self):
        self.markers = []
        self.sources = {}
        self.tick = self.cluster_start = float('-inf')
        self.main = None
        self.last_clutches = {}
        self.round = None
        self.cutoff = float('-inf')
        self.kill_round = None
        self.uncredited = []
        self.last_kill = self.last_signal = None
        self.samples = self.messages = 0

    def snapshot(self):
        return dict(sources=len(self.sources), samples=self.samples, messages=self.messages,
                    total=len(self.markers), markers=[
                        {k: v for k, v in vars(m).items() if k != 'players'} for m in self.markers[-12:]])

    def chat(self, stamp, room, event):
        source = self.sources.get(room)
        if source is not None and event.get('kind', 'danmaku') == 'danmaku':
            source.chat(stamp, event)
            self.messages += 1

    def update(self, viewer, now, clock, shifts):
        if now - self.tick < .25:
            return
        self.tick = now
        primary = viewer.alignment.reference
        if primary != self.main:
            self.main = primary
            self.last_clutches.clear()
            self.round = None
            self.sources.clear()
            self.cluster_start = float('-inf')
            self.last_kill = self.last_signal = None
        self.cutoff = now - viewer.replay.seconds
        while self.markers and self.markers[0].stamp < self.cutoff:
            self.markers.pop(0)
        active = {key: row.decoder.history for key, row in viewer.rows.items()
                  if row.decoder is not None and not row.paused and row.sync_state == '已同步'
                  and key in shifts and key not in viewer.independent_playback}
        if primary not in active or viewer.sync_waiting:
            active.clear()
        for key in self.sources.keys() - active.keys():
            del self.sources[key]
        if primary in active:
            if self.round is not None and self.round.key[0] != id(active[primary]):
                self.round = None
                self.last_signal = None
                self.cluster_start = float('-inf')
            previews = getattr(viewer.rows[primary].decoder, 'preview_frames', None)
            if previews is not None:
                for age, event in previews.take_events(active[primary], clock + shifts[primary]):
                    if event.kind == 'kill':
                        self._kill(now - age, event, active[primary])
                    elif event.kind == 'credit':
                        self._credit(event, active[primary])
                    elif event.kind == 'clutch':
                        self._clutch(event, active[primary], now - age, now - viewer.replay.seconds)
        signals = []
        for key, history in active.items():
            target = clock + shifts[key]
            source = self.sources.get(key)
            if source is not None and target == source.last_target:
                continue
            if source is None or not 0 < target - source.last_target < 1:
                source = self.sources[key] = _Source(now)
            pcm = history.pcm_at(target - .125, RATE // 8)
            signal = source.sample(now, target, _level(pcm))
            self.samples += 1
            if signal:
                signals.append((source, *signal))
        if signals:
            self._detect(now, signals)

    def _game(self, event, history, stamp):
        key = id(history), event.round_id
        if self.round is None or self.round.key != key:
            self.round = RoundScoring(key)
        self.round.latest = max(self.round.latest, stamp)
        # A reaction can lead the first confirmed elimination by a few seconds.
        signal = self.last_signal
        if signal and signal.kind == 'match' and abs(signal.stamp - stamp) <= 4 and signal in self.markers:
            self.last_signal = replace(signal, kind='reaction')
            self.markers[self.markers.index(signal)] = self.last_signal
            if signal.voices >= 2:
                self.round.cheers.append(self.last_signal)

    def _score(self):
        picks = [m for m in self.round.picks() if m.stamp >= self.cutoff]
        if picks == self.round.shown:
            return
        for old in self.round.shown:
            if old in self.markers:
                self.markers.remove(old)
        for mark in picks:
            insort(self.markers, mark, key=lambda m: m.stamp)
        self.round.shown = picks

    def _clutch(self, event, history, confirmed, cutoff):
        # The preview queue releases the event on confirmation, but replay
        # starts at the first 1vN. Keep that position if playback delay drifts.
        key = id(history), event.round_id, event.start
        stamp = confirmed - (event.pts - event.start)
        # 1vN and its 1v1 can both receive the same round result.
        last = self.last_clutches.get(event.opponents)
        if last and last[0] == key:
            previous = last[1]
            if previous not in self.markers:
                return
            self.markers.remove(previous)
            stamp = previous.stamp
        if stamp < cutoff:
            return
        marker = Highlight(stamp, 'clutch', 0, 1, 0, 0, opponents=event.opponents, outcome=event.outcome,
                           players=event.players)
        self.last_clutches[event.opponents] = key, marker
        insort(self.markers, marker, key=lambda m: m.stamp)
        self._game(event, history, confirmed)
        self.round.clutch(event, marker, confirmed)
        self._score()

    def _kill(self, stamp, event=None, history=None):
        previous = self.last_kill
        team = event.team if event else 0
        current = id(history), event.round_id if event else 0
        if (previous is not None and self.kill_round == current
                and 0 <= stamp - previous.stamp <= 3 and previous in self.markers):
            self.markers.remove(previous)
            self.last_kill = replace(previous, kills=previous.kills + 1, kill_teams=previous.kill_teams | team)
        else:
            self.kill_round = current
            self.uncredited.clear()
            self.last_kill = Highlight(stamp, 'kill', 0, 1, 0, 0, 1, kill_teams=team)
        if event is not None:
            self._game(event, history, stamp)
            self.uncredited.append((event.pts, team))
        insort(self.markers, self.last_kill, key=lambda marker: marker.stamp)

    def _credit(self, event, history):
        # Counter updates are delayed. Only credit the exact elimination in
        # the current group, never an older group or a different decoder.
        marker = self.last_kill
        key = event.start, 1 if event.slot <= 5 else 2
        if key not in self.uncredited:
            key = event.start, 0  # 1v1 camera without a visible roster
        if (self.kill_round != (id(history), event.round_id)
                or key not in self.uncredited or marker not in self.markers):
            return
        self.uncredited.remove(key)
        credits = {slot: (count, total) for slot, count, total in marker.credits}
        count = credits.get(event.slot, (0, 0))[0]
        credits[event.slot] = count + 1, event.total
        updated = tuple((slot, *values) for slot, values in sorted(credits.items()))
        players = {p[0]: p for p in marker.players + event.players}
        self.last_kill = replace(marker, credits=updated, players=tuple(players.values()))
        self.markers[self.markers.index(marker)] = self.last_kill
        if self.round and self.round.key == self.kill_round:
            self.round.credit(event, self.last_kill)
            self._score()

    def _detect(self, now, signals):
        voices = []
        rooms = 0
        ratio = strength = 0
        hot = match = False
        for source, loud, chat, excited, game, gain in signals:
            if loud and not any(_same_audio(source.levels, other) for other in voices):
                voices.append(source.levels)
                strength = max(strength, gain)
            elif not chat:
                continue
            rooms += 1
            ratio = max(ratio, chat)
            hot |= excited
            match |= game and bool(chat)
        # A busy chat on one channel does not turn a single commentator's
        # volume spike into agreement between two independent voices.
        if match or (len(voices) >= 2 and (strength >= 3.5 or hot or ratio >= 4)):
            kind = 'match'
        elif (hot and ratio >= 5) or (rooms >= 2 and ratio and (hot or strength >= 4.5)):
            kind = 'reaction'
        else:
            return
        # Keep the generic signal classifier for other broadcasts. During
        # detected play the game decides highlights. Voices keep their lane.
        in_game = self.round is not None and now - self.round.latest <= 60
        if in_game:
            kind = 'reaction'
        score = min(100, 40 + 20 * (rooms >= 2) + 10 * hot + 10 * match
                    + int(min(20, ratio * 3)) + int(min(25, strength * 5)))
        stamp = now - (1 if voices else 3)
        if in_game and len(voices) >= 2:
            cheer = Highlight(stamp, kind, score, rooms, len(voices), ratio)
            self.round.cheers.append(cheer)
            self._score()
        # A sequence of close peaks must not move a later event back to the
        # start of a whole round. Only upgrade the initial reaction briefly.
        age = now - self.cluster_start
        if self.last_signal is not None and age < 4:
            previous = self.last_signal
            if (previous.kind == 'match', previous.score) >= (kind == 'match', score):
                return
            stamp = previous.stamp
            self.markers.remove(previous)
        elif age < 12:
            return
        else:
            self.cluster_start = now
        self.last_signal = Highlight(stamp, kind, score, rooms, len(voices), ratio)
        insort(self.markers, self.last_signal, key=lambda marker: marker.stamp)
