"""Gallery prefetch ordering and request bounds, without real network traffic."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from check_bili_watchlater import APP, models
from ddm_plugin_bili_watchlater.covers import CoverLoader, MAX_ACTIVE
from ddm_plugin_bili_watchlater.gallery_renderer import GalleryRenderer
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QRect, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtWidgets import QWidget


class GridPrefetchTests(unittest.TestCase):
    def test_warm_cards_are_bounded_and_yield_to_search_and_hide(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(SimpleNamespace(credentials=lambda _platform: None))
        page._geometry_settings = Mock()
        renderer = page.renderer
        try:
            page._view_mode = 'grid'
            page.preferences['grid_columns'] = 6
            page.list_controller.items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}', title=f'Video {i}')
                                          for i in range(240)]
            page.list_controller.items_version += 1
            page.resize(1650, 1080)
            with patch.object(page, '_load'), patch.object(page.covers, '_pump'), \
                    patch.object(renderer, 'danmaku_provider', return_value=None):
                page.show()
                page._render(reset_scroll=True)
                page._render_limit = 48
                page._render(keep_position=True)
                APP.processEvents()
                page._grow_settle_timer.stop()
                renderer.refetch_visible_covers()
                self.assertTrue(renderer._warm_timer.isActive())
                before = list(page._cards)
                with patch.object(page.covers, 'get') as request:
                    renderer._warm_card()
                    request.assert_not_called()
                self.assertEqual(page._cards[:-1], before)
                self.assertEqual(page._render_limit, len(page._cards))
                self.assertEqual(page.grid_layout.count(), len(before))
                self.assertGreaterEqual(page._cards[-1].y(), page.grid_widget.height())
                bar = page.grid_scroll.verticalScrollBar()
                bar.setValue(120)
                self.assertFalse(renderer._warm_timer.isActive())
                renderer.refetch_visible_covers()
                self.assertFalse(renderer._warm_timer.isActive())
                renderer.refetch_visible_covers()
                self.assertTrue(renderer._warm_timer.isActive())
                for _ in range(240):
                    if not renderer._warm_timer.isActive():
                        break
                    renderer._warm_card()
                self.assertFalse(renderer._warm_timer.isActive())
                self.assertLessEqual(len(page._cards), 132)
                self.assertGreater(len(page._cards), len(before)+1)
                self.assertEqual(page.grid_layout.count(), len(page._cards))
                self.assertEqual(bar.value(), 120)
                self.assertEqual([card.item for card in page._cards], page._items[:page._render_limit])
                with patch.object(page._wheel_scrollers[-1], 'pending', return_value=60):
                    bar.setValue(600)
                    self.assertTrue(renderer._warm_timer.isActive())
                    self.assertGreater(renderer._warm_timer.interval(), 16)
                    renderer._warm_card()
                    self.assertFalse(renderer._warm_timer.isActive())
                self.assertEqual(page.grid_layout.count(), len(page._cards)-1)
                page.preferences['grid_columns'] = 3
                renderer.fit_grid()
                self.assertEqual(page.grid_layout.count(), len(page._cards))
                self.assertIs(page.grid_layout.itemAtPosition(*divmod(len(page._cards)-1, 3)).widget(), page._cards[-1])
                bar.setValue(bar.maximum())
                page._grow_settle_timer.stop()
                saved = page._render_limit
                renderer._warm_card()
                self.assertEqual(page._render_limit, saved)
                page.preferences['grid_columns'] = 6
                renderer.fit_grid()
                bar.setValue(1200)
                page._grow_settle_timer.stop()
                renderer.refetch_visible_covers()
                renderer.refetch_visible_covers()
                self.assertTrue(renderer._warm_timer.isActive())
                renderer._warm_card()
                page.search.setText('Video 111')
                before = list(page._cards)
                bar.setValue(bar.maximum())
                renderer.grow_page()
                renderer._warm_card()
                self.assertEqual(page._cards, before)
                self.assertFalse(renderer._warm_timer.isActive())
                page._render()
                self.assertEqual([card.item.title for card in page._cards], ['Video 111'])
                self.assertEqual(page.grid_layout.count(), 1)
                renderer._warm_timer.start(100)
                page.hide()
                self.assertFalse(renderer._warm_timer.isActive())
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_scroll_uses_prepared_rows_before_emergency_growth_and_keeps_last_card(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(SimpleNamespace(credentials=lambda _platform: None))
        page._geometry_settings = Mock()
        try:
            page._view_mode = 'grid'
            page.preferences['grid_columns'] = 6
            page._items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}') for i in range(65)]
            page._items_version += 1
            page.resize(1650, 1080)
            with patch.object(page, '_load'), patch.object(page.covers, '_pump'):
                page.show()
                page._render_limit = 48
                page._render(keep_position=True)
                APP.processEvents()
                page._grow_settle_timer.stop()
                bar = page.grid_scroll.verticalScrollBar()
                first = page._cards[0]
                with patch.object(page._wheel_scrollers[-1], 'pending', return_value=60):
                    bar.setValue(bar.maximum() - 500)
                    self.assertFalse(page._grow_settle_timer.isActive())
                    self.assertEqual(page.renderer._warm_timer.interval(), 1)
                    page.renderer._warm_card()
                    self.assertEqual(page.grid_layout.count(), len(page._cards)-1)
                bar.setValue(bar.maximum())
                page._grow_settle_timer.stop()
                page.renderer.grow_page()
                self.assertEqual(page.grid_layout.count(), len(page._cards))
                self.assertIs(page._cards[0], first)
                self.assertEqual(first.y(), 0)
                for _ in range(20):
                    page._grow_settle_timer.stop()
                    page.renderer._warm_card()
                self.assertEqual(page.grid_layout.count(), 65)
                self.assertIs(page.grid_layout.itemAtPosition(10, 4).widget(), page._cards[-1])
                self.assertEqual([card.item for card in page._cards], page._items)
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_grid_prefetches_toward_the_next_rows_then_reprioritizes_on_reversal(self):
        for columns in (4, 6):
            with self.subTest(columns=columns):
                self.check_grid_prefetch(columns)

    def check_grid_prefetch(self, columns):
        page = QWidget()
        self.addCleanup(page.deleteLater)
        page.list_controller = SimpleNamespace(closing=False)
        page.card_preview = Mock()
        page._view_mode, page._visible, page._inline_panel = 'grid', True, None
        page.grid_scroll, page.grid_layout, page.stack, page.covers = Mock(), Mock(), Mock(), Mock()
        page.removal_undo, page.external_cover_urls = Mock(), Mock(return_value=[])
        page.removal_undo.notice.image_urls.return_value = []
        page.stack.currentWidget.return_value = page.grid_scroll
        page.grid_scroll.viewport().rect.return_value = QRect(0, 0, 1552, 800)
        page.grid_layout.spacing.return_value = 18
        renderer = GalleryRenderer(page)
        renderer._grid_columns = columns
        for i in range(96):
            card = Mock()
            card.geometry.return_value = QRect(i % columns * 258, i // columns * 258, 240, 240)
            card.item.cover_url, card.item.bvid = f'cover-{i}', ''
            renderer._cards.append(card)

        def fetch(top):
            page.grid_scroll.verticalScrollBar().value.return_value = top
            with patch.object(renderer, 'danmaku_provider', return_value=None):
                renderer.refetch_visible_covers()
            return [int(url.split('-')[1]) for url in page.covers.prioritize.call_args.args[0]]

        self.assertEqual(fetch(0)[:columns], list(range(columns)))
        down = fetch(4 * 258)
        self.assertEqual(set(down), set(range(4 * columns, 12 * columns)))
        self.assertGreaterEqual(min(down[:columns]), 7 * columns)
        up = fetch(3 * 258)
        self.assertEqual(set(up), set(range(columns, 7 * columns)))
        self.assertLess(max(up[:columns]), 4 * columns)
        self.assertEqual(fetch(3 * 258)[:columns], list(range(3 * columns, 4 * columns)))

        # Only four rows exist. Preload upcoming image URLs from the filtered
        # order without constructing more cards or requesting their avatars.
        renderer.release_covers()
        renderer._filter_cache = ((), [row.item for row in renderer._cards])
        renderer._cards = renderer._cards[:4 * columns]
        self.assertEqual(fetch(0), list(range(8 * columns)))
        self.assertEqual(len(renderer._cards), 4 * columns)

    def test_append_paints_prefetched_images_and_accepts_late_delivery_before_next_scan(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(SimpleNamespace(credentials=lambda _platform: None))
        page._geometry_settings = Mock()
        page._view_mode, page._grid_columns = 'grid', 4
        items = [models.WatchLaterItem(aid=i + 1, bvid=f'fixture{i}',
                  cover_url=f'https://i0.hdslb.com/bfs/archive/{i}.jpg') for i in range(3)]
        image = QPixmap(16, 9)
        image.fill(Qt.blue)
        try:
            page._render_limit = 1
            page.renderer.rebuild_cards(items)
            page.covers._cache[items[1].cover_url] = image
            page._render_limit = 3
            page.renderer.rebuild_cards(items, append_only=True)
            self.assertIs(page._cards[1].cover._pixmap, image)
            self.assertIsNone(page._cards[2].cover._pixmap)
            page._visible = True
            page.covers._cache[items[2].cover_url] = image
            page.renderer.cover_ready(items[2].cover_url)
            self.assertIs(page._cards[2].cover._pixmap, image)
            bar = page.grid_scroll.verticalScrollBar()
            bar.setRange(0, 600)
            normal = page.renderer._growth_delay(bar)
            bar.setValue(590)
            self.assertLess(page.renderer._growth_delay(bar), normal)
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_appending_new_row_does_not_squeeze_existing_cards_for_one_frame(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(SimpleNamespace(credentials=lambda _platform: None))
        page._geometry_settings = Mock()
        try:
            page._view_mode = 'grid'
            page.preferences['grid_columns'] = 4
            page.list_controller.items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}')
                                          for i in range(80)]
            page.list_controller.items_version += 1
            page.resize(1230, 916)
            with patch.object(page, '_load'), patch.object(page.covers, '_pump'):
                page.show()
                page._render(reset_scroll=True)
                page._render_limit = 40
                page._render(keep_position=True)
                APP.processEvents()
                bar = page.grid_scroll.verticalScrollBar()
                bar.setValue(bar.maximum() - 200)
                previous = [card.y() for card in page._cards]
                y = bar.value()
                page.renderer.grow_page()
                self.assertGreater(len(page._cards), len(previous))
                # Inspect before Qt's deferred LayoutRequest can correct the grid.
                self.assertEqual(page._cards[36].y(), previous[36])
                self.assertGreaterEqual(page.grid_widget.height(), page.grid_layout.minimumSize().height())
                self.assertEqual(bar.value(), y)
                APP.processEvents()
                self.assertEqual(page._cards[36].y(), previous[36])
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_four_column_paging_splits_work_until_scroll_buffer_runs_low(self):
        from ddm_plugin_bili_watchlater.page import WatchLaterPage
        page = WatchLaterPage(SimpleNamespace(credentials=lambda _platform: None))
        page._geometry_settings = Mock()
        try:
            page._view_mode, page._visible = 'grid', True
            page.stack.setCurrentWidget(page.grid_scroll)
            page._render_total = 135
            bar = page.grid_scroll.verticalScrollBar()
            bar.setRange(0, 600)
            with patch.object(page.renderer, 'render'):
                # 只填满当前末行时没有 rangeChanged。滚轮仍须等到下一行出现。
                page._grid_columns = 6
                page._render_limit = 28
                bar.setValue(600)
                page._grow_settle_timer.stop()
                page.renderer.grow_page()
                self.assertEqual(page._render_limit, 30)
                self.assertTrue(page._grow_settle_timer.isActive())
                for columns, remaining, count in ((4, 500, 1), (4, 200, 2), (6, 500, 2)):
                    with self.subTest(columns=columns, remaining=remaining):
                        page._grid_columns = columns
                        page._render_limit = 24
                        bar.setValue(600 - remaining)
                        page._grow_settle_timer.stop()
                        page.renderer.grow_page()
                        self.assertEqual(page._render_limit, 24 + count)
                        self.assertTrue(page._grow_settle_timer.isActive())
        finally:
            page.shutdown()
            page.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_wide_grid_request_limit_is_bounded_and_resets_for_other_views(self):
        covers = CoverLoader()
        try:
            urls = [f'https://i0.hdslb.com/bfs/archive/{i}.jpg' for i in range(35)]
            with patch.object(covers._manager, 'get', side_effect=lambda _: Mock()):
                covers.resume()
                covers.prioritize(urls, wide_grid=True)
                self.assertEqual(len(covers._active), 8)
                covers.clear()
                covers.prioritize(urls)
                self.assertEqual(len(covers._active), MAX_ACTIVE)
        finally:
            covers.shutdown()
            covers.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_revisit_decodes_cached_bytes_even_with_network_slots_full(self):
        covers = CoverLoader()
        cached = [f'https://i0.hdslb.com/bfs/archive/revisit{i}.jpg' for i in range(12)]
        first = [f'https://i0.hdslb.com/bfs/archive/first{i}.jpg' for i in range(MAX_ACTIVE)]
        try:
            with patch.object(covers._manager, 'get', side_effect=lambda _: Mock()) as request, \
                    patch.object(covers._decode_pool, 'start') as decode:
                for url in cached:
                    covers._remember_payload(url, b'jpeg')
                covers.resume()
                covers.prioritize(first + cached)
                self.assertEqual(request.call_count, MAX_ACTIVE)
                self.assertEqual(decode.call_count, MAX_ACTIVE)
                self.assertEqual(covers._decoding, set(cached[:MAX_ACTIVE]))
                self.assertEqual(covers._pending, cached[MAX_ACTIVE:])
                covers.pause()
                self.assertFalse(covers._pending)
                covers.clear()
                self.assertFalse(covers._payloads)
                self.assertEqual(covers._payload_bytes, 0)
                covers._decoded(cached[0], QImage(16, 9, QImage.Format_RGB32))
                self.assertIsNone(covers.cached(cached[0]))
        finally:
            covers.shutdown()
            covers.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_encoded_cache_is_bounded_by_bytes_and_rejects_invalid_images(self):
        covers = CoverLoader()
        try:
            with patch('ddm_plugin_bili_watchlater.covers.MAX_PAYLOAD_BYTES', 10):
                covers._remember_payload('old', b'12345')
                covers._remember_payload('recent', b'abcdef')
                covers._remember_payload('oversized', b'x' * 11)
                self.assertEqual(list(covers._payloads), ['recent'])
                self.assertEqual(covers._payload_bytes, 6)
                covers._decoding.add('recent')
                covers._decoded('recent', QImage())
                self.assertFalse(covers._payloads)
                self.assertEqual(covers._payload_bytes, 0)
            with patch('ddm_plugin_bili_watchlater.covers.MAX_PAYLOADS', 2):
                for key in ('old', 'first', 'second'):
                    covers._remember_payload(key, b'abc')
                self.assertEqual(list(covers._payloads), ['first', 'second'])
                self.assertEqual(covers._payload_bytes, 6)
        finally:
            covers.shutdown()
            covers.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_evicted_pixmap_reloads_from_png_without_a_second_request(self):
        covers = CoverLoader()
        image = QImage(16, 9, QImage.Format_RGB32)
        image.fill(Qt.red)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        self.assertTrue(image.save(buffer, 'PNG'))
        reply = Mock()
        reply.attribute.return_value = 200
        reply.error.return_value = QNetworkReply.NoError
        reply.readAll.return_value = buffer.data()
        url = 'https://i0.hdslb.com/bfs/archive/test.png'
        try:
            covers.resume()
            with patch.object(covers._manager, 'get', return_value=reply) as request:
                for first in (True, False):
                    self.assertIsNone(covers.get(url))
                    if first:
                        covers._finished(reply)
                    self.assertTrue(covers._decode_pool.waitForDone(3000))
                    APP.processEvents()
                    self.assertEqual(covers.cached(url).toImage().pixelColor(0, 0), Qt.red)
                    covers._cache.pop(url)
                request.assert_called_once()
        finally:
            covers.shutdown()
            covers.deleteLater()
            APP.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
