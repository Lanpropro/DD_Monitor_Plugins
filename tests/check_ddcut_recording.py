"""Real local growing recordings: host controls, indexes, seeking and export.

No real account, stream URL or installed plugin is loaded. A local file is read
at real-time speed only to verify functionality; this is not a performance test.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--format', choices=('ts', 'mp4', 'mkv', 'av1'))
args, remainder = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ['PATH'] = str(args.host.resolve()) + os.pathsep + os.environ['PATH']
os.environ['DDM_NO_SAVE'] = '1'
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QWidget
from ddm import motion
from ddm.app_shortcuts import AppShortcuts
from ddm.plugins import PluginContext, PluginManager
from ddm.recording import RecordingManager, RecordingSession, input_args
from ddm.capture_control import CaptureControl
from ddm.widgets import Tile as LiveTile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ddcut_recording_test', ROOT / 'plugins/DDCut_Replay/plugin.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
media = sys.modules[spec.name + '.media']
ui = sys.modules[spec.name + '.workspace']
markers = sys.modules[spec.name + '.live_markers']
keyboard = sys.modules[spec.name + '.shortcut_bindings']
APP = QApplication.instance() or QApplication([])
FFMPEG = shutil.which('ffmpeg')


def wait_for(condition, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if condition():
            return
        time.sleep(.025)
    raise AssertionError('Timed out waiting for a real media result')


class Tile:
    room = {'uname': "本地,录制'甲", 'room_id': 'offline', 'live': True}
    stream_headers = {}
    stream_codec = 'avc'

    def __init__(self, source):
        self.stream_url = str(source)

    def isVisible(self):
        return True


class RecordingTests(unittest.TestCase):
    def test_growing_timeline_seek_export_and_unload_preserve_recording(self):
        with tempfile.TemporaryDirectory(prefix='ddcut-growing-') as temp:
            root = Path(temp)
            source = root / 'local.mp4'
            subprocess.run([FFMPEG, '-y', '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30',
                '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '24',
                '-c:v', 'libx264', '-threads', '1', '-g', '30', '-c:a', 'aac', str(source)],
                check=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            video_only = root / 'video-only.mp4'
            subprocess.run([FFMPEG, '-y', '-hide_banner', '-loglevel', 'error', '-i', str(source),
                '-c:v', 'copy', '-an', str(video_only)], check=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            av1 = root / 'av1.mp4'
            if args.format in (None, 'av1'):
                subprocess.run([FFMPEG, '-y', '-hide_banner', '-loglevel', 'error',
                    '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10', '-t', '18',
                    '-c:v', 'libaom-av1', '-cpu-used', '8', '-threads', '2', '-g', '10', str(av1)],
                    check=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            for fmt in ([args.format] if args.format else ('ts', 'mp4', 'mkv', 'av1')):
                with self.subTest(format=fmt):
                    tile = Tile(av1 if fmt == 'av1' else video_only if fmt == 'ts' else source)
                    if fmt == 'av1':
                        tile.stream_codec = 'av1'
                    host = QMainWindow()
                    host.show()
                    host.settings = {'recording_dir': str(root / fmt), 'recording_format': 'mp4' if fmt == 'av1' else fmt,
                                     'recording_codec': 'copy', 'recording_lock_quality': False,
                                     'recording_replay_enabled': False, 'ffmpeg_path': FFMPEG}
                    host.wall = SimpleNamespace(tiles=[tile])
                    host.recorder = RecordingManager(host.settings)
                    host.capture_control = CaptureControl(host)
                    host._pending_capture = {}
                    host._recording_enabled = lambda: True
                    host._start_capture = host.capture_control.start_capture
                    host._fullscreen_tile = None
                    host.shortcuts = {}
                    manager = PluginManager(plugins_dir=str(root / 'no-plugins'), enabled=[])
                    manager.window = host
                    context = PluginContext(manager, 'ddcut_replay')
                    plugin = module.DDCutReplay()
                    live = LiveTile(tile.room)
                    other = LiveTile({**tile.room, 'platform': 'other'})
                    host._tile_under_cursor = lambda: live
                    shortcuts = AppShortcuts(host)
                    APP.installEventFilter(shortcuts)
                    for grid_tile in (live, other):
                        grid_tile.resize(900, 350)
                        grid_tile.show()
                        manager.attach_tile(grid_tile)
                    with patch.object(module.config, 'data_root', return_value=str(root / fmt)), \
                         patch('ddm.recording.input_args', side_effect=lambda url, headers: ['-re', *input_args(url, headers)]):
                        plugin.on_load(context)
                        plugin.set_recording_settings_takeover(True)
                        plugin.set_capture_mode('clip')
                        try:
                            panel = plugin.create_recording_settings_panel(host)
                            mark = next(widget for widget in live.findChildren(QWidget)
                                        if widget.property('ddcutLiveMarker'))
                            other_mark = next(widget for widget in other.findChildren(QWidget)
                                              if widget.property('ddcutLiveMarker'))
                            self.assertFalse(panel.live_markers.isChecked())
                            self.assertTrue(mark.isHidden())
                            # This is the same control method wired to the main
                            # window's original tile recording signal.
                            host.capture_control.toggle_recording(tile)
                            session = host.recorder.sessions[tile]
                            self.assertIsInstance(session, module.ReplayRecordingSession)
                            wait_for(lambda: (session.update_review() or session.review_info()) is not None)
                            first = context.recording.live_recording(str(id(tile)), session.session_id)
                            self.assertEqual(first['format'], 'fmp4' if fmt == 'av1' else 'ts')
                            self.assertEqual(first['index_format'], 'hls')
                            self.assertEqual(session.settings['recording_codec'], 'copy')
                            live_text = Path(first['path']).read_text(encoding='utf-8')
                            self.assertIn('#EXT-X-PLAYLIST-TYPE:EVENT', live_text)
                            self.assertNotIn('#EXT-X-ENDLIST', live_text)
                            self.assertIsNone(session.process.poll())
                            self.assertTrue(all(Path(p['path']).is_file() and not p['path'].endswith('.tmp') for p in first['segments']))
                            self.assertTrue(mark.isHidden())
                            panel.live_markers.setChecked(True)
                            self.assertTrue(mark.isVisible())
                            self.assertTrue(other_mark.isHidden())
                            bar = live.bottom.layout()
                            self.assertEqual(mark.objectName(), 'TileCtrl')
                            self.assertEqual(mark.size(), live.danmaku_settings_button.size())
                            group = mark.parentWidget().parentWidget()
                            self.assertEqual(bar.indexOf(group), bar.indexOf(live.danmaku_settings_button) + 1)
                            self.assertEqual(bar.indexOf(group), bar.indexOf(live.recording_button) - 1)
                            self.assertIn(group, live.bottom.contrast_groups[1])
                            APP.setActiveWindow(live)
                            with patch.object(plugin.live_marker_controls, 'notify') as notify, patch(
                                    spec.name + '.recorder.write_marker_times', side_effect=OSError('offline fixture')):
                                QTest.mouseClick(mark, Qt.LeftButton)
                                notify.assert_called_once()
                                self.assertEqual(notify.call_args.kwargs['kind'], 'warning')
                                self.assertIsNone(mark.confirmation)
                            with patch.object(mark, 'show_feedback', wraps=mark.show_feedback) as feedback:
                                QTest.mouseClick(mark, Qt.LeftButton)
                                confirmation = mark.confirmation
                                self.assertTrue(confirmation.isVisible())
                                QTest.keyClick(live, Qt.Key_P)
                                repeat = QKeyEvent(QEvent.KeyPress, Qt.Key_P, Qt.NoModifier, 'p', True)
                                APP.sendEvent(live, repeat)
                                self.assertEqual(feedback.call_count, 2)
                                self.assertIs(mark.confirmation, confirmation)
                                editor = QLineEdit(live)
                                editor.show()
                                editor.setFocus()
                                QTest.keyClick(editor, Qt.Key_P)
                                self.assertEqual(editor.text(), 'p')
                                self.assertEqual(feedback.call_count, 2)
                                editor.hide()
                                bindings = keyboard.ShortcutBindings(plugin.hub.preferences, plugin.hub.save)
                                bindings.set_sequence('live_mark', QKeySequence('K'))
                                QTest.keyClick(live, Qt.Key_P)
                                QTest.keyClick(live, Qt.Key_M)
                                self.assertEqual(feedback.call_count, 2)
                                QTest.keyClick(live, Qt.Key_K)
                                self.assertEqual(feedback.call_count, 3)
                            raw_marks = Path(first['path']).with_name('live-markers.json')
                            self.assertEqual(len(json.loads(raw_marks.read_text(encoding='utf-8'))), 3)
                            panel.live_markers.setChecked(False)
                            self.assertTrue(mark.isHidden())
                            self.assertFalse(confirmation.isVisible())
                            panel.live_markers.setChecked(True)
                            self.assertTrue(json.loads(plugin.hub.state_file.read_text(encoding='utf-8'))
                                            ['preferences']['live_recording_markers'])
                            if fmt == 'av1':
                                self.assertIn('#EXT-X-MAP:', live_text)
                                self.assertTrue(all(Path(p['init']).is_file() for p in first['segments']))

                            def null_preview(view, path):
                                view.stop()
                                import mpv
                                view.core = mpv.MPV(vo='null', ao='null', mute=True, keep_open=True, **ui.preview_options(path),
                                    log_handler=lambda level, prefix, text: print(prefix, text) if level in ('error', 'fatal', 'warn') else None)
                                view.core.play(view.source_url(path))

                            with patch.object(ui.Preview, 'load', null_preview):
                                view = plugin.workspace = ui.Workspace(plugin)
                                view.show()
                                view.open_current_recording()
                                try:
                                    wait_for(lambda: view.preview.position() > .1)
                                except AssertionError as error:
                                    raise AssertionError(dict(status=view.status.text(),sources=len(view.sources_data),
                                        page=view.library_review.indexOf(view.library_review.currentWidget()),
                                        core=bool(view.preview.core),path=(view.current or {}).get('path'))) from error
                                original_core = view.preview.core
                                self.assertTrue(view.preview.core.mute)
                                view.preview.core.pause = True
                                wait_for(lambda: (session.update_review() or session.review_info())['duration'] > first['duration'] + 1)
                                view.refresh_live()
                                self.assertGreater(view.timeline.duration, first['duration'])
                                self.assertEqual(len(view.timeline.markers), 3)
                                view.seek_live_edge()
                                wait_for(lambda: view.preview.position() > first['duration'] - .5)
                                self.assertIs(view.preview.core, original_core)
                                self.assertGreater(view.preview.position(), first['duration'] - .5)
                                self.assertTrue(view.preview.core.pause)
                                self.assertTrue(view.preview.core.mute)
                                selected = dict(view.current)
                                end = selected['duration'] - .25
                                start = end - 1.5
                                target = root / f'{fmt}-clip.mp4'
                                job = plugin.hub.submit('growing-export', 'export', media.export_clip,
                                    FFMPEG, selected, start, end, 'precise', target, root / 'work')
                                wait_for(lambda: job.future.done())
                                self.assertEqual(job.state, 'done', job.message)
                                self.assertAlmostEqual(job.result['actual_duration'], 1.5, delta=.16)
                                if fmt == 'ts':
                                    first_clip = plugin.hub.submit('video-only-start', 'export', media.export_clip,
                                        FFMPEG, selected, .5, 2, 'precise', root / 'first-clip.mp4', root / 'work')
                                    wait_for(lambda: first_clip.future.done())
                                    self.assertEqual(first_clip.state, 'done', first_clip.message)
                                    self.assertAlmostEqual(first_clip.result['actual_duration'], 1.5, delta=.1)
                                self.assertIsNone(session.process.poll())
                                host.settings['recording_replay_enabled'] = True
                                self.assertFalse(host.recorder.save_replay(tile))
                                self.assertFalse(list((root / fmt / 'replays').glob('*')))
                                if fmt == 'av1':
                                    snapshot = context.recording.snapshot(str(id(tile)), session.session_id)
                                    snap_job = plugin.hub.submit('HLS snapshot', 'snapshot', media.prepare_snapshot,
                                        FFMPEG, snapshot, root / 'snapshot', root / 'work')
                                    wait_for(lambda: snap_job.future.done())
                                    self.assertEqual(snap_job.state, 'done', snap_job.message)
                                    context.recording.release(snapshot['lease'])
                                view.close()
                                self.assertFalse(session.stopping)
                                if fmt in ('ts', 'av1'):
                                    old_path = view.current['path']
                                    session.settings['recording_segment_minutes'] = 1
                                    session.output_started_at = time.monotonic() - 61
                                    host.recorder._poll()
                                    wait_for(lambda: session.chunk >= 2 and not session.rotating)
                                    wait_for(lambda: session.review_info() is not None)
                                    self.assertNotEqual(session.review_info()['path'], old_path)
                                    view.refresh_live()
                                    self.assertIsNone(view.live_source)
                                    self.assertEqual(view.current['path'], old_path)
                                    self.assertTrue(json.loads(Path(old_path).with_name('recording.json').read_text(encoding='utf-8'))['complete'])
                                    self.assertEqual(len(view.timeline.markers), 3)
                                    plugin.poll()
                                    self.assertEqual(len(view.timeline.markers), 3)
                                    self.assertFalse(host.recorder.save_replay(tile))
                                    self.assertFalse(list((root / fmt / 'replays').glob('*')))
                            plugin.on_unload()
                            self.assertIs(host.recorder.session_factory, RecordingSession)
                            self.assertFalse(session.stopping)
                            if fmt == 'mp4':
                                # Simulate FFmpeg waiting on blocked input and never consuming q.
                                process = session.process
                                with patch('ddm.recording.STOP_TIMEOUT_SECONDS', 0), patch.object(
                                        host.recorder, '_end_process'):
                                    host.capture_control.toggle_recording(tile)
                                    host.recorder._poll()
                                self.assertNotEqual(process.wait(timeout=5), 0)
                            else:
                                host.capture_control.toggle_recording(tile)
                            wait_for(lambda: tile not in host.recorder.sessions)
                            saved = json.loads(Path(first['path']).with_name('recording.json').read_text(encoding='utf-8'))
                            self.assertTrue(saved['complete'])
                            vod_text = Path(first['path']).read_text(encoding='utf-8')
                            self.assertIn('#EXT-X-PLAYLIST-TYPE:VOD', vod_text)
                            self.assertIn('#EXT-X-ENDLIST', vod_text)
                            self.assertGreater(saved['duration'], first['duration'])
                            self.assertTrue(all(Path(p['path']).is_file() for p in saved['segments']))
                            recorded = saved['recorded_markers']
                            self.assertEqual([mark['title'] for mark in recorded],
                                             ['直播标记 1', '直播标记 2', '直播标记 3'])
                            for mark in recorded:
                                self.assertGreater(mark['time'], 0)
                                self.assertLessEqual(mark['time'], saved['duration'])
                            scanned = media.scan_directory(media.Job('scan', 'scan'), root / fmt)
                            entry = next(item for item in scanned if item['path'] == first['path'])
                            self.assertEqual(entry['recorded_markers'], recorded)
                        finally:
                            APP.removeEventFilter(shortcuts)
                            host.recorder.shutdown()
                            if plugin.timer and plugin.timer.isActive():
                                plugin.on_unload()
                            for grid_tile in (live, other):
                                manager.detach_tile(grid_tile)
                                grid_tile.close()
                                grid_tile.deleteLater()
                            host.close()

    def test_confirmation_position_retrigger_and_reduced_motion(self):
        from ddcut_recording_test.live_marker_control import LiveMarkerButton

        button = LiveMarkerButton()
        button.move(220, 150)
        button.show()
        APP.processEvents()
        try:
            with patch.object(motion, 'enabled', return_value=True):
                button.show_feedback()
                badge = button.confirmation
                self.assertTrue(badge.isVisible())
                self.assertTrue(badge.windowFlags() & Qt.WindowTransparentForInput)
                top = button.mapToGlobal(QPoint())
                pin = button.mapToGlobal(QPoint(button.width() // 2, button.height() // 2))
                self.assertEqual(badge.mapToGlobal(badge.badge_center().toPoint()), pin)
                popup_position = badge.pos()
                lift = badge.lift_animation
                lift.pause()
                positions = []
                for frame in range(0, lift.duration(), 10):
                    lift.setCurrentTime(frame)
                    positions.append(badge.badge_center().y())
                lift.setCurrentTime(lift.duration())
                settled = badge.badge_center()
                self.assertGreater(positions[0], settled.y())
                self.assertLess(min(positions), settled.y())
                self.assertLess((badge.mapToGlobal(settled.toPoint())).y() + badge.SIZE // 2, top.y())
                self.assertEqual(badge.pos(), popup_position)
                badge.fade()
                button.show_feedback()
                self.assertIs(button.confirmation, badge)
                self.assertEqual(badge.mapToGlobal(badge.badge_center().toPoint()), pin)
                wait_for(lambda: badge.badge_center() == settled and badge.strength == 1.)
                wait_for(lambda: not badge.isVisible())
            with patch.object(motion, 'enabled', return_value=False):
                button.show_feedback()
                self.assertTrue(badge.isVisible())
                self.assertEqual(badge.strength, 1.)
                self.assertEqual(badge.badge_center(), settled)
                wait_for(lambda: not badge.isVisible())
        finally:
            button.close()
            button.deleteLater()

    def test_live_marker_alignment_skips_disconnected_time_and_preserves_edits(self):
        segments = [{'wall_start': 100, 'duration': 3}, {'wall_start': 115, 'duration': 6}]
        recorded = markers.align_markers([99, 102.25, 110, 117, 126], segments, 100)
        self.assertEqual([mark['time'] for mark in recorded], [0, 2.25, 3, 5, 9])
        partial = markers.align_markers([99, 102.25, 110, 117, 126], segments[:1], 100, complete=False)
        self.assertEqual(partial, recorded[:2])
        manual = {'time': 1, 'title': '手动标记'}
        entry = {'recorded_markers': partial, 'markers': [manual]}
        self.assertTrue(markers.import_recorded_markers(entry))
        self.assertEqual(entry['markers'][1], manual)
        entry['markers'] = [manual]
        entry['recorded_markers'] = recorded
        self.assertTrue(markers.import_recorded_markers(entry))
        self.assertEqual(entry['markers'], [manual, *recorded[2:]])
        entry['recorded_markers'] = recorded
        self.assertFalse(markers.import_recorded_markers(entry))

    def test_scan_recovers_saved_click_when_archive_never_finished(self):
        with tempfile.TemporaryDirectory(prefix='ddcut-interrupted-') as temp:
            root = Path(temp)
            archive = root / 'DDCut_Replay' / 'interrupted'
            archive.mkdir(parents=True)
            playlist = archive / 'archive.m3u8'
            playlist.touch()
            metadata = {'path': str(playlist), 'created_at': 100, 'recording': True, 'complete': False,
                        'segments': [{'wall_start': 101, 'duration': 6}]}
            (archive / 'recording.json').write_text(json.dumps(metadata), encoding='utf-8')
            markers.write_marker_times(archive, [102.5, 113.0])
            entry, = media.scan_directory(media.Job('scan', 'scan'), root)
            self.assertEqual(entry['recorded_markers'], [{'time': 1.5, 'title': '直播标记 1'}])

    def test_scan_refreshes_sealed_archive_timing_without_erasing_annotations(self):
        with tempfile.TemporaryDirectory(prefix='ddcut-repaired-') as temp:
            root = Path(temp)
            archive = root / 'DDCut_Replay' / 'repaired'
            archive.mkdir(parents=True)
            playlist = archive / 'archive.m3u8'
            playlist.touch()
            segment = {'path': str(archive / 'part.ts'), 'duration': 2.5}
            repaired = {'path': str(playlist), 'created_at': 100, 'ended_at': 116,
                        'recording': True, 'complete': True, 'index_format': 'hls',
                        'duration': 2.5, 'segments': [segment]}
            (archive / 'recording.json').write_text(json.dumps(repaired), encoding='utf-8')
            plugin = module.DDCutReplay()
            plugin.hub = media.TaskHub(root / 'catalog')
            plugin.service = SimpleNamespace(options=lambda: {})
            marker = {'time': 1.5, 'title': '保留的标记'}
            ranges = [{'start': .5, 'end': 2.0}]
            cached = {**repaired, 'duration': 35800, 'segments': [{**segment, 'duration': 35800}],
                      'markers': [marker], 'ranges': ranges}
            try:
                plugin.hub.add_entry(cached)
                scan = plugin.hub.submit('scan', 'scan', media.scan_directory, root)
                wait_for(lambda: scan.future.done())
                plugin.poll()
                self.assertEqual(cached['duration'], 2.5)
                self.assertEqual(cached['segments'], [segment])
                self.assertEqual(cached['markers'], [marker])
                self.assertEqual(cached['ranges'], ranges)
            finally:
                plugin.hub.close()

    def test_av1_copy_keeps_codec_and_uses_compatible_container(self):
        settings = {'recording_format': 'ts', 'recording_codec': 'copy'}
        session = module.ReplayRecordingSession(Tile('unused'), settings, True, Path('unused'), 'av1')
        self.assertEqual(session.settings['recording_codec'], 'copy')
        self.assertEqual(session.extension, 'mp4')
        self.assertEqual(settings['recording_format'], 'ts')


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
