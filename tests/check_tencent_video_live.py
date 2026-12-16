"""Exercise Tencent Video imports through the host with public-page fixtures."""
import argparse
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import requests
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--host", required=True, type=Path)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ["DDM_NO_SAVE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ddm.bili_workers import InfoResolver, StreamResolver
from ddm.plugins import PluginManager
from ddm.room_add_input import normalize_room_lines
from ddm.room_navigation import RoomNavigation
from ddm.sidebar_item import NavItem
from ddm.sidebar_items import SidebarItems


FP1 = "https://v.qq.com/live/p/newtopic/376714/index.html"
FP2 = "https://v.qq.com/live/p/newtopic/376715/index.html"
OLD = "https://v.qq.com/live/p/newtopic/295133/index.html"
COVER = "https://vfiles.gtimg.cn/fixture.jpg"


def response(title, phase, status=200, *, starts_at=""):
    result = requests.Response()
    result.status_code = status
    result._content_consumed = True
    result._content = (
        f'<title>{title}</title><script>window.__NUXT__=(function(){{'
        f'M.baseInfo={{title:"{title}",start_timestamp:"{starts_at}",'
        f'cover_url:"https:\\u002F\\u002Fvfiles.gtimg.cn\\u002Ffixture.jpg"}};'
        f'return {{playingStatus:"{phase}",liveInfo:M}};}}());</script>'
    ).encode("utf-8")
    return result


class TencentVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manager = PluginManager(plugins_dir=str(ROOT / "plugins"), enabled=["tencent_video_live"])
        cls.addClassCleanup(cls.manager.unload)
        cls.manager.load()
        cls.platform = cls.manager.platforms["tencent_video"]
        cls.navigation = RoomNavigation(SimpleNamespace(plugins=cls.manager))
        package = cls.platform.__class__.__module__.rsplit(".", 1)[0]
        cls.module = importlib.import_module(f"{package}.room_page")
        cls.player = importlib.import_module(f"{package}.platform")

    def test_host_add_input_and_resolver(self):
        room_ids = normalize_room_lines(
            f"{FP1}?share=1\n{FP2}\n{FP1.replace('index.html', 'index_h5.html')}#share",
            self.navigation.normalize_room_input,
        )
        self.assertEqual(room_ids, ["tencent_video:376714", "tencent_video:376715"])
        samples = [(FP1, "F1阿布扎比大奖赛第一次练习赛"),
                   (FP2, "F1阿布扎比大奖赛第二次练习赛")]
        for room_id, (url, title) in zip(room_ids, samples):
            with self.subTest(room_id=room_id):
                resolved = []
                resolver = InfoResolver(room_id, platform=self.manager.platform_for(room_id))
                resolver.resolved.connect(resolved.append)
                with patch.object(self.module.requests, "get", return_value=response(title, "preview")) as get:
                    resolver.run()
                    get.assert_called_once_with(url, timeout=(4, 8), allow_redirects=False)
                self.assertEqual(len(resolved), 1)
                room = resolved[0]
                self.assertEqual((room["room_id"], room["title"], room["cover_url"]), (room_id, title, COVER))
                self.assertTrue(room["live_known"])
                self.assertFalse(room["live"])
                self.assertEqual(room["playback_mode"], "stream")
                self.assertEqual(self.navigation.room_browser_url(room), url)

    def test_login_is_a_platform_capability_without_a_tile_shortcut(self):
        tile = SimpleNamespace(room={'room_id': 'tencent_video:376714'})
        labels = [label for label, _, _ in self.manager.tile_actions(tile)]
        self.assertNotIn('腾讯视频账号设置', labels)
        context = self.manager.plugins[0].context
        self.assertEqual(self.platform.playback_account is not None,
                         callable(getattr(context, 'account_browser_directory', None)))

    def test_saved_room_uses_bundled_avatar_and_platform_badge(self):
        app = QApplication.instance() or QApplication([])
        room = {"room_id": "tencent_video:376714", "platform": "tencent_video", "uname": "腾讯视频"}
        card = NavItem(room, 0)
        self.addCleanup(card.close)
        logo = str(ROOT / "plugins/tencent_video_live/icon.png")
        self.assertTrue(SidebarItems.apply_room_card_branding(card, self.manager))
        self.assertEqual(card.thumb.face_pixmap().toImage(), QPixmap(logo).toImage())
        self.assertEqual(card.platform_badge.icon.pixmap(20, 20).toImage(),
                         QIcon(logo).pixmap(20, 20).toImage())
        self.assertEqual(card.platform_badge.accessibleName(), "腾讯视频")
        for mark in (card.thumb.face_pixmap().toImage(), card.platform_badge.icon.pixmap(20).toImage()):
            self.assertEqual(mark.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(mark.pixelColor(mark.width() * 2 // 5, mark.height() // 2).getRgb(),
                             (255, 255, 255, 255))
        app.processEvents()

    def test_only_official_single_room_links(self):
        for text in (
            "376714", "tencent_video:abc", "https://v.qq.com/s/topic/v_sports/render/uX0ceyb1.html",
            "https://v.qq.com/cover/abc.html", "https://v.qq.com.test/live/p/newtopic/376714/index.html",
            "https://user@v.qq.com/live/p/newtopic/376714/index.html",
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.manager.platform_for(text))

    def test_review_unknown_and_request_failures(self):
        old_room = self.platform.normalize(OLD)
        next_room = self.platform.normalize(FP2)
        unknown_room = self.platform.normalize(FP1)
        with patch.object(self.module.requests, "get", side_effect=[
            response("已结束 &amp; 回顾", "review"), requests.Timeout(),
            response("状态暂不明确", "newValue"),
        ]):
            states = self.platform.rooms_status([old_room, next_room, unknown_room])
        self.assertEqual(states[old_room]["title"], "已结束 & 回顾")
        self.assertTrue(states[old_room]["live_known"])
        self.assertFalse(states[old_room]["live"])
        self.assertNotIn(next_room, states)
        self.assertFalse(states[unknown_room]["live_known"])

    def test_invalid_page_and_redirect_are_rejected(self):
        with self.assertRaises(self.module.RoomPageError):
            self.module.parse_room_page("<title>腾讯视频</title>")
        with patch.object(self.module.requests, "get", return_value=response("非房间", "preview", 302)):
            with self.assertRaises(self.module.RoomPageError):
                self.platform.room_info(FP1)
        with patch.object(self.module.requests, "get", return_value=response("已结束", "review")):
            with self.assertRaises(self.module.RoomEndedError) as end:
                self.platform.play_url(FP1)
            self.assertTrue(end.exception.live_ended)

    def test_confirmed_end_survives_stale_status_polls_until_the_next_event(self):
        url = FP1
        canonical = self.platform.normalize(url)
        now = 20.
        with (patch.object(self.platform, '_account', None),
              patch.object(self.player, "monotonic", side_effect=lambda: now),
              patch.object(self.module.requests, "get") as request,
              patch.object(self.player, "get_guest_stream", side_effect=self.module.RoomEndedError("直播已结束")) as guest):
            request.return_value = response("此前的节目", "live")
            with self.assertRaises(self.module.RoomEndedError):
                self.platform.play_url(url)
            for now in (21., 320., 7200.):
                room = self.platform.rooms_status([canonical])[canonical]
                self.assertTrue(room["live_known"])
                self.assertFalse(room["live"])
            guest.assert_called_once()
            guest.side_effect = None
            guest.return_value = "https://live.qq.com/confirmed.m3u8"
            self.assertEqual(self.platform.play_url(url)[0], guest.return_value)
            self.assertTrue(self.platform.room_info(url).live)
            guest.side_effect = self.module.RoomEndedError("直播已结束")
            with self.assertRaises(self.module.RoomEndedError):
                self.platform.play_url(url)
            request.return_value = response("下一场节目", "live")
            self.assertTrue(self.platform.room_info(url).live)

    def test_new_start_time_reopens_a_room_with_the_same_title(self):
        with (patch.object(self.platform, '_account', None), patch.object(self.module.requests, "get") as request,
              patch.object(self.player, "get_guest_stream", side_effect=self.module.RoomEndedError("直播已结束"))):
            request.return_value = response("同名节目", "live", starts_at="1796284800")
            with self.assertRaises(self.module.RoomEndedError):
                self.platform.play_url(FP2)
            self.assertFalse(self.platform.room_info(FP2).live)
            request.return_value = response("同名节目", "live", starts_at="1796371200")
            self.assertTrue(self.platform.room_info(FP2).live)

    def test_expired_account_notifies_the_host_unless_playback_was_cancelled(self):
        from ddm.bili import Cancelled
        for externally_cancelled in (False, True):
            with self.subTest(externally_cancelled=externally_cancelled):
                account = Mock()
                account.snapshot.return_value = ('signed', Path('fixture-profile'))
                account.status.return_value = 'verified'
                account.is_current.return_value = True
                platform = self.player.TencentVideoPlatform(account)
                resolver = StreamResolver(platform.normalize(FP1), platform=platform)
                failures = []
                resolver.failed.connect(lambda _room, reason: failures.append(reason))

                def expire(*args):
                    account.status.return_value = 'expired'
                    account.is_current.return_value = False
                    account.snapshot.return_value = ('after-expiry', None)
                    if externally_cancelled:
                        resolver.cancel()
                    raise Cancelled()

                with (patch.object(self.module.requests, 'get', return_value=response('直播中', 'live')),
                      patch.object(platform._sessions, 'resolve', side_effect=expire)):
                    resolver.run()
                if externally_cancelled:
                    self.assertEqual(failures, [])
                else:
                    self.assertEqual(failures, [resolver.failure_user_message])
                    self.assertIn('登录已过期', failures[0])

    def test_live_room_resolves_stream_as_guest(self):
        source = "https://live.example.test/current.m3u8"
        def cancelled():
            return False
        on_ad_wait = [].append
        on_remaining, on_media = [].append, [].append
        def resolve(url, cancel, waiting, remaining, media, *, quality):
            self.assertEqual((url, cancel, waiting, remaining, media),
                             (FP1, cancelled, on_ad_wait, on_remaining, on_media))
            self.assertEqual(quality.requested, 250)
            quality.publish([{'qn': 540, 'desc': '540P 标清'}, {'qn': 360, 'desc': '360P 流畅'}])
            quality.actual = 540
            return source
        with patch.object(self.platform, '_account', None), \
                patch.object(self.module.requests, "get", return_value=response("直播中", "live")), \
                patch.object(self.player, "get_guest_stream", side_effect=resolve) as resolver:
            room = self.platform.room_info(FP1)
            self.assertTrue(room.live)
            self.assertTrue(room.extra["live_known"])
            self.assertEqual(self.platform.play_url(FP1, cancelled=cancelled, on_ad_wait=on_ad_wait,
                                                    on_ad_remaining=on_remaining, on_ad_media=on_media),
                             (source, 540, "tencent_video", {}))
            self.assertEqual([item['qn'] for item in self.platform.room_quality_options(FP1)], [540, 360])
        resolver.assert_called_once()
        if self.platform.playback_account:
            self.assertEqual(self.platform.room_quality_options(FP1), [])
        with patch.object(self.module.requests, "get") as request:
            from ddm.bili import Cancelled
            with self.assertRaises(Cancelled):
                self.platform.play_url(FP1, cancelled=lambda: True)
            request.assert_not_called()


class GuestPlaybackTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        manager = PluginManager(plugins_dir=str(ROOT / "plugins"), enabled=["tencent_video_live"])
        manager.load()
        cls.addClassCleanup(manager.unload)
        package = manager.platforms["tencent_video"].__class__.__module__.rsplit(".", 1)[0]
        cls.guest = importlib.import_module(f"{package}.guest_live")
        cls.quality = importlib.import_module(f"{package}.guest_quality")

    async def test_guest_quality_uses_the_public_rows_and_verifies_the_switch(self):
        rows = [dict(label=label, current=idx == 2, blocked=idx == 0, point={'x': idx, 'y': 50})
                for idx, label in enumerate(('2160P 会员', '1080P 高清', '540P 标清'))]
        menu = dict(video={'x': 50, 'y': 50}, button={'x': 20, 'y': 20}, open=True, options=rows)
        for requested, expected in ((10000, 1080), (0, 540), (-1, 540), (250, 540), (540, 540), (360, 0)):
            updates = []
            sel = self.quality.GuestQuality(requested, updates.append)
            page = SimpleNamespace(command=AsyncMock())
            with (self.subTest(requested=requested),
                  patch.object(self.quality, '_sample', new_callable=AsyncMock, return_value=menu),
                  patch.object(self.quality, '_mouse', new_callable=AsyncMock) as mouse,
                  patch.object(self.quality.asyncio, 'sleep', new_callable=AsyncMock)):
                if not expected:
                    with self.assertRaises(self.quality.RoomPageError):
                        await sel.choose(page, 'active')
                else:
                    self.assertTrue(await sel.choose(page, 'active'))
                    self.assertEqual(sel.actual, expected)
                    clicks = [call.args[1] for call in mouse.await_args_list if call.kwargs.get('click')]
                    self.assertEqual(clicks, [rows[1]['point']] if expected == 1080 else [])
                self.assertEqual([item['qn'] for item in updates[-1]], [1080, 540])
            if expected == 1080:
                for label, height, source, result in ((rows[1]['label'], 1080, 'active', True),
                        (rows[1]['label'], 540, 'active', False), (rows[2]['label'], 1080, 'active', False),
                        (rows[1]['label'], 1080, 'other', False)):
                    state = dict(width=1920, height=height, label=label, source=source)
                    with patch.object(self.quality, '_sample', new_callable=AsyncMock, return_value=state):
                        self.assertEqual(await sel.confirmed(page, 'active'), result)

    async def test_no_menu_uses_only_observed_program_size_and_waits_for_controls(self):
        updates = []
        sel = self.quality.GuestQuality(1080, updates.append)
        video = dict(source='current', width=960, height=540)
        with (patch.object(self.quality, '_sample', new_callable=AsyncMock, return_value=video),
              patch.object(self.quality, 'monotonic', side_effect=(1, 1, 7))):
            self.assertFalse(await sel._no_menu(None, 'current'))
            with self.assertRaises(self.quality.RoomPageError):
                await sel._no_menu(None, 'current')
        self.assertEqual(updates, [[{'qn': 540, 'desc': '540P'}]])
        known_menu = dict(video={'x': 42, 'y': 15}, button=None, options=[{'label': '720P'}])
        with (patch.object(self.quality, '_sample', new_callable=AsyncMock, return_value=known_menu),
              patch.object(self.quality.asyncio, 'sleep', new_callable=AsyncMock),
              patch.object(self.quality, '_mouse', new_callable=AsyncMock),
              patch.object(sel, '_no_menu', new_callable=AsyncMock) as no_menu):
            self.assertFalse(await sel.choose(SimpleNamespace(command=AsyncMock()), 'current'))
            no_menu.assert_not_awaited()

    def test_same_height_menu_entries_remain_distinct_and_stable(self):
        rows = [dict(label=label, blocked=False) for label in ('1080P 60帧', '1080P 30帧', '720P')]
        tiers = self.quality.available(rows)
        self.assertEqual(len(tiers), 3)
        self.assertEqual(tiers[720], rows[2])
        self.assertEqual(self.quality.available(reversed(rows)), tiers)
        self.assertTrue(all(0 < key < 2**31 for key in tiers))
        self.assertEqual(list(self.quality.available([rows[0], rows[0]])), [])

    async def test_quality_master_needs_unique_loaded_variant_and_preserves_external_audio(self):
        pl = self.guest.GuestPlaylists()
        url = 'https://live.qq.com/master.m3u8'
        low, high = (f'https://live.qq.com/{variant}.m3u8' for variant in ('low', 'high'))
        header = '#EXTM3U\n'
        audio = '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",URI="audio.m3u8"\n'
        l = '#EXT-X-STREAM-INF:BANDWIDTH=100,RESOLUTION=1280x720\nlow.m3u8\n'
        h = '#EXT-X-STREAM-INF:BANDWIDTH=200,RESOLUTION=1280x720\nhigh.m3u8\n'
        async def master(id_, body):
            pl.observe(url, id_)
            return await pl.quality_url(url, 720, 1, AsyncMock(return_value={'body': header + body}))
        self.assertEqual(await master('a', audio + l), url)
        with self.assertRaises(self.guest.RoomPageError):
            await master('b', audio + l + h)
        self.assertEqual(await master('c', l + h), '')
        pl.observe(high, 'h')
        self.assertEqual(await master('d', l + h), high)
        pl.observe(low, 'l')
        self.assertEqual(await master('e', l + h), '')

    async def test_stream_follows_actual_playback_after_ads(self):
        events = []
        page = self.guest._GuestPage(None, lambda: False, events.append)
        source = "https://live.qq.com/current.m3u8"
        for i, url in enumerate((source, "https://live.qq.com/advert.m3u8", "https://live.qq.com/other-angle.m3u8")):
            page.observed.observe(url, str(i))
        states = ({"ad": True, "position": 1}, {"ad": True, "position": 2},
                  {"position": 3, "source": source}, {"position": 4, "source": source},
                  {"position": 5, "source": source}, {"position": 5, "source": source})
        page.command = AsyncMock(side_effect=[{}, {}, {}, *(
            {"result": {"value": state}} for state in states)])
        with (patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock),
              patch.object(page.observed, "rolling", new_callable=AsyncMock, return_value=True) as rolling):
            self.assertEqual(await page.live_stream(FP1), source)
        self.assertEqual(rolling.await_args.args[0], source)
        self.assertEqual(page.command.await_count, 9)
        self.assertEqual(events, [True, False])

    async def test_cancellation_clears_an_active_ad(self):
        from ddm.bili import Cancelled

        events = []
        page = self.guest._GuestPage(None, lambda: bool(events), events.append)
        page.command = AsyncMock(side_effect=[{}, {}, {}, {"result": {"value": {"ad": True}}}])
        with patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock):
            with self.assertRaises(Cancelled):
                await page.live_stream(FP1)
        self.assertEqual(events, [True, False])

    async def test_ad_details_are_scoped_to_a_single_guest_session(self):
        waits, seconds, media = [], [], []
        page = self.guest._GuestPage(None, lambda: False, waits.append, seconds.append, media.append)
        clip = {"url": "https://cdn.qq.com/ad.mp4", "position": 3.5}
        states = [{"ad": True, "adRemaining": 45, "adMedia": clip}] * 2 + [
            {"ad": True, "adRemaining": 44, "adMedia": dict(clip, position=4.5)},
            {"ad": True}, {"ad": True, "adRemaining": 0, "adMedia": clip}, {"ended": True}]
        page.command = AsyncMock(side_effect=[{}, {}, {}, *({"result": {"value": state}} for state in states)])
        with patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock):
            with self.assertRaises(self.guest.RoomEndedError):
                await page.live_stream(FP1)
        self.assertEqual(waits, [True, False])
        self.assertEqual(seconds, [45, 44, None, 0, None])
        self.assertEqual(media, [clip, dict(clip, position=4.5), None, clip, None])

    @unittest.skipUnless(shutil.which("node"), "requires Node to evaluate the browser selector")
    def test_read_only_current_visible_ad_and_its_group_countdown(self):
        script = r"""
        const assert = require('node:assert/strict');
        globalThis.window = {};
        globalThis.location = new URL('https://v.qq.com/live/p/newtopic/377119/index.html');
        const counter = {innerText:'88', getClientRects:()=>[{}], checkVisibility:()=>true};
        const ad = {currentSrc:'https://cdn.qq.com/spot.mp4', currentTime:2, duration:15,
                    getClientRects:()=>[{}], closest:()=>true, readyState:4, videoWidth:864, paused:false};
        const live = {...ad, currentSrc:'blob:program', closest:()=>null};
        const scope = {contains:()=>true, querySelectorAll:q=>q==='.txp_ad .txp_ad_countdown'?[counter]:[]};
        globalThis.document = {querySelector:()=>scope, querySelectorAll:()=>[ad,live], body:{innerText:'赛事倒计时 62 秒'}};
        const read = () => """ + self.guest._PLAYER_STATE + r""";
        assert.deepEqual(read().adMedia, {url:ad.currentSrc,position:2});
        assert.equal(read().adRemaining,88);
        assert.equal(read().source,'blob:program');
        counter.innerText='0'; assert.equal(read().adRemaining,0);
        counter.innerText=''; assert.equal(read().adRemaining,null);
        for (const src of ['https://cdn.qq.com.evil.test/ad', 'https://user@cdn.qq.com/ad',
                           'http://cdn.qq.com/ad', 'blob:advert']) {
            ad.currentSrc=src; assert.equal(read().adMedia,null);
        }
        ad.currentSrc='https://cdn.qq.com/ad'; ad.mediaKeys={}; assert.equal(read().adMedia,null);
        ad.mediaKeys=null; ad.paused=true; assert.equal(read().adMedia,null);
        counter.checkVisibility=()=>false;
        assert.equal(read().ad,false);
        assert.equal(read().adRemaining,null);
        """
        subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True)

    async def test_restrictions_do_not_return_an_observed_address(self):
        for flag in ("restricted", "drm"):
            with self.subTest(flag=flag):
                page = self.guest._GuestPage(None, lambda: False)
                page.observed.observe("https://live.qq.com/current.m3u8", "candidate")
                page.command = AsyncMock(side_effect=[{}, {}, {}, {"result": {"value": {flag: True}}}])
                with self.assertRaisesRegex(RuntimeError, "访客身份"):
                    await page.live_stream(FP1)

    async def test_blob_requires_the_playing_sdk_instance_and_an_observed_playlist(self):
        page = self.guest._GuestPage(None, lambda: False)
        current = "https://live.qq.com/main.m3u8"
        for i, url in enumerate((current, "https://live.qq.com/ad.m3u8", "https://live.qq.com/bench.m3u8")):
            page.observed.observe(url, str(i))
        for selected, expected in ((current, current), ("https://live.qq.com/unobserved.m3u8", ""), ("", "")):
            with self.subTest(selected=selected):
                page.command = AsyncMock(side_effect=[
                    {"result": {"objectId": "prototype"}}, {"objects": {"objectId": "players"}},
                    {"result": {"value": selected}}, {}])
                self.assertEqual(await page.playing_url("blob:main"), expected)
                invocation = page.command.call_args_list[2].args
                self.assertEqual(invocation[1]["arguments"], [{"value": "blob:main"}])
                self.assertEqual(page.command.call_args_list[-1].args[0], "Runtime.releaseObjectGroup")

    async def test_no_ad_and_swapped_video_still_require_the_same_advancing_source(self):
        page = self.guest._GuestPage(None, lambda: False)
        current = "https://live.qq.com/main.m3u8"
        page.observed.observe(current, "candidate")
        states = [{"source": current, "position": 1}, {"source": "blob:other", "position": 99},
                  {"source": current, "position": 3}, {"source": current, "position": 4},
                  {"source": current, "position": 5}, {"source": current, "position": 5}]
        page.command = AsyncMock(side_effect=[{}, {}, {}, *({"result":{"value": s}} for s in states)])
        with (patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock),
              patch.object(page.observed, "rolling", new_callable=AsyncMock, return_value=True)):
            self.assertEqual(await page.live_stream(FP1), current)
        self.assertEqual(page.command.await_count, 9)

    async def test_master_needs_a_refreshed_listed_variant_and_honors_its_new_end_marker(self):
        playlists = self.guest.GuestPlaylists()
        master = "https://live.qq.com/race/master.m3u8"
        variant = "https://live.qq.com/race/main.m3u8"
        playlists.observe(master, "master")
        bodies = {"master": "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1200000\nmain.m3u8"}
        async def body(method, params):
            self.assertEqual(method, "Network.getResponseBody")
            return {"body": bodies[params["requestId"]]}
        for i in range(2):
            receipt = f"other-{i}"
            bodies[receipt] = f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{i}\n#EXTINF:3,\n{i}.ts"
            playlists.observe("https://live.qq.com/race/advert.m3u8", receipt)
        self.assertFalse(await playlists.rolling(master, 0, body))
        for i in range(2):
            receipt = f"live-{i}"
            bodies[receipt] = bodies[f"other-{i}"]
            playlists.observe(variant, receipt)
        boundary = playlists.serial
        self.assertFalse(await playlists.rolling(master, boundary, body))
        self.assertTrue(await playlists.rolling(master, 0, body))
        bodies["finish"] = bodies["live-1"] + "\n#EXT-X-ENDLIST"
        playlists.observe(variant, "finish")
        self.assertFalse(await playlists.rolling(master, boundary, body))

    async def test_visible_end_stops_guest_resolution_and_clears_ad_wait(self):
        events = []
        page = self.guest._GuestPage(None, lambda: False, events.append)
        page.command = AsyncMock(side_effect=[{}, {}, {}, {"result":{"value":{"ad":True}}},
                                              {"result":{"value":{"ended":True}}}])
        with patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock):
            with self.assertRaises(self.guest.RoomEndedError):
                await page.live_stream(FP1)
        self.assertEqual(events, [True, False])

    async def test_new_terminal_response_supersedes_in_flight_window_check(self):
        playlists = self.guest.GuestPlaylists()
        url = "https://live.qq.com/current.m3u8"
        playlists.observe(url, "1")
        playlists.observe(url, "2")
        async def body(method, params):
            request_id = params["requestId"]
            if request_id == "1":
                playlists.observe(url, "3")
            text = f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{request_id}\n#EXTINF:3,\nseg.ts"
            return {"body": text + ("\n#EXT-X-ENDLIST" if request_id == "3" else "")}
        self.assertFalse(await playlists.rolling(url, 0, body))
        self.assertFalse(await playlists.rolling(url, 0, body))

    def test_only_successful_official_hls_responses_are_candidates(self):
        good = {"status": 200, "url": "https://live.qq.com/current.m3u8"}
        self.assertTrue(self.guest._is_hls_response(good))
        self.assertFalse(self.guest._is_hls_response(dict(good, status=403)))
        self.assertFalse(self.guest._is_hls_response(dict(good, url="https://qq.com.example.test/live.m3u8")))
        self.assertFalse(self.guest._is_hls_response(dict(good, url="https://live.qq.com/advert.mp4")))

    def test_redirect_chain_needs_a_matching_final_response_and_unique_destination(self):
        observed = self.guest.GuestPlaylists()
        entry, hop, live, other = ("https://live.qq.com/" + path for path in
                                   ("entry?k=1", "edge", "race.m3u8", "other.m3u8"))
        def trace(request, steps, final, status=200):
            observed.network_event("Network.requestWillBeSent", {"requestId": request, "frameId": "main",
                "request": {"url": steps[0][0]}}, "main", self.guest._is_hls_response)
            for origin, target in steps:
                observed.network_event("Network.requestWillBeSent", {"requestId": request, "frameId": "main",
                    "redirectResponse": {"status": 307, "url": origin}, "request": {"url": target}},
                    "main", self.guest._is_hls_response)
            observed.network_event("Network.responseReceived", {"requestId": request, "frameId": "main",
                "response": {"status": status, "url": final}}, "main", self.guest._is_hls_response)
        trace("1", [(entry, hop), (hop, live)], live, 403)
        self.assertEqual(observed.loaded_url(entry), "")
        trace("3", [(entry, hop), (hop, live)], live)
        for source in (entry, hop, live):
            self.assertEqual(observed.loaded_url(source), live)
        self.assertEqual(observed.loaded_url(entry + "0"), "")
        trace("4", [(entry, other)], other)
        self.assertEqual(observed.loaded_url(entry), "")

    def test_outgoing_request_is_linked_to_its_own_browser_response(self):
        observed = self.guest.GuestPlaylists()
        entry = "https://live.qq.com/original"
        final = "https://video.qq.com/edge/live.m3u8"
        def event(method, **fields):
            observed.network_event("Network." + method, dict(requestId="one", frameId="main", **fields),
                                   "main", self.guest._is_hls_response)
        event("requestWillBeSent", request={"url": entry})
        event("loadingFailed")
        event("responseReceived", response={"url": final, "status": 200})
        self.assertEqual(observed.loaded_url(entry), "")
        event("requestWillBeSent", request={"url": entry})
        event("responseReceived", response={"url": final, "status": 200})
        self.assertEqual(observed.loaded_url(entry), final)

    @unittest.skipUnless(shutil.which("node"), "requires Node to evaluate the browser selector")
    def test_browser_url_resolution_and_sdk_ad_gate(self):
        script = "const select = (" + self.guest._ACTIVE_HLS + ");" + """
        const assert = require('node:assert/strict');
        const video = {currentSrc:'blob:race', isConnected:true, readyState:4, paused:false,
                       closest:() => null, baseURI:'https://v.qq.com/live/'};
        const player = {currentVideoElement:video, url:'//cdn.qq.com:443/hls?key=abc#part'};
        const active = (...players) => select.call(players, 'blob:race');
        assert.equal(active(player), 'https://cdn.qq.com/hls?key=abc');
        assert.equal(active({...player, url:'stream?key=x'}), 'https://v.qq.com/live/stream?key=x');
        assert.equal(active({...player, isPlayingAd:true}), false);
        assert.equal(active(player, {...player, url:''}), '');
        assert.equal(active({...player, url:'blob:other'}), '');
        """
        subprocess.run([shutil.which("node"), "-"], input=script, text=True, check=True)

    def test_cross_cdn_candidate_requires_a_secure_public_response(self):
        # Browser metadata fixtures only. No DNS lookup is needed to classify a response.
        candidate = {"status": 200, "url": "https://event-cdn.example.org/live",
                     "mimeType": "application/vnd.apple.mpegurl", "remoteIPAddress": "8.8.8.8",
                     "securityState": "secure"}
        self.assertTrue(self.guest._is_hls_response(candidate))
        for update in ({"remoteIPAddress": ""}, {"remoteIPAddress": "::1"}, {"securityState": "insecure"},
                       {"fromServiceWorker": True}, {"url": "http://event-cdn.example.org/live"},
                       {"url": "https://name@event-cdn.example.org/live"},
                       {"url": "https://event-cdn.example.org:8080/live"},
                       {"status": 403}, {"mimeType": "video/mp4"}):
            with self.subTest(update=update):
                self.assertFalse(self.guest._is_hls_response({**candidate, **update}))

    async def test_guest_handoff_requires_active_frame_player_and_an_advancing_window(self):
        # Recreate the CDP response/command ordering; no browser, network or real media URLs.
        program = "https://event-cdn.example.org/live/main.m3u8"
        blob = "blob:program"
        entry = "https://live.qq.com/selected-source"
        for case in ("live", "redirect", "ended", "unchanged", "other_player", "foreign_frame", "insecure_peer",
                     "ad_returns", "foreign_redirect", "unrelated_request", "stale_ad_alias", "cross_frame_chain"):
            with self.subTest(case=case):
                messages, notices, reads = [], [], []
                final = {"ad": True} if case == "ad_returns" else {"source": blob, "position": 10.1}
                samples = iter(({"ad": True}, {"source": blob, "position": 7},
                                {"source": blob, "position": 8}, {"source": blob, "position": 9},
                                {"source": blob, "position": 10}, final,
                                {"ended": True}))
                def send(command):
                    method, params = command["method"], command["params"]
                    result = {}
                    if method == "Page.navigate":
                        result["frameId"] = "event"
                    elif method == "Runtime.evaluate" and params["expression"] == self.guest._PLAYER_STATE:
                        state = next(samples)
                        if state.get("position") in (7, 8, 9, 10):
                            # Two fresh responses after the program starts, also with a redirected SDK source.
                            number = str(state["position"])
                            response = {"url": program, "mimeType": "application/vnd.apple.mpegurl",
                                        "status": 200, "securityState": "secure", "remoteIPAddress": "8.8.8.8"}
                            if case == "insecure_peer":
                                response["remoteIPAddress"] = "127.0.0.1"
                            linked = case in ("redirect", "ended", "unchanged", "ad_returns", "foreign_redirect",
                                              "unrelated_request", "cross_frame_chain")
                            if linked or case == "stale_ad_alias" and number == "7":
                                messages.append({"method": "Network.requestWillBeSent", "params": {
                                    "frameId": "widget" if case in ("foreign_redirect", "cross_frame_chain") else "event",
                                    "requestId": number + "other" if case == "unrelated_request" else number,
                                    "request": {"url": entry}}})
                                messages.append({"method": "Network.requestWillBeSent", "params": {
                                    "frameId": "widget" if case == "foreign_redirect" else "event",
                                    "requestId": number + "other" if case == "unrelated_request" else number,
                                    "request": {"url": program}, "redirectResponse": {"url": entry, "status": 302}}})
                            messages.append({"method": "Network.responseReceived", "params": {
                                "frameId": "widget" if case == "foreign_frame" else "event",
                                "requestId": number, "response": response}})
                        result = {"result": {"value": state}}
                    elif method == "Runtime.evaluate":
                        result = {"result": {"objectId": "prototype"}}
                    elif method == "Runtime.queryObjects":
                        result = {"objects": {"objectId": "players"}}
                    elif method == "Runtime.callFunctionOn":
                        selected = program if case in ("live", "foreign_frame", "insecure_peer") else entry
                        if case == "other_player":
                            selected = "https://event-cdn.example.org/other.m3u8"
                        result = {"result": {"value": selected}}
                    elif method == "Network.getResponseBody":
                        receipt = params["requestId"]
                        reads.append(receipt)
                        sequence = "7" if case == "unchanged" else receipt
                        body = f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{sequence}\n#EXTINF:3,\n{sequence}.ts\n"
                        result = {"body": body + ("#EXT-X-ENDLIST" if case == "ended" else "")}
                    messages.append({"id": command["id"], "result": result})
                def receive():
                    return SimpleNamespace(type=self.guest.aiohttp.WSMsgType.TEXT, data=json.dumps(messages.pop(0)))
                socket = SimpleNamespace(send_json=AsyncMock(side_effect=send), receive=AsyncMock(side_effect=receive))
                page = self.guest._GuestPage(socket, lambda: False, notices.append)
                with patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock):
                    if case in ("live", "redirect"):
                        self.assertEqual(await page.live_stream(FP1), program)
                        self.assertEqual(set(reads), {"9", "10"})
                    else:
                        with self.assertRaises(self.guest.RoomEndedError):
                            await page.live_stream(FP1)
                        if case in ("other_player", "foreign_frame", "insecure_peer", "foreign_redirect",
                                    "unrelated_request", "stale_ad_alias", "cross_frame_chain"):
                            self.assertEqual(reads, [])
                self.assertEqual(notices, [True, False])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *remaining])
