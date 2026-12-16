"""Grade confirmed PGL events independently of the raw replay lanes."""
from dataclasses import replace


class RoundScoring:
    def __init__(self, key):
        self.key = key
        self.personal = {}
        self.credits = {}
        self.attempt = self.duel = None
        self.cheers = []
        self.shown = []
        self.latest = float('-inf')

    def credit(self, event, group):
        # Use individual eliminations, not the number of victims in a trade.
        self.credits.setdefault(event.slot, []).append((event.start, event.total))
        for slot, count, total in group.credits:
            if slot != event.slot:
                continue
            if total >= 4:
                count = total
                reason, score = ('回合五杀', 99) if total == 5 else ('回合四杀', 92)
            elif count >= 3:
                reason, score = '个人三杀', 78
            else:
                return
            players = tuple(p for p in group.players if p[0] == slot)
            mark = replace(group, kind='match', score=score, reason=reason, rooms=0,
                           kills=count, credits=((slot, count, total),), players=players)
            self.personal[slot] = mark

    def clutch(self, event, marker, confirmed):
        if event.opponents == 1:
            self.duel = event, marker, confirmed
        else:
            self.attempt = event, marker, confirmed

    def _cheer(self, *stamps):
        return max((s for s in self.cheers if any(abs(s.stamp - t) <= 4 for t in stamps)),
                   key=lambda s: s.score, default=None)

    @staticmethod
    def _boost(mark, cheer):
        if cheer is None:
            return mark
        return replace(mark, score=min(100, mark.score + 12), voices=cheer.voices,
                       rooms=cheer.rooms, chat_ratio=cheer.chat_ratio)

    def _finish(self):
        # An attempt and its subsequent duel share one decision. A late win
        # banner must never move the replay point to the end of the round.
        if self.attempt:
            event, mark, end = self.attempt
            n = event.opponents
            hits = sum(t > event.start for t, _ in self.credits.get(event.slot, ()))
            key_times = [mark.stamp, end]
            if self.duel:
                key_times.append(self.duel[1].stamp)
            cheer = self._cheer(*key_times)
            if mark.outcome == 'won':
                score = 84 if n == 2 else min(99, 94 + 2 * (n - 3))
                return event.slot, self._boost(replace(mark, kind='match', rooms=0, score=score,
                                                      reason=f'1v{n} 翻盘'), cheer)
            if mark.outcome == 'lost' and (hits == n or (n >= 4 and hits >= n - 1)):
                # A short final exchange can follow a long period of waiting.
                stamp = self.duel[1].stamp if n == 2 and self.duel else mark.stamp
                return event.slot, self._boost(replace(mark, kind='match', rooms=0, score=82,
                                                      stamp=stamp, kills=hits, reason=f'1v{n} 惜败'), cheer)

        if self.duel:
            event, mark, end = self.duel
            if mark.outcome:
                cheer = self._cheer(mark.stamp, end)
                # Both finalists must have made a real contribution. Ordinary
                # duels need additional corroboration from independent voices.
                totals = [self.credits.get(slot, ()) for slot in event.duel_slots]
                active = len(totals) == 2 and all(totals)
                if active and (cheer or min(hits[-1][1] for hits in totals) >= 3):
                    return event.slot, self._boost(replace(mark, kind='match', score=78, rooms=0,
                                                          reason='1v1 决胜'), cheer)
        return None

    def picks(self):
        picks = {slot: self._boost(m, self._cheer(m.stamp)) for slot, m in self.personal.items()}
        finish = self._finish()
        if finish:
            slot, mark = finish
            if slot not in picks or mark.score >= picks[slot].score:
                picks[slot] = mark
        return list(picks.values())
