"""Exercise Tencent Video imports through the host with public-page fixtures."""
import argparse
import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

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

from ddm.bili_workers import InfoResolver
from ddm.plugins import PluginManager
from ddm.room_add_input import normalize_room_lines
from ddm.room_navigation import RoomNavigation
from ddm.sidebar_item import NavItem
from ddm.sidebar_items import SidebarItems


FP1 = "https://v.qq.com/live/p/newtopic/376714/index.html"
FP2 = "https://v.qq.com/live/p/newtopic/376715/index.html"
OLD = "https://v.qq.com/live/p/newtopic/295133/index.html"
COVER = "https://vfiles.gtimg.cn/fixture.jpg"


def response(title, phase, status=200):
    result = requests.Response()
    result.status_code = status
    result._content_consumed = True
    result._content = (
        f'<title>{title}</title><script>window.__NUXT__=(function(){{'
        f'M.baseInfo={{title:"{title}",cover_url:"https:\\u002F\\u002Fvfiles.gtimg.cn\\u002Ffixture.jpg"}};'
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
            with self.assertRaisesRegex(RuntimeError, "未开播"):
                self.platform.play_url(FP1)

    def test_live_room_resolves_stream_as_guest(self):
        source = "https://live.example.test/current.m3u8"
        def cancelled():
            return False
        on_ad_wait = [].append
        with patch.object(self.module.requests, "get", return_value=response("直播中", "live")), \
                patch.object(self.player, "get_guest_stream", return_value=source) as resolver:
            room = self.platform.room_info(FP1)
            self.assertTrue(room.live)
            self.assertTrue(room.extra["live_known"])
            self.assertEqual(self.platform.play_url(FP1, cancelled=cancelled, on_ad_wait=on_ad_wait),
                             (source, 0, "tencent_video", {}))
        resolver.assert_called_once_with(FP1, cancelled, on_ad_wait)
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

    async def test_stream_follows_actual_playback_after_ads(self):
        events = []
        page = self.guest._GuestPage(None, lambda: False, events.append)
        page.hls = "https://live.qq.com/current.m3u8"
        states = ({"ad": True, "position": 1}, {"ad": True, "position": 2},
                  {"position": 3}, {"position": 4})
        page.command = AsyncMock(side_effect=[{}, {}, {}, *(
            {"result": {"value": state}} for state in states)])
        with patch.object(self.guest.asyncio, "sleep", new_callable=AsyncMock):
            self.assertEqual(await page.live_stream(FP1), page.hls)
        self.assertEqual(page.command.await_count, 7)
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

    async def test_restrictions_do_not_return_an_observed_address(self):
        for flag in ("restricted", "drm"):
            with self.subTest(flag=flag):
                page = self.guest._GuestPage(None, lambda: False)
                page.hls = "https://live.qq.com/current.m3u8"
                page.command = AsyncMock(side_effect=[{}, {}, {}, {"result": {"value": {flag: True}}}])
                with self.assertRaisesRegex(RuntimeError, "访客身份"):
                    await page.live_stream(FP1)

    def test_only_successful_official_hls_responses_are_candidates(self):
        good = {"status": 200, "url": "https://live.qq.com/current.m3u8"}
        self.assertTrue(self.guest._is_hls_response(good))
        self.assertFalse(self.guest._is_hls_response(dict(good, status=403)))
        self.assertFalse(self.guest._is_hls_response(dict(good, url="https://qq.com.example.test/live.m3u8")))
        self.assertFalse(self.guest._is_hls_response(dict(good, url="https://live.qq.com/advert.mp4")))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *remaining])
