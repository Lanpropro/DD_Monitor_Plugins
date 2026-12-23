"""DD轨迹 v1.2.3 的本机事件、实付换算、事件去重及本人补录。无外部文件和账号依赖。"""
import base64
import json
import math
import re
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import bili_pb


TZ = timezone(timedelta(hours=8))
GUARD = {1: "总督", 2: "提督", 3: "舰长"}
INTERACT = {1: "进入直播间", 2: "关注了主播", 3: "分享了直播间", 4: "特别关注", 5: "互相关注"}


def _is_entry_event(ev):
    cmd = str(ev.get("cmd") or "")
    return (cmd.startswith("ENTRY_EFFECT")
            or (cmd.startswith("INTERACT_WORD")
                and ev.get("interact") == "进入直播间"))


def local_event(data, account):
    if (data["uid"], data["generation"]) != (account["uid"], account["generation"]):
        raise ValueError("账号已变更")
    row = dict(uid=account["uid"], uname=account["uname"], room=int(data["room_id"]),
               ts=int(data["ts"]), src="local")
    kind = data["kind"]
    if kind == "danmu":
        row.update(cmd="DANMU_MSG", text=data["text"])
    elif kind == "entry":
        row.update(cmd="INTERACT_WORD", interact="进入直播间")
    elif kind == "like":
        row.update(cmd="LIKE_INFO_V3_CLICK", text="点赞 × %d" % data["quantity"], num=data["quantity"])
    elif kind == "gift":
        row.update(cmd="SEND_GIFT", gift=data["text"], num=data["quantity"],
                   total_coin=data["coins"], free=int(not data["coins"]))
    elif kind == "sc":
        row.update(cmd="SUPER_CHAT_MESSAGE", text=data["text"], price=data["coins"] / 1000)
    else:
        raise ValueError("未知本机操作")
    return row


def pick(fields, num, kind, text=False):
    """从 protobuf 解析结果里取指定字段号的值。"""
    for field, fkind, val in fields:
        if field == num and fkind == kind:
            if text:
                try:
                    return val.decode("utf-8", "replace")
                except Exception:
                    return None
            return val
    return None


def apply_medal_fields(ev, medal):
    """统一提取礼物、SC、上舰、互动中的粉丝牌信息。"""
    if not isinstance(medal, dict):
        return ev
    level = medal.get("medal_level", medal.get("level"))
    name = (medal.get("medal_name") or medal.get("name")
            or medal.get("medalName"))
    anchor = (medal.get("anchor_uname") or medal.get("anchor_name")
              or medal.get("anchorName"))
    roomid = (medal.get("anchor_roomid") or medal.get("roomid")
              or medal.get("anchorRoomid"))
    if level is not None:
        ev["medal"] = level
        ev["medal_level"] = level
    if name:
        ev["medal_name"] = name
    if anchor:
        ev["medal_anchor"] = anchor
    if roomid:
        try:
            ev["medal_room"] = int(roomid)
        except (TypeError, ValueError):
            pass
    return ev


def normalize(msg, rid):
    cmd = str(msg.get("cmd") or "").split(":")[0]
    data = msg.get("data") or {}
    ev = {"ts": int(time.time() * 1000), "room": rid, "cmd": cmd}
    try:
        if cmd == "DANMU_MSG":
            info = msg["info"]
            medal_info = (info[3] or []) if len(info) > 3 else []
            ev.update(uid=info[2][0], uname=info[2][1], text=info[1],
                      ts=info[0][4],
                      medal=medal_info[0] if medal_info else None,
                      medal_level=medal_info[0] if medal_info else None,
                      medal_name=(medal_info[1] if len(medal_info) > 1 else ""),
                      medal_anchor=(medal_info[2] if len(medal_info) > 2 else ""),
                      medal_room=(medal_info[3] if len(medal_info) > 3 else None))
        elif cmd == "SEND_GIFT":
            ev.update(uid=data.get("uid"), uname=data.get("uname"), gift=data.get("giftName"),
                      num=data.get("num"), price=data.get("price"),
                      total_coin=data.get("total_coin"), coin_type=data.get("coin_type"),
                      free=1 if data.get("coin_type") == "silver" else 0,
                      ts=int(data.get("timestamp") or 0) or ev["ts"])
            apply_medal_fields(ev, data.get("medal_info"))
            if data.get("tid") not in (None, "", 0, "0"):
                ev["transaction_id"] = str(data["tid"])
        elif cmd == "GUARD_BUY":
            ev.update(uid=data.get("uid"), uname=data.get("username"),
                      guard=GUARD.get(data.get("guard_level"), data.get("guard_level")),
                      num=data.get("num"), price=data.get("price"),
                      payflow_id=data.get("payflow_id"))
            apply_medal_fields(ev, data.get("medal_info"))
        elif cmd == "USER_TOAST_MSG":
            guard_level = data.get("guard_level")
            ev.update(
                uid=data.get("uid"), uname=data.get("uname"),
                guard=GUARD.get(guard_level) or data.get("role_name") or guard_level,
                num=data.get("num") or 1,
                guard_paid_price=data.get("price"),
                payflow_id=data.get("payflow_id"),
                guard_level=guard_level)
        elif cmd in ("SUPER_CHAT_MESSAGE", "SUPER_CHAT_MESSAGE_JPN"):
            # 日文副本与主事件是同一笔，统一成同一个 cmd，避免重复计数
            ev["cmd"] = "SUPER_CHAT_MESSAGE"
            ev["jpn"] = 1 if cmd.endswith("_JPN") else 0
            if data.get("id") not in (None, "", 0, "0"):
                ev["transaction_id"] = str(data["id"])
            ui = data.get("user_info") or {}
            ev.update(uid=data.get("uid"), uname=ui.get("uname"), text=data.get("message"),
                      price=data.get("price"))
            apply_medal_fields(ev, ui.get("medal"))
        elif cmd.startswith("INTERACT_WORD"):
            d = data.get("pb_decoded") if isinstance(data.get("pb_decoded"), dict) else data
            if d.get("pb") and (not d.get("uid") or not d.get("msg_type")):
                fields = bili_pb.dump(base64.b64decode(d["pb"]))
                if d.get("uid") and int(d["uid"]) != pick(fields, 1, "varint"):
                    return {}
                d = {"uid": pick(fields, 1, "varint"), "uname": pick(fields, 2, "bytes", text=True),
                     "msg_type": pick(fields, 5, "varint")}
                if d["msg_type"] not in INTERACT:
                    return {}
                stamp = pick(fields, 7, "varint")
                if stamp:
                    ev["ts"] = int(stamp) * 1000
            ev.update(uid=d.get("uid"), uname=d.get("uname"),
                      interact=INTERACT.get(d.get("msg_type"), d.get("msg_type")))
            apply_medal_fields(
                ev, d.get("fans_medal") or d.get("medal_info") or d.get("medal"))
        elif cmd == "LIKE_INFO_V3_CLICK":
            ev.update(uid=data.get("uid"), uname=data.get("uname"), text="点赞")
        elif cmd.startswith("ENTRY_EFFECT"):
            ev.update(cmd="ENTRY_EFFECT", uid=data.get("uid"), interact="进入直播间")
        elif cmd == "SEND_GIFT_V2":
            # 部分直播间把礼物升级成 protobuf 格式，需要按字段位置解析
            ev["cmd"] = "SEND_GIFT"
            raw = base64.b64decode(data.get("pb") or "")
            root = bili_pb.dump(raw)
            ev["uid"] = pick(root, 1, "varint")
            ev["uname"] = pick(root, 2, "bytes", text=True)
            gift = bili_pb.dump(pick(root, 10, "bytes") or b"")
            ev["gift"] = pick(gift, 2, "bytes", text=True)
            ev["num"] = pick(gift, 3, "varint") or 1
            ev["price"] = pick(gift, 5, "varint") or 0
            ev["coin_type"] = pick(gift, 8, "bytes", text=True)
            ev["free"] = 1 if ev["coin_type"] == "silver" else 0
            ev["total_coin"] = int(ev["price"]) * int(ev["num"])
            stamp = pick(gift, 10, "varint")
            if stamp:
                ev["ts"] = int(stamp) * 1000
        else:
            return {}
        ev["uid"] = int(ev["uid"])
        ev["ts"] = int(ev["ts"])
        if ev["ts"] < 10**11:
            ev["ts"] *= 1000
        if ev["ts"] < 1230768000000 or ev["ts"] > (time.time() + 86400) * 1000:
            ev["ts"] = int(time.time() * 1000)
        value = yuan_of(ev)
        if not math.isfinite(value) or value < 0:
            return {}
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OverflowError):
        return {}
    ev["src"] = "live"
    return ev


def yuan_of(ev):
    """把一条事件折算成人民币支出（元）。规则：
    SC 的 price 本身就是元；上舰/金瓜子礼物按 1000 金瓜子 = 1 元；银瓜子礼物为免费。"""
    cmd = ev.get("cmd") or ""
    price = float(ev.get("price") or 0)
    if cmd == "SUPER_CHAT_MESSAGE":
        return price
    if cmd == "GUARD_BUY":
        # 手动补录保存总金额，直播事件按单月计。
        if ev.get("src") == "manual":
            return price / 1000.0
        # 同一采集会话中优先使用配对的实际上舰单价。
        if ev.get("paid_price") is not None:
            price = float(ev.get("paid_price") or 0)
        return price * float(ev.get("num") or 1) / 1000.0
    if cmd == "SEND_GIFT":
        if ev.get("free"):
            return 0.0
        coin = float(ev.get("total_coin") or 0) or price * float(ev.get("num") or 1)
        return coin / 1000.0
    return 0.0


def spend_summary(events):
    out = {"total": 0.0, "gift": 0.0, "guard": 0.0, "sc": 0.0, "free_gift_count": 0}
    for e in events:
        cmd = e.get("cmd") or ""
        amount = yuan_of(e)
        out["total"] += amount
        if cmd == "SEND_GIFT":
            out["gift"] += amount
            if e.get("free"):
                out["free_gift_count"] += 1
        elif cmd == "GUARD_BUY":
            out["guard"] += amount
        elif cmd == "SUPER_CHAT_MESSAGE":
            out["sc"] += amount
    return out


def _collapse_sc(events, window_ms=120000):
    """缺少交易号时沿用 v1.2.0 的同文同价合并窗口。"""
    groups = defaultdict(list)
    out = []
    for e in events:
        if e.get("cmd") != "SUPER_CHAT_MESSAGE" or e.get("src") == "manual":
            out.append(e)
            continue
        text = "".join((e.get("text") or "").split())
        key = (e.get("room"), e.get("uid"), round(yuan_of(e), 2), text)
        groups[key].append(e)

    for group in groups.values():
        identified = [e for e in group if e.get("transaction_id")]
        retained = identified.copy()
        legacy = []
        for e in sorted(group, key=lambda event: event.get("ts") or 0):
            if e.get("transaction_id"):
                continue
            ts = e.get("ts") or 0
            matches = [i for i, known in enumerate(identified)
                       if abs(ts - (known.get("ts") or 0)) <= window_ms]
            if len(matches) == 1:
                index = matches[0]
                known = retained[index]
                if known.get("jpn") and not e.get("jpn"):
                    retained[index] = dict(e, transaction_id=known["transaction_id"])
                continue
            if matches:
                # 多笔已知交易同时符合条件，无法确定无编号记录属于哪一笔。
                out.append(e)
                continue
            if not legacy or ts - (legacy[-1].get("ts") or 0) > window_ms:
                legacy.append(e)
            elif not e.get("jpn") or legacy[-1].get("jpn"):
                # 优先主消息。同类型的副本沿用旧版行为，保留较晚记录。
                legacy[-1] = e
        out.extend(retained)
        out.extend(legacy)
    return sorted(out, key=lambda e: e.get("ts") or 0)


def _collapse_exact(events):
    """折叠时间戳和语义完全相同的跨来源/同来源重复记录。"""
    groups = defaultdict(list)
    paid = []
    transactions = {}
    for event in events:
        cmd = str(event.get("cmd") or "")
        if cmd in ("SEND_GIFT", "SUPER_CHAT_MESSAGE", "GUARD_BUY"):
            manual = event.get("src") == "manual"
            ident = event.get("manual_id") if manual else (event.get("transaction_id") or event.get("payflow_id"))
            if ident not in (None, "", "0", 0):
                key = (event.get("uid"), event.get("room"), cmd, manual, str(ident))
                prior = transactions.get(key)
                has_payment = (cmd == "GUARD_BUY" and event.get("paid_price") is not None
                               and prior is not None and prior.get("paid_price") is None)
                if prior is None or has_payment or (prior.get("jpn") and not event.get("jpn")):
                    transactions[key] = event
            else:
                paid.append(event)
            continue
        if _is_entry_event(event):
            cmd = "ENTRY_EFFECT"
            body = "进入直播间"
        else:
            body = " ".join(str(
                event.get("text") or event.get("gift") or event.get("guard")
                or event.get("interact") or "").split())
        try:
            quantity = int(event.get("num") or 1)
        except (TypeError, ValueError):
            quantity = 1
        key = (
            event.get("room"), event.get("uid"), cmd,
            int(event.get("ts") or 0), body, round(yuan_of(event), 2),
            quantity, event.get("coin_type") or "",
            event.get("manual_id") if event.get("src") == "manual" else "",
        )
        groups[key].append(event)
    priority = {"manual": 0, "live": 1}
    out = paid + list(transactions.values())
    for items in groups.values():
        items.sort(key=lambda e: priority.get(e.get("src") or "live", 9))
        out.append(items[0])
    out.sort(key=lambda e: e.get("ts") or 0)
    return out


def _collapse_entries(events):
    """折叠 B 站同一次进入产生的 15 秒双推送。"""
    out, groups = [], defaultdict(list)
    for e in events:
        if e.get("src") == "manual" or not _is_entry_event(e):
            out.append(e)
            continue
        key = (e.get("src") or "live", e.get("collector_run") or "",
               e.get("room"), e.get("uid"))
        groups[key].append(e)
    for items in groups.values():
        items.sort(key=lambda e: e.get("ts") or 0)
        clusters, cur = [], [items[0]]
        for e in items[1:]:
            if (e.get("ts") or 0) - (cur[-1].get("ts") or 0) <= _ENTRY_DEDUPE_MS:
                cur.append(e)
            else:
                clusters.append(cur)
                cur = [e]
        clusters.append(cur)
        for cluster in clusters:
            effects = [
                e for e in cluster
                if str(e.get("cmd") or "").startswith("ENTRY_EFFECT")
            ]
            out.append((effects or cluster)[0])
    out.sort(key=lambda e: e.get("ts") or 0)
    return out


def _guard_toast_info(event):
    if event.get("cmd") != "USER_TOAST_MSG":
        return None
    detail = {}
    raw_detail = str(event.get("detail") or "")
    try:
        parsed = json.loads(raw_detail)
        if isinstance(parsed, dict):
            detail = parsed
    except Exception:
        pass

    def number(name):
        value = event.get(name)
        if name == "price" and value is None:
            value = event.get("guard_paid_price")
        if value is None:
            value = detail.get(name)
        if value is None:
            match = re.search(r'"%s"\s*:\s*"?(-?\d+(?:\.\d+)?)' % re.escape(name),
                              raw_detail)
            value = match.group(1) if match else None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    level = number("guard_level")
    paid_price = number("price")
    count = number("num")
    role_name = detail.get("role_name")
    if not role_name:
        match = re.search(r'"role_name"\s*:\s*"([^"]+)"', raw_detail)
        role_name = match.group(1) if match else ""
    guard = GUARD.get(int(level)) if level else None
    guard = guard or role_name or event.get("guard")
    if not guard or paid_price is None or paid_price <= 0:
        return None
    return {
        "room": event.get("room"),
        "uid": event.get("uid"),
        "collector_run": event.get("collector_run") or "",
        "guard": guard,
        "num": max(1, int(count or 1)),
        "paid_price": paid_price,
        "payflow_id": event.get("payflow_id") or detail.get("payflow_id") or "",
        "ts": int(event.get("ts") or 0),
    }


def _apply_local_guard_toast_prices(events):
    """把本地 USER_TOAST_MSG 携带的实际上舰价格配对回 GUARD_BUY。"""
    def order_id(row):
        value = row.get("payflow_id")
        return "" if value in (None, "", 0, "0") else str(value)

    def group(row):
        try:
            quantity = max(1, int(row.get("num") or 1))
        except (TypeError, ValueError):
            quantity = 1
        return (row.get("room"), row.get("uid"), row.get("collector_run") or "",
                row.get("guard"), quantity)

    # Reserve identified payments before trying the time fallback. An earlier
    # anonymous purchase must not consume another order's notification.
    orders = {(group(e), order_id(e)) for e in events
              if e.get("cmd") == "GUARD_BUY" and e.get("src") == "live" and order_id(e)}
    exact = {}
    toasts = defaultdict(list)
    for event in events:
        info = _guard_toast_info(event)
        if not info:
            continue
        key = group(info)
        order = order_id(info)
        if (key, order) in orders:
            exact.setdefault((key, order), info)
        else:
            toasts[key].append(info)
    for values in toasts.values():
        values.sort(key=lambda item: item["ts"])

    used = set()
    out = []
    for event in events:
        if (event.get("cmd") != "GUARD_BUY"
                or event.get("src") != "live"
                or event.get("paid_price") is not None):
            out.append(event)
            continue
        key, order = group(event), order_id(event)
        match = exact.get((key, order))
        if match is None:
            stamp = int(event.get("ts") or 0)
            best_diff = 3001
            for info in toasts.get(key, []):
                if order and order_id(info):
                    continue  # Both orders are known and different.
                identity = (key, info["ts"], info["paid_price"], order_id(info))
                if identity in used:
                    continue
                diff = abs(info["ts"] - stamp)
                if diff < best_diff:
                    match, best_diff = info, diff
        if not match:
            out.append(event)
            continue
        used.add((key, match["ts"], match["paid_price"], order_id(match)))
        merged = dict(event)
        merged["gross_price"] = float(event.get("price") or 0)
        merged["paid_price"] = match["paid_price"]
        merged["paid_price_src"] = "USER_TOAST_MSG"
        if not order and order_id(match):
            merged["payflow_id"] = match["payflow_id"]
        out.append(merged)
    return out


def dedupe_events(events):
    # 本机回执各代表一次成功操作，同文同价的两笔订单也应分别统计。
    if all(e.get("src") in ("local", "manual") for e in events):
        return sorted(events, key=lambda e: e["ts"])
    events = _apply_local_guard_toast_prices(events)
    events = [e for e in events if e.get("cmd") not in ("USER_TOAST_MSG", "GIFT_POPUP")]
    return _collapse_entries(_collapse_sc(_collapse_exact(events)))


def _manual_timestamp(value):
    if value is None or str(value).strip() == "":
        return int(time.time() * 1000)
    if isinstance(value, (int, float)):
        stamp = float(value)
        return int(stamp if stamp > 100000000000 else stamp * 1000)
    text = str(value).strip()
    try:
        stamp = float(text)
        return int(stamp if stamp > 100000000000 else stamp * 1000)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("时间格式应为 YYYY-MM-DD HH:MM:SS 或 ISO 8601") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return int(dt.timestamp() * 1000)


def _manual_amount(value, default=0.0):
    if value is None or str(value).strip() == "":
        return float(default)
    text = str(value).replace("¥", "").replace("￥", "").replace(",", "").strip()
    try:
        amount = float(text)
    except ValueError as exc:
        raise ValueError("金额必须是数字，单位为元") from exc
    if not math.isfinite(amount) or amount < 0 or amount > 1e10:
        raise ValueError("请填写有效的非负金额")
    return round(amount, 3)


class PossibleDuplicateError(ValueError):
    """手动补录与已有记录高度相似，需要用户确认。"""

    def __init__(self, candidates):
        self.candidates = candidates
        super().__init__("发现疑似重复记录，请确认后再保存。")


def _event_body(event):
    return " ".join(str(
        event.get("text") or event.get("gift") or event.get("guard")
        or event.get("interact") or "").split())


def find_manual_duplicates(candidate, events):
    """返回与待补录事件高度相似的已有记录，不自动删除或合并。"""
    try:
        candidate_uid = int(candidate.get("uid") or 0)
    except (TypeError, ValueError):
        candidate_uid = 0
    cmd = str(candidate.get("cmd") or "")
    body = _event_body(candidate)
    amount = round(yuan_of(candidate), 2)
    stamp = int(candidate.get("ts") or 0)
    matches = []
    for event in events:
        if event.get("cmd") != cmd or event.get("room") != candidate.get("room"):
            continue
        try:
            event_uid = int(event.get("uid") or 0)
        except (TypeError, ValueError):
            event_uid = 0
        if candidate_uid and event_uid and candidate_uid != event_uid:
            continue
        if _event_body(event) != body:
            continue
        if abs(round(yuan_of(event), 2) - amount) > 0.01:
            continue
        estimated = bool(candidate.get("estimated") or event.get("estimated"))
        if cmd == "GUARD_BUY":
            tolerance = 30 * 60 * 1000 if estimated else 2 * 60 * 1000
        elif cmd in ("SEND_GIFT", "SUPER_CHAT_MESSAGE"):
            tolerance = 30 * 60 * 1000 if estimated else 2 * 60 * 1000
        else:
            tolerance = 30 * 60 * 1000 if estimated else 10 * 1000
        diff = abs(int(event.get("ts") or 0) - stamp)
        if diff > tolerance:
            continue
        matches.append({
            "ts": event.get("ts"),
            "src": event.get("src") or "live",
            "num": event.get("num"),
            "amount": round(yuan_of(event), 2),
            "note": event.get("note") or "",
            "diff_ms": diff,
        })
    matches.sort(key=lambda item: item["diff_ms"])
    return matches[:10]


def manual_event(payload, mid, uname):
    """创建本人手动补录，具体账号和房间由工作进程限定。"""
    if not isinstance(payload, dict):
        raise ValueError("补录内容必须是 JSON 对象")
    room = payload.get("room", payload.get("roomid"))
    try:
        room = int(room)
    except (TypeError, ValueError) as exc:
        raise ValueError("room 必须是有效的直播间号") from exc
    if room <= 0:
        raise ValueError("room 必须大于 0")

    kind = str(payload.get("type") or payload.get("event_type") or "").strip().lower()
    aliases = {
        "弹幕": "danmu", "礼物": "gift", "醒目留言": "sc", "上舰": "guard",
        "进入": "entry", "进入直播间": "entry",
        "super_chat": "sc", "superchat": "sc",
    }
    kind = aliases.get(kind, kind)
    cmd_map = {
        "DANMU_MSG": "danmu", "SEND_GIFT": "gift",
        "SUPER_CHAT_MESSAGE": "sc", "GUARD_BUY": "guard",
        "INTERACT_WORD": "entry", "ENTRY_EFFECT": "entry",
    }
    cmd = str(payload.get("cmd") or "").upper()
    kind = cmd_map.get(cmd, kind)
    if kind not in ("danmu", "gift", "sc", "guard", "entry"):
        raise ValueError("type 必须是 danmu/gift/sc/guard/entry 或对应中文名称")

    content = payload.get("content")
    if content is None:
        content = (payload.get("text") or payload.get("gift")
                   or payload.get("guard") or payload.get("interact"))
    content = str(content or "").strip()
    if kind in ("danmu", "gift", "sc") and not content:
        raise ValueError("弹幕、礼物和醒目留言必须填写内容或名称")
    if kind == "guard":
        content = content or "舰长"
        if content not in GUARD.values():
            raise ValueError("上舰类型必须是舰长、提督或总督")
    if kind == "entry":
        content = content or "进入直播间"

    quantity = payload.get("quantity", payload.get("num", 1))
    try:
        quantity = int(quantity)
    except (TypeError, ValueError) as exc:
        raise ValueError("数量必须是正整数") from exc
    if quantity <= 0:
        raise ValueError("数量必须大于 0")

    defaults = {"gift": 0.0, "sc": 0.0, "guard": 138.0, "danmu": 0.0, "entry": 0.0}
    amount = _manual_amount(payload.get("amount", payload.get("price")),
                            defaults[kind])
    ev = {
        "ts": _manual_timestamp(payload.get("time", payload.get("ts"))),
        "room": room,
        "uid": mid,
        "uname": uname,
        "src": "manual",
        "estimated": int(bool(payload.get("estimated", 0))),
        "manual_id": uuid.uuid4().hex,
        "note": str(payload.get("note") or "客户端手动补录")[:500],
    }
    if kind == "danmu":
        ev.update(cmd="DANMU_MSG", text=content)
    elif kind == "gift":
        total_coin = round(amount * 1000)
        ev.update(cmd="SEND_GIFT", gift=content, num=quantity,
                  price=round(total_coin / quantity), total_coin=total_coin,
                  coin_type="gold", free=0)
    elif kind == "sc":
        ev.update(cmd="SUPER_CHAT_MESSAGE", text=content, price=amount)
    elif kind == "guard":
        ev.update(cmd="GUARD_BUY", guard=content, num=quantity,
                  price=round(amount * 1000))
    else:
        ev.update(cmd="INTERACT_WORD", interact=content)
    if not 1230768000000 <= ev["ts"] <= (time.time() + 60) * 1000:
        raise ValueError("请填写有效的历史时间（北京时间）")
    return ev
