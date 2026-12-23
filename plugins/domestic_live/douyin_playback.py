"""Douyin playback operations. Mutable state stays on the platform instance."""
import json
import re
import zlib
from urllib.parse import urlsplit
from streamlink.plugins.douyin import Douyin
from streamlink.stream.http import HTTPStream


def _sdk_stream_data(page, value):
    if not isinstance(value, str) or not re.fullmatch(r"\$[0-9a-f]+", value):
        return value
    # React Flight 将较长的 SDK JSON 放在独立的 UTF-8 文本记录中。
    chunks = re.findall(r'self\.__(?:rsc|pace)_f\.push\(\s*\[\s*\d+\s*,\s*("(?:\\.|[^"\\])*")\s*]\s*\)', page)
    wire = "".join(json.loads(chunk) for chunk in chunks).encode("utf-8")
    record = re.search(rb"(?:^|\n)" + value[1:].encode() + rb":T([0-9a-f]+),", wire)
    if record is None:
        return ""
    try:
        return wire[record.end():record.end() + int(record[1], 16)].decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _share_info(page, internal, uid, visitor):
    chunks = re.findall(r'self\.__rsc_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)', page)
    for chunk in reversed(chunks):
        text = re.sub(r"^\w+:", "", json.loads(chunk))
        if not text.startswith('["$",'):
            continue
        node = json.JSONDecoder().raw_decode(text)[0]
        if len(node) != 4 or not isinstance(node[3], dict):
            continue
        data = node[3].get("data")
        if not isinstance(data, dict) or not isinstance(data.get("room"), dict):
            continue
        room = data["room"]
        owner = room.get("owner") or {}
        owner_uid = str(owner.get("idStr") or "")
        if (str(room.get("idStr")) != internal or
                (uid and owner_uid != uid) or not re.fullmatch(r"[1-9][0-9]{0,19}", owner_uid)):
            continue
        rid = str(owner.get("webRid") or "")
        if not re.fullmatch(r"[0-9]{1,20}", rid) or type(room.get("status")) is not int:
            break
        stream = room.get("streamUrl") or {}
        pull = stream.get("liveCoreSdkData", {}).get("pullData", {})
        qualities = pull.get("options", {}).get("qualities", [])
        return {"id_str": internal, "status": room["status"], "title": room.get("title", ""),
                "ttwid": visitor if isinstance(visitor, str) else "",
                "owner": {"id_str": owner_uid, "web_rid": rid, "nickname": owner.get("nickname", ""),
                          "avatar_thumb": {"url_list": (owner.get("avatarThumb") or {}).get("urlList", [])}},
                "cover": {"url_list": (room.get("cover") or {}).get("urlList", [])},
                "stream_url": {"flv_pull_url": stream.get("flvPullUrl") or {},
                    "hls_pull_url_map": stream.get("hlsPullUrlMap") or {},
                    "live_core_sdk_data": {"pull_data": {"stream_data": _sdk_stream_data(page, pull.get("streamData", "")),
                        "options": {"qualities": [
                        dict(item, sdk_key=item.get("sdkKey")) for item in qualities]}}}}}

    raise RuntimeError("抖音直播分享页信息获取失败，请稍后重试")


def _streams(self, session, room_id, quality=250, *, preview=False):
    room = self.room_data(room_id, session)["room"]
    if room["status"] != 2:
        return {}
    stream_url = room.get("stream_url") or {}
    urls = {key.lower(): value for key, value in (stream_url.get("flv_pull_url") or {}).items()
            if isinstance(value, str) and urlsplit(value).scheme in ("http", "https")}
    hls_urls = {key.lower(): value for key, value in (stream_url.get("hls_pull_url_map") or {}).items()
                if isinstance(value, str) and urlsplit(value).scheme in ("http", "https")}
    # 这些档位对应网页 SDK 的 ld/sd/hd/uhd；分辨率、帧率只用本房间元数据。
    sdk_keys = {"sd1": "ld", "sd2": "sd", "hd1": "hd", "full_hd1": "uhd"}
    metadata = stream_url.get("live_core_sdk_data", {}).get("pull_data", {}).get(
        "options", {}).get("qualities", [])
    metadata = {item.get("sdk_key"): item for item in metadata}
    raw = stream_url.get("live_core_sdk_data", {}).get("pull_data", {}).get("stream_data", "")
    try:
        sdk = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        sdk = {}
    data = sdk.get("data", {}) if isinstance(sdk, dict) else {}
    # 分享页有时不列原画元数据，但 SDK 仍给出实际 origin 地址。
    if isinstance(data, dict) and "origin" in data and "origin" not in metadata:
        metadata["origin"] = {"name": "原画"}
    sdk_names = {value: key for key, value in sdk_keys.items()}
    for sdk_key, item in metadata.items():
        if item.get("disable") or not isinstance(data, dict):
            continue
        main = (data.get(sdk_key) or {}).get("main") or {}
        if not isinstance(main, dict) or main.get("enableEncryption") in (True, 1):
            continue
        key = sdk_names.get(sdk_key, sdk_key)
        for protocol, candidates in (("flv", urls), ("hls", hls_urls)):
            url = main.get(protocol)
            if isinstance(url, str) and urlsplit(url).scheme in ("http", "https"):
                candidates.setdefault(key, url)
    keys = sorted(urls.keys() | hls_urls.keys(),
                  key=lambda key: (key == "origin", Douyin.stream_weight(key)[0]), reverse=True)
    if not keys:
        return {}
    options = []
    for index, key in enumerate(keys):
        item = metadata.get(sdk_keys.get(key, key), {})
        label = item.get("name") or key.upper()
        desc = label
        resolution = str(item.get("resolution") or "")
        if re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", resolution):
            desc += f" · {resolution}"
        if isinstance(item.get("fps"), int) and item["fps"] > 0:
            desc += f" · {item['fps']}fps"
        # 稳定的整数仅用于软件保存/信号；不能当作像素高度或平台 rate。
        qn = 10000 if index == 0 else 3000000 + (zlib.crc32(key.encode()) & 0xFFFFFF)
        options.append({"qn": qn, "desc": desc, "label": label, "key": key})
    self._qualities[room_id] = options
    selected = self._select_quality(room_id, quality, preview)
    streams = {}
    for candidates in (urls, hls_urls):
        url = candidates.get(selected["key"])
        if not url:
            continue
        if url.startswith("http://"):
            url = "https://" + url[7:]
        stream = HTTPStream(session, url)
        stream.ddm_quality = selected["qn"]
        streams["hls" if streams else "source"] = stream
    return streams
