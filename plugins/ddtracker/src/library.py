"""按 UID 隔离的追加式本地归档。采集和补录只在工作进程的事件循环落盘。"""
from collections import Counter
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import uuid

from . import events as E
from . import report

LABELS = {"DANMU_MSG": "弹幕", "SEND_GIFT": "礼物", "SUPER_CHAT_MESSAGE": "醒目留言",
          "GUARD_BUY": "上舰", "LIKE_INFO_V3_CLICK": "点赞"}
ROOM_ACTIVITY = frozenset(("弹幕", "礼物", "醒目留言", "上舰", "点赞"))
PAGE_SIZE = 100


def kind(e):
    code = e.get("cmd", "")
    if E._is_entry_event(e):
        return "进房"
    if code.startswith("LIKE_INFO"):
        return "点赞"
    return LABELS.get(code, "互动")


def describe(e):
    name = E._event_body(e)
    if e.get("cmd") == "GUARD_BUY":
        name += " · %s 个月" % (e.get("num") or 1)
    elif e.get("cmd") == "SEND_GIFT":
        name += " × %s" % (e.get("num") or 1)
        if e.get("free"):
            name += " · 免费"
    if e.get("estimated"):
        name += " · 估算"
    return name


def acquire(directory):
    """进程退出时由操作系统释放；不写 PID、登录信息或启动命令。"""
    handle = (directory / "collector.lock").open("a+b")
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError("此账号的数据目录正由其他采集进程使用") from exc
    return handle


class Library:
    def __init__(self, root, uid, limit_mb=64):
        self.uid = int(uid)
        if self.uid <= 0:
            raise ValueError("无有效账号")
        self.directory = Path(root).resolve() / str(self.uid)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = acquire(self.directory)
        self.limit = max(1, int(limit_mb)) * 1024 * 1024
        self.run_id = uuid.uuid4().hex[:12]
        self.bad_lines = 0
        self.raw = []
        self.names = {}
        self._version = -1
        self._clean = []
        self._file = None
        self.parts = sorted(self.directory.glob("live_events.[0-9][0-9][0-9][0-9][0-9][0-9].jsonl"))
        try:
            for part in self.parts:
                with part.open("rb") as source:
                    for line in source:
                        if not line.strip():
                            continue
                        try:
                            e = json.loads(line)
                            if int(e["uid"]) != self.uid:
                                continue
                            rid = int(e["room"])
                            if not (rid > 0 and 1230768000000 <= int(e["ts"]) <= 4102444800000
                                    and math.isfinite(E.yuan_of(e)) and e["cmd"]):
                                raise ValueError
                            e.update(uid=self.uid, room=rid, ts=int(e["ts"]))
                            self.raw.append(e)
                            if e.get("anchor"):
                                self.names[rid] = str(e["anchor"])
                        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                            self.bad_lines += 1
        except Exception:
            self.close()
            raise

    def append(self, event, anchor):
        if event.get("uid") != self.uid or event.get("room", 0) <= 0:
            raise ValueError("账号或房间不匹配")
        row = dict(event, anchor=anchor, collector_run=self.run_id)
        line = (json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        if self._file is None or self._file.tell() + len(line) > self.limit:
            if self._file is not None:
                self._file.close()
                self._file = None
            last = self.parts[-1] if self.parts else None
            if last and last.stat().st_size + len(line) <= self.limit:
                self._file = last.open("a+b", buffering=0)
                if self._file.tell():
                    self._file.seek(-1, 2)
                    if self._file.read(1) != b"\n":
                        self._file.write(b"\n")
            else:
                seq = int(last.stem.split(".")[-1]) + 1 if last else 1
                path = self.directory / ("live_events.%06d.jsonl" % seq)
                self._file = path.open("xb", buffering=0)
                self.parts.append(path)
        try:
            if self._file.write(line) != len(line):
                raise OSError("数据未能完整写入")
        except OSError:
            self._file.close()
            self._file = None
            raise
        self.raw.append(row)
        self.names[row["room"]] = anchor

    def close(self):
        if self._file:
            self._file.close()
        self.lock.close()

    def snapshot(self):
        # 只由单个分析线程调用。采集只追加，快照截止位置固定。
        version = len(self.raw)
        if self._version != version:
            self._clean = E.dedupe_events(self.raw[:version])
            self._version = version
        return self._clean

    def query(self, options, names):
        rows = self.snapshot()
        now = datetime.now(E.TZ)
        since = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today = int(since.timestamp() * 1000)
        month = int(since.replace(day=1).timestamp() * 1000)
        period = options.get("range")
        cutoff = {"今天": today, "本月": month, "近 7 天": today-6*86400000}.get(period, 0)
        until = None
        if period == "自定义时间段":
            # 按北京时间取整日，用次日零点作为开区间右端，保留结束日最后一毫秒。
            try:
                start = datetime.strptime(options["start_date"], "%Y-%m-%d").replace(tzinfo=E.TZ)
                end = datetime.strptime(options["end_date"], "%Y-%m-%d").replace(tzinfo=E.TZ)
                cutoff = int(start.timestamp()) * 1000
                until = int((end + timedelta(days=1)).timestamp()) * 1000
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                until = 0
        rid = int(options.get("room") or 0)
        mode = options.get("kind")
        needle = str(options.get("search") or "").strip().casefold()
        totals, rooms, day_counts = Counter(), Counter(), Counter()
        ranking = Counter()
        room_choices = set()
        specific_kind = bool(mode and mode != "全部类型")
        selected = []
        for e in rows:
            room = e["room"]
            if e["ts"] < cutoff or (until is not None and e["ts"] >= until):
                continue
            typ = kind(e)
            if mode == "手动补录":
                if e.get("src") != "manual":
                    continue
            elif mode == "消费":
                if E.yuan_of(e) <= 0:
                    continue
            elif specific_kind and mode != typ:
                continue
            # 房间选项按日期和类型生成，排行还要匹配所选房间和关键词。
            contributes = specific_kind or typ in ROOM_ACTIVITY
            if contributes:
                room_choices.add(room)
            if rid and room != rid:
                continue
            if needle and needle not in " ".join((str(room), names.get(room, ""),
                          describe(e), str(e.get("note") or ""))).casefold():
                continue
            if contributes:
                ranking[room] += 1
            totals[typ] += 1
            totals[e["src"]] += 1
            rooms[room] += 1
            day_counts[(today-e["ts"]-1)//86400000 + 1] += 1
            selected.append(e)
        spend = E.spend_summary(selected)
        count = len(selected)
        pages = max(1, (count + PAGE_SIZE-1)//PAGE_SIZE)
        page = max(1, min(pages, int(options.get("page") or 1)))
        end = count - (page-1)*PAGE_SIZE
        items = []
        for e in reversed(selected[max(0, end-PAGE_SIZE):end]):
            items.append([datetime.fromtimestamp(e["ts"]/1000, E.TZ).strftime("%Y-%m-%d %H:%M:%S"),
                          e["room"], names.get(e["room"]) or str(e["room"]), kind(e),
                          describe(e), E.yuan_of(e), "补录" if e["src"] == "manual" else "实时",
                          e.get("note", "")])
        return dict(items=items, count=count, totals=totals, pages=pages, page=page,
                    today=day_counts[0], spend=spend, room_count=len(rooms),
                    top=[[names.get(r) or str(r), n] for r, n in
                         sorted(ranking.items(), key=lambda item: (-item[1], item[0]))],
                    trend=[[(since-timedelta(days=d)).strftime("%m.%d"), day_counts[d]]
                           for d in reversed(range(14))],
                    names={r: names.get(r) or str(r) for r in room_choices}, version=self._version)

    def export(self, account, names, period):
        rows = [dict(e, _yuan=E.yuan_of(e)) for e in self.snapshot()]
        medals = {e["room"]: e["medal_name"] for e in rows if e.get("medal_name")
                  and e.get("medal_room") == e["room"]}
        pages = report.render_pages(rows, account, names, self.uid, medal_names=medals)
        folder = self.directory / "reports" / datetime.now(E.TZ).strftime("%Y%m%d-%H%M%S-%f")
        folder.mkdir(parents=True, exist_ok=False)
        for filename, html in pages.items():
            with (folder / filename).open("x", encoding="utf-8") as out:
                out.write(html)
        suffix = {"year": "-year", "month": "-month"}.get(period, "")
        return str(folder / ("live_report%s.html" % suffix))
