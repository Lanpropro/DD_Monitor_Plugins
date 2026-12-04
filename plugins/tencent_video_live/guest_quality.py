"""Select a quality through the official guest player's own menu."""
import asyncio
import re
from zlib import crc32
from time import monotonic

from .room_page import RoomPageError


_MENU = r"""(() => {
    const scope = document.querySelector('.player-wrapper');
    const button = scope?.querySelector('.txp_btn_definition');
    const video = [...scope?.querySelectorAll('video') || []].find(v =>
        !v.closest('.txp_ad') && !v.paused && v.videoWidth && v.readyState >= 3);
    const point = el => {
        if (!el || !el.getClientRects().length) return null;
        const r = el.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
        return x >= 0 && y >= 0 && x < innerWidth && y < innerHeight ? {x, y} : null;
    };
    const clickable = (el, owner = el) => {
        const p = point(el);
        return p && owner.contains(document.elementFromPoint(p.x, p.y)) ? p : null;
    };
    const popup = button?.querySelector('.txp_popup_definition');
    const open = !!popup?.getClientRects().length;
    const options = [...(popup?.querySelectorAll('.txp_menuitem') || [])].map(row => {
        const label = (open ? row.innerText : row.textContent).trim().replace(/\s+/g, ' ');
        const restricted = /会员|专享|登录|付费|VIP|解锁/i;
        const blocked = restricted.test(label) || row.matches('[disabled],[aria-disabled="true"]') ||
            [row,...row.querySelectorAll('*')].some(el =>
                /disabled|locked|(?:^|[-_ ])(?:s?vip|pay)(?:[-_ ]|$)/i.test(el.getAttribute('class') || '') ||
                ['title','aria-label','alt','src','href','xlink:href'].some(k => restricted.test(el.getAttribute(k) || '')));
        return {label, blocked, current:row.classList.contains('txp_current'), point:open ? clickable(row) : null};
    });
    return {open, options, button:clickable(button?.querySelector('.txp_label'), button) || clickable(button),
        video:point(video)};
})()"""

_CURRENT = r"""(() => {
    const scope = document.querySelector('.player-wrapper');
    const video = [...(scope?.querySelectorAll('video') || [])].filter(v => !v.closest('.txp_ad') &&
        !v.paused && v.readyState >= 3 && v.videoWidth && v.getClientRects().length);
    const labels = scope?.querySelectorAll('.txp_btn_definition .txp_menuitem.txp_current') || [];
    if (video.length !== 1) return {};
    const v = video[0];
    return {source:v.currentSrc, width:v.videoWidth, height:v.videoHeight,
        label:labels.length === 1 ? labels[0].textContent.trim() : ''};
})()"""


def _height(label):
    match = re.search(r'(?<!\d)(\d{3,4})\s*p\b', label, re.I | re.ASCII)
    if match:
        return int(match[1])
    match = re.search(r'(?<!\d)([248])\s*k\b', label, re.I | re.ASCII)
    return {'2': 1440, '4': 2160, '8': 4320}[match[1]] if match else 0


def _distinct_qn(label):
    return (1 << 30) | (crc32(''.join(label.split()).casefold().encode()) & ((1 << 30) - 1))


def available(rows):
    grouped = {}
    for row in rows:
        label = row['label']
        height = _height(label)
        if height and not row['blocked']:
            grouped.setdefault(height, []).append(row)
    tiers = {}
    for height, group in sorted(grouped.items(), reverse=True):
        for row in group:
            qn = height if len(group) == 1 else _distinct_qn(row['label'])
            # Identical labels or colliding IDs cannot uniquely select an item.
            tiers[qn] = None if qn in tiers else row
    return {qn: row for qn, row in tiers.items() if row is not None}


async def _sample(page, expr):
    value = await page.command('Runtime.evaluate', {'expression': expr, 'returnByValue': True})
    return value.get('result', {}).get('value') or {}


async def _mouse(page, point, *, click=False):
    await page.command('Input.dispatchMouseEvent', {'type': 'mouseMoved', **point})
    if click:
        for step in ('mousePressed', 'mouseReleased'):
            await page.command('Input.dispatchMouseEvent', {'type': step, 'button': 'left', 'clickCount': 1, **point})


class GuestQuality:
    def __init__(self, requested, publish):
        self.requested = requested
        self.publish = publish
        self.actual = 0
        self.height = 0
        self.label = ''
        self.waiting_source = None
        self.waiting_since = 0

    async def _no_menu(self, page, source):
        if self.waiting_source != source:
            self.waiting_source, self.waiting_since = source, monotonic()
        if monotonic() - self.waiting_since < 5:
            return False  # Controls may still be mounting around an already visible video.
        shown = await _sample(page, _CURRENT)
        height = min(shown.get('height', 0), shown.get('width', 0))
        if shown.get('source') != source or not height:
            return False
        self.publish([{'qn': height, 'desc': f'{height}P'}])
        if self.requested not in (height, -1, 0, 250, 10000):
            raise RoomPageError(f'腾讯官网本场目前只观察到 {height}P，请重新选择。')
        self.actual = self.height = height
        return True

    async def choose(self, page, source):
        await page.command('Runtime.evaluate', {'expression': """(() => {
            const area = document.querySelector('.player-wrapper');
            const video = [...(area?.querySelectorAll('video') || [])].find(v =>
                !v.closest('.txp_ad') && v.videoWidth && !v.paused);
            if (video) video.scrollIntoView({block:'center',inline:'nearest'});
        })()"""})
        menu = await _sample(page, _MENU)
        if not menu.get('video'):
            return False
        await _mouse(page, dict(menu['video'], y=menu['video']['y'] + 10))
        await _mouse(page, menu['video'])
        await asyncio.sleep(.25)
        menu = await _sample(page, _MENU)
        if not menu.get('button'):
            if menu.get('options'):
                return False  # This is a menu with known items, temporarily outside the hit area.
            return await self._no_menu(page, source)
        await _mouse(page, menu['button'])
        await asyncio.sleep(.35)
        opened = await _sample(page, _MENU)
        if not opened.get('open'):
            await _mouse(page, menu['button'], click=True)
            await asyncio.sleep(.35)
            opened = await _sample(page, _MENU)
        rows = opened.get('options') or []
        if not opened.get('open') or not rows:
            return False if rows else await self._no_menu(page, source)
        choices = available(rows)
        self.publish([{'qn': qn, 'desc': row['label']} for qn, row in choices.items()])
        if self.requested == 10000:
            target = next(iter(choices), 0)
        elif self.requested in (-1, 0, 250):
            target = next((h for h, row in choices.items() if row['current']), 0)
        else:
            target = self.requested
            if target not in choices and target >= (1 << 30):
                target = next((qn for qn, r in choices.items() if _distinct_qn(r['label']) == target), 0)
        row = choices.get(target)
        if row is None:
            raise RoomPageError('腾讯官网本场访客菜单未提供可唯一选择的所需画质，请重新选择。')
        if not row['current']:
            if not row['point']:
                raise RoomPageError('腾讯官网当前无法选择该画质，请重新选择。')
            await _mouse(page, row['point'], click=True)
        await _mouse(page, menu['video'])
        await asyncio.sleep(.45)
        self.actual, self.label = target, row['label']
        self.height = _height(self.label)
        return True

    async def confirmed(self, page, source):
        state = await _sample(page, _CURRENT)
        return (state.get('source') == source and
                (not self.label or ''.join(state.get('label', '').split()) == ''.join(self.label.split())) and
                min(state.get('height', 0), state.get('width', 0)) == self.height)
