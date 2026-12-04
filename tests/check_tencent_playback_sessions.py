"""Check Tencent playback ownership without opening a browser or reading login data."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path[:0] = [str(ROOT / 'plugins'), str(args.host.resolve())]
from tencent_video_live import playback_sessions as sessions


class SessionsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.browsers = []
        self.switches = []
        self.pages = sessions._Pages()

        class Browser:
            def __init__(browser, generation, _profile_dir):
                self.browsers.append(browser)
                browser.generation = generation
                browser.process = SimpleNamespace(poll=lambda: None)
                browser.endpoint = ('127.0.0.1:1', '')
                browser.client = SimpleNamespace(ws_connect=self.connect)
                browser.next_target = 0
                browser.open = set()
                browser.close = AsyncMock()
                browser.start = AsyncMock()

            async def control(browser, method, **params):
                if method == 'Target.getTargetInfo':
                    return {'targetInfo': {'type': 'page'}} if params['targetId'] in browser.open else {}
                if method == 'Target.closeTarget':
                    browser.open.discard(params['targetId'])
                    return {}
                self.assertEqual(method, 'Target.createTarget')
                browser.next_target += 1
                target = hex(browser.next_target)[2:]
                browser.open.add(target)
                return {'targetId': target}

        async def play(page, url, *, reuse):
            self.switches.append((url, page.socket, reuse))
            page.frame_id = 'frame'
            return 'program'

        self.enterContext(patch.object(sessions, '_Browser', Browser))
        self.enterContext(patch.object(sessions._GuestPage, 'live_stream', play))
        self.addAsyncCleanup(self.pages.close)

    @asynccontextmanager
    async def connect(self, address):
        yield address

    async def play(self, owner, event='race', generation='guest'):
        return await self.pages.resolve(owner, (event,), generation, None, event, lambda: False,
                                        None, None, None, None)

    async def test_owner_keeps_page_but_not_other_rooms_owners_or_identities(self):
        for owner, room, identity in (('a', 'race', 'guest'), ('a', 'race', 'guest'),
                                     ('b', 'race', 'guest'), ('a', 'next', 'guest'),
                                     ('b', 'race', 'account')):
            self.assertEqual(await self.play(owner, room, identity), 'program')
        self.assertEqual([reuse for _, _, reuse in self.switches], [False, True, False, False, False])
        self.assertEqual(self.switches[0][1], self.switches[1][1])
        self.assertNotEqual(self.switches[0][1], self.switches[2][1])
        self.assertEqual(len(self.browsers), 2)
        self.browsers[0].close.assert_awaited_once()

    async def test_transient_calls_idle_expiration_and_closed_browser_target(self):
        await self.play(None)
        self.assertFalse(self.pages.tabs)
        self.browsers[0].close.assert_awaited_once()
        await self.play('wall')
        tab = self.pages.tabs['wall']
        self.browsers[-1].open.clear()
        await self.play('wall')
        self.assertFalse(self.switches[-1][2])
        await self.pages.expire('wall', tab)
        self.assertIn('wall', self.pages.tabs)
        await self.pages.expire('wall', self.pages.tabs['wall'])
        self.assertFalse(self.pages.tabs)
        self.browsers[-1].close.assert_awaited_once()

    async def test_release_and_close_cancel_pending_resolves(self):
        await self.play('wall')
        await self.play('f1')
        running = asyncio.Queue()
        async def wait(page, url, **_):
            page.frame_id = 'frame'
            running.put_nowait(url)
            await asyncio.Event().wait()
        with patch.object(sessions._GuestPage, 'live_stream', wait):
            first = asyncio.create_task(self.play('wall'))
            second = asyncio.create_task(self.play('f1'))
            await running.get()
            await running.get()
            await self.pages.release('wall')
            self.assertTrue(first.cancelled())
            self.assertFalse(second.done())
            self.assertIn('f1', self.pages.tabs)
            await self.pages.close()
            self.assertTrue(second.cancelled())
            self.assertFalse(self.pages.tabs)
        self.browsers[-1].close.assert_awaited_once()

    async def test_superseding_one_playback_keeps_its_own_page(self):
        await self.play('wall')
        tab = self.pages.tabs['wall']
        entered = asyncio.Event()
        async def wait(page, url, **_):
            page.frame_id = 'frame'
            entered.set()
            await asyncio.Event().wait()
        with patch.object(sessions._GuestPage, 'live_stream', wait):
            previous = asyncio.create_task(self.play('wall'))
            await entered.wait()
        self.assertEqual(await self.play('wall'), 'program')
        self.assertTrue(previous.cancelled())
        self.assertIs(self.pages.tabs['wall'], tab)
        self.assertTrue(self.switches[-1][2])

    async def test_official_login_control_needs_two_separated_guest_observations(self):
        from tencent_video_live import account_display, account_login
        updated = []
        states = AsyncMock(side_effect=[None, False, None, False, False, True])
        with (patch.object(account_login, 'page_account_state', states),
              patch.object(account_display, 'page_display_account', AsyncMock(return_value={'uid': '12345'})) as read,
              patch.object(sessions, 'monotonic', side_effect=[10, 10.1, 14, 18, 22, 26, 30])):
            check = sessions._verify_account(lambda state, display: updated.append((state, display)))
            for _ in range(7):
                await check(None)
        self.assertEqual(updated, [(False, {}), (True, {'uid': '12345'})])
        read.assert_awaited_once()

    async def test_restricted_signed_in_page_cannot_return_a_previous_guest_stream(self):
        await self.play('wall')
        guest_tab = self.pages.tabs['wall']
        from tencent_video_live.guest_live import _GuestPage
        for flag in ('restricted', 'drm'):
            async def denied(page, url, *, reuse):
                page.frame_id = 'account-frame'
                self.assertIsNot(page.observed, guest_tab.observed)
                with patch.object(page, 'command', AsyncMock(return_value={'result': {'value': {flag: True}}})):
                    await _GuestPage.player_state(page)
            with (self.subTest(flag=flag), patch.object(_GuestPage, 'live_stream', denied),
                  self.assertRaises(sessions.RoomPageError)):
                await self.play('wall', generation='account')


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
