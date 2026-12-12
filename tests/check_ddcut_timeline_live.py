"""Live cues, track actions and locally decoded filmstrip frames in edited projects."""
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

from check_ddcut_ranges_chat import app, args, ffmpeg, remainder, run, until
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea
from ddcut_ranges_test.project import new_project, place_media
from ddcut_ranges_test.project_timeline import ProjectTimeline
from ddcut_ranges_test.project_timeline_media import project_annotations


def recording(path):
    data = new_project(free_tracks=True)
    data['media'][path] = {'path': path, 'duration': 60, 'title': '测试录像', 'type': 'video',
                           'has_audio': True, 'markers': [{'time': t, 'title': str(t)} for t in (4, 6, 8, 10, 12)]}
    return data


class LiveTimelineTests(unittest.TestCase):
    def setUp(self):
        self.scroll = QScrollArea()
        self.scroll.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            self.scroll.move(-30000, -30000)
        self.scroll.setWidgetResizable(True)
        self.timeline = ProjectTimeline()
        self.scroll.setWidget(self.timeline)
        self.scroll.viewport().installEventFilter(self.timeline)
        self.scroll.resize(680, 285)
        self.scroll.show()
        app.processEvents()

    def tearDown(self):
        self.scroll.close()
        self.scroll.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_live_cues_follow_split_speed_and_reused_source(self):
        data = recording('saved.mp4')
        place_media(data, 'saved.mp4', 1, source_in=6, length=1, speed=2)
        place_media(data, 'saved.mp4', 2, source_in=8, length=2, speed=2)
        place_media(data, 'saved.mp4', 6, source_in=8, length=2, speed=.5)
        before = deepcopy(data)
        line = self.timeline
        line.set_project(data)
        self.assertEqual([(t, raw) for t, raw, _ in line.markers], [(1, 6), (2, 8), (3, 10), (6, 8)])
        _, heat = project_annotations(data, line.videos, {'saved.mp4': [(8, 4)]})
        self.assertEqual(heat, [(1, 2, 4), (2, 3.25, 4), (6, 8, 4)])
        line.zoom = 4
        line.reflow()
        app.processEvents()
        seeks = []
        line.seekRequested.connect(seeks.append)
        QTest.mouseClick(line, Qt.LeftButton, pos=QPoint(round(line.x(1))+3, 12))
        self.assertEqual(seeks, [1])
        line.position = 3
        self.click_control('next')
        self.assertEqual(seeks[-1], 6)
        self.assertGreater(self.scroll.horizontalScrollBar().value(), 0)
        line.position = 6
        self.click_control('previous')
        self.assertEqual(seeks[-1], 3)
        self.assertEqual(data, before)

    def click_control(self, icon, track=None):
        button = next(rect for rect, kind, _, _, action in self.timeline.controls()
                      if kind == icon and (not track or action[1] == track))
        QTest.mouseClick(self.timeline, Qt.LeftButton, pos=button.center().toPoint())

    def test_controls_lock_resize_hover_and_open_original(self):
        line = self.timeline
        data = recording('saved.mp4')
        identity = place_media(data, 'saved.mp4', 0, source_in=6, length=4, speed=2)
        line.set_project(data)
        controls, sources, cuts = [], [], []
        line.trackAction.connect(lambda *args: controls.append(args))
        line.sourceRequested.connect(lambda *args: sources.append(args))
        line.cutRequested.connect(lambda *args: cuts.append(args))
        self.click_control('eye', 1)
        self.click_control('unlock', 1)
        self.click_control('speaker', 1)
        self.assertEqual(controls, [('visual', 1, 'hidden'), ('visual', 1, 'locked'), ('audio', 1, 'muted')])
        rect = next(block[3] for block in line.blocks if block[0]['id'] == identity)
        at = rect.center().toPoint()
        hover = QPointF(rect.left()+2, at.y())
        app.sendEvent(line, QMouseEvent(QEvent.MouseMove, hover, line.mapToGlobal(hover),
                                       Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        self.assertEqual(line.edge_hover, (identity, 'left'))
        QTest.mouseDClick(line, Qt.LeftButton, pos=at)
        self.assertEqual(sources[0][0], identity)
        self.assertAlmostEqual(sources[0][1], 2, delta=.02)
        data['track_states'] = {'visual:1': {'locked': True}}
        line.set_project(data)
        QTest.mousePress(line, Qt.LeftButton, pos=at)
        self.assertIsNone(line.drag)
        QTest.mouseRelease(line, Qt.LeftButton, pos=at)
        line.set_cut_mode(True)
        QTest.mouseClick(line, Qt.LeftButton, pos=at)
        self.assertFalse(cuts)

    def test_zoom_reopen_and_hide_do_not_queue_obsolete_frames(self):
        data = recording('saved.mp4')
        place_media(data, 'saved.mp4', 0, length=8)
        line = self.timeline
        pool = Mock()
        pool.submit.side_effect = lambda *_: Future()
        line.set_media_tools(pool, 'ffmpeg', Path('.'))
        line.set_project(data)
        for factor in (1, 2, 3, 4, 8, 4, 2, 1):
            line.zoom = factor
            line.reflow()
            line.grab()
        self.assertEqual(pool.submit.call_count, 1)
        old = line.media_tools
        pending = old.job
        line.set_media_tools(pool, 'ffmpeg', Path('.'))
        self.assertFalse(old.timer.isActive())
        self.assertTrue(pending.future.cancelled())
        self.assertTrue(pending.cancel.is_set())
        line.grab()
        self.assertEqual(pool.submit.call_count, 2)
        active = line.media_tools.job
        self.assertTrue(active.future.set_running_or_notify_cancel())
        line.hide()
        self.assertTrue(active.cancel.is_set())
        active.future.set_result(b'')
        line.grab()
        self.assertEqual(pool.submit.call_count, 2)
        self.assertFalse(line.media_tools.timer.isActive())

    @unittest.skipUnless(ffmpeg, 'FFmpeg unavailable')
    def test_async_filmstrip_and_optional_heat(self):
        with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(max_workers=1) as pool:
            path = str(Path(temp) / 'colour.mp4')
            run(ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=160x90:r=10:d=2',
                '-f', 'lavfi', '-i', 'color=blue:s=160x90:r=10:d=58',
                '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0', '-threads', '1', '-c:v', 'libx264', path)
            sidecar = Path(temp) / 'chat.json'
            sidecar.write_text(json.dumps([{'time': 14, 'text': 'hi'}]), encoding='utf-8')
            data = recording(path)
            data['media'][path]['danmaku_path'] = str(sidecar)
            place_media(data, path, 0, length=4)
            place_media(data, path, 5, source_in=14, length=2)
            line = self.timeline
            line.set_media_tools(pool, ffmpeg, Path(temp))
            line.set_project(data)
            reader = line.media_tools
            self.assertFalse(line.heat_bars)
            self.click_control('heat')
            try:
                def ready():
                    line.grab()  # Windows may skip painting a test window parked outside the desktop.
                    return line.heat_bars and any(2.1 < stamp < 3.9 for _, stamp in reader.frames)
                until(ready)
                self.assertEqual(line.heat_bars, [(5, 7, 1)])
                self.assertGreater(reader.frames[path, 0].pixelColor(20, 20).red(), 200)
                blue = next(frame for (_, stamp), frame in reader.frames.items() if 2.1 < stamp < 3.9)
                self.assertGreater(blue.pixelColor(20, 20).blue(), 200)
                self.click_control('heat')
                self.assertFalse(line.heat_bars)
                line.hide()
                self.assertIsNone(reader.job)
                self.assertFalse(reader.timer.isActive())
            finally:
                reader.stop()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
