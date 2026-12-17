"""DD轨迹的独立 B 站采集器。唯一房间输入是宿主侧栏快照。"""
import asyncio
import base64
import hashlib
import json
import re
import ssl
import time
from urllib.parse import urlencode, urlsplit

import aiohttp
import certifi

from . import events as E

API = "https://api.bilibili.com"
LIVE = "https://api.live.bilibili.com"
HEADERS = {"User-Agent": E.UA, "Origin": "https://live.bilibili.com",
           "Referer": "https://live.bilibili.com/"}


class LoginExpired(Exception):
    pass


class RetryLater(Exception):
    pass


def signature(rid, key):
    params = {"id": str(rid), "type": "0", "wts": str(int(time.time()))}
    params["w_rid"] = hashlib.md5((urlencode(sorted(params.items())) + key).encode()).hexdigest()
    return params


def wbi_key(nav):
    images = nav.get("wbi_img") or {}
    raw = "".join((images.get(k) or "").rsplit("/", 1)[-1].split(".")[0]
                  for k in ("img_url", "sub_url"))
    return "".join(raw[i] for i in E.MIXIN)[:32] if len(raw) >= 64 else ""




class Bili:
    def __init__(self, cookies):
        self.cookies = {k: str(cookies[k]) for k in ("SESSDATA", "buvid3") if cookies.get(k)}
        self.key = ""
        self.uid = 0
        self.connection_gate = asyncio.Semaphore(3)
        self.device_lock = asyncio.Lock()
        self.client = aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
            connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()), limit=0),
            timeout=aiohttp.ClientTimeout(total=18, sock_connect=10))

    async def close(self):
        await self.client.close()

    async def get(self, url, params=None):
        async with self.client.get(url, headers=HEADERS, cookies=self.cookies,
                                   params=params, allow_redirects=False) as response:
            if response.status in (412, 429, 403):
                raise RetryLater
            response.raise_for_status()
            payload = await response.json(content_type=None)
        if payload.get("code") == -101:
            raise LoginExpired
        if payload.get("code") in (-352, -412, -509, -403):
            raise RetryLater
        if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
            raise ValueError("B 站接口未返回可用数据")
        return payload["data"]

    async def identity(self):
        if not self.cookies.get("SESSDATA"):
            raise LoginExpired
        nav = await self.get(API + "/x/web-interface/nav")
        uid = int(nav.get("mid") or 0)
        if not nav.get("isLogin") or uid <= 0 or (self.uid and uid != self.uid):
            raise LoginExpired
        self.uid = uid
        self.key = wbi_key(nav)
        return {"uid": uid, "uname": str(nav.get("uname") or uid),
                "billCoin": nav.get("money", "-"), "avatar": str(nav.get("face") or "")}

    async def assets(self):
        raw = await self.get(LIVE + "/xlive/web-ucenter/user/get_user_info")
        if raw.get("uid") and int(raw["uid"]) != self.uid:
            raise LoginExpired
        wealth = raw.get("wealth_info") or {}
        return {**{k: raw[k] for k in ("billCoin", "user_level", "user_intimacy") if k in raw},
                "wealth_info": {k: wealth.get(k, "-") for k in ("level", "level_total_score")}}

    async def avatar(self, url):
        parts = urlsplit(url)
        if not re.fullmatch(r"i[0-9]+\.hdslb\.com", parts.hostname or ""):
            return ""
        url = "https://" + parts.hostname + parts.path.split("@", 1)[0] + "@96w_96h_1c.png"
        async with self.client.get(url, allow_redirects=False) as result:
            if result.status != 200:
                return ""
            data = bytearray()
            async for chunk in result.content.iter_chunked(8192):
                data.extend(chunk)
                if len(data) > 102400:
                    return ""
            if not data.startswith(b"\x89PNG") or len(data) > 102400:
                return ""
            return "data:image/png;base64," + base64.b64encode(data).decode("ascii")

    async def connect(self, rid, attempt):
        async with self.connection_gate:
            if not self.cookies.get("buvid3"):
                async with self.device_lock:
                    if not self.cookies.get("buvid3"):
                        info = await self.get(API + "/x/frontend/finger/spi")
                        self.cookies["buvid3"] = info["b_3"]
            if not self.key:
                raise ValueError("缺少登录签名信息")
            conf = await self.get(LIVE + "/xlive/web-room/v1/index/getDanmuInfo",
                                  signature(rid, self.key))
            hosts = conf.get("host_list") or []
            if not hosts or not conf.get("token"):
                raise ValueError("未取得弹幕服务器")
            endpoint = hosts[attempt % len(hosts)]
            domain = endpoint["host"].lower()
            if not re.fullmatch(r"[a-z0-9.-]+\.bilibili\.com", domain):
                raise ValueError("未知的弹幕服务器")
            port = int(endpoint.get("wss_port") or 443)
            real = int(conf.get("room_id") or rid)
            if real != rid:
                raise ValueError("请在监控室中重新添加真实房间号")
            url = "wss://%s:%d/sub" % (domain, port)
            auth = {"uid": self.uid, "roomid": rid, "protover": 3, "platform": "web",
                    "type": 2, "key": conf["token"], "buvid": self.cookies["buvid3"]}
            ws = await asyncio.wait_for(self.client.ws_connect(
                url, headers=HEADERS, max_msg_size=8*1024*1024, heartbeat=None), 18)
            try:
                await ws.send_bytes(E.pack(7, json.dumps(auth).encode()))
            except BaseException:
                await ws.close()
                raise
            return ws


async def receive(ws, rid, on_ready, accept):
    """只有通过连接鉴权并且房间仍属于当前订阅时才交给写入端。"""
    ready = False
    last = beat = time.monotonic()
    while True:
        now = time.monotonic()
        if now-last > (80 if ready else 18):
            raise TimeoutError
        if ready and now-beat >= 25:
            await ws.send_bytes(E.pack(2))
            beat = now
        try:
            frame = await asyncio.wait_for(ws.receive(), timeout=5)
        except asyncio.TimeoutError:
            continue
        if frame.type != aiohttp.WSMsgType.BINARY:
            raise ConnectionError
        last = time.monotonic()
        for op, body in E.unpack(frame.data):
            if op == 8:
                if json.loads(body).get("code") != 0:
                    raise PermissionError("弹幕鉴权失败")
                ready = True
                on_ready()
                await ws.send_bytes(E.pack(2))
                beat = last
            elif op == 5 and ready:
                try:
                    raw = json.loads(body)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(raw, dict):
                    e = E.normalize(raw, rid)
                    if e:
                        accept(e)
        await asyncio.sleep(0)


async def watch(bili, rid, status, accept, expired):
    attempt = failures = 0
    while True:
        ready_time = 0
        def ready():
            nonlocal ready_time
            ready_time = time.monotonic()
            status("采集中")
        wait = 0
        ws = None
        try:
            status("正在连接")
            ws = await bili.connect(rid, attempt)
            await receive(ws, rid, ready, accept)
        except LoginExpired:
            expired()
            return
        except RetryLater:
            wait, reason = 300, "请求受限"
        except PermissionError:
            wait, reason = 60, "弹幕鉴权失败"
        except Exception as exc:
            reason = "连接中断" if ready_time else "连接失败"
            if isinstance(exc, ValueError) and str(exc).startswith("请在监控室"):
                reason, wait = str(exc), 300
            elif not ready_time:
                reason += "（" + type(exc).__name__ + "）"
        finally:
            if ws is not None:
                try:
                    await asyncio.wait_for(ws.close(), 1)
                except Exception:
                    pass
        if ready_time and time.monotonic()-ready_time > 30:
            failures = 0
        failures += 1
        attempt += 1
        wait = wait or min(120, 2 ** min(failures + 1, 7))
        status("%s · %d 秒后重试" % (reason, wait))
        await asyncio.sleep(wait)
