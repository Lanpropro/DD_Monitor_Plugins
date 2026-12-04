"""Let the user sign in on Tencent. Chromium keeps the session inside its own profile."""
import asyncio
import re
import subprocess
from time import monotonic

from ddm.bili import Cancelled

from .account_display import page_display_account
from .guest_live import _GuestPage, _find_browser
from .playback_sessions import _Browser
from .room_page import RoomPageError


HOME = 'https://v.qq.com/'
_ACCOUNT_CONTROL = r"""(() => {
    if (location.origin !== 'https://v.qq.com' || document.readyState === 'loading') return {};
    const panel = document.querySelector('.quick_user');
    const visible = e => e && e.getClientRects().length && (!e.checkVisibility ||
        e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}));
    if (!visible(panel)) return {};
    const guest = [...panel.querySelectorAll('.quick_login')].some(visible);
    const avatar = panel.querySelector('#mod_head_notice_trigger._checklogin');
    const signedInControl = visible(avatar);
    const logout = [...panel.querySelectorAll('[data-type="logout"],.common-card .logout')]
        .some(el => visible(el) && /^(?:退出登录|退出账号|退出帐号)$/.test(el.innerText.trim()));
    if (guest && (signedInControl || logout)) return {};
    const login = window.txv && window.txv.login;
    if (login && typeof login.isLogin === 'function') {
        let status;
        try { status = login.isLogin(); } catch (error) { return {}; }
        if (status === true && (signedInControl || logout)) return {verified:true};
        if (status === false && guest) return {guest:true};
        return {};
    }
    if (guest) return {guest:true};
    if (logout) return {verified:true};
    if (!signedInControl) return {};
    const r = avatar.getBoundingClientRect();
    return {x:r.x + r.width / 2, y:r.y + r.height / 2};
})()"""


async def _control_state(page):
    result = await page.command('Runtime.evaluate', {'expression': _ACCOUNT_CONTROL, 'returnByValue': True})
    return result.get('result', {}).get('value') or {}


async def page_account_state(page):
    state = await _control_state(page)
    if not state.get('guest') and not state.get('verified') and 'x' in state:
        # The website exposes the signed-in action when its account menu is open.
        await page.command('Input.dispatchMouseEvent', {
            'type': 'mouseMoved', 'x': state['x'], 'y': state['y']})
        await asyncio.sleep(.35)
        state = await _control_state(page)
    if state.get('verified') is True and not state.get('guest'):
        return True
    if state.get('guest') is True and not state.get('verified'):
        return False
    return None


def _stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)


async def _verify(profile, cancelled, on_identity=None):
    # Inspect only the public account control after the user closes the login window.
    browser = _Browser(None, profile)
    try:
        await browser.start(cancelled.is_set)
        created = await browser.control('Target.createTarget', url=HOME)
        target = created.get('targetId', '')
        if not re.fullmatch('[0-9a-fA-F]+', target):
            return None
        address, _ = browser.endpoint
        async with browser.client.ws_connect(f'ws://{address}/devtools/page/{target}') as socket:
            page = _GuestPage(socket, cancelled.is_set)
            previous = None
            since = monotonic()
            deadline = monotonic() + 22
            while not cancelled.is_set() and monotonic() < deadline:
                state = await page_account_state(page)
                now = monotonic()
                if state is None or state is not previous:
                    since = now
                elif now - since >= (1 if state else 4):
                    if state and on_identity is not None:
                        on_identity(await page_display_account(page))
                    return state
                previous = state
                await asyncio.sleep(.4)
            return None
    finally:
        await browser.close()


def sign_in(profile, cancelled, on_identity=None):
    executable = _find_browser()
    process = subprocess.Popen([executable, '--no-first-run', '--no-default-browser-check',
                                '--disable-background-mode', '--disable-sync',
                                f'--user-data-dir={profile}', f'--app={HOME}'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = monotonic() + 600
        while process.poll() is None:
            if cancelled.wait(.2):
                return False
            if monotonic() >= deadline:
                raise RoomPageError('腾讯官网登录等待超时。')
    finally:
        _stop(process)
    if cancelled.is_set():
        return False
    try:
        result = asyncio.run(_verify(profile, cancelled, on_identity))
    except Cancelled:
        if cancelled.is_set():
            return False
        raise
    if cancelled.is_set():
        return False
    if result is not True:
        raise RoomPageError('未能确认腾讯账号，请在官网完成登录后关闭专用窗口。')
    return True
