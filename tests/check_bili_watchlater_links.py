"""Direct links through the host event filters, without network or account writes."""
import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent
import check_bili_watchlater as host

APP = host.APP
links = importlib.import_module('ddm_plugin_bili_watchlater.video_link')
workers = importlib.import_module('ddm_plugin_bili_watchlater.workers')
BV = 'BV1xx411c7mD'
URL = 'https://www.bilibili.com/video/' + BV + '/?p=2&t=120'


class LinkTests(unittest.TestCase):
    def test_share_and_nonvideo(self):
        self.assertEqual(links.parse_link('【标题】 ' + URL + '。'), links.VideoLink(BV, part=1, seconds=120))
        self.assertEqual(links.parse_link(BV).bvid, BV)
        self.assertEqual(links.parse_link('m.bilibili.com/video/' + BV).bvid, BV)
        for value in (URL + ' ' + URL, 'https://live.bilibili.com/12', 'file:///video/' + BV,
                      URL.replace('www.', 'www.evil.'), URL.replace('www.', 'x@www.'),
                      URL.replace('p=2', 'p=0'), URL + '&t=1', URL.replace('120', '-1')):
            self.assertIsNone(links.parse_link(value), value)

    def test_short_redirect_is_bounded(self):
        link = links.parse_link('https://b23.tv/aB123?t=20')
        with patch.object(links.requests, 'get') as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 302
            response.headers = {'Location': 'https://example.com/'}
            with self.assertRaises(ValueError):
                links.resolve_link(link)
            self.assertEqual(get.call_count, 1)
            self.assertFalse(get.call_args.kwargs['allow_redirects'])
            response.headers = {'Location': 'https://live.bilibili.com/11'}
            self.assertEqual(links.resolve_link(link)[0], response.headers['Location'])
            response.headers = {'Location': URL}
            with patch.object(links, 'video_stat', return_value=SimpleNamespace(
                    item=host.models.WatchLaterItem(bvid=BV, aid=42, duration=600, videos=2))):
                self.assertEqual(links.resolve_link(link)[1:], (1, 20))


class WallTests(unittest.TestCase):
    setUp = host.HostTests.setUp
    tearDown = host.HostTests.tearDown

    def drop(self, target, pos, url=URL):
        mime = QMimeData()
        mime.setUrls([QUrl(url)])
        enter = QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        drop = QDropEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        for event in (enter, drop):
            APP.sendEvent(target, event)
            self.assertTrue(event.isAccepted(), event.type())
            self.assertEqual(event.dropAction(), Qt.CopyAction)

    def test_direct_drop(self):
        with patch.object(self.plugin.links, 'submit') as submit:
            self.drop(self.tile, self.tile.rect().center())
            self.assertIs(submit.call_args.args[0], self.tile)
            self.assertEqual(submit.call_args.args[1].part, 1)


    def test_local_entries_survive_refresh_and_restart(self):
        values = {}
        context = SimpleNamespace(setting=values.get, set_setting=values.__setitem__)
        cls = type(self.plugin.watch_order)
        order = cls(context)
        order.update([], 'a')
        self.item.pages = (host.models.VideoPage(101, 'First', 600),)
        order.add_link(self.item)
        order.add_link(self.item)
        self.assertEqual(len(order.snapshot()), 1)
        self.assertTrue(order.snapshot()[0].link_only)
        order = cls(context)
        order.update([], 'b')
        self.assertFalse(order.snapshot())
        order.update([], 'a')
        self.assertEqual(order.snapshot()[0].pages, self.item.pages)
        self.assertTrue(order.remove(BV))
        order.update([], 'a')
        self.assertFalse(order.snapshot())
        order.add_link(self.item)
        order.update([self.item], 'a')
        self.assertEqual(order.snapshot(), [self.item])
        order.update([], 'a')
        self.assertFalse(order.snapshot())

    def test_custom_drop_and_link_override(self):
        wall = self.window.wall
        wall.set_layout('custom_grid16')
        APP.processEvents()
        grid = wall.snap_grid
        point = grid.drag_units()[14].center()
        tile = wall.pane_danmaku.cell_tiles()[grid.cells().index((3, 2, 1, 1))]
        self.item.pages = (host.models.VideoPage(101, 'First', 600), host.models.VideoPage(102, 'Other', 650))
        with patch.object(self.plugin.links, '_start') as task, patch.object(workers.VodResolveRequest, 'start'), \
                patch.object(self.plugin.playback.progress_store, 'begin', return_value=(0, 12.)):
            self.drop(wall, point)
            self.assertTrue(task.called)
            self.plugin.links.complete(self.plugin.links.serial, (self.item, 1, 120))
            binding = self.plugin._bindings[BV]
            self.assertIs(binding.tile, tile)
            self.assertEqual((binding.part, binding.cid, binding.progress), (1, 102, 120))
            self.assertFalse(binding.allow_remote_resume)
            self.assertEqual(self.plugin._ordered_items()[0].bvid, BV)
            self.assertFalse(self.plugin.page.items_snapshot())
            self.plugin.playback.start_vod_for_tile(tile, self.item, link_position=(0, 10))
            ctx = self.plugin.playback.vod_context[binding.request_id]
            self.assertEqual((ctx['target_part'], ctx['start']), (0, 10))
            with patch.object(self.plugin, '_start_vod_for_tile') as play:
                self.plugin._on_video_dropped(tile, BV)
                self.assertEqual(play.call_args.args[1].bvid, BV)

    def test_saved_order_survives_link_only_loading_state(self):
        values = {'watch_order': dict(account='a', keys=['two', 'one'])}
        order = type(self.plugin.watch_order)(SimpleNamespace(setting=values.get, set_setting=values.__setitem__))
        order.update([], 'a')
        order.add_link(self.item)
        self.assertEqual(order.keys, [BV, 'two', 'one'])
        self.assertEqual(order.snapshot()[0].bvid, BV)
        order.remove(BV)
        self.assertEqual(order.keys, ['two', 'one'])
        order.update([host.models.WatchLaterItem(bvid=k) for k in ['one', 'two']], 'a')
        self.assertEqual(order.keys, ['two', 'one'])

    def test_metadata_is_scoped_without_public_uid(self):
        page = self.plugin._ensure_page()
        values = {}
        self.plugin.context.setting = values.get
        self.plugin.context.set_setting = values.__setitem__
        page._cookies = {'SESSDATA': 'session-one'}
        self.plugin._sync_watch_order([], linked=self.item)
        self.assertNotIn('session-one', str(values))
        self.assertEqual(self.plugin._ordered_items()[0].bvid, BV)
        page._cookies = {'SESSDATA': 'session-two'}
        self.plugin._sync_watch_order([])
        self.assertFalse(self.plugin._ordered_items())
        page._cookies = {'SESSDATA': 'session-one'}
        self.plugin._sync_watch_order([])
        self.assertEqual(self.plugin._ordered_items()[0].bvid, BV)

    def test_live_and_internal_drags_are_untouched(self):
        for uri in ('https://live.bilibili.com/123', 'https://example.com/abc', 'file:///tmp/a.mp4', URL):
            mime = QMimeData()
            mime.setUrls([QUrl(uri)])
            if uri == URL:
                mime.setData('application/x-ddm-room', b'123')
            event = QDragEnterEvent(self.tile.rect().center(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            self.assertFalse(self.plugin.links.drag(self.tile, event))

    def test_late_completion_and_recording(self):
        c = self.plugin.links
        link = links.parse_link(URL)
        with patch.object(c, '_start'), patch.object(self.plugin.playback, 'start_vod_for_tile') as play:
            c.submit(self.tile, link)
            first = c.serial
            c.submit(self.tile, link)
            c.complete(first, (self.item, None, None))
            play.assert_not_called()
            self.tile.set_room(dict(room_id='1234', live=False))
            c.complete(c.serial, (self.item, None, None))
            play.assert_not_called()
            with patch.object(self.window, '_pending_capture', {self.tile: True}, create=True), \
                    patch.object(self.plugin, '_notify_warning'):
                c.submit(self.tile, link)
                self.assertFalse(c.pending)

    def test_context_paste_and_search(self):
        from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit
        page = self.plugin._ensure_page()
        with patch.object(self.plugin.links, 'submit') as submit, \
                patch.object(QInputDialog, 'getText', return_value=(URL, True)):
            menu = self.plugin.presentation.build_empty_tile_menu(self.tile)
            next(a for a in menu.actions() if a.text() == '通过链接播放…').trigger()
            self.assertIs(submit.call_args.args[0], self.tile)
            submit.reset_mock()
            page.search.setText(BV)
            page.search.returnPressed.emit()
            self.assertEqual(submit.call_args.args[1].bvid, BV)
            submit.reset_mock()
            with patch.object(self.plugin.input, 'any_tile_under_cursor', return_value=self.tile), \
                    patch.object(QApplication, 'clipboard', return_value=Mock(text=lambda: URL)), \
                    patch.object(QApplication, 'focusWidget', return_value=self.tile):
                APP.sendEvent(self.tile, QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.ControlModifier))
                submit.assert_called_once()
                edit = QLineEdit()
                with patch.object(QApplication, 'focusWidget', return_value=edit):
                    event = QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.ControlModifier)
                    self.assertFalse(self.plugin._key_filter.eventFilter(edit, event))
                submit.assert_called_once()


if __name__ == '__main__':
    unittest.main()
