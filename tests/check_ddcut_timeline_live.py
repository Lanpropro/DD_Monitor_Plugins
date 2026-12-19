"""Live cues, track actions and locally decoded filmstrip frames in edited projects."""
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from check_ddcut_ranges_chat import app, args, ffmpeg, remainder, run, until
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea
from ddcut_ranges_test import project_timeline
from ddcut_ranges_test.project import ProjectDocument, add_project_track, new_project, place_media
from ddcut_ranges_test.project_timeline import (HEADER_WIDTH, MAX_ROW_HEIGHT, MIN_ROW_HEIGHT, ProjectTimeline,
                                               ROW_HEIGHT, RULER_HEIGHT)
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

    def test_track_icons_render_without_sidebar_paths(self):
        from ddm.sidebar_navigation import PATHS
        spec = importlib.util.spec_from_file_location(project_timeline.__name__, project_timeline.__file__)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(PATHS, clear=True):
            spec.loader.exec_module(module)
            pictures = set()
            for kind in ('plus', 'lock', 'unlock', 'eye', 'hidden'):
                image = QImage(24, 24, QImage.Format_ARGB32)
                image.fill(Qt.transparent)
                with QPainter(image) as painter:
                    module.TrackIcons.draw_icon(painter, kind, QColor('white'), image.rect())
                pixels = image.constBits().tobytes()
                self.assertTrue(any(pixels), kind)
                pictures.add(pixels)
            self.assertEqual(len(pictures), 5)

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

    def drag_header(self, row, delta, cancel=False):
        line = self.timeline
        edge = QPoint(round(line.visible_window().left())+32, line.row_top(row+1)-2)
        end = edge + QPoint(0, delta)
        line.update_hover(edge)
        self.assertEqual(line.cursor().shape(), Qt.SizeVerCursor)
        QTest.mousePress(line, Qt.LeftButton, pos=edge)
        app.sendEvent(line, QMouseEvent(QEvent.MouseMove, QPointF(end), QPointF(line.mapToGlobal(end)),
                                       Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        if cancel:
            self.assertNotEqual(line.row_top(row+1)-2, edge.y())
            QTest.keyClick(line, Qt.Key_Escape)
        QTest.mouseRelease(line, Qt.LeftButton, pos=end)
        app.processEvents()

    def test_track_height_preferences_reorder_cancel_and_reset(self):
        line = self.timeline
        data = recording('saved.mp4')
        identity = place_media(data, 'saved.mp4', 0, length=8)
        before = deepcopy(data)
        line.set_project(data, identity)
        changes = []
        line.trackHeightsChanged.connect(lambda: changes.append(True))
        self.drag_header(0, -32)
        self.drag_header(2, 42)
        self.drag_header(1, 11, cancel=True)
        heights = line.preferences['project_layout']['track_heights']
        self.assertEqual(heights, {'subtitle:0': MIN_ROW_HEIGHT, 'visual:1': ROW_HEIGHT+42})
        self.assertEqual(len(changes), 2)
        self.assertEqual(line.selection, {identity})
        self.assertEqual(data, before)
        add_project_track(data, 'visual')
        line.set_project(data)
        reopened = ProjectTimeline(deepcopy(line.preferences))
        reopened.set_project(data)
        for widget in (line, reopened):
            self.assertEqual([widget.row_height(i) for i in range(len(widget.rows))],
                             [MIN_ROW_HEIGHT, ROW_HEIGHT, ROW_HEIGHT, ROW_HEIGHT+42, ROW_HEIGHT, ROW_HEIGHT])
            self.assertEqual(widget.minimumHeight(), widget.row_top(len(widget.rows)))
            for i in range(len(widget.rows)):
                self.assertEqual(widget.row_index(widget.row_top(i)), i)
                self.assertEqual(widget.row_index(widget.row_top(i+1)-.1), i)
            video = next(block[3] for block in widget.blocks if block[0]['id'] == identity)
            self.assertEqual(video.top(), widget.row_top(3))
            self.assertEqual(video.height(), widget.row_height(3)-6)
        reopened.deleteLater()
        QTest.mouseDClick(line, Qt.LeftButton, pos=QPoint(24, line.row_top(4)-2))
        self.assertEqual(line.row_height(3), ROW_HEIGHT)
        self.assertEqual(heights, {'subtitle:0': MIN_ROW_HEIGHT})
        self.assertEqual(len(changes), 3)

    def test_resize_scrolled_header_and_drag_clip_between_tracks(self):
        line = self.timeline
        data = recording('saved.mp4')
        identity = place_media(data, 'saved.mp4', 0, length=8)
        line.zoom = 2
        line.set_project(data)
        app.processEvents()
        self.scroll.horizontalScrollBar().setValue(125)
        self.scroll.verticalScrollBar().setValue(35)
        self.drag_header(1, -32)
        self.drag_header(3, 210)
        self.assertEqual(line.row_height(1), MIN_ROW_HEIGHT)
        self.assertEqual(line.row_height(3), MAX_ROW_HEIGHT)
        actions = []
        line.trackAction.connect(lambda *args: actions.append(args))
        self.click_control('eye', 2)
        self.assertEqual(actions, [('visual', 2, 'hidden')])
        video = next(block[3] for block in line.blocks if block[0]['id'] == identity)
        edits = []
        line.editRequested.connect(edits.append)
        QTest.mousePress(line, Qt.LeftButton, pos=video.center().toPoint())
        target = QPoint(round(video.center().x()), line.row_top(1)+12)
        line.update_drag(QPointF(target))
        self.assertEqual(line.drag_rect(video).height(), MIN_ROW_HEIGHT-6)
        QTest.mouseRelease(line, Qt.LeftButton, pos=target)
        self.assertEqual((edits[0]['target_kind'], edits[0]['track']), ('visual', 2))

    def test_resized_media_badges_and_partial_waveform(self):
        line = self.timeline
        data = recording('saved.mp4')
        place_media(data, 'saved.mp4', 0, length=8)
        place_media(data, 'saved.mp4', 9, length=.4)
        for item in data['layers']:
            if item['kind'] == 'video':
                item.update(effect='mono', transition='black')
        self.scroll.resize(900, 434)
        line.waveforms['saved.mp4'] = [.2, .7, .85, .56, .3, .1, .5, .25]*400
        line.set_media_tools(None, 'ffmpeg', Path('.'))
        for stamp in range(11):
            frame = QImage(96, 54, QImage.Format_RGB32)
            frame.fill(QColor('#498564' if stamp%4 else '#4671aa'))
            line.media_tools.frames['saved.mp4', stamp] = frame
        line.set_project(data)
        app.processEvents()
        self.drag_header(1, -26)
        self.drag_header(2, 42)
        self.drag_header(3, 84)
        shot = self.scroll.viewport().grab()
        image = shot.toImage()
        dpr = image.devicePixelRatio()
        videos = []
        for item, _, _, rect, _ in line.blocks:
            if item['kind'] == 'video':
                videos.append(rect)
                item.update(effect='none', transition='none')
        plain = self.scroll.viewport().grab().toImage()
        for offset in (23, 43):
            icon = (round((videos[0].right()-offset)*dpr), round((videos[0].top()+3)*dpr),
                    round(16*dpr), round(16*dpr))
            self.assertNotEqual(image.copy(*icon), plain.copy(*icon))
        small = (round(videos[1].left()*dpr), round(videos[1].top()*dpr), round(videos[1].width()*dpr), round(20*dpr))
        self.assertEqual(image.copy(*small), plain.copy(*small))
        for y in (line.row_top(2)+21, line.row_top(3)-9):
            self.assertEqual(image.pixelColor(round((HEADER_WIDTH+8)*dpr), round(y*dpr)).name(), '#4671aa')
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            shot.save(str(args.screenshots/'track-heights.png'))
        self.scroll.resize(900, 150)
        app.processEvents()
        self.scroll.verticalScrollBar().setValue(line.row_top(3)+14)
        with patch.object(project_timeline, 'audio_waveform_path', wraps=project_timeline.audio_waveform_path) as wave:
            self.scroll.viewport().grab()
        self.assertEqual(wave.call_args.args[1].height(), line.row_height(3)-6-17-2)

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
        self.drag_header(2, -14, cancel=True)
        self.assertIsNone(reader.job)
        assert_red()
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

    def test_caption_text_hover_handles_and_double_click(self):
        line = self.timeline
        data = recording('clip')
        place_media(data, 'clip', 0, length=10)
        data['subtitles'] = [dict(id='cue', start=1, end=6, text='原文\nTranslation'),
                             dict(id='short', start=6, end=6.06, text='<短句>')]
        line.set_project(data)
        app.processEvents()
        rect, small = [b[3] for b in line.blocks if b[0].get('kind') == 'subtitle']
        self.assertAlmostEqual(small.right(), line.x(6.06))
        point = rect.center().toPoint()
        requested = []
        line.captionRequested.connect(requested.append)
        QTest.mouseDClick(line, Qt.LeftButton, pos=point)
        self.assertEqual(requested, ['cue'])
        line.update_hover(QPointF(rect.right()-1, rect.center().y()))
        self.assertEqual(line.edge_hover, ('cue', 'right'))
        pixmap = line.grab()
        image = pixmap.toImage()
        scale = pixmap.devicePixelRatio()
        for y in (rect.top(), rect.center().y()):
            colors = {image.pixel(int(scale*x), int(scale*py))
                      for x in range(int(rect.left()+9), int(rect.left()+54))
                      for py in range(int(y+4), int(y+rect.height()/2-4))}
            self.assertGreater(len(colors), 3)
        from PySide6.QtGui import QHelpEvent
        with patch.object(project_timeline, 'QToolTip') as tooltip:
            pos = small.center().toPoint()
            app.sendEvent(line, QHelpEvent(QEvent.ToolTip, pos, line.mapToGlobal(pos)))
            self.assertIn('&lt;短句&gt;', tooltip.showText.call_args.args[1])
        if args.screenshots:
            args.screenshots.mkdir(exist_ok=True, parents=True)
            pixmap.save(str(args.screenshots/'caption-edge.png'))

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
