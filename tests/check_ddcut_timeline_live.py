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
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea
from ddcut_ranges_test.project import ProjectDocument, add_project_track, new_project, place_media
from ddcut_ranges_test.project_timeline import HEADER_WIDTH, ProjectTimeline, ROW_HEIGHT, RULER_HEIGHT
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

    def test_no_blank_tiles_during_zoom_and_only_new_time_slots_decode(self):
        data = recording('saved.mp4')
        place_media(data, 'saved.mp4', 0, length=10, speed=2, source_in=3.25)
        line = self.timeline
        pool = Mock()
        pool.submit.side_effect = lambda *_: Future()
        line.set_media_tools(pool, 'ffmpeg', Path('.'))
        line.set_project(data)
        app.processEvents()
        reader = line.media_tools
        frame = QImage(96, 54, QImage.Format_RGB32)
        frame.fill(QColor('#de3232'))
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'red.bmp'
            self.assertTrue(frame.save(str(target)))
            pixels = target.read_bytes()

        def fill_visible():
            line.grab()
            for _ in range(30):
                if not reader.job:
                    return
                reader.job.future.set_result(pixels)
                reader.collect()
                line.grab()
            self.fail('Too many requests for visible filmstrip')

        def assert_red():
            shot = self.scroll.viewport().grab()
            image = shot.toImage()
            dpr = image.devicePixelRatio()
            rect = line.blocks[0][3]
            y = round((rect.bottom()-12)*dpr)
            for x in range(int(rect.left()+6), int(min(line.visible_window().right(), rect.right()-5)), 9):
                self.assertEqual(image.pixelColor(round(x*dpr), y).name(), '#de3232', (line.zoom, x))

        fill_visible()
        original = set(reader.frames)
        self.assertGreater(len(original), 5)
        self.assertIn(('saved.mp4', 3.25), original)
        line.zoom = 1.04
        line.reflow()
        assert_red()
        self.assertIsNone(reader.job)
        line.zoom = 2.08
        line.reflow()
        assert_red()
        self.assertIsNotNone(reader.job)
        self.assertIsNone(reader.nearest_frame('other.mp4', 3.25, 0, 24))
        self.assertIsNone(reader.nearest_frame('saved.mp4', 29, 28, 32))
        fill_visible()
        self.assertLess(pool.submit.call_count-len(original), len(original))
        self.assertTrue(original.issubset(reader.frames))
        line.zoom = 1
        line.reflow()
        assert_red()
        self.assertIsNone(reader.job)
        self.assertEqual(pool.submit.call_count, len(reader.frames))

    def test_add_track_control_survives_scroll_and_marker_controls(self):
        data = recording('saved.mp4')
        data['media']['saved.mp4']['danmaku_path'] = 'chat.json'
        place_media(data, 'saved.mp4', 0, length=30)
        line = self.timeline
        line.zoom = 3
        line.set_project(data)
        app.processEvents()
        self.scroll.horizontalScrollBar().setValue(125)
        self.scroll.verticalScrollBar().setValue(35)
        additions = []
        line.addTrackRequested.connect(lambda: additions.append(True))
        buttons = {name: rect for rect, name, _, _, action in line.controls() if action is None}
        self.assertEqual(set(buttons), {'plus', 'previous', 'next', 'heat'})
        for name, rect in buttons.items():
            self.assertTrue(line.visible_window().contains(rect))
            self.assertLessEqual(rect.right(), line.visible_window().left() + HEADER_WIDTH)
            self.assertFalse(any(rect.intersects(other) for key, other in buttons.items() if key != name))
        self.click_control('plus')
        self.assertEqual(additions, [True])
        self.assertFalse(line.scrubbing)

    def test_caption_row_and_added_tracks_survive_reopen_and_history(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = ProjectDocument(Path(folder)/'tracks.ddcut.json', new_project(free_tracks=True))
            line = self.timeline
            line.set_project(doc.data)
            initial = [('subtitle', 0), ('visual', 2), ('visual', 1), ('audio', 1), ('audio', 2)]
            self.assertEqual(line.rows, initial)
            def add_track():
                doc.commit(lambda data: add_project_track(data, lane))
                line.set_project(doc.data)
            line.addTrackRequested.connect(add_track)
            for lane in ('audio', 'visual', 'visual', 'audio'):
                self.click_control('plus')
                track = doc.data['extra_tracks'][lane][-1]
                self.assertIn((lane, track), line.rows)
                self.assertEqual(line.rows[0], ('subtitle', 0))
                self.assertEqual(line.minimumHeight(), RULER_HEIGHT + len(line.rows)*ROW_HEIGHT)
            final = line.rows.copy()
            self.assertEqual(len(final), len(initial)+4)
            doc.undo()
            line.set_project(doc.data)
            self.assertNotIn(('audio', 4), line.rows)
            doc.redo()
            line.set_project(ProjectDocument(doc.path).data)
            self.assertEqual(line.rows, final)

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
            self.scroll.resize(680, 330)
            app.processEvents()
            line.set_media_tools(pool, ffmpeg, Path(temp))
            line.set_project(data)
            reader = line.media_tools
            self.assertFalse(line.heat_bars)
            self.click_control('heat')
            try:
                def ready():
                    line.grab()  # Windows may skip painting a test window parked outside the desktop.
                    return line.heat_bars and not reader.job and any(stamp >= 14 for _, stamp in reader.frames)
                until(ready)
                self.assertEqual(line.heat_bars, [(5, 7, 1)])
                self.assertGreater(reader.frames[path, 0].pixelColor(20, 20).red(), 200)
                blue = next(frame for (_, stamp), frame in reader.frames.items() if 2.1 < stamp < 3.9)
                self.assertGreater(blue.pixelColor(20, 20).blue(), 200)
                if args.screenshots:
                    args.screenshots.mkdir(parents=True, exist_ok=True)
                    self.scroll.viewport().grab().save(str(args.screenshots/'filmstrip-original.png'))
                    line.zoom = 2.25
                    line.reflow()
                    self.scroll.viewport().grab().save(str(args.screenshots/'filmstrip-during-zoom.png'))
                self.click_control('heat')
                self.assertFalse(line.heat_bars)
                line.hide()
                self.assertIsNone(reader.job)
                self.assertFalse(reader.timer.isActive())
            finally:
                reader.stop()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
