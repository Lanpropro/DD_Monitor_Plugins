"""Native Qt preview scheduling, with offline video metadata and colored sheets."""
import threading
import time
import unittest
from unittest.mock import patch

from check_bili_watchlater import APP
from ddm_plugin_bili_watchlater import vod_preview as preview
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPoint, QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest


def sheet(color):
    image = QImage(240, 135, QImage.Format_RGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, 'PNG')
    return bytes(buffer.data())


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.urls = [f'https://fixture.invalid/{i}' for i in range(4)]
        self.data = dict(image=self.urls, index=[0, 1800, 3600, 5300],
                         img_x_len=1, img_y_len=1, img_x_size=240, img_y_size=135)
        self.images = dict(zip(self.urls, map(sheet, ('red', 'green', 'blue', 'gold'))))
        self.meta = self.enterContext(patch.object(preview, '_fetch_videoshot', return_value=self.data))
        self.get = self.enterContext(patch.object(preview, '_fetch_sprite_bytes', side_effect=self.images.get))
        self.enterContext(patch.object(preview.PreviewPopup, '_available_geometry',
                                       return_value=QRect(-9000, -9000, 800, 600)))
        self.p = preview.VodPreviewProvider('fixture', 123)
        self.gate = threading.Event()

    def tearDown(self):
        self.p.release()
        self.gate.set()
        self.assertTrue(self.p._pool.waitForDone(1500))
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait_for(self, condition):
        until = time.monotonic() + 1.5
        while not condition() and time.monotonic() < until:
            QTest.qWait(5)
        self.assertTrue(condition())

    def test_first_hover_only_loads_target_and_keeps_exact_clock(self):
        self.p.request_preview(QPoint(-8500, -8500), 5334.999999999999)
        popup = self.p._popup
        self.assertLess(popup.height(), 50)
        self.wait_for(lambda: popup._pixmap is not None)
        self.get.assert_called_once_with(self.urls[3])
        self.assertEqual(popup._text, '1:28:55')
        self.assertEqual(popup._pixmap.toImage().pixelColor(1, 1), QColor('gold'))
        self.p.request_preview(QPoint(-8500, -8500), 100)
        self.assertIsNone(popup._pixmap)
        self.p.cancel_preview()
        QTest.qWait(100)
        self.assertFalse(popup.isVisible())
        self.assertEqual(self.get.call_count, 1)

    def test_card_moves_during_metadata_fetch_and_reuses_last_target(self):
        self.meta.side_effect = lambda *_: self.gate.wait(2) and self.data
        self.p.frame_at(0)
        self.p.frame_at(1900)
        self.p.frame_at(5335)
        self.gate.set()
        self.wait_for(lambda: self.p.frame_at(5335)[0] is not None)
        self.get.assert_called_once_with(self.urls[3])
        self.meta.assert_called_once_with('fixture', '123')

    def test_cancel_while_fetching_index_skips_images_until_reentry(self):
        self.meta.side_effect = lambda *_: self.gate.wait(2) and self.data
        self.p.request_preview(QPoint(), 2000)
        self.p.cancel_preview()
        self.gate.set()
        self.assertTrue(self.p._pool.waitForDone(1000))
        QTest.qWait(100)
        self.get.assert_not_called()
        self.wait_for(lambda: self.p.frame_at(3800)[0] is not None)
        self.get.assert_called_once_with(self.urls[2])

    def test_inflight_does_not_queue_intermediate_sheets_or_show_stale_frame(self):
        self.get.side_effect = lambda url: self.gate.wait(2) and self.images[url]
        self.p.request_preview(QPoint(), 0)
        self.wait_for(lambda: self.get.called)
        self.p.request_preview(QPoint(), 1900)
        self.p.request_preview(QPoint(), 3700)
        self.p.request_preview(QPoint(), 5400)
        QTest.qWait(100)
        self.gate.set()
        self.wait_for(lambda: self.p._popup._pixmap is not None)
        self.assertEqual(self.p._popup._pixmap.toImage().pixelColor(1, 1), QColor('gold'))
        self.assertEqual([c.args[0] for c in self.get.call_args_list], self.urls[::3])

    def test_rewind_reuses_compressed_sheet_after_decoded_eviction(self):
        for second in (0, 1900, 3700, 5400, 0):
            self.wait_for(lambda: self.p.frame_at(second)[0] is not None)
            self.assertLessEqual(len(self.p._sprites), 2)
        self.assertEqual(self.get.call_count, 4)
        self.p.release()
        self.assertFalse(self.p._compressed)

    def test_bad_image_from_previous_hover_does_not_cancel_current_target(self):
        self.images[self.urls[0]] = b'not an image'
        self.get.side_effect = lambda url: self.gate.wait(2) and self.images[url]
        self.p.request_preview(QPoint(), 0)
        self.wait_for(lambda: self.get.called)
        self.p.request_preview(QPoint(), 5335)
        self.gate.set()
        self.wait_for(lambda: self.p._popup._pixmap is not None)
        self.p.request_preview(QPoint(), 0)
        QTest.qWait(100)
        self.assertEqual(self.get.call_count, 2)

    def test_raw_cache_evicts_oldest_bytes_and_skips_oversized_sheets(self):
        with patch.object(preview, 'MAX_COMPRESSED_BYTES', max(map(len, self.images.values()))):
            for second in (0, 1900, 3700):
                self.wait_for(lambda: self.p.frame_at(second)[0] is not None)
            self.assertEqual(list(self.p._compressed), [self.urls[2]])
            self.images[self.urls[3]] += b' ' * preview.MAX_COMPRESSED_BYTES
            self.wait_for(lambda: self.p.frame_at(5400)[0] is not None)
            self.assertEqual(list(self.p._compressed), [self.urls[2]])

    def test_move_back_to_decoded_sheet_cancels_pending_fetch(self):
        self.wait_for(lambda: self.p.frame_at(0)[0] is not None)
        for second in (1900, 3700, 5400, 0):
            self.p.frame_at(second)
        QTest.qWait(100)
        self.get.assert_called_once_with(self.urls[0])

    def test_missing_index_disables_without_downloading_or_retrying(self):
        self.meta.return_value = None
        self.p.request_preview(QPoint(), 5335)
        self.wait_for(lambda: self.p.state() == 'disabled')
        self.p.request_preview(QPoint(), 0)
        self.meta.assert_called_once()
        self.get.assert_not_called()
        self.assertFalse(self.p._popup.isVisible())

    def test_failure_and_release_do_not_retry_or_resurrect_popup(self):
        self.get.side_effect = None
        self.get.return_value = None
        self.p.request_preview(QPoint(), 0)
        self.wait_for(lambda: self.p.state() == 'disabled')
        self.p.request_preview(QPoint(), 0)
        self.assertFalse(self.p._popup.isVisible())
        self.assertEqual(self.get.call_count, 1)
        self.p.release()
        self.p._on_meta(0, preview._parse_meta(self.data))
        self.p.request_preview(QPoint(), 0)
        self.assertEqual(self.p.state(), 'released')
        self.assertIsNone(self.p._popup)


if __name__ == '__main__':
    unittest.main()
