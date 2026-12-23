"""本机可见播放计时。每个账号单独保存北京时间自然日合计，房间 0 表示去重时长。"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
import time

from .events import TZ


class WatchTimer:
    def __init__(self):
        self.previous = set()
        self.last = None
        self.pending = Counter()
        self.names = {}
        self.saved_at = time.monotonic()

    def sample(self, rooms, now, wall_ms):
        # 复用本体播放状态，只计相邻两次都可见播放的房间。跳过休眠、长阻塞。
        shared = self.previous.intersection(rooms)
        elapsed = now - self.last if self.last is not None else 0
        self.previous = set(rooms)
        self.last = now
        if not shared or not 0 < elapsed <= 2000:
            return
        day = datetime.fromtimestamp(wall_ms // 1000, TZ).date()
        midnight = int(datetime(day.year, day.month, day.day, tzinfo=TZ).timestamp()) * 1000
        today = min(elapsed, wall_ms - midnight)
        for date, duration in ((day, today), (day - timedelta(days=1), elapsed - today)):
            if duration:
                key = date.isoformat()
                self.pending[key, 0] += duration
                for rid in shared:
                    self.pending[key, rid] += duration
                    self.names[rid] = rooms[rid]["uname"]

    def drain(self):
        rows = [(day, rid, ms, self.names.get(rid, "")) for (day, rid), ms in self.pending.items()]
        self.pending.clear()
        self.names.clear()
        self.saved_at = time.monotonic()
        return rows


def save(directory, rows):
    with closing(sqlite3.connect(directory / "watch.sqlite3")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS watched (
            day TEXT, room INTEGER, ms INTEGER NOT NULL, name TEXT,
            PRIMARY KEY(day, room))""")
        db.executemany("""INSERT INTO watched VALUES(?,?,?,?)
            ON CONFLICT(day, room) DO UPDATE SET ms=ms+excluded.ms, name=excluded.name""", rows)


def summary(directory, names, start, end, now):
    path = directory / "watch.sqlite3"
    if not path.exists():
        return [], {}
    with closing(sqlite3.connect(path)) as db, db:
        days = [row[0] for row in db.execute("SELECT day FROM watched WHERE room=0 AND day<=? ORDER BY day",
                                            (now.date().isoformat(),))]
        totals = {}
        for rid, duration, name, _ in db.execute("""
            SELECT room, SUM(ms), name, MAX(day) FROM watched WHERE day BETWEEN ? AND ? GROUP BY room
            """, (start.date().isoformat() if start else "", end.date().isoformat())):
            totals[rid] = duration
            if rid:
                names.setdefault(rid, name)
    return days, totals
