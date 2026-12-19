"""DDCut Replay real local-media, lifecycle and offscreen Qt regression."""
import argparse
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--screenshots', type=Path)
args, remainder = parser.parse_known_args()
if args.screenshots:
    args.screenshots.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.host.resolve()))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['DDM_NO_SAVE'] = '1'

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QEnterEvent, QFont, QFontDatabase, QImage, QKeySequence, QMouseEvent, QPalette, QWheelEvent
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QPushButton, QScrollArea
from PySide6.QtTest import QTest
from ddm.plugins import PluginContext, PluginManager
from ddm.settings_window import SettingsWindow
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ToggleSwitch

spec = importlib.util.spec_from_file_location('ddcut_test_plugin', ROOT / 'plugins/DDCut_Replay/plugin.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
media = sys.modules['ddcut_test_plugin.media']
ui = sys.modules['ddcut_test_plugin.workspace']
APP = QApplication.instance() or QApplication([])
for font_path in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/segoeui.ttf'):
    if Path(font_path).is_file():
        QFontDatabase.addApplicationFont(font_path)
APP.setFont(QFont('Microsoft YaHei', 10))
FFMPEG = shutil.which('ffmpeg')


def wait_job(job):
    job.future.result(timeout=40)
    return job


class RecordingOverviewStatusTests(unittest.TestCase):
    def test_paused_title_overlay_is_uploaded_only_on_changes_and_cleared_for_playback(self):
        from PySide6.QtGui import QPixmap
        overlay_module = sys.modules['ddcut_test_plugin.home_overlay']
        player = Mock()
        preview = SimpleNamespace(core=player, width=lambda: 800, height=lambda: 400,
                                  devicePixelRatioF=lambda: 1.5, font=APP.font, starting_playback=lambda: False)
        overlay = overlay_module.HomeOverlay(preview)
        entry = dict(title='本地片段', path='test.mp4', room=dict(uname='本地测试'))
        face = QPixmap(80, 80)
        face.fill(QColor('#ff4455'))
        with patch.object(overlay_module, 'picture', return_value=face) as picture, \
                patch.object(overlay, 'upload', wraps=overlay.upload) as upload:
            overlay.update(entry, True)
            overlay.update(entry, True)
            self.assertEqual(player.overlay_add.call_count, 1)
            self.assertEqual(player.overlay_add.call_args.args[:3], (58, 0, 0))
            image = upload.call_args.args[2]
            self.assertEqual(image.width(), 1200)
            self.assertEqual(image.pixelColor(44, 80), QColor('#ff4455'))
            self.assertNotEqual(image.pixelColor(28, 64), QColor('#ff4455'))
            preview.width = lambda: 640
            overlay.update(entry, True)
            self.assertEqual(player.overlay_add.call_count, 2)
            overlay.update(entry, False)
            overlay.update(entry, False)
            player.overlay_remove.assert_called_once_with(58)
            overlay.update(entry, True)
            picture.assert_called_once_with(entry, 'avatar_path', entry['room'])
            picture.return_value = None
            entry['room']['uname'] = '另一位主播'
            overlay.update(entry, True)
            self.assertEqual(upload.call_args.args[2].pixelColor(35, 80), ui.theme.qcolor(ui.theme.ACCENT))

    def test_recent_volume_has_the_host_surface_in_both_themes(self):
        widgets = sys.modules['ddcut_test_plugin.library_widgets']
        preview = sys.modules['ddcut_test_plugin.recent_preview']
        home = QScrollArea()
        home.setAttribute(Qt.WA_DontShowOnScreen)
        home.assets = widgets.RecentMediaGrid()
        home.setWidget(home.assets)
        hover = preview.RecentPreview(home, str)
        self.addCleanup(ui.theme.apply, ui.theme.mode())
        self.addCleanup(home.close)
        self.addCleanup(hover.shutdown)
        panel = hover.volume_panel
        hover.volume_label.setNum(100)
        panel.resize(hover.mute.width(), 120)
        home.show()
        panel.show()
        for mode in ('dark', 'light'):
            ui.theme.apply(mode)
            APP.processEvents()
            self.assertEqual(panel.width(), hover.mute.width())
            self.assertGreaterEqual(hover.volume_label.width(), hover.volume_label.fontMetrics().horizontalAdvance('100'))
            self.assertLess(hover.volume.geometry().bottom(), hover.volume_label.y())
            image = panel.grab().toImage()
            surface = image.pixelColor(4, image.height() // 2)
            self.assertGreater(surface.alpha(), 185)
            self.assertEqual(surface.lightness() > 128, mode == 'light')

    def test_recent_list_wraps_by_width_without_changing_the_full_library(self):
        widgets = sys.modules['ddcut_test_plugin.library_widgets']
        for cls, widths in ((widgets.RecentMediaGrid, [(780, 1), (1280, 2), (1920, 3), (2400, 4), (780, 1)]),
                            (widgets.MediaGrid, [(1920, 1)])):
            grid = cls()
            self.addCleanup(grid.close)
            grid.setAttribute(Qt.WA_DontShowOnScreen)
            grid.addItems([str(i) for i in range(24)])
            grid.list_mode = True
            grid.show()
            for width, columns in widths:
                grid.resize(width, 270)
                APP.processEvents()
                grid.doItemsLayout()
                rects = [grid.visualItemRect(grid.item(i)) for i in range(columns + 1)]
                self.assertEqual(len({rect.x() for rect in rects}), columns)
                self.assertEqual(rects[0].y(), rects[columns - 1].y())
                self.assertGreater(rects[-1].top(), rects[0].bottom())
                self.assertEqual(grid.horizontalScrollBar().maximum(), 0)

    def test_recent_list_preserves_author_next_to_reserved_hover_controls(self):
        widgets = sys.modules['ddcut_test_plugin.library_widgets']
        entry = dict(title='素材' * 60, path='test.mp4', room=dict(uname='小夏'), duration=1239,
                     created_at=datetime(2026, 11, 29, 19, 52).timestamp())
        card = widgets.MediaCard(entry, None)
        self.addCleanup(card.close)
        card.setAttribute(Qt.WA_DontShowOnScreen)
        card.set_list_mode(True)
        grid = widgets.RecentMediaGrid()
        grid.list_mode = True
        card.resize(540, grid.card_height(540) - 2)
        card.show()
        self.assertEqual(card.image.size().toTuple(), (128, 72))
        self.assertEqual(card.image.duration, '00:20:39')
        self.assertGreaterEqual(card.image.y(), 5)
        self.assertLess(card.image.geometry().bottom(), card.height() - 5)
        self.assertLess(card.image.geometry().right(), card.title.x())
        author = next(label for label in card.findChildren(widgets.ElidedLabel)
                      if label not in (card.title, card.file_info))
        self.assertEqual(author.text(), '小夏')
        self.assertGreaterEqual(author.width(), author.sizeHint().width())
        self.assertLess(author.geometry().right(), card.file_info.x())
        self.assertEqual(card.file_info.text(), '11-29 19:52')
        self.assertLess(author.geometry().right(), card.list_controls.x())
        self.assertLess(card.list_controls.geometry().right(), card.file_info.x())
        self.assertLess(card.title.geometry().bottom(), card.list_controls.y())
        self.assertLess(card.file_info.geometry().right(), card.width())
        card.resize(368, grid.card_height(368) - 2)
        APP.processEvents()
        self.assertEqual(card.image.size().toTuple(), (128, 72))
        self.assertLess(card.title.geometry().right(), card.file_info.x())
        self.assertLess(card.file_info.geometry().bottom(), card.list_controls.y())
        self.assertEqual(author.text(), '小夏')
        self.assertLess(author.geometry().right(), card.list_controls.x())
        card.resize(540, grid.card_height(540) - 2)
        APP.processEvents()
        self.assertLess(card.list_controls.geometry().right(), card.file_info.x())
        card.set_list_mode(False)
        grid.list_mode = False
        card.resize(223, grid.card_height(223))
        APP.processEvents()
        self.assertFalse(card.list_controls.isVisible())
        self.assertTrue(card.file_info.isVisible())
        self.assertEqual(card.file_info.text(), '11-29 19:52')
        self.assertLess(card.title.geometry().bottom(), card.file_info.y())
        self.assertLess(author.geometry().right(), card.file_info.x())

    def test_partial_recent_card_keeps_scroll_position_until_keyboard_navigation(self):
        widgets = sys.modules['ddcut_test_plugin.library_widgets']
        grid = widgets.RecentMediaGrid(max_columns=2)
        self.addCleanup(grid.close)
        grid.setAttribute(Qt.WA_DontShowOnScreen)
        grid.setMouseTracking(True)
        grid.resize(524, 285)
        grid.addItems([str(i) for i in range(16)])
        grid.show()
        grid.reflow()
        grid.doItemsLayout()
        grid.setCurrentRow(0)
        bar = grid.verticalScrollBar()
        bar.setValue(58)
        before = grid.visualItemRect(grid.item(2))
        self.assertGreater(before.bottom(), grid.viewport().height())
        point = before.topLeft() + QPoint(48, 32)
        QTest.mouseMove(grid.viewport(), point)
        self.assertEqual(bar.value(), 58)
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseMove(grid.viewport(), point + QPoint(10, 0))
        QTest.qWait(APP.doubleClickInterval() + 150)
        self.assertEqual(grid.currentRow(), 2)
        self.assertEqual(grid.visualItemRect(grid.item(2)), before)
        QTest.keyClick(grid, Qt.Key_Down)
        self.assertEqual(grid.currentRow(), 4)
        self.assertTrue(grid.viewport().rect().contains(grid.visualItemRect(grid.item(4))))

    def test_recent_media_scrolls_by_lines_and_honors_pixel_deltas(self):
        widgets = sys.modules['ddcut_test_plugin.library_widgets']
        grid = widgets.RecentMediaGrid(max_columns=2)
        self.addCleanup(grid.close)
        self.addCleanup(APP.setWheelScrollLines, APP.wheelScrollLines())
        APP.setWheelScrollLines(3)
        grid.setAttribute(Qt.WA_DontShowOnScreen)
        grid.addItems([str(i) for i in range(24)])
        grid.resize(510, 473)
        grid.show()
        grid.reflow()
        grid.doItemsLayout()
        bar = grid.verticalScrollBar()

        def wheel(pixels=0, angle=0):
            point = grid.viewport().rect().center()
            event = QWheelEvent(point, grid.viewport().mapToGlobal(point), QPoint(0, pixels), QPoint(0, angle),
                                Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate if pixels else Qt.NoScrollPhase, False)
            APP.sendEvent(grid.viewport(), event)
            return event.isAccepted()

        for width in (510, 840):
            grid.resize(width, 473)
            APP.processEvents()
            bar.setValue(0)
            self.assertTrue(wheel(angle=-120))
            step = bar.value()
            self.assertEqual(step, 3 * grid.fontMetrics().lineSpacing())
            self.assertLess(step, grid.gridSize().height())
            for _ in range(4):
                wheel(angle=-30)
            self.assertAlmostEqual(bar.value(), 2 * step, delta=1)
            at = bar.value()
            self.assertTrue(wheel(pixels=-11, angle=-120))
            self.assertEqual(bar.value(), at + 11)
            self.assertTrue(wheel(pixels=7))
            self.assertEqual(bar.value(), at + 4)
            bar.setValue(bar.maximum() - 3)
            self.assertTrue(wheel(pixels=-10))
            self.assertEqual(bar.value(), bar.maximum())
            self.assertFalse(wheel(pixels=-10))

    def test_home_uses_host_monitor_status_badges(self):
        recording_row = sys.modules['ddcut_test_plugin.recording_home'].RecordingRow
        self.addCleanup(ui.theme.apply, ui.theme.mode())
        for kind, live, label, color in (
                ('monitoring', False, '监控中', '#006fa3'),
                ('monitoring', True, '直播中', '#48549a'),
                ('recording', True, '录制中', '#fb7299')):
            with self.subTest(kind=kind, live=live):
                entry = dict(room=dict(uname='监控示例'), state=kind, live=live, created_at=0)
                opened = []
                row = recording_row(entry, '', label, '回看' if kind == 'recording' else None,
                                    lambda: opened.append(True))
                try:
                    row.setAttribute(Qt.WA_DontShowOnScreen)
                    row.resize(222, 50)
                    row.show()
                    for mode in ('dark', 'light'):
                        ui.theme.apply(mode)
                        APP.processEvents()
                        self.assertEqual(row.status.text(), label)
                        badge = row.status.grab().toImage()
                        self.assertEqual(badge.pixelColor(badge.width() - 5, badge.height() // 2), QColor(color))
                    if kind == 'recording':
                        self.assertIs(row.status, row.action)
                        self.assertTrue(row.action.accessibleName().startswith('回看'))
                        QTest.mouseClick(row.action, Qt.LeftButton)
                        self.assertEqual(opened, [True])
                finally:
                    row.close()
                    row.deleteLater()


class ReplayDiagnosticsTests(unittest.TestCase):
    def test_capture_records_cadence_and_slowest_stage(self):
        diagnostics = sys.modules['ddcut_test_plugin.replay_diagnostics']
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'danmaku-capture.jsonl'
            trace = diagnostics.ReplayDanmakuTrace(path, 'material')
            with patch.object(diagnostics.time, 'perf_counter', side_effect=[1, 1.005, 1.010, 2.03, 2.06, 2.07]):
                for _ in range(2):
                    trace.begin()
                    trace.mark('libmpv.overlay_add')
                    trace.finish(14.05, enabled=True, events=27, overlays=8, error=False)
            record = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(record['surface'], 'material')
            self.assertEqual((record['frames'], record['repeated_positions']), (2, 1))
            self.assertAlmostEqual(record['max_gap_ms'], 1030)
            self.assertEqual(record['worst']['stage_ms'], {'libmpv.overlay_add': 30})
            self.assertEqual(record['worst']['overlays'], 8)
            with patch.dict(os.environ, {'DDCUT_REPLAY_TRACE': '0'}):
                self.assertIsNone(diagnostics.replay_trace('material'))

    def test_review_markers_share_the_progress_track_without_blocking_seek(self):
        timeline = ui.ReviewTimeline()
        timeline.resize(720, 160)
        timeline.set_duration(40)
        timeline.markers = [{'time': 10, 'title': '标记 1'}, {'time': 20, 'title': '标记 2'}]
        timeline.setAttribute(Qt.WA_DontShowOnScreen)
        timeline.show()
        try:
            targets = []
            timeline.seekRequested.connect(targets.append)
            marks = [QPoint(round(timeline.x_for(row['time'])), timeline.marker_y()) for row in timeline.markers]
            self.assertTrue(all(timeline.track().contains(point.x(), point.y()) for point in marks))
            QTest.mouseClick(timeline, Qt.LeftButton, pos=marks[0])
            QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, pos=marks[1])
            self.assertEqual(timeline.selected_markers, {0, 1})
            self.assertFalse(targets)
            QTest.mouseDClick(timeline, Qt.LeftButton, pos=marks[0])
            self.assertEqual(targets, [10])
            seek_point = QPoint(marks[1].x(), 20)
            QTest.mouseClick(timeline, Qt.LeftButton, pos=seek_point)
            self.assertAlmostEqual(targets[-1], 20, delta=.05)
        finally:
            timeline.close()

    def test_review_wheel_keeps_cursor_time_and_pans_without_seeking(self):
        timeline = ui.ReviewTimeline()
        timeline.resize(720, 160)
        timeline.set_duration(100)
        timeline.set_position(18)
        point = timeline.track().center()
        stamp = timeline.seconds_at(point.x())
        targets = []
        timeline.seekRequested.connect(targets.append)

        def wheel(delta, modifier):
            event = QWheelEvent(point, point, QPoint(), QPoint(0, delta), Qt.NoButton,
                                modifier, Qt.NoScrollPhase, False)
            APP.sendEvent(timeline, event)

        wheel(120, Qt.AltModifier)
        self.assertAlmostEqual(timeline.seconds_at(point.x()), stamp)
        self.assertEqual(timeline.zoom, 1.25)
        before = timeline.view_start
        wheel(-120, Qt.ShiftModifier)
        self.assertGreater(timeline.view_start, before)
        self.assertEqual(timeline.zoom, 1.25)
        self.assertEqual(timeline.position, 18)
        self.assertFalse(targets)
        wheel(120, Qt.NoModifier)
        self.assertEqual(timeline.zoom, 1.25)
        for _ in range(6):
            wheel(-120, Qt.AltModifier)
        self.assertEqual(timeline.zoom, .5)
        self.assertEqual(timeline.span, 200)
        self.assertEqual(timeline.view_start, 0)
        self.assertAlmostEqual(timeline.x_for(100), point.x())
        wheel(-120, Qt.ShiftModifier)
        self.assertEqual(timeline.view_start, 0)
        timeline.set_wheel_modifier('zoom', '')
        for modifier in (Qt.AltModifier, Qt.NoModifier):
            wheel(120, modifier)
            self.assertEqual(timeline.zoom, .5)
        QTest.mouseClick(timeline, Qt.LeftButton, pos=QPoint(round(timeline.track().right() - 10), 20))
        self.assertFalse(targets)

    def test_audio_waveform_draws_up_from_the_bottom_and_ends_with_the_media(self):
        timeline = ui.ReviewTimeline()
        timeline.resize(720, 180)
        timeline.set_duration(40)
        timeline.set_zoom(.5)
        timeline.set_waveform([0, .25, .5, 1, .6])
        timeline.grab()
        rect = timeline.waveform_path.boundingRect()
        lane = timeline.audio_track()
        self.assertAlmostEqual(rect.bottom(), lane.bottom() - 1)
        self.assertAlmostEqual(rect.top(), lane.top() + 3)
        self.assertAlmostEqual(rect.right(), timeline.x_for(timeline.duration))


class DDCutReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ddcut-offline-')
        self.root = Path(self.temp.name)
        self.hub = media.TaskHub(self.root / 'data')
        self.source = self.root / "source 片段'甲.mp4"
        subprocess.run([FFMPEG, '-y', '-hide_banner', '-loglevel', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30', '-f', 'lavfi',
            '-i', 'anullsrc=r=48000:cl=stereo', '-t', '4.2', '-c:v', 'libx264',
            '-threads', '1', '-g', '30', '-c:a', 'aac', str(self.source)], check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        self.entry = {'path': str(self.source), 'title': '本地静音测试 · 房间示例',
                      'created_at': time.time(), **media.probe(media.Job('probe', 'test'), FFMPEG, self.source, self.root)}

    def tearDown(self):
        self.hub.close()
        self.temp.cleanup()

    def test_host_shortcut_opens_recording_settings_and_reuses_active_workspace(self):
        plugin = module.DDCutReplay()
        workspace = SimpleNamespace(isVisible=lambda: True, isMinimized=lambda: False)
        plugin.action = SimpleNamespace(isChecked=lambda: True)
        events = []
        workspace.settings = lambda: events.append('recording')

        def open_workspace():
            events.append('workspace')
            plugin.workspace = workspace

        plugin.open = open_workspace
        plugin.open_managed_recording_settings()
        plugin.open_managed_recording_settings()
        self.assertEqual(events, ['workspace', 'recording', 'recording'])

    def test_precise_and_copy_export_have_real_decodable_results(self):
        for mode, suffix in [('precise', '.mp4'), ('copy', '.mkv')]:
            target = self.root / ('clip-' + mode + suffix)
            job = wait_job(self.hub.submit(mode, 'export', media.export_clip,
                FFMPEG, self.entry, .75, 2.25, mode, target, self.root))
            self.assertEqual(job.state, 'done', job.message)
            info = media.probe(media.Job('probe', 'test'), FFMPEG, target, self.root)
            self.assertTrue(info['has_audio'])
            self.assertGreater(info['duration'], 1)
            if mode == 'precise':
                self.assertAlmostEqual(info['duration'], 1.5, delta=.15)
            self.assertFalse(list(self.root.glob('*.partial.*')))
        # Results completed just before shutdown are indexed, and old persisted
        # successful jobs also recover into the new clip category on restart.
        self.hub.close()
        self.assertEqual(len([e for e in self.hub.entries if e.get('kind') == 'clip']), 2)
        saved = json.loads(self.hub.state_file.read_text(encoding='utf-8'))
        saved['entries'] = []
        self.hub.state_file.write_text(json.dumps(saved), encoding='utf-8')
        reopened = media.TaskHub(self.hub.root)
        self.assertEqual(len(reopened.entries), 2)
        reopened.close()

    def test_existing_output_is_untouched_and_invalid_bounds_fail(self):
        target = self.root / 'existing.mp4'
        target.write_bytes(b'old-finished-output')
        for start, end in [(0, 2), (3, 2), (-1, 2), (0, 20)]:
            job = wait_job(self.hub.submit('reject', 'export', media.export_clip,
                FFMPEG, self.entry, start, end, 'precise', target, self.root))
            self.assertEqual(job.state, 'failed')
            self.assertEqual(target.read_bytes(), b'old-finished-output')

    def test_cancel_reaps_ffmpeg_and_cleans_own_partial(self):
        output = self.root / 'cancel.partial.mp4'

        def long_process(job):
            try:
                return media.run_process(job, [FFMPEG, '-y', '-hide_banner', '-loglevel', 'error',
                    '-stream_loop', '-1', '-i', str(self.source), '-t', '600', '-c:v', 'libx264',
                    '-preset', 'veryslow', '-an', str(output)], self.root, duration=600)
            finally:
                output.unlink(missing_ok=True)

        job = self.hub.submit('cancel', 'export', long_process)
        deadline = time.monotonic() + 5
        while job.progress == 0 and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(job.state, 'running')
        self.hub.cancel(job)
        wait_job(job)
        self.assertEqual(job.state, 'cancelled', job.message)
        self.assertFalse(output.exists())
        self.assertFalse(list(self.root.glob('*.log')))

    def test_snapshot_and_project_without_ffprobe(self):
        from ddcut_test_plugin.project_media import inspect_file
        snapshot = dict(parts=[str(self.source)], room={}, session_id='offline', created_at=1, snapshot_at=5)
        job = media.Job('snapshot', 'snapshot')
        # Use the actual FFmpeg binary via PATH, with no adjacent probe utility.
        with patch.object(media.shutil, 'which', return_value=None):
            result = media.prepare_snapshot(job, Path(FFMPEG).name, snapshot, self.root / '回看', self.root)
            self.assertAlmostEqual(result['duration'], 4.2, delta=.2)
            self.assertEqual((result['video_width'], result['video_height']), (320, 180))
            self.assertEqual(result['video_codec'], 'h264')
            self.assertTrue(result['has_audio'])
            self.assertEqual(result['frame_rate'], '30/1')
            info = inspect_file(job, Path(FFMPEG).name, result['path'], self.root)
            self.assertEqual(info['type'], 'video')
            self.assertAlmostEqual(info['duration'], result['duration'], delta=.1)

    def test_snapshot_is_decodable_and_persists_selection_markers(self):
        snapshot = {'parts': [str(self.source)], 'room': {'uname': '测试房间'},
                    'session_id': 'offline-session', 'created_at': 1, 'snapshot_at': 5}
        job = wait_job(self.hub.submit('snapshot', 'snapshot', media.prepare_snapshot,
            FFMPEG, snapshot, self.root / 'review', self.root))
        self.assertEqual(job.state, 'done', job.message)
        self.assertAlmostEqual(job.result['duration'], self.entry['duration'], delta=.2)
        self.hub.add_entry({**job.result, 'selection': [.5, 2], 'markers': [{'time': 1, 'title': '精彩点'}]})
        job.delivered = True
        self.hub.close()
        loaded = media.TaskHub(self.root / 'data')
        self.assertEqual(loaded.entries[0]['selection'], [.5, 2])
        self.assertEqual(loaded.entries[0]['markers'][0]['title'], '精彩点')
        loaded.close()

    def test_restart_marks_pending_tasks_interrupted(self):
        self.hub.jobs.append(media.Job(title='interrupted', kind='export'))
        self.hub.save()
        loaded = media.TaskHub(self.root / 'data')
        self.assertEqual(loaded.jobs[-1].state, 'interrupted')
        loaded.close()

    def test_snapshot_rejects_incompatible_segments(self):
        other = self.root / 'other.mp4'
        subprocess.run([FFMPEG, '-y', '-hide_banner', '-loglevel', 'error', '-i',
            str(self.source), '-vf', 'scale=160:90', '-c:v', 'libx264', '-threads', '1',
            '-an', str(other)], check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        snapshot = {'parts': [str(self.source), str(other)], 'room': {'uname': '测试'},
                    'session_id': 'changed', 'created_at': 1, 'snapshot_at': 5}
        job = wait_job(self.hub.submit('snapshot', 'snapshot', media.prepare_snapshot,
            FFMPEG, snapshot, self.root / 'review', self.root))
        self.assertEqual(job.state, 'failed')
        self.assertIn('编码', job.message)
        self.assertFalse(list((self.root / 'review').glob('*.mkv')))

    def test_first_open_keeps_cached_library_when_sources_fail(self):
        host = QMainWindow()
        self.hub.add_entry(self.entry)
        def unavailable():
            raise RuntimeError('source unavailable')
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=unavailable), preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        try:
            self.assertEqual(view.library.count(), 1)
            self.assertEqual(view.status.text(), 'source unavailable')
        finally:
            view.close()
            host.close()

    def test_home_preview_waits_for_its_own_first_frame(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': FFMPEG}),
            preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        watch = view.home.watch
        preview = watch.preview
        first, second = Mock(), Mock(pause=True, seeking=False, eof_reached=False)
        clock = PropertyMock(return_value=1.25)
        type(second).time_pos = clock
        try:
            with patch.dict(sys.modules, mpv=SimpleNamespace(MPV=Mock(side_effect=[first, second]))):
                view.review(self.entry, home=True, paused=True)
                first.event_callback.assert_called_once_with('playback-restart')
                old_restart = first.event_callback.return_value.call_args.args[0]
                preview.load(self.entry['path'])
            first.terminate.assert_called_once()
            second.event_callback.assert_called_once_with('playback-restart')
            restart = second.event_callback.return_value.call_args.args[0]
            old_restart(None)
            view.save_last_review()
            view.resume_position = (2., True)
            preview.tick_chat()
            view.tick_preview()
            clock.assert_not_called()
            second.seek.assert_not_called()

            restart(None)
            positions = []
            preview.positionChanged.connect(positions.append)
            preview.tick_chat()
            view.tick_preview()
            self.assertEqual(positions, [1.25])
            second.seek.assert_called_once_with(2., 'absolute+exact')
            self.assertIsNone(view.resume_position)
            self.assertEqual(watch.position, 1.25)

            view.stop_home_review()
            restart(None)
            preview.tick_chat()
            self.assertFalse(preview.chat_timer.isActive())
            self.assertIsNone(preview.core)
            second.terminate.assert_called_once()
            self.assertEqual(positions, [1.25])
        finally:
            view.close()
            host.close()

    def test_home_probe_keeps_progress_inside_watch(self):
        host = QMainWindow()
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': FFMPEG}),
            preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        watch = view.home.watch
        try:
            with patch.object(self.hub, 'submit', return_value=SimpleNamespace(id='probe')) as submit:
                view.load_entry(self.entry, home=True, paused=True)
                self.assertEqual(view.pending_review, 'probe')
                self.assertEqual(watch.placeholder.text(), '正在读取录像…')
                self.assertTrue(view.status.isHidden())

                view.report_export(str(self.source), '已生成切片')
                with patch.object(watch.preview, 'load'):
                    view.finish_review_request(self.entry, 'import')
                self.assertEqual(view.status.text(), '已生成切片')
                self.assertFalse(view.status_action.isHidden())

                view.load_entry(self.entry, home=True, paused=True)
                view.open_full_from_home()
                self.assertEqual(submit.call_count, 2)
                self.assertFalse(view.pending_entry[2])
                self.assertIn('正在探测', view.status.text())
                with patch.object(view.full_preview, 'load'), patch.object(view.review_audio, 'start'):
                    view.finish_review_request(self.entry, 'import')
                self.assertIs(view.library_review.currentWidget(), view.review_panel)
                self.assertTrue(view.status.isHidden())

            view.load_entry({**self.entry, 'path': str(self.root / 'missing.mp4')}, home=True)
            self.assertEqual(watch.placeholder.text(), '无法读取录像')
            self.assertIn('原录像已移动或删除', view.status.text())
            self.assertFalse(view.status.isHidden())
        finally:
            view.close()
            host.close()

    def test_home_geometry_is_ready_when_the_embedded_workspace_opens(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        host.resize(1500, 960)
        host.show()
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {}),
            preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        view.setParent(host, Qt.Widget)
        home = view.home
        def positions():
            controls = (home.title, home.shortcuts, home.watch, home.watch.timeline, home.watch.play)
            return [(w.mapTo(home, QPoint()), w.size()) for w in controls]
        try:
            for width in (1500, 940, 824, 620, 1500):
                with self.subTest(width=width):
                    view.hide()
                    view.resize(width, host.height())
                    view.show()
                    opening = positions()
                    QTest.qWait(40)
                    self.assertEqual(opening, positions())
                    self.assertFalse(home.stats_panel.isVisible())
                    self.assertEqual(home.horizontalScrollBar().maximum(), 0)
                    self.assertTrue(home.recording_panel.recording_settings.isVisible())
                    self.assertEqual(home.import_button.height(), 36)
                    self.assertEqual(home.task_button.width(), home.plugin_settings.width())
                    self.assertFalse(any(b.accessibleName() == '新建工程' for b in home.findChildren(QPushButton)))
                    for shortcut in home.shortcuts.buttons:
                        self.assertGreaterEqual(shortcut.label.width(), shortcut.label.sizeHint().width())
                    if home.viewport().width() >= 810:
                        self.assertLess(home.watch.x(), home.activities.x())
                    play = home.watch.play.mapTo(home.watch, home.watch.play.rect().center())
                    self.assertAlmostEqual(play.x(), home.watch.surface.geometry().center().x(), delta=1)
                    home.stats_toggle.click()
                    APP.processEvents()
                    columns = 3 if home.viewport().width() >= 650 else 2
                    self.assertEqual(sum(tile.y() == home.tiles[0].y() for tile in home.tiles), columns)
                    home.stats_toggle.click()
        finally:
            view.close()
            host.close()

    def test_workspace_uses_host_components_and_readable_rows(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        data = [{'source_id': str(i), 'session_id': 'local',
                 'room': {'uname': title, 'room_id': str(i)},
                 'state': 'recording', 'created_at': time.time() - 120}
                for i, title in enumerate(f'本地测试房间{i+1}' for i in range(6))]
        data[1].update(state='reconnecting', recording_mode='normal')
        data[3]['state'] = 'stopping'
        monitors = [dict(room_id=room, name=name, platform='bilibili', display_room_id=room, state=state)
                    for room, name, state in [('0', '已有录制', 'monitoring'), ('offwall', '未上墙监控', 'monitoring'),
                                               ('pending', '准备录制', 'preparing')]]
        monitors[1]['live'] = True
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: data, monitoring_status=lambda: monitors, options=lambda: {}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        self.assertIsNone(view.project_editor)
        self.assertIsNone(view.cover_editor)
        host.setCentralWidget(view)
        host.resize(2048, 1152)
        self.assertEqual([action.accessibleName() for action in view.shortcuts.buttons],
                         ['素材预览', '剪辑工程', '封面制作', '外部输入'])
        self.assertFalse(any(action.text() == '返回画面墙' for action in view.findChildren(QPushButton)))
        for action in (view.open_button, view.review_tasks, view.review_project):
            self.assertIsInstance(action, ui.ActionButton)
            self.assertEqual(action.cursor().shape(), Qt.PointingHandCursor)
        for selector, values in (
            (view.home.kind, ['', 'original', 'material', 'replay', 'local']),
            (view.review_assets.kind, ['', '原版录像', '切片素材', '即时重放', '本地视频']),
            (view.library_tools.sort, ['created_at', 'title', 'duration', 'size']),
            (view.library_tools.span, [12, 24]),
            (view.export_scope, ['current', 'separate', 'merge', 'full']),
            (view.mode, ['copy', 'precise']),
            (view.chat_kind, ['all', 'danmaku', 'super_chat']),
            (view.chat_scope, ['all', 'selection']),
        ):
            self.assertIsInstance(selector, ui.SelectControl)
            self.assertEqual([selector.itemData(i) for i in range(selector.count())], values)
        self.assertEqual(view.review_project.objectName(), 'PrimaryButton')
        self.assertEqual(view.review_project.text(), '新建工程')
        self.assertEqual(view.export_button.text(), '生成切片')
        self.assertFalse(view.export_button.icon().isNull())
        self.assertEqual(view.export_button.accessibleName(), '生成切片…')
        self.assertEqual(view.export_button.cursor().shape(), Qt.PointingHandCursor)
        self.assertEqual(view.tabs.objectName(), 'PluginTabs')
        self.assertEqual([view.tools.tabText(i) for i in range(view.tools.count())], ['选区', '弹幕', '亮点'])
        try:
            host.show()
            QTest.mouseClick(view.shortcuts.buttons[0], Qt.LeftButton)
            self.assertIs(view.library_review.currentWidget(), view.listing)
            self.assertEqual(view.category.value(), 'archive')
            view.show_home()
            panel = view.recording_panel
            self.assertFalse(view.home.import_button.text())
            self.assertEqual(view.home.import_button.accessibleName(), '导入素材')
            self.assertFalse(panel.recording_settings.isVisible())
            self.assertEqual(view.home.task_button.accessibleName(), '后台任务')
            self.assertLess(view.home.task_button.x(), view.home.plugin_settings.x())
            self.assertLess(view.home.plugin_settings.x(), view.home.import_button.x())
            self.assertFalse(view.home.task_button.text())
            with patch.object(ui.QFileDialog, 'getOpenFileName', return_value=('', '')) as pick:
                QTest.mouseClick(view.home.import_button, Qt.LeftButton)
                pick.assert_called_once()
            for mode in ('dark', 'light'):
                ui.theme.apply(mode)
                host.setStyleSheet(ui.theme.qss())
                APP.processEvents()
                self.assertEqual(view.category.value(), 'archive')
                self.assertEqual(panel.count.text(), '6 项录制 · 2 项监控')
                self.assertEqual(len(panel.rows), 8)
                self.assertFalse(panel.findChildren(QDialog))
                self.assertEqual(panel.rows[0].y(), panel.rows[1].y())
                self.assertLess(panel.rows[0].geometry().right(), panel.rows[1].x())
                self.assertLess(panel.rows[0].geometry().bottom(), panel.rows[2].y())
                self.assertTrue(panel.rows[1].action.accessibleName().startswith('回看'))
                self.assertTrue(panel.rows[0].action.accessibleName().startswith('回看'))
                monitor = panel.rows[-2]
                self.assertIsNone(monitor.action)
                status = monitor.status
                self.assertEqual(status.text(), '直播中')
                badge = status.grab().toImage()
                self.assertEqual(badge.pixelColor(badge.width() - 5, badge.height() // 2), QColor('#48549a'))
                self.assertTrue(panel.rows[0].elapsed.isVisible())
                self.assertRegex(panel.rows[0].elapsed.text(), r'^00:02:\d{2}$')
                self.assertTrue(panel.rows[0].rect().contains(panel.rows[0].elapsed.geometry()))
                self.assertTrue(monitor.elapsed.isHidden())
                self.assertLessEqual(max(row.height() for row in panel.rows), 48)
                self.assertGreater(panel.rows[0].width(), 222)
                self.assertIs(view.library_review.currentWidget(), view.home)
                self.assertFalse(view.filters.isVisible())
                self.assertEqual([tile.value.text() for tile in view.home.tiles[:2]], ['6 项', '2 项'])
                view.home.stats_toggle.click()
                APP.processEvents()
                self.assertEqual(view.home.tiles[2].height(), view.home.tiles[1].height())
                with patch.object(ui.QMessageBox, 'information') as info:
                    for disk in (view.home.tiles[2], view.home.disk_status):
                        self.assertTrue(disk.isVisible())
                        QTest.mouseClick(disk, Qt.LeftButton)
                        info.assert_not_called()
                        self.assertNotIsInstance(disk, QPushButton)
                        self.assertEqual(disk.focusPolicy(), Qt.NoFocus)
                        self.assertEqual(disk.cursor().shape(), Qt.ArrowCursor)
                        self.assertFalse(any(label.text() == '›' for label in disk.findChildren(ui.QLabel)))
                        disk.setAttribute(Qt.WA_UnderMouse, False)
                        normal = disk.grab().toImage()
                        disk.setAttribute(Qt.WA_UnderMouse, True)
                        self.assertEqual(disk.grab().toImage(), normal)
                        disk.setAttribute(Qt.WA_UnderMouse, False)
                view.home.stats_toggle.click()
                APP.processEvents()
                self.assertTrue(view.home.title.isVisible())
                self.assertLess(view.shortcuts.buttons[0].y(), view.shortcuts.buttons[2].y())
                self.assertTrue(all(action.isVisible() and action.height() >= 50 for action in view.shortcuts.buttons))
                icons = [tile.layout().itemAt(0).widget() for tile in view.home.tiles]
                accent = ui.theme.qcolor(ui.theme.ACCENT).getRgb()[:3]
                for icon in (*icons, view.shortcuts.buttons[0].icon, view.home.import_button.layout().itemAt(0).widget()):
                    pixels = icon.grab().toImage()
                    colors = (pixels.pixelColor(x, y).getRgb()[:3] for x in range(pixels.width())
                              for y in range(pixels.height()))
                    self.assertTrue(any(max(abs(a - b) for a, b in zip(color, accent)) <= 6 for color in colors),
                                    (mode, icon.kind))
                self.assertEqual(len(panel.records), 8)
                self.assertEqual(panel.records[-2][0]['room']['uname'], '未上墙监控')
                self.assertIsNone(panel.records[-2][3])
                view.home.archive.click()
                self.assertIs(view.library_review.currentWidget(), view.listing)
                view.search.setText('没有匹配')
                self.assertIs(view.library_stack.currentWidget(), view.library_empty_page)
                self.assertIn('没有找到', view.library_empty.text())
                self.assertFalse(view.open_button.isEnabled())
                self.assertEqual(panel.count.text(), '6 项录制 · 2 项监控')
                view.search.clear()
                self.assertEqual(view.library_empty.text(), '暂无历史录像')
                self.assertFalse(view.folder_button.isEnabled())
                self.assertNotEqual(view.open_button.palette().color(QPalette.Disabled, QPalette.ButtonText),
                                    view.open_button.palette().color(QPalette.Disabled, QPalette.Button))
                view.show_home()
                if args.screenshots:
                    args.screenshots.mkdir(parents=True, exist_ok=True)
                    host.grab().save(str(args.screenshots / f'ddcut-home-{mode}.png'))
            records = panel.records
            monitor, *details = records[-2]
            monitored = tuple((dict(monitor, room=dict(monitor['room'], uname='监控长名字' * 8 + str(i))),
                               *details) for i in range(4))
            home_height = panel.height()
            panel.set_records(monitored + records[:1])
            APP.processEvents()
            self.assertEqual(panel.count.text(), '1 项录制 · 4 项监控')
            self.assertEqual(len(panel.rows), 5)
            self.assertIsNotNone(panel.rows[0].action)
            self.assertEqual(panel.height(), home_height)
            bar = panel.scroll.verticalScrollBar()
            self.assertEqual(bar.maximum(), 0)
            self.assertTrue(panel.scroll.viewport().rect().contains(panel.rows[-1].geometry()))
            self.assertTrue(all(row.width() <= 336 for row in panel.rows))
            for row in panel.rows[1:]:
                name = row.findChild(ui.QLabel, 'replayMediaTitle')
                self.assertNotEqual(name.text(), name.toolTip())
                self.assertLess(name.geometry().right(), row.status.x())
            cards = panel.rows.copy()
            for width in (780, 820):
                host.resize(host.width() + 3 * (width - panel.width()), 1152)
                APP.processEvents()
                self.assertAlmostEqual(panel.width(), width, delta=1)
                columns = 2 if width == 780 else 3
                self.assertEqual(panel.rows[columns - 1].geometry().right(), panel.scroll.viewport().rect().right())
                self.assertEqual(panel.rows[0].x(), 0)
                self.assertAlmostEqual(panel.rows[0].width(), panel.rows[1].width(), delta=1)
            host.resize(1750, 1152)
            APP.processEvents()
            self.assertEqual(panel.rows, cards)
            host.resize(1060, 760)
            APP.processEvents()
            self.assertEqual(panel.rows, cards)
            self.assertLess(panel.rows[0].geometry().bottom(), panel.rows[1].y())
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            self.assertEqual(panel.rows[-1].geometry().bottom() - bar.value(), panel.scroll.viewport().rect().bottom())
            home_height = panel.height()
            panel.set_records(records)
            APP.processEvents()
            view.home.tiles[1].click()
            self.assertEqual(bar.value(), min(panel.rows[-2].y(), bar.maximum()))
            self.assertGreater(bar.value(), 0)
            view.home.tiles[0].click()
            self.assertEqual(bar.value(), 0)
            self.assertEqual(panel.height(), home_height)
            host.resize(2048, 1152)
            APP.processEvents()
            self.assertEqual(len(panel.rows), 8)
            panel.set_records(records[-1:])
            APP.processEvents()
            self.assertLessEqual(panel.rows[0].width(), 336)
            self.assertAlmostEqual(panel.rows[0].geometry().center().x(), panel.scroll.viewport().rect().center().x(), delta=1)
            panel.set_records(records)
            APP.processEvents()
            with patch.object(view, 'prepare_review') as review:
                self.assertIsNone(panel.rows[-1].action)
                QTest.mouseClick(panel.rows[5], Qt.LeftButton)
                self.assertEqual(review.call_args.args[0]['source_id'], '5')
                review.reset_mock()
                QTest.mouseClick(panel.rows[1], Qt.RightButton)
                review.assert_not_called()
                with patch.object(ui.QMessageBox, 'information') as details:
                    QTest.mouseClick(panel.rows[1], Qt.LeftButton)
                    details.assert_not_called()
                review.assert_called_once_with(view.active_sources['1'])
            self.assertEqual(len(view.active_sources), 6)
            view.home.task_button.click()
            self.assertTrue(view.task_panel.isVisible())
            view.home.task_button.click()
            self.assertFalse(view.task_panel.isVisible())
            view.resize(920, 600)
            APP.processEvents()
            self.assertLessEqual(view.minimumSizeHint().width(), 920)
            self.assertLessEqual(view.minimumSizeHint().height(), 600)
        finally:
            view.close()
            host.close()
            host.deleteLater()
            APP.processEvents()

    def test_recent_hover_is_independent_muted_and_cancelled_on_navigation(self):
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QToolTip

        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {}), preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1280, 960)
        host.show()
        home = view.home
        grid, hover = home.assets, home.hover_preview
        viewport = grid.viewport()
        entries = [dict(self.entry, path=str(self.root / f'{i}.mp4'), created_at=100-i) for i in range(18)]
        entries[0] = dict(self.entry, created_at=100)

        def check_no_details(widget):
            point = widget.mapTo(viewport, widget.rect().center())
            item = grid.itemAt(point)
            self.assertIs(item, grid.item(1))
            APP.sendEvent(viewport, QHelpEvent(QEvent.ToolTip, point, viewport.mapToGlobal(point)))
            self.assertNotIn(entries[1]['path'], QToolTip.text())
            self.assertFalse(item.toolTip())
            self.assertFalse(grid.itemWidget(item).toolTip())
            self.assertEqual(item.data(Qt.AccessibleTextRole), grid.itemWidget(item).accessibleName())

        def move(index):
            point = grid.visualItemRect(grid.item(index)).topLeft() + QPoint(36, 30)
            APP.sendEvent(viewport, QMouseEvent(QEvent.MouseMove, point, viewport.mapToGlobal(point),
                                               Qt.NoButton, Qt.NoButton, Qt.NoModifier))

        def wheel(point, pixels):
            APP.sendEvent(viewport, QWheelEvent(point, viewport.mapToGlobal(point), QPoint(0, pixels),
                                               QPoint(), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False))
            APP.processEvents()

        def start(index):
            move(index)
            self.assertTrue(hover.delay.isActive())
            hover.delay.stop()
            hover.start()
            self.assertTrue(hover.session.muted)
            hover.session.duration = 10.
            hover.session.image = QImage(160, 90, QImage.Format_RGB32)
            hover.tick()
            self.assertTrue(hover.isVisible())
            return hover.session

        try:
            home.set_entries(entries, set(), {})
            APP.processEvents()
            home.watch.update_position(1.25, paused=True)
            first, second = (grid.itemWidget(grid.item(i)) for i in (0, 1))
            self.assertGreaterEqual(second.x() - first.geometry().right(), 20)
            self.assertFalse(first.image.kind)
            self.assertTrue(first.file_info.isVisible())
            self.assertEqual(first.file_info.text(), first.stamp)
            self.assertIn('本地视频', first.accessibleName())
            self.addCleanup(QToolTip.hideText)
            check_no_details(second.image)
            with patch.object(hover.pool, 'submit') as submit:
                submit.return_value.done.return_value = False
                move(0)
                move(1)
                APP.sendEvent(viewport, QEvent(QEvent.Leave))
                self.assertFalse(hover.delay.isActive())
                submit.assert_not_called()
                session = start(1)
                self.assertEqual(hover.path, entries[1]['path'])
                self.assertTrue(hover.geometry().contains(hover.controls.geometry()))
                check_no_details(hover.controls)
                self.assertEqual(hover.chat.toolTip(), '无独立弹幕或已压入画面')
                self.assertEqual(hover.heat.toolTip(), '无弹幕热度数据')
                for button in (hover.chat, hover.heat, hover.mute):
                    self.assertLess(hover.slider.geometry().right(), button.x())
                    self.assertEqual(button.geometry().center().y(), hover.slider.geometry().center().y())
                self.assertFalse(hover.chat.isEnabled())
                self.assertFalse(hover.heat.isEnabled())
                self.assertFalse(hover.volume.isVisible())
                p = hover.mute.rect().center()
                APP.sendEvent(hover.mute, QEnterEvent(p, hover.mute.mapTo(host, p), hover.mute.mapToGlobal(p)))
                self.assertTrue(hover.volume.isVisible())
                self.assertEqual(hover.volume.orientation(), Qt.Vertical)
                self.assertTrue(viewport.rect().contains(hover.volume_panel.geometry()))
                self.assertEqual(hover.volume_label.text(), '50')
                self.assertEqual(hover.volume_panel.width(), hover.mute.width())
                self.assertEqual(hover.volume_panel.x(), hover.mute.mapTo(viewport, QPoint()).x())
                QTest.mouseClick(hover.mute, Qt.LeftButton)
                self.assertFalse(session.muted)
                self.assertEqual(hover.mute.kind, 'speaker')
                height = hover.volume.height()
                QTest.mouseClick(hover.volume, Qt.LeftButton, pos=QPoint(13, height - 7))
                self.assertTrue(session.muted)
                self.assertEqual(session.volume, 0)
                self.assertEqual(hover.volume_label.text(), '0')
                QTest.mousePress(hover.volume, Qt.LeftButton, pos=QPoint(13, 7))
                self.assertEqual(hover.volume_label.text(), '100')
                QTest.mouseRelease(hover.volume, Qt.LeftButton, pos=QPoint(13, round(height * .7)))
                self.assertFalse(session.muted)
                self.assertEqual(session.volume, hover.volume.value())
                self.assertEqual(hover.volume_label.text(), str(session.volume))
                self.assertGreater(session.volume, 0)
                self.assertLess(session.volume, 50)
                self.assertEqual(home.watch.volume.value(), 50)
                anchor = hover.geometry().center()
                origin = hover.geometry()
                controls = hover.controls.geometry()
                for pixels in (-18, 18):
                    wheel(anchor, pixels)
                    self.assertIs(hover.session, session)
                    self.assertFalse(session.muted or session.stopped.is_set())
                    self.assertEqual(hover.geometry(), origin.translated(0, -grid.verticalScrollBar().value()))
                    self.assertEqual(hover.controls.geometry(), controls.translated(0, -grid.verticalScrollBar().value()))
                self.assertEqual(submit.call_count, 1)
                slider = hover.slider
                QTest.mousePress(slider, Qt.LeftButton, pos=QPoint(8, 10))
                QTest.mouseMove(slider, slider.rect().center())
                self.assertTrue(session.target[1])
                QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(slider.width()-8, 10))
                self.assertGreater(session.target[0], 9.)
                self.assertFalse(session.target[1])
                self.assertIs(home.watch.entry, entries[0])
                self.assertEqual(home.watch.position, 1.25)
                self.assertEqual(grid.currentRow(), 0)
                QTest.mousePress(slider, Qt.LeftButton, pos=QPoint(8, 10))
                QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(slider.width() + 145, 10))
                self.assertTrue(session.stopped.is_set())
                self.assertFalse(hover.volume_panel.isVisible())
                second_session = start(2)
                self.assertEqual(session.volume, second_session.volume)
                self.assertTrue(second_session.muted)
                wheel(hover.geometry().center(), -hover.height())
                self.assertTrue(second_session.stopped.is_set())
                self.assertFalse(hover.isVisible())
                # A cover that extends below the viewport keeps its toolbar on the
                # real bottom edge. Scrolling it into view must not reload the clip.
                bar = grid.verticalScrollBar()
                index = next(i for i in range(grid.count())
                             if grid.visualItemRect(grid.item(i)).top() > viewport.height())
                lower = grid.itemWidget(grid.item(index)).image
                bar.setValue(bar.value() + lower.mapTo(viewport, lower.rect().bottomLeft()).y()
                             - viewport.height() - 40)
                clipped = start(index)
                self.assertGreater(hover.controls.y(), viewport.rect().bottom())
                self.assertEqual(hover.geometry().bottom() - hover.controls.geometry().bottom(), 4)
                point = QPoint(hover.geometry().center().x(), viewport.height() - 24)
                self.assertTrue(hover.geometry().contains(point))
                wheel(point, -50)
                self.assertIs(hover.session, clipped)
                self.assertTrue(viewport.rect().contains(hover.controls.geometry()))
                self.assertEqual(hover.geometry().bottom() - hover.controls.geometry().bottom(), 4)
                grid.verticalScrollBar().setValue(0)
                third = start(1)
                home.list_button.click()
                self.assertTrue(third.stopped.is_set())
                APP.processEvents()
                self.assertEqual(first.y(), second.y())
                self.assertGreater(second.x(), first.geometry().right())
                for i in range(4):
                    item = grid.item(i)
                    card = grid.itemWidget(item)
                    self.assertEqual(card.x(), (first, second)[i % 2].x())
                    self.assertLess(card.image.geometry().right(), card.title.x())
                check_no_details(second.title)
                fourth = start(1)
                check_no_details(hover.controls)
                check_no_details(second.file_info)
                self.assertEqual(hover.size().toTuple(), (128, 72))
                self.assertEqual(hover.pos(), second.image.mapTo(viewport, QPoint()))
                self.assertTrue(hover.controls.isVisible())
                self.assertGreater(hover.controls.x(), hover.geometry().right())
                wheel(hover.geometry().center(), -10)
                self.assertIs(hover.session, fourth)
                self.assertEqual(hover.controls.pos(), second.list_controls.mapTo(viewport, QPoint()))
                self.assertTrue(second.geometry().contains(hover.controls.geometry()))
                date = second.file_info
                self.assertLess(hover.controls.geometry().right(), date.mapTo(viewport, QPoint()).x())
                self.assertEqual(date.text(), second.stamp)
                home.search.setText('过滤全部')
                self.assertTrue(fourth.stopped.is_set())
                self.assertFalse(hover.controls.isVisible())
                home.search.clear()
                APP.processEvents()
                fifth = start(0)
                view.show_library()
                self.assertTrue(fifth.stopped.is_set())
                self.assertFalse(hover.refresh.isActive())
                full = ui.QListWidgetItem(view.library)
                view.fill_identity(view.library, full, entries[0])
                self.assertIn(entries[0]['path'], full.toolTip())
                self.assertEqual(view.library.itemWidget(full).toolTip(), full.toolTip())
        finally:
            view.close()
            host.close()

    def test_hover_chat_respects_time_offset_and_skips_burned_overlays(self):
        load = sys.modules['ddcut_test_plugin.recent_preview'].read_preview_chat
        path = self.source.with_suffix('.danmaku.json')
        entry = dict(self.entry, danmaku_offset=1.)
        events = [{'text': '同步', 'time': .5}, {'text': '片尾之外', 'time': 3.1}]
        ui.write_json(path, events)
        scene, density = load(entry, (320, 180), 4.)
        self.assertTrue(scene.packets)
        self.assertEqual(density.index(1.), 30)
        self.assertEqual(sum(density), 1.)
        ui.write_json(path, events, video_burned=True)
        burned, counts = load(entry, (320, 180), 4.)
        self.assertIsNone(burned)
        self.assertEqual(counts, density)

    def test_recent_refresh_reuses_cards_and_preserves_the_visible_recording(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {}), preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1280, 800)
        host.show()
        home = view.home
        grid = home.assets
        entries = [dict(path=str(self.root / f'{n}.mp4'), title=f'录像 {n}', created_at=100 - n)
                   for n in range(24)]
        entries[0]['path'] = str(self.source)
        try:
            home.set_entries(entries, set(), {})
            APP.processEvents()
            # Keep the first visible card fixed when later columns wrap to the next row.
            anchor = next(grid.item(i) for i in range(grid.count())
                          if grid.visualItemRect(grid.item(i)).top() > grid.visualItemRect(grid.item(0)).top())
            card = grid.itemWidget(anchor)
            grid.scrollToItem(anchor, grid.ScrollHint.PositionAtTop)
            bar = grid.verticalScrollBar()
            bar.setValue(bar.value() + 17)
            offset = bar.value()
            top = grid.visualItemRect(anchor).top()
            self.assertGreater(offset, 0)
            self.assertIs(grid.currentItem(), grid.item(0))
            with patch.object(sys.modules['ddcut_test_plugin.home_dashboard'], 'MediaCard', wraps=ui.MediaCard) as create:
                home.set_entries(entries, set(), {})
                create.assert_not_called()
                entries[0]['duration'] = 12
                home.set_entries(entries, set(), {})
                self.assertEqual(create.call_count, 1)
                self.assertEqual(grid.itemWidget(grid.item(0)).image.duration, '00:00:12')
                self.assertIs(grid.itemWidget(anchor), card)
                self.assertEqual(bar.value(), offset)
                entries.append(dict(path=str(self.root / 'new.mp4'), title='新录像', created_at=110))
                home.set_entries(entries, set(), {})
                self.assertEqual(create.call_count, 2)
                self.assertEqual(grid.count(), 24)
                self.assertEqual(grid.currentItem().data(Qt.UserRole), str(self.source))
                self.assertEqual(grid.visualItemRect(anchor).top(), top)
                entries[12]['created_at'] = 111
                home.set_entries(entries, set(), {})
                self.assertEqual(grid.item(0).data(Qt.UserRole), entries[12]['path'])
                self.assertIs(grid.itemWidget(anchor), card)
                self.assertEqual(grid.visualItemRect(anchor).top(), top)
        finally:
            view.close()
            host.close()

    def test_completed_scan_updates_home_before_building_the_library_cards(self):
        host = QMainWindow()
        plugin = module.DDCutReplay()
        plugin.context = SimpleNamespace(window=host)
        plugin.hub = self.hub
        plugin.service = SimpleNamespace(sources=lambda: [], options=lambda: {})
        plugin.preview_server = SimpleNamespace(source_url=str)
        view = plugin.workspace = ui.Workspace(plugin)
        try:
            wait_job(self.hub.submit('扫描录像', 'scan', lambda job: [self.entry]))
            plugin.poll()
            self.assertEqual(view.home.assets.count(), 1)
            self.assertEqual(view.library.count(), 0)
            view.browse_library('archive')
            self.assertEqual(view.library.item(0).data(Qt.UserRole), self.entry['path'])
        finally:
            view.close()
            host.close()

    def test_home_calendar_selects_without_navigating_and_activates_full_review(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {}), preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1280, 960)
        host.show()
        home = view.home
        panel = home.calendar_panel
        calendar = panel.calendar
        latest = datetime(2026, 11, 29, 15)
        recent = [dict(self.entry, path=str(self.root / f'recent-{i}.mp4'), created_at=latest.timestamp() - i * 60)
                  for i in range(24)]
        earlier = dict(self.entry, created_at=datetime(2026, 11, 27, 23, 59).timestamp(), duration=120)
        try:
            home.set_entries([earlier, *recent], set(), {})
            home.list_button.click()
            home.search_toggle.click()
            home.search.setText('recent-')
            APP.processEvents()
            bar = home.assets.verticalScrollBar()
            bar.setValue(bar.maximum())
            position = bar.value()
            self.assertGreater(position, 0)
            self.assertEqual(home.assets.count(), 24)
            self.assertEqual(home.calendar.kind, 'calendar')
            home.calendar.click()
            APP.processEvents()
            self.assertTrue(panel.isVisible())
            self.assertTrue(home.calendar.isChecked())
            self.assertEqual(panel.date.date().toPython(), latest.date())
            self.assertEqual(len(calendar.entries), 24)
            self.assertFalse(panel.open_button.isEnabled())
            panel.span.setValue('12')
            self.assertEqual(calendar.hours, 12)
            before = calendar.bounds()
            panel.previous.click()
            self.assertEqual(calendar.bounds()[0], before[0] - 6 * 3600)
            panel.next.click()
            self.assertEqual(calendar.bounds(), before)
            panel.span.setValue('24')
            panel.date.setDate(panel.date.date().addDays(-1))
            APP.processEvents()
            self.assertEqual(calendar.entries, [earlier])
            calendar.grab()
            hit = calendar.hits[0][0].center().toPoint()
            with patch.object(view, 'load_entry') as load:
                QTest.mouseClick(calendar, Qt.LeftButton, pos=hit)
                load.assert_not_called()
                self.assertTrue(panel.open_button.isEnabled())
                self.assertEqual(calendar.selected_paths, {earlier['path']})
                self.assertIs(view.library_review.currentWidget(), home)
                self.assertFalse(view.library_tools.calendar_toggle.isChecked())
                QTest.keyClick(panel, Qt.Key_Escape)
                self.assertFalse(panel.isVisible())
                self.assertFalse(home.calendar.isChecked())
                self.assertEqual(home.search.text(), 'recent-')
                self.assertEqual(bar.value(), position)
                home.calendar.click()
                calendar.grab()
                QTest.mouseDClick(calendar, Qt.LeftButton, pos=hit)
                self.assertFalse(panel.isVisible())
                load.assert_called_once_with(earlier)
                home.calendar.click()
                home.set_entries(recent, set(), {})
                self.assertFalse(calendar.entries)
                self.assertFalse(panel.open_button.isEnabled())
                panel.close_button.click()
                self.assertFalse(panel.isVisible())
            host.resize(390, 960)
            APP.processEvents()
            home.calendar.click()
            APP.processEvents()
            self.assertLessEqual(panel.width(), home.width())
            for button in panel.span.buttons.values():
                width = button.width() - 2 * panel.span.item_padding
                self.assertEqual(button.fontMetrics().elidedText(button.text(), Qt.ElideRight, width), button.text())
            view.show_library()
            self.assertFalse(panel.isVisible())
        finally:
            host.close()
            view.close()

    def test_home_recent_cards_overview_navigation_and_resume_fallback(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        entries = []
        created = time.time() - 100
        for index in range(5):
            path = self.root / f'recording-{index}.mp4'
            shutil.copyfile(self.source, path)
            entries.append({**self.entry, 'path': str(path), 'title': f'录制 {index}', 'created_at': created + index})
        entries[4]['recording_origin'] = 'host'
        missing = {**entries[-1], 'path': str(self.root / 'missing.mp4'), 'title': '缺失录像', 'created_at': created + 8}
        clip = {**entries[-1], 'path': str(self.source), 'kind': 'clip', 'created_at': created + 9}
        self.hub.entries[:] = [clip, *entries, missing]
        self.hub.preferences['last_home_review'] = {'path': entries[0]['path'], 'position': 2}
        self.hub.save()
        reopened = media.TaskHub(self.hub.root)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=reopened,
            independent_window_enabled=lambda: False,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'directory': str(self.root)}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(2048, 1152)
        host.show()
        try:
            APP.processEvents()
            home = view.home
            view.library_tools.request_stats()
            view.library_tools.future.result(timeout=10)
            view.library_tools.tick()
            self.assertEqual(home.assets.count(), 6)
            self.assertEqual([home.assets.itemWidget(home.assets.item(i)).title.text() for i in range(3)],
                             ['缺失录像', '录制 4', '录制 3'])
            self.assertGreater(home.assets.itemWidget(home.assets.item(0)).image.height(), 100)
            self.assertEqual(home.archive.toolTip(), '全部录像 6 项')
            self.assertEqual(home.disk_bar.value(), home.tiles[2].progress.value())
            self.assertEqual(home.tiles[5].value.text(), '1 项')
            self.assertNotEqual(home.tiles[2].value.text(), '—')
            self.assertNotEqual(home.tiles[3].value.text(), '—')
            self.assertEqual(home.watch.entry['path'], entries[0]['path'])
            self.assertEqual(home.watch.position, 0)
            self.assertFalse(home.watch.ready)
            self.assertIsNone(home.watch.preview.core)
            self.assertEqual(home.watch.surface.currentWidget(), home.watch.placeholder)
            self.assertIn('进入预览', home.watch.full.text())
            labels = {control.accessibleName() for control in home.watch.findChildren(QPushButton)}
            self.assertNotIn('回看详情与隐藏选项', labels)
            self.assertNotIn('隐藏快捷回看', labels)
            with patch.object(view, 'load_entry') as load:
                QTest.mouseClick(home.watch.full, Qt.LeftButton)
                load.assert_called_once_with(home.watch.entry, start=home.watch.position, paused=True)
            for control in (home.watch.play, home.watch.mute, home.watch.marks,
                            home.watch.in_point, home.watch.out_point, home.watch.chat, home.watch.heat):
                self.assertEqual(control.text(), '')
                self.assertTrue(control.accessibleName())
            height_before = home.assets.height()
            view.set_home_watch_visible(False)
            APP.processEvents()
            self.assertFalse(home.watch.isVisible())
            self.assertTrue(home.show_watch.isVisible())
            self.assertEqual(home.assets.max_columns, 5)
            self.assertGreater(home.assets.height(), height_before)
            first = home.assets.item(0)
            home.list_button.click()
            APP.processEvents()
            self.assertEqual(home.assets.itemWidget(first).image.size().toTuple(), (128, 72))
            self.assertTrue(home.list_button.isChecked())
            home.grid_button.click()
            APP.processEvents()
            self.assertGreater(home.assets.itemWidget(first).image.height(), 100)
            self.assertIs(home.assets.item(0), first)
            self.assertFalse(reopened.preferences['home_watch_visible'])
            with patch.object(view, 'load_entry') as load:
                QTest.mouseClick(home.shortcuts.buttons[0], Qt.LeftButton)
                load.assert_called_once_with(home.watch.entry, start=home.watch.position, paused=True)
            self.assertFalse(home.watch.isVisible())
            for width in (2048, 620, 460, 390, 2048):
                host.resize(width, 1152)
                APP.processEvents()
                self.assertTrue(home.calendar.isVisible())
                fixed = (home.assets, home.activities, home.search_toggle, home.calendar,
                         home.grid_button, home.list_button)
                before = [widget.geometry() for widget in fixed]
                home.search_toggle.click()
                APP.processEvents()
                self.assertTrue(home.filters.isVisible())
                self.assertIs(host.focusWidget(), home.search)
                self.assertEqual([widget.geometry() for widget in fixed], before)
                self.assertEqual(home.horizontalScrollBar().maximum(), 0)
                center = home.search.mapTo(home.dashboard, home.search.rect().center())
                self.assertAlmostEqual(center.y(), home.search_toggle.geometry().center().y(), delta=1)
                gap = home.search_toggle.x() - home.search.mapTo(home.dashboard, home.search.rect().topRight()).x()
                self.assertTrue(0 < gap <= 16)
                self.assertTrue(80 <= home.search.width() <= 300, home.search.width())
                self.assertTrue(home.kind.isVisible())
                self.assertTrue(home.calendar.isVisible())
                home.search_toggle.click()
                APP.processEvents()
                self.assertEqual([widget.geometry() for widget in fixed], before)
            home.search_toggle.click()
            QTest.keyClicks(home.search, 'recording-4')
            self.assertEqual(home.search.text(), 'recording-4')
            home.kind.setCurrentIndex(home.kind.findData('original'))
            self.assertEqual(sum(not home.assets.item(i).isHidden() for i in range(home.assets.count())), 1)
            home.kind.setCurrentIndex(home.kind.findData('replay'))
            self.assertTrue(home.empty.isVisible())
            home.search_toggle.click()
            self.assertFalse(home.filters.isVisible())
            self.assertEqual(home.search.text(), '')
            self.assertEqual(home.kind.currentIndex(), 0)
            home.search_toggle.click()
            home.show_watch.click()
            self.assertTrue(home.watch.isVisible())
            self.assertTrue(reopened.preferences['home_watch_visible'])
            home.plugin_settings.click()
            settings = view.findChild(QDialog, 'replayPluginSettings')
            self.assertTrue(settings.isVisible())
            self.assertIs(settings.pane_thumbnail.layout_model, view.review_layout)
            self.assertIsInstance(settings.visible, ToggleSwitch)
            self.assertIsInstance(settings.super_chat, ToggleSwitch)
            self.assertIsInstance(settings, SettingsWindow)
            self.assertEqual(settings.windowModality(), Qt.NonModal)
            self.assertEqual(settings.navigation.currentItem().text(), '总览')
            self.assertEqual(settings.subnavigation.count(), 1)
            self.assertEqual(settings.subnavigation.currentItem().text(), '快捷回看')
            self.assertTrue(settings.placement.isVisible())
            self.assertTrue(settings.volume.isVisible())
            self.assertTrue(settings.directory.isVisible())
            self.assertFalse(settings.navigation_island.isVisible())
            self.assertEqual(len(settings.directory.pages), 9)
            self.assertEqual(settings.window_header.breadcrumb.text(), '插件设置')
            settings.resize(760, 610)
            APP.processEvents()
            self.assertEqual(settings.window_header.breadcrumb.text(), '插件设置  ›  总览  ›  快捷回看')
            settings.navigation.setCurrentRow(3)
            self.assertEqual(settings.subnavigation.currentItem().text(), '独立窗口')
            QTest.keyClick(settings.subnavigation, Qt.Key_Down)
            self.assertEqual(settings.subnavigation.currentItem().text(), '外观')
            self.assertEqual(settings.window_header.breadcrumb.text(), '插件设置  ›  通用  ›  外观')
            self.assertTrue(settings.material.isVisible())
            self.assertFalse(settings.placement.isVisible())
            card = settings.material.parentWidget()
            self.assertEqual(card.objectName(), 'SettingsSection')
            self.assertEqual(card.layout().itemAt(0).widget().objectName(), 'SettingsSectionTitle')
            settings.material.setCurrentIndex(settings.material.findData('glass'))
            settings.opacity.setValue(44)
            self.assertEqual(reopened.preferences['home_material'], 'glass')
            self.assertEqual(reopened.preferences['home_glass_opacity'], 44)
            settings.navigation.setCurrentRow(1)
            settings.move(settings.screen().availableGeometry().topLeft() + QPoint(150, 80))
            self.assertEqual(settings.navigation.width(), settings.navigation.COMPACT_WIDTH)
            island = settings.navigation_island
            self.assertTrue(island.isWindow() and island.isVisible())
            self.assertIs(settings.navigation.window(), island)
            self.assertIs(settings.subnavigation.window(), settings)
            self.assertLess(island.geometry().right(), settings.subnavigation.mapToGlobal(QPoint()).x())
            self.assertTrue(settings.mask().isEmpty())
            settings.navigation.setCurrentRow(2)
            self.assertEqual(settings.navigation.currentItem().text(), '创作')
            self.assertEqual([settings.subnavigation.item(row).text() for row in range(3)],
                             ['素材预览', '剪辑工程', '封面制作'])
            settings.navigation.setCurrentRow(1)
            self.assertEqual(settings.subnavigation.currentRow(), 0)
            rail = settings.navigation
            motion_module = sys.modules['ddcut_test_plugin.settings_navigation']
            with patch.object(motion_module, 'motion_enabled', return_value=True):
                rail.set_expanded(True, animate=True)
                rail._expand.setCurrentTime(rail._expand.duration() // 2)
                self.assertLess(rail.COMPACT_WIDTH, rail.width())
                self.assertLess(rail.width(), rail.EXPANDED_WIDTH)
                current = rail.expansion
                rail.set_expanded(False, animate=True)
                self.assertAlmostEqual(rail.expansion, current)
                rail._expand.setCurrentTime(rail._expand.duration())
                self.assertEqual(rail.width(), rail.COMPACT_WIDTH)
            with patch.object(motion_module, 'motion_enabled', return_value=False):
                panel = settings.geometry()
                rail.set_expanded(True, animate=True)
                self.assertEqual(rail.width(), rail.EXPANDED_WIDTH)
                self.assertGreater(island.geometry().right(), settings.subnavigation.mapToGlobal(QPoint()).x())
                self.assertEqual(settings.geometry(), panel)
                rail.set_expanded(False, animate=True)
                self.assertEqual(island.width(), rail.COMPACT_WIDTH + 17)
            settings.move(settings.pos() + QPoint(20, 16))
            self.assertAlmostEqual(island.geometry().center().y(), settings.geometry().center().y(), delta=2)
            settings.super_chat.setChecked(False)
            self.assertFalse(reopened.preferences['home_sc_enabled'])
            settings.volume.setValue(63)
            self.assertEqual(home.watch.volume.value(), 63)
            self.assertEqual(reopened.preferences['home_volume'], 63)
            settings.window_header.close_button.click()
            self.assertFalse(settings.isVisible())
            self.assertFalse(island.isVisible())
            view.select_home_entry(missing)
            self.assertEqual(home.watch.placeholder.text(), '无法读取录像')
            view.refresh_home()
            if args.screenshots:
                host.grab().save(str(args.screenshots / 'ddcut-dashboard-2048.png'))
            for control, category, expected in [(home.archive, 'archive', 6), (home.tiles[5], 'clip', 1)]:
                control.click()
                self.assertIs(view.library_review.currentWidget(), view.listing)
                self.assertEqual(view.category.value(), category)
                self.assertEqual(view.library.count(), expected)
                self.assertFalse(view.library_tools.calendar_toggle.isChecked())
                view.show_home()
            Path(entries[0]['path']).unlink()
            view.refresh_home()
            self.assertEqual(home.watch.entry['path'], entries[-1]['path'])
            self.assertEqual(home.watch.play.accessibleName(), '播放')
            host.resize(860, 650)
            APP.processEvents()
            self.assertEqual(home.horizontalScrollBar().maximum(), 0)
            self.assertGreater(home.assets.verticalScrollBar().maximum(), 0)
            self.assertGreaterEqual(home.assets.width(), home.watch.width())
        finally:
            view.close()
            host.close()
            reopened.close()

    def test_current_export_uses_visible_endpoints_and_preserves_saved_ranges(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': FFMPEG}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        try:
            events = [dict(kind='danmaku', time=stamp, text=text) for stamp, text in
                      ((.5, '已保存选区内'), (2, '当前入出点内'))]
            sidecar = self.source.with_suffix('.danmaku.json')
            sidecar.write_text(json.dumps(events), encoding='utf-8')
            self.entry['danmaku_path'] = str(sidecar)
            with patch.object(ui.Preview, 'load'):
                view.review(self.entry)
            view.set_review_point(0, .25)
            view.set_review_point(1, 1.25)
            self.assertTrue(view.cut_export.generate.isEnabled())
            view.new_range_button.click()
            view.inpoint.setValue(1.75)
            view.outpoint.setValue(3.25)
            view.ranges_all.click()
            self.assertEqual((view.inpoint.value(), view.outpoint.value()), (1.75, 3.25))
            self.assertFalse(view.current['ranges'][0]['enabled'])
            view.range_list.item(0).setCheckState(Qt.Checked)
            self.assertTrue(view.ranges_all.isChecked())
            self.assertEqual(view.current['selection'], [.25, 1.25])
            view.mode.setCurrentIndex(view.mode.findData('precise'))
            target = self.root / 'current-draft.mp4'
            self.assertEqual(view.cut_export.summary.text(), '00:00:01.750 → 00:00:03.250')
            with patch.object(ui.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
                QTimer.singleShot(0, view.cut_export.generate.click)
                view.export_button.click()
            job = wait_job(next(item for item in self.hub.jobs if item.kind == 'export'))
            self.assertEqual(job.state, 'done', job.message)
            self.assertEqual((job.result['requested_start'], job.result['requested_end']), (1.75, 3.25))
            self.assertAlmostEqual(job.result['actual_duration'], 1.5, delta=.1)
            self.assertEqual(view.current['ranges'], [{'start': .25, 'end': 1.25, 'enabled': True}])
            view.chat_model.events = events
            view.chat_scope.setCurrentIndex(view.chat_scope.findData('selection'))
            chat_target = self.root / 'selected-chat.json'
            with patch.object(ui.QFileDialog, 'getSaveFileName', return_value=(str(chat_target), '')):
                view.export_chat('json')
            chat = json.loads(chat_target.read_text(encoding='utf-8'))
            self.assertEqual([(row['time'], row['text']) for row in chat], [(.25, '当前入出点内')])
            view.outpoint.setValue(1)
            self.assertFalse(view.cut_export.generate.isEnabled())
            view.export_scope.setCurrentIndex(view.export_scope.findData('merge'))
            self.assertTrue(view.cut_export.generate.isEnabled())
        finally:
            view.close()
            host.close()
            host.deleteLater()
            APP.processEvents()

    def test_review_keeps_material_search_and_ranges_between_switches(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        first = {**self.entry, 'title': '第一段录像', 'ranges': [{'start': .5, 'end': 1.5, 'enabled': True}],
                 'segments': [dict(duration=4)]}
        other = {**self.entry, 'path': str(self.root/'second.m3u8'), 'title': '第二段录像',
                 'segments': [dict(duration=4)]}
        for entry, (width, height) in ((first, (48, 96)), (other, (160, 56))):
            image = QImage(width, height, QImage.Format_RGB32)
            image.fill(Qt.cyan)
            path = self.root / f'cover-{width}.png'
            self.assertTrue(image.save(str(path)))
            entry['cover_path'] = str(path)
        first.update(room={'uname': '本地主播'}, avatar_path=first['cover_path'])
        generated = {**other, 'path': str(self.root/'generated.mp4'), 'title': '已导出成品', 'kind': 'clip'}
        current = {**other, 'path': str(self.root/'active.m3u8'), 'title': '正在录制'}
        source = dict(source_id='live', session_id='active', state='recording', room={'uname': '当前主播'},
                      created_at=time.time())
        self.hub.add_entry(first)
        self.hub.add_entry(other)
        self.hub.add_entry(generated)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            independent_window_enabled=lambda: False,
            service=SimpleNamespace(sources=lambda: [source], options=lambda: {},
                                    live_recording=lambda *_: current),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        try:
            self.assertEqual(view.library.count(), 2)
            view.category.setValue('clip')
            self.assertEqual(view.library.count(), 1)
            self.assertEqual(view.library.item(0).data(Qt.UserRole), generated['path'])
            view.category.setValue('archive')
            with patch.object(ui.Preview, 'load') as load:
                view.review(first)
                APP.processEvents()
                assets = view.review_assets
                self.assertTrue(assets.isVisible() and view.review_player.isVisible() and view.inspector.isVisible())
                self.assertGreaterEqual(assets.width(), assets.minimumWidth())
                cards = [assets.list.itemWidget(assets.list.item(index)) for index in range(assets.list.count())]
                self.assertEqual({(card.thumbnail.width(), card.thumbnail.height()) for card in cards}, {(72, 41)})
                for card in cards:
                    self.assertAlmostEqual(card.thumbnail.x(), card.layout().contentsRect().left(), delta=1)
                    self.assertGreater(card.title.mapTo(card, QPoint()).x(), card.thumbnail.geometry().right())
                    self.assertGreater(card.title.width(), 0)
                    self.assertGreater(card.kind.y(), card.thumbnail.geometry().bottom())
                    self.assertGreater(card.recorded_at.y(), card.title.geometry().bottom())
                    self.assertEqual(card.recorded_at.x(), card.title.x())
                card = assets.list.itemWidget(assets.list.currentItem())
                self.assertTrue(card.property('active') and card.avatar.isVisible())
                self.assertEqual(card.author_name.text(), '本地主播')
                self.assertGreater(card.avatar.mapTo(card, QPoint()).y(),
                                   card.title.mapTo(card, card.title.rect().bottomLeft()).y())
                self.assertGreater(card.title.font().pixelSize(), card.author_name.font().pixelSize())
                self.assertEqual(card.recorded_at.text(), datetime.fromtimestamp(first['created_at']).strftime('%m-%d %H:%M'))
                self.assertGreater(assets.kind.y(), assets.category.geometry().bottom())
                self.assertFalse(card.avatar.pixmap().isNull())
                self.assertFalse(view.review_avatar.pixmap().isNull())
                self.assertEqual(view.review_date.text(), datetime.fromtimestamp(first['created_at']).strftime('%Y-%m-%d %H:%M:%S'))
                for label in (view.review_avatar, view.review_author, view.review_date):
                    self.assertAlmostEqual(label.geometry().center().y(), view.review_title.geometry().center().y(), delta=2)
                self.assertTrue(view.status.isHidden())
                playback = view.review_playback
                self.assertIs(playback.parentWidget(), view.review_layout.widget(1))
                self.assertLess(playback.y(), view.timeline.y())
                self.assertIs(view.review_mark.parentWidget(), playback.annotations)
                self.assertIs(view.review_zoom_fit.parentWidget(), playback.zoom)
                self.assertIs(view.play_button.parentWidget(), playback.controls)
                self.assertIs(view.mute_button.parentWidget(), playback.audio)
                self.assertIs(view.review_volume.parentWidget(), playback.audio)
                self.assertIs(view.playback_rate.parentWidget(), playback.speed)

                def center_x(widget):
                    return widget.mapToGlobal(widget.rect().center()).x()

                QTest.qWait(20)
                self.assertAlmostEqual(center_x(view.play_button), center_x(view.review_screen), delta=1)
                self.assertLess(center_x(view.review_skip_back), center_x(view.play_button))
                self.assertGreater(center_x(view.review_skip_forward), center_x(view.play_button))
                self.assertEqual(playback.overlays.geometry().right(), playback.rect().right())
                rate = view.playback_rate
                self.assertEqual(rate.rate(), 1)
                QTest.mouseClick(rate, Qt.LeftButton, pos=QPoint(rate.width() - rate.PADDING, 10))
                self.assertEqual(rate.rate(), 5)
                one = rate.PADDING + round((rate.width() - 2 * rate.PADDING) / rate.maximum())
                QTest.mouseClick(rate, Qt.LeftButton, pos=QPoint(one, 10))
                self.assertEqual(rate.rate(), 1)
                with (patch.dict(view.current, {'duration': 40}), patch.object(view, 'loaded_duration', 40),
                      patch.object(view.preview, 'seek') as seek):
                    view.timeline.set_duration(40)
                    view.show_review_position(0)
                    step = view.review_skip_forward
                    self.assertEqual(step.size(), view.play_button.size())
                    QTest.mousePress(step, Qt.LeftButton)
                    QTest.qWait(650)
                    QTest.mouseRelease(step, Qt.LeftButton)
                    targets = [call.args[0] for call in seek.call_args_list]
                    self.assertGreaterEqual(len(targets), 3)
                    self.assertEqual(targets, list(range(5, 5 * (len(targets) + 1), 5)))
                    view.review_skip_back.click()
                    seek.assert_called_with(targets[-1] - 5)
                view.timeline.set_duration(first['duration'])
                view.show_review_position(0)
                self.assertIs(view.review_chat.parentWidget(), playback.overlays)
                self.assertIs(view.review_chat_settings.parentWidget(), playback.overlays)
                self.assertGreater(view.review_chat_settings.x(), view.review_chat.geometry().right())
                self.assertGreaterEqual(view.playback_rate.width(), 170)
                view.review_zoom_out.click()
                self.assertEqual(view.zoom_label.text(), '0.5×')
                self.assertTrue(all(not control.text() for control in
                                    (view.review_zoom_out, view.review_zoom_in, view.review_zoom_fit)))
                self.assertFalse(view.review_zoom_out.isEnabled())
                view.review_zoom_fit.click()
                self.assertEqual(view.timeline.zoom, 1)
                self.assertEqual(view.review_back.accessibleName(), '返回总览')
                self.assertIs(view.review_back.parentWidget(), assets)
                self.assertTrue(view.inspector.isAncestorOf(view.review_tasks))
                self.assertTrue(view.inspector.isAncestorOf(view.review_settings))
                view.timeline.setFocus()
                with patch.object(view.preview, 'position', return_value=.5):
                    QTest.keyClick(view.timeline, Qt.Key_M)
                    QTest.keyClick(view.timeline, Qt.Key_I)
                with patch.object(view.preview, 'position', return_value=1.5):
                    QTest.keyClick(view.timeline, Qt.Key_O)
                self.assertEqual(view.current['markers'][-1]['time'], .5)
                self.assertEqual((view.inpoint.value(), view.outpoint.value()), (.5, 1.5))
                marker_count = len(view.current['markers'])
                view.tools.setCurrentIndex(1)
                view.chat_search.setFocus()
                QTest.keyClicks(view.chat_search, 'mio')
                self.assertEqual(view.chat_search.text(), 'mio')
                self.assertEqual(len(view.current['markers']), marker_count)
                self.assertEqual((view.inpoint.value(), view.outpoint.value()), (.5, 1.5))
                view.chat_search.clear()
                view.tools.setCurrentIndex(0)
                view.timeline.select_annotation(marker=len(view.current['markers']) - 1)
                view.review_clear.click()
                view.select_range(view.current['selected_range'])
                QTest.mouseClick(view.review_chat_settings, Qt.LeftButton)
                APP.processEvents()
                self.assertTrue(view.review_chat_popup.isVisible())
                self.assertIsNone(view.findChild(QDialog, 'replayPluginSettings'))
                popup = view.review_chat_popup.controls.controls
                popup['review_chat_size'][0].setValue(54)
                popup['review_chat_speed'][0].setValue(150)
                view.review_chat_popup.sc_toggle.click()
                self.assertFalse(self.hub.preferences['review_sc_enabled'])
                self.assertFalse(view.preview.super_chats.enabled)
                self.assertTrue(self.hub.preferences.get('highlight_sc_enabled', True))
                view.review_chat_popup.more_settings.trigger()
                APP.processEvents()
                self.assertFalse(view.review_chat_popup.isVisible())
                settings = view.findChild(QDialog, 'replayPluginSettings')
                self.assertTrue(settings.isVisible())
                self.assertEqual(settings.navigation.currentItem().text(), '创作')
                self.assertEqual(settings.subnavigation.currentItem().text(), '素材预览')
                self.assertEqual(settings.windowModality(), Qt.NonModal)
                page = settings.settings_pages.currentWidget()
                self.assertGreater(page.verticalScrollBar().value(), 0)
                self.assertTrue(page.viewport().rect().contains(settings.preview_chat_heading.mapTo(page.viewport(), QPoint())))
                self.assertTrue(settings.review_super_chat.isVisible())
                self.assertFalse(settings.review_super_chat.isChecked())
                renderer = view.preview.chat
                controls = settings.preview_chat_sliders.controls
                self.assertEqual(controls['review_chat_size'][0].value(), 54)
                self.assertEqual(controls['review_chat_speed'][0].value(), 150)
                controls['review_chat_area'][0].setValue(33)
                self.assertEqual(popup['review_chat_area'][0].value(), 33)
                self.assertEqual((renderer.font_size, renderer.speed, renderer.area), (54, 1.5, .33))
                self.assertEqual((view.material_chat_option('chat_size'), view.material_chat_option('chat_speed')), (36, 1))
                settings.sc_weight.setChecked(False)
                self.assertFalse(settings.sc_scores['highlight_sc_amount'].isEnabled())
                self.assertFalse(self.hub.preferences['highlight_sc_enabled'])
                settings.review_super_chat.setChecked(True)
                self.assertTrue(self.hub.preferences['review_sc_enabled'])
                self.assertTrue(view.review_chat_popup.sc_toggle.isChecked())
                self.assertFalse(hasattr(view, 'review_sc'))
                settings.navigation.setCurrentRow(3)
                settings.subnavigation.setCurrentRow(2)
                self.assertEqual(settings.subnavigation.currentItem().text(), '快捷键')
                shortcuts = settings.settings_pages.currentWidget()
                zoom = shortcuts.wheel_edits['zoom']
                pan = shortcuts.wheel_edits['pan']
                self.assertTrue(zoom.isVisible())
                self.assertEqual(zoom.objectName(), shortcuts.edits['mark'].objectName())
                self.assertEqual(zoom.width(), shortcuts.edits['mark'].width())
                zoom.setFocus()
                QTest.keyClick(zoom, Qt.Key_Shift)
                self.assertEqual(pan.text(), 'Alt + 滚轮')
                self.assertEqual(self.hub.preferences['review_timeline_wheel'], {'zoom': 'Shift', 'pan': 'Alt'})
                QTest.keyClick(zoom, Qt.Key_Delete)
                self.assertEqual(zoom.text(), '')
                self.assertEqual(view.timeline.wheel_modifier('zoom'), '')
                next(button for button in shortcuts.findChildren(QPushButton)
                     if button.accessibleName() == '恢复时间轴的时间轴缩放快捷键').click()
                self.assertEqual(zoom.text(), 'Alt + 滚轮')
                self.assertEqual(pan.text(), '')
                stored = json.loads(self.hub.state_file.read_text(encoding='utf-8'))['preferences']
                self.assertEqual(stored['review_timeline_wheel'], {'zoom': 'Alt', 'pan': ''})
                view.home.plugin_settings.click()
                self.assertEqual(view.findChildren(QDialog, 'replayPluginSettings'), [settings])
                QTest.mouseClick(view.review_settings, Qt.LeftButton)
                self.assertEqual(settings.subnavigation.currentItem().text(), '素材预览')
                self.assertEqual(settings.settings_pages.currentWidget().verticalScrollBar().value(), 0)
                layout = view.review_layout
                APP.processEvents()
                self.assertEqual(settings.settings_pages.currentWidget().horizontalScrollBar().maximum(), 0)
                self.assertNotIn('布局预设', [label.text() for label in settings.findChildren(ui.QLabel)])
                self.assertEqual(settings.material_chat['danmaku_offset'].parentWidget().objectName(), 'CompactStepper')
                self.assertEqual(settings.heat_threshold.parentWidget().objectName(), 'CompactStepper')
                self.assertGreater(settings.heat_keywords.width(), settings.heat_threshold.parentWidget().width())
                settings.heat_keywords.setText('好看,高能')
                settings.heat_keywords.editingFinished.emit()
                self.assertEqual(view.current['heat_keywords'], '好看,高能')
                if args.screenshots:
                    settings.grab().save(str(args.screenshots / 'ddcut-settings-material-preview.png'))
                self.assertEqual(layout.upper.indexOf(assets), 0)
                settings.settings_pages.currentWidget().ensureWidgetVisible(settings.pane_thumbnail)
                APP.processEvents()
                thumbnail = settings.pane_thumbnail
                self.assertTrue(thumbnail.isVisible())

                def drag(source, target):
                    start = thumbnail.pane_bounds()[source].center().toPoint()
                    finish = thumbnail.pane_bounds()[target].center().toPoint()
                    QTest.mousePress(thumbnail, Qt.LeftButton, pos=start)
                    QTest.mouseMove(thumbnail, finish)
                    QTest.mouseRelease(thumbnail, Qt.LeftButton, pos=finish)

                drag('inspector', 'materials')
                self.assertEqual(layout.upper.indexOf(view.inspector), 0)
                drag('materials', 'player')
                self.assertEqual(layout.order(), ('inspector', 'materials', 'player'))
                self.assertEqual(layout.upper.indexOf(view.review_player), 2)
                QTest.qWait(20)
                self.assertAlmostEqual(center_x(view.play_button), center_x(view.review_screen), delta=1)
                self.assertEqual(playback.overlays.geometry().right(), playback.rect().right())
                self.assertEqual(layout.prefs['review_layout']['standard']['order'], list(layout.order()))
                bottom = thumbnail.rect().bottomLeft()
                start = thumbnail.pane_bounds()['inspector'].center().toPoint()
                QTest.mousePress(thumbnail, Qt.LeftButton, pos=start)
                QTest.mouseMove(thumbnail, bottom)
                QTest.mouseRelease(thumbnail, Qt.LeftButton, pos=bottom)
                self.assertEqual(layout.order(), ('inspector', 'materials', 'player'))
                QTest.keyClick(thumbnail, Qt.Key_Right, Qt.ControlModifier)
                QTest.keyClick(thumbnail, Qt.Key_Right, Qt.ControlModifier)
                self.assertEqual(layout.order(), ('materials', 'player', 'inspector'))
                if args.screenshots:
                    settings.grab().save(str(args.screenshots / 'ddcut-settings-pane-order.png'))
                settings.settings_pages.currentWidget().verticalScrollBar().setValue(0)
                previous_width = assets.width()
                host.resize(1920, 900)
                APP.processEvents()
                self.assertGreater(assets.width(), previous_width)
                self.assertIs(assets.parentWidget(), layout.upper)
                self.assertEqual(layout.widget(1).width(), layout.width())
                self.assertLess(assets.mapTo(layout, assets.rect().bottomLeft()).y(), layout.widget(1).y())
                before = layout.upper.sizes()
                layout.upper.moveSplitter(before[0]+35, 1)
                self.assertGreater(layout.upper.sizes()[0], before[0])
                QTest.qWait(20)
                self.assertAlmostEqual(center_x(view.play_button), center_x(view.review_screen), delta=1)
                layout.moveSplitter(layout.sizes()[0]-35, 1)
                self.assertIn('bottom', view.hub.preferences['review_layout']['standard'])
                self.assertEqual(view.hub.preferences['review_layout']['preset'], 'standard')
                settings.navigation.setCurrentRow(3)
                settings.subnavigation.setCurrentRow(2)
                settings.settings_pages.currentWidget().edits['mark'].setKeySequence(QKeySequence('J'))
                settings.accept()
                host.activateWindow()
                view.timeline.setFocus()
                APP.processEvents()
                marker_count = len(view.current['markers'])
                with patch.object(view.preview, 'position', return_value=2.5):
                    QTest.keyClick(view.timeline, Qt.Key_M)
                    self.assertEqual(len(view.current['markers']), marker_count)
                    QTest.keyClick(view.timeline, Qt.Key_J)
                self.assertEqual(len(view.current['markers']), marker_count + 1)
                for key, minimize, name in (('materials', assets.minimize, '素材列表'),
                                            ('inspector', view.inspector_minimize, '片段检查器')):
                    pane = layout.widgets[key]
                    QTest.mouseClick(minimize, Qt.LeftButton)
                    APP.processEvents()
                    restore = view.review_restore[key]
                    self.assertTrue(pane.isHidden() and restore.isVisible())
                    self.assertIsInstance(restore, NavigationButton)
                    self.assertEqual((restore.text(), restore.accessibleName(), restore.toolTip()),
                                     ('', '展开' + name, '展开' + name))
                    self.assertIs(restore.parentWidget(), view.review_player)
                    action = view.review_back if key == 'materials' else view.review_tasks
                    self.assertTrue(view.review_player.isAncestorOf(action) and action.isVisible())
                    if key == 'materials':
                        self.assertLess(restore.geometry().right(), view.review_title.x())
                    else:
                        self.assertGreater(restore.x(), view.review_folder.geometry().right())
                    self.assertEqual(layout.upper.sizes()[layout.upper.indexOf(pane)], 0)
                    QTest.mouseClick(restore, Qt.LeftButton)
                    self.assertTrue(pane.isVisible() and restore.isHidden())
                self.assertNotEqual(view.review_restore['materials'].kind, view.review_restore['inspector'].kind)
                self.assertEqual(assets.list.currentItem().data(Qt.UserRole), first['path'])
                self.assertEqual(assets.list.count(), 2)
                view.open_review_material('archive', generated['path'])
                self.assertEqual(view.current['path'], first['path'])
                assets.search.setText('第二段')
                self.assertEqual(sum(not assets.list.item(i).isHidden() for i in range(assets.list.count())), 2)
                self.assertEqual(view.search.text(), '')

                def choose(identity):
                    item = next(assets.list.item(i) for i in range(assets.list.count())
                                if assets.list.item(i).data(Qt.UserRole) == identity)
                    assets.list.scrollToItem(item)
                    APP.processEvents()
                    QTest.mouseClick(assets.list.viewport(), Qt.LeftButton, pos=assets.list.visualItemRect(item).center())

                choose(other['path'])
                self.assertEqual(view.current['path'], other['path'])
                self.assertEqual(assets.list.currentItem().data(Qt.UserRole), other['path'])
                self.assertEqual(assets.search.text(), '第二段')
                assets.search.clear()
                choose(first['path'])
                self.assertEqual(view.current['selection'], [.5, 1.5])
                self.assertEqual(len(view.current['ranges']), 1)
                assets.category.setValue('live')
                self.assertFalse(assets.kind.isEnabled())
                choose('live')
                self.assertEqual(view.live_source, ('live', 'active'))
                self.assertEqual(assets.list.currentItem().data(Qt.UserRole), 'live')

                view.resize(600, 540)  # Embedded width after the host's own sidebar.
                APP.processEvents()
                self.assertFalse(assets.isVisible())
                QTest.mouseClick(view.review_restore['materials'], Qt.LeftButton)
                self.assertTrue(assets.isVisible() and view.review_player.isHidden())
                self.assertIs(view.review_restore['inspector'].parentWidget(), assets)
                self.assertTrue(assets.isAncestorOf(view.review_tasks) and view.review_tasks.isVisible())
                self.assertIs(view.review_playback.parentWidget(), layout.widget(1))
                self.assertTrue(view.review_playback.isVisible())
                assets.category.setValue('archive')
                choose(first['path'])
                self.assertFalse(assets.isVisible())
                self.assertTrue(view.review_player.isVisible())
                self.assertIs(view.review_playback.parentWidget(), layout.widget(1))
                host.resize(920, 600)
                QTest.qWait(20)
                self.assertAlmostEqual(center_x(view.play_button), center_x(view.review_screen), delta=1)
                groups = (playback.clock, playback.audio, playback.controls, playback.speed,
                          playback.annotations, playback.zoom, playback.overlays)
                for i, group in enumerate(groups):
                    self.assertTrue(playback.rect().contains(group.geometry()))
                    self.assertFalse(any(group.geometry().intersects(other.geometry()) for other in groups[i + 1:]))
                self.assertEqual(view.current['path'], first['path'])
                view.review(generated)
                self.assertIsNone(assets.list.currentItem())
                self.assertEqual(assets.list.count(), 2)
                self.assertEqual(load.call_count, 6)
        finally:
            view.close()
            host.close()
            host.deleteLater()
            APP.processEvents()

    def test_grid_reflows_and_activated_item_opens_inline_without_refresh_reload(self):
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        cover = media.thumbnail(media.Job('cover', 'test'), FFMPEG, self.source, self.root / 'covers')
        for index in range(6):
            path = self.root / f'local-{index}.mp4'
            shutil.copy2(self.source, path)
            self.hub.add_entry({**self.entry, 'path': str(path), 'cover_path': cover,
                'avatar_path': cover, 'kind': 'recording', 'title': f'本地录像 {index + 1}',
                'room': {'platform': 'bilibili', 'room_id': 'offline', 'uname': '测试主播',
                         'title': f'直播标题{index + 1}'}})
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=self.hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': FFMPEG}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        view.show_library()
        host.resize(1500, 900)
        view.category.setValue('archive')
        host.show()
        try:
            for mode in ('dark', 'light'):
                ui.theme.apply(mode)
                host.setStyleSheet(ui.theme.qss())
                APP.processEvents()
                rectangles = [view.library.visualItemRect(view.library.item(i)) for i in range(6)]
                self.assertEqual(len({r.x() for r in rectangles}), 5)
                self.assertLessEqual(max(r.right() for r in rectangles), view.library.viewport().width())
                card = view.library.itemWidget(view.library.item(0))
                self.assertFalse(card.image.pixmap().isNull())
                self.assertEqual(card.image.kind, '本地视频')
                if args.screenshots:
                    host.grab().save(str(args.screenshots / f'ddcut-grid-{mode}.png'))
            folder_action = next(action for action in card.actions.findChildren(QPushButton)
                                 if action.accessibleName() == '打开所在位置')
            with patch.object(view, 'open_folder') as open_folder:
                QTest.mouseClick(folder_action, Qt.LeftButton)
                self.assertEqual(open_folder.call_args.args[0], view.library.item(0).data(Qt.UserRole))
            with patch.object(ui.Preview, 'load') as load:
                previous_jobs = len(self.hub.jobs)
                QTest.mouseClick(view.library.viewport(), Qt.LeftButton, pos=rectangles[0].center())
                self.assertEqual(len(self.hub.jobs), previous_jobs)
                self.assertTrue(view.folder_button.isEnabled())
                self.assertTrue(view.library_tools.manage_button.isEnabled())
                with patch.object(ui.QDesktopServices, 'openUrl') as open_url:
                    view.folder_button.click()
                    self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), self.root)
                QTest.keyClick(view.library, Qt.Key_Return)
                wait_job(self.hub.jobs[-1])
                info = self.hub.jobs[-1].result
                self.hub.add_entry(info)
                view.review(info)
                APP.processEvents()
                self.assertFalse(view.review_panel.isHidden())
                self.assertEqual(load.call_count, 1)
                view.refresh_library()
                APP.processEvents()
                self.assertEqual(load.call_count, 1)
                self.assertTrue(view.listing.isHidden())
                self.assertTrue(view.filters.isHidden())
                self.assertTrue(view.inspector.isVisible())
                self.assertEqual(view.review_back.accessibleName(), '返回素材库')
                self.assertTrue(view.review_library_button.isVisible())
                self.assertGreater(view.preview.width(), view.review_panel.width() * .5)
                self.assertLess(view.timeline.heat_track().bottom(), view.timeline.track().top())
                self.assertLess(view.timeline.track().bottom(), view.timeline.audio_track().top())
                self.assertTrue(view.timeline.track().contains(view.timeline.range_track()))
                self.assertTrue(view.rect().contains(view.export_button.mapTo(view, view.export_button.rect().bottomRight())))
                width = view.preview.width()
                view.inspector_minimize.click()
                APP.processEvents()
                self.assertGreater(view.preview.width(), width)
                view.review_restore['inspector'].click()
                APP.processEvents()
                self.assertEqual(load.call_count, 1)
                if args.screenshots:
                    host.grab().save(str(args.screenshots / 'ddcut-grid-inline.png'))
            view.review_back.click()
            self.assertIs(view.library_review.currentWidget(), view.listing)
            self.assertEqual(view.category.value(), 'archive')
            self.assertTrue(view.library.currentItem().isSelected())
            host.resize(920, 600)
            APP.processEvents()
            self.assertLessEqual(view.minimumSizeHint().width(), 920)
            self.assertEqual(view.library.horizontalScrollBar().maximum(), 0)
            scroll = view.library.verticalScrollBar()
            scroll.setValue(scroll.maximum())
            previous = scroll.value()
            self.assertGreater(previous, 0)
            view.refresh_library()
            APP.processEvents()
            self.assertEqual(scroll.value(), previous)
            # A bare '4' also matches every .mp4 suffix under token-based search.
            view.search.setText('直播标题4')
            APP.processEvents()
            visible = [view.library.item(i) for i in range(6) if not view.library.item(i).isHidden()]
            self.assertEqual(len(visible), 1)
        finally:
            view.close()
            host.close()
            host.deleteLater()
            APP.processEvents()

    def test_moved_recording_uses_discovered_file_instead_of_old_sidecar_path(self):
        folder = self.root / 'replays'
        folder.mkdir()
        moved = folder / '回放.mkv'
        moved.write_bytes(b'relocated')
        moved.with_suffix('.mkv.recording.json').write_text(json.dumps({
            'path': str(self.source), 'title': '移动的回放',
            'cover_path': str(self.source.with_suffix('.cover_path.png'))}), encoding='utf-8')
        cover = moved.with_suffix('.cover_path.png')
        cover.write_bytes(b'cover')
        entries = media.scan_directory(media.Job('scan', 'scan'), self.root)
        entry = next(row for row in entries if row['title'] == '移动的回放')
        self.assertEqual(Path(entry['path']), moved)
        self.assertEqual(Path(entry['cover_path']), cover)
        from ddcut_test_plugin.library_data import deletion_plan, delete_files
        plans = deletion_plan([entry], entries)
        delete_files(media.Job('delete', 'test'), plans)
        self.assertFalse(moved.exists())
        self.assertTrue(self.source.is_file())

    def test_scan_classifies_legacy_files_without_treating_hls_segments_as_recordings(self):
        replays = self.root / 'replays'
        replays.mkdir()
        shutil.copy2(self.source, replays / 'legacy.ts')
        archive = self.root / 'DDCut_Replay' / 'archive'
        archive.mkdir(parents=True)
        (archive / 'part-00001.ts').write_bytes(b'internal segment')
        playlist = archive / 'playlist.m3u8'
        playlist.write_text('#EXTM3U', encoding='utf-8')
        (archive / 'recording.json').write_text(json.dumps({'path': str(playlist),
            'title': 'archive', 'created_at': 1, 'recording': True, 'kind': 'recording',
            'index_format': 'hls'}), encoding='utf-8')
        entries = media.scan_directory(media.Job('scan', 'test'), self.root)
        labels = {Path(entry['path']).name: ui.media_type(entry) for entry in entries}
        self.assertEqual(labels[self.source.name], '本地视频')
        sidecar = self.source.with_suffix(self.source.suffix + '.recording.json')
        sidecar.write_text(json.dumps({'kind': 'recording', 'room': {'uname': '测试'}, 'ended_at': 10}), encoding='utf-8')
        verified = next(row for row in media.scan_directory(media.Job('scan', 'test'), self.root)
                        if row['path'] == str(self.source))
        self.assertEqual(ui.media_type(verified), '原版录像')
        self.assertEqual(labels['legacy.ts'], '即时重放')
        self.assertEqual(labels['playlist.m3u8'], '切片素材')
        self.assertNotIn('part-00001.ts', labels)
        self.assertEqual(ui.media_type({'path': str(replays / 'old.ts')}), '即时重放')
        self.assertEqual(ui.media_type({'path': 'import.ts'}), '本地视频')

    def test_workspace_layout_close_reopen_and_unload(self):
        host = QMainWindow()
        host.recorder = SimpleNamespace(exports=[])
        host.setStyleSheet(ui.theme.qss())
        data = {'source_id': '1', 'session_id': 'offline',
                'room': {'uname': '本地测试房间', 'room_id': 'offline'},
                'state': 'recording', 'created_at': time.time() - 120}
        service = SimpleNamespace(api_version=1, sources=lambda: [data], options=lambda: {'directory': str(self.root), 'ffmpeg': FFMPEG},
                                  close=lambda: None, open_settings=lambda: None)
        manager = PluginManager(plugins_dir=str(self.root / 'plugins'), enabled=[])
        manager.window = host
        context = PluginContext(manager, 'ddcut_replay')
        context._recording = service
        plugin = module.DDCutReplay()
        with patch.object(module.config, 'data_root', return_value=str(self.root)), patch.object(ui.Preview, 'load'):
            plugin.on_load(context)
            self.assertTrue(plugin.toolbar.actions())
            # Avoid activation in tests; no desktop focus is requested.
            view = ui.Workspace(plugin)
            plugin.workspace = view
            plugin.hub.add_entry(self.entry)
            host.setAttribute(Qt.WA_DontShowOnScreen)
            host.resize(1180, 760)
            host.setCentralWidget(view)
            host.show()
            view.show()
            self.assertEqual(view.tabs.count(), 1)
            self.assertEqual(view.tabs.currentWidget(), view.library_page)
            self.assertEqual(view.category.value(), 'archive')
            self.assertEqual(len(view.recording_panel.rows), 1)
            view.refresh_library()
            self.assertEqual(view.library.count(), 1)
            view.search.setText('不存在的录像')
            self.assertTrue(view.library.item(0).isHidden())
            view.search.clear()
            self.assertFalse(view.library.item(0).isHidden())
            view.category.setValue('clip')
            self.assertEqual(view.library.count(), 0)
            view.review(plugin.hub.entries[0])
            view.open_recording_task('1', 'stale-session')
            self.assertIn('录制任务已变化', view.status.text())
            with patch.object(ui.Preview, 'load', side_effect=RuntimeError('无法初始化本地播放器')):
                view.review(plugin.hub.entries[0])
            self.assertEqual(view.status.text(), '无法初始化本地播放器')
            self.assertTrue(view.review_project.isEnabled())
            with patch.object(view, 'start_project_from_ranges') as create:
                view.review_project.click()
                create.assert_called_once_with([{'start': 0, 'end': view.current['duration']}])
            self.assertFalse(view.current['ranges'])
            with patch.object(view, '_open_project_document', side_effect=ImportError('missing module')), \
                    patch.object(ui.QMessageBox, 'warning') as warning:
                view.open_project_document(None)
                warning.assert_called_once_with(view, '打开剪辑工程失败', 'missing module')
                self.assertIn('missing module', view.status.text())
            view.inpoint.setValue(1)
            self.assertFalse(view.new_range_button.isEnabled())
            self.assertFalse(view.current['ranges'])
            self.assertFalse(view.range_empty.isHidden())
            self.assertTrue(view.range_list.isHidden())
            self.assertFalse(view.remove_range_button.isEnabled())
            self.assertIn('出点必须晚于入点', view.selection_label.text())
            view.outpoint.lineEdit().selectAll()
            QTest.keyClicks(view.outpoint.lineEdit(), '00:00:02.500')
            self.assertEqual(view.outpoint.value(), 2.5)
            self.assertTrue(view.cut_export.generate.isEnabled())
            self.assertTrue(view.new_range_button.isEnabled())
            with patch.object(view.preview, 'position', return_value=0):
                view.new_range_button.click()
            self.assertEqual(view.current['ranges'], [{'start': 1, 'end': 2.5, 'enabled': True}])
            self.assertTrue(view.range_empty.isHidden())
            self.assertFalse(view.range_list.isHidden())
            self.assertTrue(view.remove_range_button.isEnabled())
            self.assertFalse(view.move_range_up.isEnabled())
            self.assertFalse(view.move_range_down.isEnabled())
            self.assertIn('1/1 段', view.range_summary.text())
            self.assertTrue(view.cut_export.generate.isEnabled())
            self.assertTrue(view.review_project.isEnabled())
            with patch.object(view, 'start_project_from_ranges') as create:
                QTest.mouseClick(view.review_project, Qt.LeftButton)
                create.assert_called_once_with([{'start': 1, 'end': 2.5, 'enabled': True}])
            view.inpoint.setValue(3)
            self.assertFalse(view.cut_export.generate.isEnabled())
            self.assertFalse(view.new_range_button.isEnabled())
            self.assertFalse(view.apply_range_button.isEnabled())
            self.assertEqual(view.current['selection'], [1, 2.5])
            view.set_selection(1, 2.5)
            self.assertEqual((view.timeline.start, view.timeline.end), (1, 2.5))
            view.inpoint.lineEdit().setText('00:00:00.500')
            view.inpoint.interpretText()
            self.assertEqual(view.inpoint.value(), .5)
            view.timeline.set_zoom(2)
            self.assertGreater(view.timeline_scroll.maximum(), 0)
            view.timeline_scroll.setValue(500)
            self.assertEqual(view.timeline.view_start, .5)
            view.timeline.set_zoom(1)
            with patch.object(ui.QInputDialog, 'getText', return_value=('精彩点', True)):
                view.add_marker()
            self.assertEqual(view.current['markers'][0]['title'], '精彩点')
            self.assertEqual(view.timeline.markers[0]['title'], '精彩点')
            # Export opens options without replacing the review workspace.
            target = self.root / 'ui-export.mp4'
            view.mode.setCurrentIndex(1)
            view.set_selection(.5, 2)
            with patch.object(ui.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
                QTimer.singleShot(0, view.cut_export.generate.click)
                view.export_button.click()
            self.assertTrue(view.task_panel.isHidden())
            self.assertEqual(view.tabs.currentWidget(), view.review_page)
            wait_job(plugin.hub.jobs[-1])
            plugin.poll()
            self.assertTrue(target.is_file())
            with patch.object(view, 'open_folder') as open_folder:
                view.status_action.click()
                open_folder.assert_called_once_with(str(target))
            self.assertAlmostEqual(plugin.hub.jobs[-1].result['actual_duration'], 1.5, delta=.1)
            view.category.setValue('clip')
            self.assertEqual(view.library.count(), 1)
            self.assertEqual(view.library.item(0).data(Qt.UserRole), str(target))
            view.tabs.setCurrentWidget(view.library_page)
            self.assertTrue(view.task_panel.isHidden())
            view.toggle_tasks(False)
            self.assertTrue(view.task_panel.isHidden())
            view.tabs.setCurrentWidget(view.review_page)
            gate = threading.Event()
            background = plugin.hub.submit('窗口关闭后继续', 'test', lambda job: gate.wait(3))
            for size in [(1180, 760), (920, 600)]:
                host.resize(*size)
                APP.processEvents()
                self.assertLessEqual(view.width(), size[0])
                self.assertLessEqual(view.minimumSizeHint().width(), size[0])
                self.assertLessEqual(view.minimumSizeHint().height(), size[1])
                view.toggle_tasks(True)
                APP.processEvents()
                self.assertLessEqual(view.minimumSizeHint().width(), size[0])
                view.toggle_tasks(False)
                self.assertEqual(view.tools.isHidden(), view.inspector.isHidden())
                if not view.inspector.isHidden():
                    for action in (view.export_button, view.review_project):
                        self.assertTrue(action.isVisible())
                        self.assertTrue(view.rect().contains(action.mapTo(view, action.rect().bottomRight())))
                    self.assertGreater(view.review_project.width(), view.export_button.width())
            # Selection handles must update the time inputs using mouse drags.
            view.set_selection(.5, 2)
            timeline = view.timeline
            range_y = round(timeline.range_track().center().y())
            QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(.5)), range_y))
            QTest.mouseMove(timeline, QPoint(round(timeline.x_for(1)), range_y))
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(1)), range_y))
            self.assertAlmostEqual(view.inpoint.value(), 1, delta=.03)
            seeks = []
            timeline.seekRequested.connect(seeks.append)
            QTest.mouseClick(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(1)), 20))
            self.assertAlmostEqual(seeks[-1], 1, delta=.03)
            self.assertAlmostEqual(view.current['selection'][0], 1, delta=.03)
            if args.screenshots:
                args.screenshots.mkdir(parents=True, exist_ok=True)
                view.resize(1180, 760)
                view.setWindowTitle('DDCut Replay · 原生界面（本地测试数据）')
                for dark in (False, True):
                    ui.theme.apply('dark' if dark else 'light')
                    host.setStyleSheet(ui.theme.qss())
                    APP.processEvents()
                    theme = 'dark' if dark else 'light'
                    view.grab().save(str(args.screenshots / f'ddcut-review-{theme}.png'))
                    view.toggle_tasks(True)
                    APP.processEvents()
                    view.grab().save(str(args.screenshots / f'ddcut-tasks-{theme}.png'))
                    view.toggle_tasks(False)
                    view.tabs.setCurrentWidget(view.library_page)
                    APP.processEvents()
                    view.grab().save(str(args.screenshots / f'ddcut-library-{theme}.png'))
                    view.tabs.setCurrentWidget(view.review_page)
            view.close()
            APP.processEvents()
            self.assertIsNone(view.preview.core)
            self.assertFalse(plugin.hub.closed)
            self.assertFalse(background.cancel.is_set())
            gate.set()
            wait_job(background)
            self.assertEqual(background.state, 'done')
            view.show()
            plugin.on_unload()
            self.assertTrue(plugin.hub.closed)
            self.assertIsNone(plugin.toolbar)
            APP.processEvents()
        host.close()


if __name__ == '__main__':
    if not FFMPEG:
        raise SystemExit('FFmpeg is required for real local-media verification')
    unittest.main(argv=[sys.argv[0], *remainder])
