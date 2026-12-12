"""Offscreen regression for direct access to quick review controls."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from check_ddcut_replay import APP, args, media, QMainWindow, QPoint, Qt, QTest, remainder, ui


class HomeReviewTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory(prefix='ddcut-review-'))
        hub = media.TaskHub(Path(root))
        self.addCleanup(hub.close)
        window = QMainWindow()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(ui.theme.apply, ui.theme.mode())
        ui.theme.apply('dark')
        window.setStyleSheet(ui.theme.qss())
        self.addCleanup(window.close)
        owner = SimpleNamespace(context=SimpleNamespace(window=window), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {}), preview_server=SimpleNamespace(source_url=str))
        self.view = ui.Workspace(owner)
        self.addCleanup(self.view.close)
        self.watch = self.view.home.watch
        self.window = window
        window.setCentralWidget(self.view)
        window.resize(1920, 1024)
        window.show()
        APP.processEvents()

    def test_edit_controls_stay_reachable_when_the_player_wraps(self):
        watch = self.watch
        watch.set_candidate(dict(path='local.mp4', title='快捷回看测试', duration=60))
        watch.set_active(True)
        for width in (1920, 1120, 858, 830, 620, 1920):
            with self.subTest(width=width):
                self.window.resize(width, 1024)
                QTest.qWait(30)
                self.assertFalse(watch.tools.isVisible())
                self.assertTrue(watch.stamp.text().endswith('00:01:00'), watch.stamp.text())
                self.assertTrue(watch.rect().contains(watch.transport.geometry()))
                for button in (watch.marks, watch.in_point, watch.out_point, watch.delete_points, watch.clear_all,
                               watch.edit_selection, watch.chat, watch.heat, watch.play, watch.mute, watch.full, watch.more):
                    self.assertTrue(button.isVisibleTo(watch), button.accessibleName())
                    center = button.mapTo(watch, button.rect().center())
                    self.assertIs(watch.childAt(center), button, button.accessibleName())
                self.assertAlmostEqual(watch.play.mapTo(watch, watch.play.rect().center()).x(),
                                       watch.surface.geometry().center().x(), delta=1)
                self.assertEqual(watch.edits.y() > watch.play.y() + 10, width != 1920)
                if args.screenshots:
                    watch.grab().save(str(args.screenshots / f'review-{width}.png'))

    def test_toolbar_keeps_one_progress_bar_when_annotations_change(self):
        watch = self.watch
        watch.set_candidate(dict(path='local.mp4', title='快捷回看测试', duration=60))
        self.assertFalse(watch.marks.isEnabled())
        watch.set_active(True)

        def geometry():
            APP.processEvents()
            return watch.surface.geometry(), watch.transport.geometry(), watch.timeline.geometry()

        original = geometry()
        watch.timeline.heat_points = [dict(time=5, count=4, level='core')]
        watch.update_annotation_controls()
        self.assertEqual(geometry(), original)
        self.assertEqual(watch.timeline.range_track(), watch.timeline.track())
        with patch.object(self.view, 'add_marker') as mark, patch.object(self.view, 'set_home_point') as point:
            for button, key in ((watch.marks, 'M'), (watch.in_point, 'I'), (watch.out_point, 'O')):
                self.assertIn(key, button.toolTip())
                QTest.mouseClick(button, Qt.LeftButton)
            mark.assert_called_once_with(instant=True)
            self.assertEqual([call.args for call in point.call_args_list], [(0,), (1,)])
        watch.timeline.markers = [dict(time=1), dict(time=12)]
        watch.draft = [1, 7]
        watch.timeline.endpoints = tuple(watch.draft)
        watch.timeline.select_annotation(marker=0)
        self.assertEqual(geometry(), original)
        watch.more.click()
        watch.more.click()
        self.assertEqual(geometry(), original)
        self.assertTrue(watch.tools.isHidden())
        self.assertIn('标记 2 项', watch.stamp.toolTip())
        self.assertTrue(watch.edit_selection.isEnabled())
        self.assertTrue(watch.delete_points.isEnabled())
        line = watch.timeline
        x = round(line.x_for(1))
        QTest.mouseClick(line, Qt.LeftButton, pos=QPoint(x, round(line.track().center().y())))
        self.assertEqual(line.selected_endpoints, {0})
        self.assertFalse(line.selected_markers)
        QTest.mouseClick(line, Qt.LeftButton, Qt.ControlModifier, pos=QPoint(x, line.marker_y()))
        self.assertEqual(line.selected_endpoints, {0})
        self.assertEqual(line.selected_markers, {0})
        line.set_position(1)
        self.assertIsNone(line.endpoint_at(QPoint(x, round(line.track().center().y()))))
        self.assertEqual(line.endpoint_at(QPoint(x, round(line.track().bottom()))), 0)
        if args.screenshots:
            watch.grab().save(str(args.screenshots / 'review-pins.png'))
        watch.timeline.markers.clear()
        watch.timeline.endpoints = (None, None)
        watch.draft = [None, None]
        watch.timeline.select_annotation()
        self.assertEqual(geometry(), original)
        watch.set_active(False)
        self.assertEqual(watch.stamp.toolTip(), '')

    def test_quick_mark_reuses_same_millisecond_without_rewriting_saved_markers(self):
        watch = self.watch
        saved = [dict(time=3.1, title='自定义标记'), dict(time=3.1, title='直播标记')]
        entry = dict(path='local.mp4', title='快捷回看测试', duration=60, markers=list(saved))
        watch.set_candidate(entry, 3.1001)
        watch.set_active(True)
        self.view.timeline.set_duration(60)
        with patch.object(self.view, 'preview', watch.preview), patch.object(self.view, 'current', entry), \
                patch.object(self.view.hub, 'save') as save:
            self.view.refresh_markers()
            self.view.sync_home_review()
            watch.marks.click()
            self.assertEqual(watch.timeline.selected_markers, {0})
            self.assertEqual(entry['markers'], saved)
            save.assert_not_called()
            watch.update_position(3.101, paused=True)
            watch.marks.click()
            watch.marks.click()
            self.assertEqual(watch.timeline.selected_markers, {2})
            self.assertEqual(len(entry['markers']), 3)
            self.assertEqual(entry['markers'][:2], saved)
            save.assert_called_once_with()

    def test_pin_bracket_and_playhead_share_a_timestamp_but_have_independent_targets(self):
        line = type(self.watch.timeline)()
        self.addCleanup(line.close)
        line.setAttribute(Qt.WA_DontShowOnScreen)
        line.resize(600, line.height())
        line.set_duration(30)
        line.markers = [dict(time=10)]
        line.endpoints = (10, 20)
        line.set_position(10)
        line.show()
        seeks, moves = [], []
        line.seekRequested.connect(seeks.append)
        line.endpointMoved.connect(lambda index, stamp: moves.append((index, stamp)))
        x = round(line.x_for(10))
        pin = QPoint(x, line.marker_y())
        QTest.mouseClick(line, Qt.LeftButton, pos=pin)
        self.assertEqual(line.selected_markers, {0})
        self.assertEqual(seeks, [])
        QTest.mouseDClick(line, Qt.LeftButton, pos=pin)
        self.assertEqual(seeks, [10])
        for y, expected in ((line.track().bottom(), 'start'), (line.track().center().y(), 'seek')):
            target = QPoint(round(line.x_for(12)), round(y))
            QTest.mousePress(line, Qt.LeftButton, pos=QPoint(x, round(y)))
            self.assertEqual(line.dragging, expected)
            QTest.mouseMove(line, target)
            QTest.mouseRelease(line, Qt.LeftButton, pos=target)
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0][0], 0)
        self.assertAlmostEqual(moves[0][1], 12, delta=.05)
        self.assertAlmostEqual(seeks[-1], 12, delta=.05)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
