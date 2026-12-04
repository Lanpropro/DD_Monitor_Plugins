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

from .guest_playlists import GuestPlaylists, is_hls_response as _is_hls_response
from .room_page import RoomEndedError, RoomPageError


_BROWSER_HINT = "请在关注卡片右键选择「用默认浏览器打开直播间」。"
_BROWSER_TIMEOUT = 15
_PLAYBACK_TIMEOUT = 135
_PLAYER_STATE = r"""(() => {
    if (location.href === 'about:blank') return {};
    if (location.origin !== 'https://v.qq.com' ||
        !/^\/live\/p\/newtopic\/\d+\/index(?:_h5)?\.html$/.test(location.pathname)) return {leftEventPage: true};
    const text = document.body?.innerText || '';
    const videos = [...document.querySelectorAll('video')];
    const main = document.querySelector('.player-wrapper');
    const visible = el => el.getClientRects().length > 0 &&
        (!el.checkVisibility || el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}));
    const scope = main || document;
    const counters = [...scope.querySelectorAll('.txp_ad .txp_ad_countdown')].filter(visible);
    const count = counters.length === 1 ? counters[0].innerText.trim() : '';
    const advertising = counters.length > 0 || /VIP可关闭该广告|广告剩余|广告倒计时|跳过广告/.test(text);
    const adverts = advertising ? videos.filter(v => (!main || main.contains(v)) &&
        v.closest('.txp_ad') && visible(v) && !v.mediaKeys && !v.paused &&
        v.readyState >= 2 && v.videoWidth > 0 && Number.isFinite(v.currentTime)) : [];
    let adMedia = null;
    if (adverts.length === 1 && adverts[0].currentSrc.startsWith('https:')) {
        const v = adverts[0], url = new URL(v.currentSrc);
        if (!url.username && !url.password && !url.port &&
            /\.(?:qq\.com|gtimg\.cn|gtimg\.com)$/.test(url.hostname)) {
            adMedia = {url: url.href, position: v.currentTime};
        }
    }
    const playing = videos.filter(video => (!main || main.contains(video)) &&
        !video.closest('.txp_ad') && video.getClientRects().length &&
        (video.currentSrc.startsWith('blob:') || /\.m3u8(?:$|[?#])/.test(video.currentSrc)) &&
        video.readyState >= 3 && video.videoWidth > 0 && !video.paused);
    const live = playing.length === 1 ? playing[0] : null;
    return {
        ended: window.__NUXT__?.state?.playingStatus === 'review' &&
            /(?:本场)?直播已结束/.test(text),
        ad: advertising,
        adRemaining: /^\d{1,4}$/.test(count) ? Number(count) : null,
        adMedia,
        restricted: /会员专享|开通体育VIP后|开通会员观看|付费观看|请先登录观看|登录后观看|仅限中国大陆|版权原因|试看结束|试看剩余/.test(text),
        drm: videos.some(video => video.mediaKeys),
        position: live?.currentTime ?? null,
        source: live?.currentSrc ?? '',
    };
})()"""

_ACTIVE_HLS = """function(source) {
    const players = this.filter(p => {
        const video = p.currentVideoElement;
        return video?.isConnected && video.currentSrc === source &&
            !video.closest('.txp_ad') && !video.paused && video.readyState >= 3;
    });
    if (players.length !== 1) return '';
    const player = players[0];
    if (player.isPlayingAd === true) return false;
    const sourceURL = player.url;
    if (typeof sourceURL !== 'string' || !sourceURL) return '';
    try {
        const address = new URL(sourceURL, player.currentVideoElement.baseURI);
        address.hash = '';
        return address.protocol === 'https:' || address.protocol === 'http:' ? address.href : '';
    } catch { return ''; }
}"""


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


class _GuestPage:
    def __init__(self, socket, cancelled, on_ad_wait=None, on_ad_remaining=None, on_ad_media=None,
                 quality=None):
        self.socket = socket
        self.cancelled = cancelled
        self.on_ad_wait = on_ad_wait
        self.on_ad_remaining = on_ad_remaining
        self.on_ad_media = on_ad_media
        self.quality = quality
        self.check_account = None
        self.sequence = 0
        self.observed = GuestPlaylists()
        self.frame_id = None

    async def playing_url(self, source):
        if not source.startswith('blob:'):
            return self.observed.loaded_url(source)
        group = 'ddm-playing-source'
        try:
            proto = await self.command('Runtime.evaluate', {
                'expression': 'window.SuperPlayer?.prototype', 'objectGroup': group})
            prototype_id = proto['result'].get('objectId')
            if not prototype_id:
                return ''
            instances = await self.command('Runtime.queryObjects', {
                'prototypeObjectId': prototype_id, 'objectGroup': group})
            selected = await self.command('Runtime.callFunctionOn', {
                'objectId': instances['objects']['objectId'], 'functionDeclaration': _ACTIVE_HLS,
                'arguments': [{'value': source}], 'returnByValue': True})
            url = selected['result'].get('value')
            if url is False:
                self.observed.reset_source_links()
            return self.observed.loaded_url(url) if isinstance(url, str) and url else ''
        finally:
            await self.command('Runtime.releaseObjectGroup', {'objectGroup': group})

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
                        if method == 'Network.getResponseBody' and event['error'].get('code') == -32000:
                            return {}  # This response may still be loading or have left the browser cache.
                        raise RoomPageError("无法读取腾讯视频访客播放器。" + _BROWSER_HINT)
                    return event.get("result", {})
                self.observed.network_event(event.get('method'), event.get('params', {}), self.frame_id, _is_hls_response)

    async def player_state(self):
        result = await self.command("Runtime.evaluate", {"expression": _PLAYER_STATE, "returnByValue": True})
        state = result.get("result", {}).get("value") or {}
        if state.get("leftEventPage"):
            raise RoomPageError("腾讯访客播放器已离开官方赛事页。" + _BROWSER_HINT)
        if state.get("ended"):
            raise RoomEndedError("腾讯视频本场直播已结束。")
        if state.get("restricted") or state.get("drm"):
            raise RoomPageError("该场赛事暂不能以访客身份在 DD 中播放。" + _BROWSER_HINT)
        return state

    async def live_stream(self, url, *, reuse=False):
        await self.command("Network.enable")
        if self.quality:
            await self.command('Emulation.setDeviceMetricsOverride', {
                'width': 1520, 'height': 920, 'deviceScaleFactor': 1, 'mobile': False})
        if reuse:
            frame = (await self.command('Page.getFrameTree'))['frameTree']['frame']
            expected, actual = urlsplit(url), urlsplit(frame.get('url', ''))
            if (actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
                raise RoomPageError('腾讯直播窗口已离开本场比赛，请重新打开。')
            self.frame_id = frame['id']
        else:
            navigation = await self.command("Page.navigate", {"url": url})
            self.frame_id = navigation.get("frameId")
        await self.command("Page.bringToFront")
        previous = None
        active_playlist = ''
        after = self.observed.serial
        ad_waiting = False
        remaining = media = None
        try:
            async with asyncio.timeout(_PLAYBACK_TIMEOUT):
                while True:
                    _cancel_if_requested(self.cancelled)
                    state = await self.player_state()
                    if self.check_account and (state.get('ad') or state.get('position') is not None):
                        await self.check_account(self)
                    advertising = bool(state.get("ad"))
                    if advertising != ad_waiting:
                        ad_waiting = advertising
                        if self.on_ad_wait is not None:
                            self.on_ad_wait(ad_waiting)
                    seconds = state.get("adRemaining") if advertising else None
                    if seconds != remaining:
                        remaining = seconds
                        if self.on_ad_remaining is not None:
                            self.on_ad_remaining(seconds)
                    current_media = state.get("adMedia") if advertising else None
                    if current_media != media:
                        media = current_media
                        if self.on_ad_media is not None:
                            self.on_ad_media(media)
                    position = None if advertising else state.get("position")
                    source = state.get("source")
                    if position is not None and self.quality:
                        if not self.quality.actual:
                            await self.quality.choose(self, source)
                            position = None
                        elif not await self.quality.confirmed(self, source):
                            position = None
                    if previous is None or previous[0] != source or position is None:
                        self.observed.reset_source_links()
                        active_playlist = ''
                        after = self.observed.serial
                    elif self.observed and source and position > previous[1]:
                        selected = await self.playing_url(source)
                        if not selected or selected != active_playlist:
                            active_playlist = selected
                            after = self.observed.serial
                        else:
                            handoff = selected
                            if self.quality:
                                handoff = await self.observed.quality_url(selected, self.quality.height, after, self.command)
                            if not handoff or not await self.observed.rolling(handoff, after, self.command):
                                previous = (source, position)
                                await asyncio.sleep(.75)
                                continue
                            serial = self.observed.serial
                            current = await self.playing_url(source)
                            final = await self.player_state()
                            if (current == selected and not final.get('ad')
                                    and final.get('source') == source and final.get('position') is not None
                                    and final['position'] >= position
                                    and (not self.quality or await self.quality.confirmed(self, source))
                                    and (handoff == selected or await self.observed.quality_url(
                                        selected, self.quality.height, after, self.command) == handoff)
                                    and self.observed.serial == serial):
                                return handoff
                            if final.get('ad') or final.get('source') != source or current != selected:
                                previous = None
                                after = self.observed.serial
                                continue
                    previous = (source, position) if position is not None else None
                    await asyncio.sleep(.75)
        finally:
            if media is not None and self.on_ad_media is not None:
                self.on_ad_media(None)
            if remaining is not None and self.on_ad_remaining is not None:
                self.on_ad_remaining(None)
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


async def _resolve(url, cancelled, on_ad_wait, on_ad_remaining=None, on_ad_media=None, quality=None):
    _cancel_if_requested(cancelled)
    with tempfile.TemporaryDirectory(prefix="ddm-tencent-guest-") as profile:
        process = subprocess.Popen([
            _find_browser(), "--headless=new", "--window-size=1520,920", "--no-first-run", "--no-default-browser-check",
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
                        page = _GuestPage(socket, cancelled, on_ad_wait, on_ad_remaining, on_ad_media, quality)
                        return await page.live_stream(url)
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


def get_guest_stream(url, cancelled=None, on_ad_wait=None, on_ad_remaining=None, on_ad_media=None, *, quality=None):
    try:
        return asyncio.run(_resolve(url, cancelled or (lambda: False), on_ad_wait, on_ad_remaining, on_ad_media,
                                    quality))
    except TimeoutError as error:
        raise RoomPageError("腾讯视频访客播放器未在等待时间内提供可用的直播流。" + _BROWSER_HINT) from error
    except (aiohttp.ClientError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise RoomPageError("腾讯视频访客取流失败，请检查网络后重试。" + _BROWSER_HINT) from error
