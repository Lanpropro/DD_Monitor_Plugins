"""Read the two fields displayed in the account row from Tencent's signed-in page."""
import re

import aiohttp

from .room_page import RoomPageError


_DISPLAY_ACCOUNT = r"""(async () => {
    if (location.origin !== 'https://v.qq.com') return null;
    const login = window.txv?.login;
    if (login?.isLogin?.() !== true) return null;
    try {
        const info = await Promise.race([login.getLoginInfo(),
            new Promise(resolve => setTimeout(() => resolve(null), 1500))]);
        if (!info || login.isLogin() !== true) return null;
        const id = info.vuserid;
        if (!(typeof id === 'string' || Number.isSafeInteger(id)) || !/^[1-9]\d{0,19}$/.test(id)) return null;
        return {uid: String(id), uname: typeof info.userNick === 'string' ? info.userNick.slice(0, 80) : ''};
    } catch { return null; }
})()"""


async def page_display_account(page):
    try:
        result = await page.command('Runtime.evaluate', {
            'expression': _DISPLAY_ACCOUNT, 'returnByValue': True, 'awaitPromise': True})
    except (RoomPageError, OSError, TimeoutError, aiohttp.ClientError):
        return {}
    info = result.get('result', {}).get('value')
    if not isinstance(info, dict) or not re.fullmatch(r'[1-9][0-9]{0,19}', str(info.get('uid', ''))):
        return {}
    name = info.get('uname')
    return {'uid': str(info['uid']), 'uname': ''.join(c for c in name if c.isprintable())[:80].strip()
            if isinstance(name, str) else ''}
