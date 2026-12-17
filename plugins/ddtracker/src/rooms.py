"""宿主房间边界。"""
import re


def host_rooms(rows):
    """丢弃非 B 站、无效或临时播放项。未知开播状态交给现有连接处理。"""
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
                            "live": bool(live) if known and live is not None else None,
                            "viewers": str(row.get("viewers") or "")[:32]}
    return result
