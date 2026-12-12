"""Offscreen regression for direct access to quick review controls."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from check_ddcut_replay import APP, args, media, QMainWindow, Qt, QTest, remainder, ui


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

    def test_toolbar_keeps_bindings_and_lanes_when_more_is_closed(self):
        watch = self.watch
        watch.set_candidate(dict(path='local.mp4', title='快捷回看测试', duration=60))
        self.assertFalse(watch.marks.isEnabled())
        watch.set_active(True)
        watch.timeline.heat_points = [dict(time=5, count=4, level='core')]
        watch.update_annotation_controls()
        self.assertLess(watch.timeline.track().bottom(), watch.timeline.height())
        self.assertLessEqual(watch.timeline.heat_track().bottom(), watch.timeline.track().top())
        with patch.object(self.view, 'add_marker') as mark, patch.object(self.view, 'set_home_point') as point:
            for button, key in ((watch.marks, 'M'), (watch.in_point, 'I'), (watch.out_point, 'O')):
                self.assertIn(key, button.toolTip())
                QTest.mouseClick(button, Qt.LeftButton)
            mark.assert_called_once_with(instant=True)
            self.assertEqual([call.args for call in point.call_args_list], [(0,), (1,)])
        watch.timeline.markers = [dict(time=3)]
        watch.draft = [1, 7]
        watch.timeline.endpoints = tuple(watch.draft)
        watch.timeline.select_annotation(marker=0)
        watch.more.click()
        watch.more.click()
        APP.processEvents()
        self.assertTrue(watch.tools.isHidden())
        self.assertTrue(watch.details.isVisible())
        self.assertTrue(watch.edit_selection.isEnabled())
        self.assertTrue(watch.delete_points.isEnabled())
        self.assertLess(watch.timeline.marker_y(), watch.timeline.height())
        watch.timeline.markers.clear()
        watch.timeline.endpoints = (None, None)
        watch.draft = [None, None]
        watch.timeline.select_annotation()
        watch.show_feedback('已清除 3 项')
        self.assertTrue(watch.feedback.isVisible())
        watch.set_active(False)
        self.assertFalse(watch.annotations.isVisible())


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
