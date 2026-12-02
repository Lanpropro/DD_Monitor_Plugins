"""Resolve the HLS stream actually played by Tencent Video's guest webpage."""
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

import aiohttp

from ddm.bili import Cancelled

from .room_page import RoomPageError


_BROWSER_HINT = "请在关注卡片右键选择「用默认浏览器打开直播间」。"
_BROWSER_TIMEOUT = 15
_PLAYBACK_TIMEOUT = 135
_PLAYER_STATE = r"""(() => {
    const text = document.body?.innerText || '';
    const videos = [...document.querySelectorAll('video')];
    const live = videos.find(video => !video.closest('.txp_ad') &&
        (video.currentSrc.startsWith('blob:') || /\.m3u8(?:$|[?#])/.test(video.currentSrc)) &&
        video.readyState >= 3 && video.videoWidth > 0 && !video.paused);
    return {
        ad: /VIP可关闭该广告|广告剩余|广告倒计时|跳过广告/.test(text),
        restricted: /会员专享|开通体育VIP后|开通会员观看|付费观看|请先登录观看|登录后观看|仅限中国大陆|版权原因|试看结束|试看剩余/.test(text),
        drm: videos.some(video => video.mediaKeys),
        position: live?.currentTime ?? null,
    };
})()"""


def _find_browser():
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        folder = os.environ.get(variable)
        if folder:
            for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                path = Path(folder) / relative
                if path.is_file():
                    return str(path)
    raise RoomPageError("腾讯视频访客取流需要 Chrome 或 Edge。" + _BROWSER_HINT)


def _cancel_if_requested(cancelled):
    if cancelled():
        raise Cancelled()


def _is_hls_response(response):
    parts = urlsplit(response.get("url", ""))
    hostname = parts.hostname or ""
    return (response.get("status") == 200 and parts.scheme == "https"
            and not parts.username and not parts.password
            and hostname.endswith((".qq.com", ".smtcdns.com", ".gtimg.cn"))
            and (parts.path.lower().endswith(".m3u8") or "mpegurl" in response.get("mimeType", "").lower()))


class _GuestPage:
    def __init__(self, socket, cancelled, on_ad_wait=None):
        self.socket = socket
        self.cancelled = cancelled
        self.on_ad_wait = on_ad_wait
        self.sequence = 0
        self.hls = ""

    async def command(self, method, params=None):
        self.sequence += 1
        await self.socket.send_json({"id": self.sequence, "method": method, "params": params or {}})
        async with asyncio.timeout(5):
            while True:
                _cancel_if_requested(self.cancelled)
                message = await self.socket.receive()
                if message.type != aiohttp.WSMsgType.TEXT:
                    raise RoomPageError("腾讯视频访客窗口已关闭。" + _BROWSER_HINT)
                event = json.loads(message.data)
                if event.get("id") == self.sequence:
                    if "error" in event:
                        raise RoomPageError("无法读取腾讯视频访客播放器。" + _BROWSER_HINT)
                    return event.get("result", {})
                if event.get("method") == "Network.responseReceived":
                    response = event["params"]["response"]
                    if _is_hls_response(response):
                        self.hls = response["url"]

    async def live_stream(self, url):
        await self.command("Network.enable")
        await self.command("Page.navigate", {"url": url})
        await self.command("Page.bringToFront")
        previous = None
        ad_waiting = False
        try:
            async with asyncio.timeout(_PLAYBACK_TIMEOUT):
                while True:
                    _cancel_if_requested(self.cancelled)
                    result = await self.command("Runtime.evaluate", {
                        "expression": _PLAYER_STATE, "returnByValue": True})
                    state = result.get("result", {}).get("value") or {}
                    if state.get("restricted") or state.get("drm"):
                        raise RoomPageError("该场赛事暂不能以访客身份在 DD 中播放。" + _BROWSER_HINT)
                    advertising = bool(state.get("ad"))
                    if advertising != ad_waiting:
                        ad_waiting = advertising
                        if self.on_ad_wait is not None:
                            self.on_ad_wait(ad_waiting)
                    position = None if advertising else state.get("position")
                    if self.hls and position is not None and previous is not None and position > previous:
                        return self.hls
                    previous = position
                    await asyncio.sleep(.75)
        finally:
            if ad_waiting and self.on_ad_wait is not None:
                self.on_ad_wait(False)


async def _debug_endpoint(process, directory, cancelled):
    path = Path(directory) / "DevToolsActivePort"
    async with asyncio.timeout(_BROWSER_TIMEOUT):
        while True:
            _cancel_if_requested(cancelled)
            if process.poll() is not None:
                raise RoomPageError("腾讯视频访客窗口未能启动。" + _BROWSER_HINT)
            if path.is_file():
                lines = path.read_text(encoding="utf-8").splitlines()
                if (len(lines) >= 2 and lines[0].isdigit() and 0 < int(lines[0]) < 65536
                        and re.fullmatch(r"/devtools/browser/[0-9a-fA-F-]+", lines[1])):
                    return f"127.0.0.1:{lines[0]}", lines[1]
            await asyncio.sleep(.1)


async def _resolve(url, cancelled, on_ad_wait):
    _cancel_if_requested(cancelled)
    with tempfile.TemporaryDirectory(prefix="ddm-tencent-guest-") as profile:
        process = subprocess.Popen([
            _find_browser(), "--headless=new", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--disable-background-mode", "--mute-audio",
            "--autoplay-policy=no-user-gesture-required", "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=5)) as client:
                address, browser_path = await _debug_endpoint(process, profile, cancelled)
                try:
                    async with client.get(f"http://{address}/json/list") as response:
                        response.raise_for_status()
                        targets = await response.json(content_type=None)
                    target = next((target["id"] for target in targets if target.get("type") == "page"), "")
                    if not re.fullmatch(r"[0-9a-fA-F]+", target):
                        raise RoomPageError("无法打开腾讯视频访客播放页。" + _BROWSER_HINT)
                    async with client.ws_connect(f"ws://{address}/devtools/page/{target}") as socket:
                        return await _GuestPage(socket, cancelled, on_ad_wait).live_stream(url)
                finally:
                    try:
                        async with client.ws_connect(f"ws://{address}{browser_path}") as socket:
                            await socket.send_json({"id": 1, "method": "Browser.close"})
                    except (aiohttp.ClientError, OSError, TimeoutError):
                        pass
        finally:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=3)


def get_guest_stream(url, cancelled=None, on_ad_wait=None):
    try:
        return asyncio.run(_resolve(url, cancelled or (lambda: False), on_ad_wait))
    except TimeoutError as error:
        raise RoomPageError("腾讯视频访客播放器未在等待时间内提供可用的直播流。" + _BROWSER_HINT) from error
    except (aiohttp.ClientError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise RoomPageError("腾讯视频访客取流失败，请检查网络后重试。" + _BROWSER_HINT) from error
