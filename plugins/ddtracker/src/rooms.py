"""宿主房间边界。"""
import re


def host_rooms(rows):
    """丢弃非 B 站、无效或临时播放项。不根据直播状态建立额外连接。"""
    result = {}
    for row in rows:
        if not isinstance(row, dict) or (row.get("platform") or "bilibili") != "bilibili":
            continue
        rid = str(row.get("room_id") or "").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,17}", rid):
            continue
        live = row.get("live")
        known = row.get("live_known", True)
        result[int(rid)] = {"room_id": int(rid), "uname": str(row.get("uname") or rid)[:120],
                            "followed": bool(row.get("followed")), "wall": bool(row.get("wall")),
                            "playing": bool(row.get("playing")),
                            "live": bool(live) if known and live is not None else None,
                            "viewers": str(row.get("viewers") or "")[:32]}
    return result


SCOPES = {"all": "全部本机互动", "followed": "仅关注列表", "wall": "仅当前画面墙"}


def eligible(scope, room):
    return scope == "all" or (scope in ("followed", "wall") and bool(room.get(scope)))
