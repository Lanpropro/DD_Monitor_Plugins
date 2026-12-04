"""Keep one official page per playback owner in the account's isolated Chrome process."""
import asyncio
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from time import monotonic

import aiohttp
from PySide6.QtCore import QLockFile

from ddm.bili import Cancelled
from .guest_live import _GuestPage, _cancel_if_requested, _debug_endpoint, _find_browser
from .guest_playlists import GuestPlaylists
from .room_page import RoomPageError


IDLE_SECONDS = 180


async def _control(client, endpoint, method, params=None):
    address, path = endpoint
    async with asyncio.timeout(4), client.ws_connect(f'ws://{address}{path}') as socket:
        await socket.send_json({'id': 1, 'method': method, 'params': params or {}})
        async for message in socket:
            if message.type == aiohttp.WSMsgType.TEXT:
                reply = message.json()
                if reply.get('id') == 1:
                    return reply.get('result', {})
    return {}


class _Browser:
    def __init__(self, generation, profile_dir):
        self.generation = generation
        self.temporary = None if profile_dir else tempfile.TemporaryDirectory(prefix='ddm-tencent-guest-')
        self.directory = Path(profile_dir or self.temporary.name)
        self.lock = QLockFile(str(self.directory / 'ddm-tencent-playback.lock'))
        self.lock.setStaleLockTime(0)
        self.process = self.endpoint = self.client = None

    async def start(self, cancelled):
        if not self.lock.tryLock(0):
            raise RoomPageError('腾讯专用浏览器正在使用，请关闭其他监控室的腾讯播放后重试。')
        marker = self.directory / 'DevToolsActivePort'
        prior = marker.read_bytes() if marker.is_file() else b''
        self.process = subprocess.Popen([
            _find_browser(), '--headless=new', '--window-size=1520,920', '--no-first-run',
            '--no-default-browser-check', '--disable-sync', '--disable-background-mode',
            '--disable-background-networking', '--disable-background-timer-throttling', '--mute-audio',
            '--autoplay-policy=no-user-gesture-required', '--remote-debugging-address=127.0.0.1',
            '--remote-debugging-port=0', f'--user-data-dir={self.directory}', 'about:blank',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.client = aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=5))
        # Chrome can leave an old DevToolsActivePort when it exits. Only control the process we launched.
        async with asyncio.timeout(15):
            while True:
                _cancel_if_requested(cancelled)
                if self.process.poll() is not None:
                    raise RoomPageError('腾讯专用浏览器启动失败，请确认登录窗口已经关闭。')
                if prior and (not marker.is_file() or marker.read_bytes() == prior):
                    await asyncio.sleep(.1)
                    continue
                endpoint = await _debug_endpoint(self.process, self.directory, cancelled)
                try:
                    identity = await _control(self.client, endpoint, 'SystemInfo.getProcessInfo')
                except (aiohttp.ClientError, OSError, TimeoutError):
                    identity = {}
                if any(p.get('type') == 'browser' and p.get('id') == self.process.pid
                       for p in identity.get('processInfo', [])):
                    self.endpoint = endpoint
                    return
                await asyncio.sleep(.1)

    async def control(self, method, **params):
        return await _control(self.client, self.endpoint, method, params)

    async def close(self):
        try:
            if self.process is not None and self.process.poll() is None:
                if self.endpoint:
                    try:
                        await self.control('Browser.close')
                    except (aiohttp.ClientError, OSError, TimeoutError):
                        pass
                try:
                    await asyncio.to_thread(self.process.wait, 2)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    await asyncio.to_thread(self.process.wait, 3)
        finally:
            if self.client:
                await self.client.close()
            if self.lock.isLocked():
                self.lock.unlock()
            if self.temporary:
                self.temporary.cleanup()


@dataclass
class _Tab:
    event: tuple
    target: str
    observed: GuestPlaylists = field(default_factory=GuestPlaylists)
    navigated: bool = False
    expiry: asyncio.TimerHandle | None = None


def _verify_account(report):
    from .account_display import page_display_account
    from .account_login import page_account_state
    last_probe = None
    last_state = None
    reported = None
    async def check(page):
        nonlocal last_probe, last_state, reported
        now = monotonic()
        if last_probe is not None and now - last_probe < 3:
            return
        last_probe = now
        state = await page_account_state(page)
        if state is not None and state != reported and (state is True or last_state is False):
            report(state, await page_display_account(page) if state else {})
            reported = state
        last_state = state
    return check


class _Pages:
    """Only accessed on the broker's event loop."""
    def __init__(self):
        self.lock = asyncio.Lock()
        self.browser = None
        self.tabs = {}
        self.jobs = {}

    async def _close_browser(self):
        for tab in self.tabs.values():
            if tab.expiry:
                tab.expiry.cancel()
        self.tabs.clear()
        if self.browser:
            browser, self.browser = self.browser, None
            await browser.close()

    async def _drop(self, owner):
        tab = self.tabs.pop(owner, None)
        if tab and tab.expiry:
            tab.expiry.cancel()
        if not self.tabs:
            await self._close_browser()
        elif tab:
            try:
                await self.browser.control('Target.closeTarget', targetId=tab.target)
            except (aiohttp.ClientError, OSError, TimeoutError):
                pass  # A browser that already exited will be recreated on the next request.

    async def _tab(self, owner, event, generation, profile_dir, cancelled):
        async with self.lock:
            _cancel_if_requested(cancelled)
            br = self.browser
            if br and (br.generation != generation or br.process.poll() is not None):
                await self._close_browser()
                br = None
            if br is None:
                br = self.browser = _Browser(generation, profile_dir)
                try:
                    await br.start(cancelled)
                except BaseException:
                    await self._close_browser()
                    raise
            tab = self.tabs.get(owner)
            if tab and tab.expiry:
                tab.expiry.cancel()
                tab.expiry = None
            if tab and tab.event == event:
                info = await br.control('Target.getTargetInfo', targetId=tab.target)
                if info.get('targetInfo', {}).get('type') == 'page':
                    return br, tab
            if tab:
                await br.control('Target.closeTarget', targetId=tab.target)
                self.tabs.pop(owner)
            created = await br.control('Target.createTarget', url='about:blank', background=True)
            target = created.get('targetId', '')
            if not re.fullmatch('[0-9a-fA-F]+', target):
                raise RoomPageError('无法创建腾讯比赛播放页。')
            tab = self.tabs[owner] = _Tab(event, target)
            return br, tab

    async def resolve(self, owner, event, generation, profile_dir, url, cancelled,
                      on_ad_wait, on_ad_remaining, on_ad_media, quality, verified=None):
        retained = owner is not None
        if not retained:
            owner = object()
        task = asyncio.current_task()
        previous, self.jobs[owner] = self.jobs.get(owner), task
        try:
            if previous:
                previous.cancel()
                await asyncio.gather(previous, return_exceptions=True)
            br, tab = await self._tab(owner, event, generation, profile_dir, cancelled)
            address, _ = br.endpoint
            async with br.client.ws_connect(f'ws://{address}/devtools/page/{tab.target}') as socket:
                page = _GuestPage(socket, cancelled, on_ad_wait, on_ad_remaining, on_ad_media, quality)
                page.observed = tab.observed
                if verified:
                    page.check_account = _verify_account(verified)
                try:
                    result = await page.live_stream(url, reuse=tab.navigated)
                finally:
                    tab.navigated = page.frame_id is not None
                _cancel_if_requested(cancelled)
                return result
        finally:
            if self.jobs.get(owner) is task:
                self.jobs.pop(owner)
                async with self.lock:
                    tab = self.tabs.get(owner)
                    if retained and tab and tab.navigated and not cancelled():
                        loop = asyncio.get_running_loop()
                        tab.expiry = loop.call_later(IDLE_SECONDS, lambda: loop.create_task(self.expire(owner, tab)))
                    else:
                        await self._drop(owner)

    async def expire(self, owner, tab):
        async with self.lock:
            if self.tabs.get(owner) is tab and owner not in self.jobs:
                await self._drop(owner)

    async def release(self, owner):
        job = self.jobs.pop(owner, None)
        if job:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        async with self.lock:
            if owner not in self.jobs:
                await self._drop(owner)

    async def close(self):
        jobs = list(self.jobs.values())
        self.jobs.clear()
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        async with self.lock:
            await self._close_browser()


class PlaybackSessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.loop = None

    def resolve(self, *args):
        with self.lock:
            if self.loop is None:
                self.loop = asyncio.new_event_loop()
                self.pages = _Pages()
                self.thread = threading.Thread(target=self.loop.run_forever, name='Tencent playback', daemon=True)
                self.thread.start()
            job = asyncio.run_coroutine_threadsafe(self.pages.resolve(*args), self.loop)
        try:
            return job.result()
        except CancelledError as error:
            raise Cancelled() from error
        except (aiohttp.ClientError, OSError, ValueError, TimeoutError, subprocess.TimeoutExpired) as error:
            raise RoomPageError('腾讯官网暂未提供经验证的直播流，请检查网络或重试。') from error

    def release(self, owner):
        with self.lock:
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.pages.release(owner), self.loop)

    def close(self):
        with self.lock:
            if self.loop:
                asyncio.run_coroutine_threadsafe(self.pages.close(), self.loop).result(timeout=18)
                self.loop.call_soon_threadsafe(self.loop.stop)
                self.thread.join(timeout=2)
                self.loop.close()
                self.loop = None
