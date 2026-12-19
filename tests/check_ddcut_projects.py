"""Editable project regression using external local files and real FFmpeg output."""
from copy import deepcopy
from array import array
from contextlib import nullcontext
from concurrent.futures import Future
import ctypes
import importlib
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from check_ddcut_ranges_chat import args, remainder, app, ffmpeg, media, run, ui, until
from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QModelIndex, QPersistentModelIndex, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QCheckBox, QFileDialog, QLineEdit, QMainWindow
from PySide6.QtTest import QTest
from ddm import theme
from ddm.ui import ActionButton, FontSelectControl, SelectControl, StepperControl, ToggleSwitch
from ddcut_ranges_test.project_assets import RecordingPicker, STICKER_MIME, TEXT_PRESETS, media_paths
from ddcut_ranges_test.project_transcription import RecognitionSetup, REQUIRED, apply_transcript, transcribe_project

project = importlib.import_module('ddcut_ranges_test.project')
engine = importlib.import_module('ddcut_ranges_test.project_media')
audio_preview = importlib.import_module('ddcut_ranges_test.project_audio')
preview_module = importlib.import_module('ddcut_ranges_test.project_preview')
timeline_module = importlib.import_module('ddcut_ranges_test.project_timeline')
audio_preview.AudioClock.output_options = {'ao': 'null'}


def dispose_test_widget(widget):
    # Cyclic GC can run on a rendering worker while a combo still has a queued layout timer.
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(widget, QEvent.DeferredDelete)


def load_headless_preview(view, path):
    from ddm.player import EMBEDDED_OPTIONS
    import mpv
    view.stop()
    view.core = mpv.MPV(**EMBEDDED_OPTIONS, vo='null', ao='null', pause=True, keep_open=True)
    view.core.play(str(path))


class RecognitionSetupTests(unittest.TestCase):
    def test_browse_keeps_setup_responsive_and_updates_only_the_chosen_field(self):
        with tempfile.TemporaryDirectory() as directory:
            initial = Path(directory)
            model = initial / '本机模型'
            model.mkdir()
            for name in REQUIRED:
                (model / name).parent.mkdir(parents=True, exist_ok=True)
                (model / name).touch()
            python = initial / 'python.exe'
            python.touch()
            host = QMainWindow()
            host.setAttribute(Qt.WA_DontShowOnScreen)
            dialog = RecognitionSetup(host, str(initial), str(python))
            dialog.show()
            try:
                buttons = {button.accessibleName(): button for button in dialog.findChildren(ActionButton)}
                model_button = buttons['浏览 Qwen3-ASR 模型目录']
                model_button.click()
                picker = dialog.findChild(QFileDialog)
                self.assertIs(app.activeModalWidget(), picker)
                self.assertTrue(picker.testOption(QFileDialog.DontUseNativeDialog))
                self.assertEqual(picker.fileMode(), QFileDialog.Directory)
                self.assertEqual(Path(picker.directory().absolutePath()), initial)
                heartbeat = []
                QTimer.singleShot(0, lambda: heartbeat.append(True))
                until(lambda: heartbeat)
                model_button.click()
                self.assertEqual(dialog.findChildren(QFileDialog), [picker])
                picker.selectFile(str(model))
                picker.reject()
                self.assertEqual(dialog.paths(), (str(initial), str(python)))
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertFalse(dialog.findChildren(QFileDialog))

                model_button.click()
                picker = dialog.findChild(QFileDialog)
                picker.selectFile(str(model))
                picker.accept()
                self.assertEqual(Path(dialog.model.text()), model)
                self.assertEqual(dialog.python.text(), str(python))
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                buttons['浏览 Python 运行环境'].click()
                picker = dialog.findChild(QFileDialog)
                self.assertTrue(picker.testOption(QFileDialog.DontUseNativeDialog))
                self.assertEqual(picker.fileMode(), QFileDialog.ExistingFile)
                self.assertIn('python.exe', picker.nameFilters()[0])
                alternate = initial / 'pythonw.exe'
                alternate.touch()
                picker.selectFile(str(alternate))
                picker.accept()
                self.assertEqual(Path(dialog.python.text()), alternate)
                self.assertEqual(Path(dialog.model.text()), model)
                dialog.save()
                self.assertEqual(dialog.result(), RecognitionSetup.DialogCode.Accepted)
            finally:
                host.close()
                host.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


class ProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='ddcut-project-')
        cls.root = Path(cls.temporary.name)
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
        cls.red, cls.blue = cls.root / 'red.mp4', cls.root / 'blue.mp4'
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:size=320x180:rate=20',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '6',
            '-c:v', 'libx264', '-threads', '1', '-g', '20', '-c:a', 'aac', cls.red)
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:size=240x320:rate=10',
            '-t', '6', '-c:v', 'libx264', '-threads', '1', '-g', '10', cls.blue)
        cls.audio = cls.root / 'tone.wav'
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=880:sample_rate=48000', '-t', '8', cls.audio)
        cls.image = cls.root / 'green.png'
        picture = QImage(32, 32, QImage.Format_ARGB32)
        picture.fill(QColor('#00ff00'))
        picture.save(str(cls.image))
        cls.media_info = {str(path): engine.inspect_file(media.Job('inspect', 'test'), ffmpeg, path, cls.root / 'work')
                          for path in (cls.red, cls.blue, cls.audio, cls.image)}

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def document(self):
        value = project.new_project('外部文件工程')
        value['media'] = deepcopy(self.media_info)
        value['render'] = {'width': 320, 'height': 180, 'fps': 20}
        first = project.append_clip(value, str(self.red), 1, 5)
        second = project.append_clip(value, str(self.blue), 0, 2)
        return value, first, second

    def test_preview_initial_seek_and_ruler_audio_commit(self):
        data, _, _ = self.document()
        editor = QMainWindow()
        editor.preview = None
        editor.muted = SimpleNamespace(isChecked=lambda: True)
        editor.playback_rate = SimpleNamespace(rate=lambda: 1)
        editor.workspace = SimpleNamespace(service=SimpleNamespace(options=lambda: {'ffmpeg': ffmpeg}))
        editor.hub = SimpleNamespace(root=self.root)
        editor.stage = SimpleNamespace(drag=None)
        timeline = editor.timeline = timeline_module.ProjectTimeline()
        editor.setCentralWidget(timeline)
        timeline.set_project(data)
        runtime = preview_module.ProjectPreview(editor)
        timeline.seekRequested.connect(runtime.seek)

        def clock(_ffmpeg, _data, begin, _work, _muted):
            return SimpleNamespace(begin=begin, position=begin, ready=True, error=lambda: '',
                                   core=SimpleNamespace(eof_reached=False, pause=True), close=Mock())

        def send(kind, seconds):
            point = QPointF(timeline.x(seconds), timeline.visible_window().top() + 12)
            QCoreApplication.sendEvent(timeline, QMouseEvent(kind, point, timeline.mapToGlobal(point),
                Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
                Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton, Qt.NoModifier))

        with patch.object(runtime, 'create_display'), patch.object(runtime, 'draw') as draw, \
                patch.object(preview_module, 'AudioClock', side_effect=clock) as factory:
            missing = deepcopy(data)
            missing['media'][missing['clips'][0]['source']]['path'] = str(self.root/'missing.mp4')
            with self.assertRaises(FileNotFoundError):
                runtime.set_project(missing)
            runtime.seek(1.25)
            self.assertEqual(runtime.position, 1.25)
            self.assertIsNone(runtime.project)
            runtime.frame_ready = True
            runtime.set_project(data)
            self.assertAlmostEqual(runtime.clock.begin, 1.25)
            runtime.timer.stop()
            for playing in (False, True):
                with self.subTest(playing=playing):
                    runtime.play(playing)
                    old = runtime.clock
                    count = factory.call_count
                    draw.reset_mock()
                    send(QEvent.MouseButtonPress, 1.0)
                    for value in (1.1, 1.2, 1.3):
                        send(QEvent.MouseMove, value)
                    self.assertTrue(timeline.scrubbing)
                    draw.assert_not_called()
                    runtime.seek_changed -= 1   # A slow UI must still keep the original clock.
                    runtime.tick()
                    draw.assert_called_once()
                    self.assertEqual(factory.call_count, count)
                    self.assertTrue(old.core.pause)
                    old.close.assert_not_called()
                    send(QEvent.MouseButtonRelease, 1.4)
                    runtime.seek_changed -= 1
                    runtime.tick()
                    self.assertFalse(timeline.scrubbing)
                    self.assertEqual(factory.call_count, count+1)
                    old.close.assert_called_once()
                    self.assertAlmostEqual(runtime.clock.begin, 1.4)
                    self.assertEqual(runtime.want_play, playing)
                    self.assertEqual(runtime.clock.core.pause, not playing)
        runtime.close()

    def test_source_frame_waits_for_async_seek_and_new_picture(self):
        source = preview_module.VideoFrames.__new__(preview_module.VideoFrames)
        source.core = Mock(spec_set=['command_async'])
        commands = [Future(), Future()]
        source.core.command_async.side_effect = commands
        source.context = SimpleNamespace(update=lambda: False)
        source.properties = {'time-pos': 0., 'seeking': False, 'container-fps': 30}
        source.size, source.image, source.initialized = (320, 180), object(), True
        source.started, source.has_frame = time.monotonic(), True
        source.seek_command = source.target = None
        source.restarts = source.seek_restart = 0
        source.paused = True
        source.precise, source.requested_stamp = False, None

        def ready(target):
            return source.frame(target, False, 1, 320, 180)[1]

        self.assertFalse(ready(3))
        self.assertFalse(ready(4))
        self.assertEqual(source.core.command_async.call_count, 1)
        commands[0].set_result(None)
        self.assertFalse(ready(4))
        source.core.command_async.assert_called_with('seek', 4, 'absolute+exact')
        # A changed clock or an old frame alone must never mark the new target ready.
        source.properties['time-pos'] = 4
        commands[1].set_result(None)
        self.assertFalse(ready(4))
        source.restarts += 1
        self.assertFalse(ready(4))
        source.has_frame = True
        self.assertTrue(ready(4))

    def test_only_contiguous_main_splits_share_a_decoder(self):
        clips = [dict(id='a', source='first', start=2, end=4),
                 dict(id='b', source='first', start=4, end=7),
                 dict(id='c', source='first', start=7, end=8),
                 dict(id='jump', source='first', start=1, end=2),
                 dict(id='other', source='second', start=2, end=5)]
        keys = preview_module.main_source_keys(clips)
        self.assertEqual(keys['a'], keys['b'])
        self.assertEqual(keys['b'], keys['c'])
        self.assertNotEqual(keys['c'], keys['jump'])
        self.assertNotEqual(keys['jump'], keys['other'])
        self.assertNotIn(('overlay', 'a'), keys.values())

    def test_new_project_defaults_and_saved_render_settings(self):
        for free_tracks in (False, True):
            with self.subTest(free_tracks=free_tracks):
                data = project.new_project(free_tracks=free_tracks)
                path = self.root / f'default-{free_tracks}.ddcut.json'
                project.write_project(path, data)
                self.assertEqual(project.read_project(path)['render'], dict(width=1920, height=1080, fps=60))
                data['render'].update(width=1280, height=720, fps=30)
                project.write_project(path, data)
                self.assertEqual(project.read_project(path)['render'], dict(width=1280, height=720, fps=30))
                self.assertEqual(project.new_project(free_tracks=free_tracks)['render'],
                                 dict(width=1920, height=1080, fps=60))

    def test_document_split_anchors_trim_move_history_and_portability(self):
        value, first, second = self.document()
        layer = project.add_layer(value, 'text', 2, text='分割字幕')
        item = value['layers'][0]
        item['duration'] = 3
        doc = project.ProjectDocument(self.root / 'edit.ddcut.json', value)
        new = doc.commit(lambda data: project.split_clip(data, first, 3))
        self.assertEqual(len(doc.data['clips']), 3)
        self.assertEqual(len(doc.data['layers']), 2)
        self.assertAlmostEqual(project.duration(doc.data), 6)
        doc.undo()
        self.assertEqual(len(doc.data['clips']), 2)
        self.assertEqual(len(doc.data['layers']), 1)
        doc.redo()
        doc.commit(lambda data: data['clips'].insert(0, data['clips'].pop(2)))
        self.assertEqual(project.placed_layers(doc.data)[0][1], 4)
        previous = deepcopy(doc.data)
        with self.assertRaises(ValueError):
            doc.commit(lambda data: data['clips'][0].update(end=999))
        self.assertEqual(doc.data, previous)
        copied = self.root / 'portable' / 'copy.ddcut.json'
        project.write_project(copied, doc.data)
        restored = project.read_project(copied)
        self.assertEqual(restored['clips'], doc.data['clips'])
        self.assertTrue(all(Path(path).is_file() for path in restored['media']))
        project.remove_item(restored, new)
        self.assertFalse(any(row['anchor'] == new for row in restored['layers']))
        copied.unlink()
        self.assertTrue(self.red.is_file())
        # Moving a project together with a referenced HLS archive must also move its segment references.
        bundle = self.root/'bundle'
        archive = bundle/'media'
        archive.mkdir(parents=True)
        playlist = archive/'recording.m3u8'
        run(ffmpeg, '-y', '-v', 'error', '-i', self.red, '-c', 'copy', '-f', 'hls',
            '-hls_time', '1', '-hls_list_size', '0', playlist)
        info = engine.inspect_file(media.Job('HLS import', 'test'), ffmpeg, playlist, self.root/'work')
        data = project.new_project('移动HLS工程')
        data['media'][str(playlist)] = info
        project.append_clip(data, str(playlist), 0, 1)
        project.write_project(bundle/'project.ddcut.json', data)
        moved = self.root/'moved-bundle'
        self.assertTrue(bundle.resolve().is_relative_to(self.root.resolve()))
        self.assertTrue(moved.resolve().is_relative_to(self.root.resolve()))
        bundle.rename(moved)
        restored = project.read_project(moved/'project.ddcut.json')
        self.assertTrue(all(Path(segment['path']).is_file() for info in restored['media'].values() for segment in info['segments']))
        result = engine.render_project(media.Job('moved HLS', 'export'), ffmpeg, restored,
                                       self.root/'moved-hls.mp4', self.root/'work')
        self.assertAlmostEqual(result['actual_duration'], 1, delta=.1)
        av1 = self.root/'av1'
        av1.mkdir()
        playlist = av1/'av1.m3u8'
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:size=160x90:rate=10',
            '-t', '2', '-c:v', 'libaom-av1', '-cpu-used', '8', '-threads', '2', '-g', '10',
            '-f', 'hls', '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', av1/'init.mp4',
            '-hls_segment_filename', av1/'part-%03d.m4s', '-hls_time', '1', '-hls_list_size', '0', playlist)
        from ddcut_ranges_test.hls import read_segments, write_playlist
        # Match the recorder's canonical archive, rather than FFmpeg's Windows backslash MAP URI.
        write_playlist(playlist, read_segments(playlist), complete=True)
        info = engine.inspect_file(media.Job('AV1 project import', 'test'), ffmpeg, playlist, self.root/'work',
                                   thumbnails=self.root/'thumbnails')
        self.assertTrue(Path(info['cover_path']).is_file())
        data = project.new_project('AV1工程')
        data['media'][str(playlist)] = info
        project.append_clip(data, str(playlist), 0, 1)
        result = engine.render_project(media.Job('AV1 project', 'export'), ffmpeg, data,
                                       self.root/'av1-project.mp4', self.root/'work')
        self.assertAlmostEqual(result['actual_duration'], 1, delta=.1)

    def test_real_waveform_and_project_export_layers_audio_speed(self):
        value, first, second = self.document()
        value['clips'][0]['speed'] = 2
        text = project.add_layer(value, 'text', .2, text='工程文字 TEST')
        value['layers'][-1].update(x=.05, y=.05, w=.8, h=.25, font_size=72, duration=1)
        sticker = project.add_layer(value, 'image', .2, str(self.image))
        value['layers'][-1].update(x=.1, y=.5, w=.2, h=.2, duration=1)
        pip = project.add_layer(value, 'video', .3, str(self.blue))
        value['layers'][-1].update(x=.6, y=.5, w=.3, h=.4, duration=1)
        sound = project.add_layer(value, 'audio', 3, str(self.audio))
        value['layers'][-1].update(duration=2, fade_in=.1, fade_out=.2)
        peaks = engine.waveform(media.Job('waveform', 'test'), ffmpeg, value['media'][str(self.audio)], self.root / 'work')
        self.assertGreater(len(peaks), 100)
        self.assertGreater(max(peaks), .9)
        target = self.root / 'project.mp4'
        job = media.Job('project', 'export')
        result = engine.render_project(job, ffmpeg, value, target, self.root / 'work', project_path='external.ddcut.json')
        self.assertAlmostEqual(result['actual_duration'], 5, delta=.15)
        info = media.probe(media.Job('probe', 'test'), ffmpeg, target, self.root / 'work')
        self.assertTrue(info['has_audio'])
        for stamp, name in ((.5, 'layers'), (2.5, 'second'), (4.5, 'tail')):
            frame = self.root / (name + '.png')
            run(ffmpeg, '-y', '-v', 'error', '-ss', stamp, '-i', target, '-frames:v', '1', frame)
            picture = QImage(str(frame))
            if name == 'layers':
                self.assertGreater(picture.pixelColor(40, 100).green(), 180)
                self.assertGreater(picture.pixelColor(230, 110).blue(), 180)
                self.assertGreater(picture.pixelColor(150, 150).red(), 180)
            elif name == 'second':
                self.assertGreater(picture.pixelColor(160, 100).blue(), 180)
            else:
                self.assertLess(max(picture.pixelColor(160, 100).getRgb()[:3]), 10)
            if args.screenshots:
                args.screenshots.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(frame, args.screenshots / frame.name)
        run(ffmpeg, '-v', 'error', '-i', target, '-f', 'null', '-')
        preview = self.root / 'preview.mp4'
        engine.render_project(media.Job('preview', 'project_preview'), ffmpeg, value, preview,
                              self.root / 'work', begin=2, length=1, preview=True)
        self.assertAlmostEqual(media.probe(media.Job('probe', 'test'), ffmpeg, preview, self.root / 'work')['duration'], 1, delta=.1)
        # A preview beginning inside a fade must use the same gain as the full export.
        value['layers'][-1].update(fade_in=1, fade_out=1)
        fading, section = self.root/'fading.mp4', self.root/'fade-section.mp4'
        engine.render_project(media.Job('fade', 'export'), ffmpeg, value, fading, self.root/'work')
        engine.render_project(media.Job('fade preview', 'project_preview'), ffmpeg, value, section,
                              self.root/'work', begin=4.2, length=.7, preview=True)
        def rms(path, offset):
            content = run(ffmpeg, '-v', 'error', '-ss', offset, '-i', path, '-t', '0.25', '-vn',
                          '-ac', '1', '-ar', '48000', '-f', 'f32le', '-').stdout
            values = array('f')
            values.frombytes(content)
            return (sum(sample*sample for sample in values)/len(values))**.5
        self.assertAlmostEqual(rms(fading, 4.3), rms(section, .1), delta=.004)

    def test_embedded_editor_import_edit_history_timeline_preview_export_and_reopen(self):
        hub = media.TaskHub(self.root/'ui-data')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            host.move(-30000, -30000)
        ui.theme.apply('dark')
        host.setStyleSheet(ui.theme.qss())
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        with (nullcontext() if args.native else patch.object(ui.Preview, 'load', load_headless_preview)):
            view = ui.Workspace(owner)
            host.setCentralWidget(view)
            host.resize(1440, 900)
            host.show()
            try:
                view.show_home()
                shortcut = view.home.shortcuts.buttons[1]
                shortcut.click()
                editor = view.project_editor
                self.assertIs(view.library_review.currentWidget(), editor)
                self.assertFalse(editor.isWindow())
                self.assertFalse(view.home.isVisible())
                self.assertTrue(editor.inspector.isAncestorOf(editor.title))
                self.assertEqual(editor.stage_header.indexOf(editor.title), -1)
                self.assertFalse(hasattr(editor, 'caption_button'))
                self.assertFalse(hasattr(editor, 'add_track_button'))
                self.assertEqual(editor.preview_quality.currentData(), 960)
                self.assertEqual(editor.canvas.currentData(), (1920, 1080))
                self.assertEqual(editor.frame_rate.value(), 60)
                self.assertEqual(editor.canvas.currentText(), '横屏 1920×1080')
                count = editor.canvas.count()
                editor.refresh()
                self.assertEqual(editor.canvas.count(), count)
                self.assertEqual(editor.canvas.currentText(), '横屏 1920×1080')
                self.assertIs(editor.home_button.parentWidget(), editor.materials)
                self.assertTrue(editor.inspector.isAncestorOf(editor.task_button))
                self.assertTrue(editor.inspector.isAncestorOf(editor.cover_button))
                self.assertTrue(editor.inspector.isAncestorOf(editor.export_button))
                self.assertIs(editor.save_button.parentWidget(), editor.export_button.parentWidget())
                self.assertIn(editor.save_as_action, editor.file_more.menu().actions())
                self.assertIs(editor.undo_button.parentWidget(), editor.tool_rail)
                self.assertIs(editor.playback.parentWidget(), editor.vertical.widget(1))
                self.assertEqual(editor.right_tabs.currentIndex(), 2)
                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('字幕'))
                self.assertIs(editor.right_tabs.currentWidget(), editor.subtitle_panel)
                with self.subTest(state='empty project'):
                    self.assertFalse(editor.export_button.isEnabled())
                    self.assertFalse(editor.append_action.isEnabled())
                    self.assertFalse(editor.subtitle_panel.add_button.isEnabled())
                    self.assertFalse(editor.subtitle_panel.export_button.isEnabled())
                    panel = editor.subtitle_panel
                    self.assertTrue(panel.tabs.isTabEnabled(1))
                    QTest.mouseClick(panel.tabs, Qt.LeftButton, pos=panel.tabs.tabRect(1).center())
                    self.assertEqual(panel.tabs.currentIndex(), 1)
                    self.assertTrue(panel.presets.isVisible())
                    panel.presets.setCurrentIndex(panel.presets.findData('gold'))
                    self.assertEqual(project.read_project(editor.document.path)['subtitle_style']['color'], '#ffe281')
                    self.assertEqual(panel.presets.currentData(), 'gold')
                    self.assertEqual(panel.tabs.currentIndex(), 1)
                    self.assertFalse(editor.document.data.get('subtitles'))
                    if args.screenshots:
                        app.processEvents()
                        host.grab().save(str(args.screenshots/'caption-style-without-cues.png'))
                    editor.history(False)
                    self.assertNotEqual(panel.presets.currentData(), 'gold')
                    QTest.mouseClick(panel.tabs, Qt.LeftButton, pos=panel.tabs.tabRect(0).center())
                editor.project_button.click()
                self.assertEqual(editor.right_tabs.currentIndex(), 2)
                self.assertIsInstance(editor.subtitle_panel.font, FontSelectControl)
                self.assertIsInstance(editor.chat, ToggleSwitch)
                self.assertTrue(all(isinstance(field.parentWidget(), StepperControl)
                                    for field in [editor.fields['at'], editor.frame_rate, editor.encoding.bitrate]))
                self.assertTrue(editor.field_rows['scale'].slider.isEnabled())
                for selector in (editor.canvas, editor.subtitle_panel.position, editor.encoding.codec,
                                 editor.encoding.priority, editor.encoding.backend):
                    self.assertIsInstance(selector, SelectControl)
                    self.assertTrue(selector.accessibleName())
                editor.show_status('')
                with patch.object(QFileDialog, 'getOpenFileNames', return_value=([], '')):
                    editor.import_button.click()
                with self.subTest(state='cancelled import'):
                    self.assertTrue(editor.status.isHidden())
                self.assertEqual(editor.timeline.rows, [('subtitle', 0), ('visual', 2), ('visual', 1),
                                                        ('audio', 1), ('audio', 2)])
                self.assertGreaterEqual(editor.split_button.size().width(), 32)
                editor.shortcut_actions['project_track']()
                self.assertTrue(editor.track_menu.isVisible())
                editor.track_menu.actions()[0].trigger()
                editor.track_menu.close()
                timeline = editor.timeline
                visual, = editor.document.data['extra_tracks']['visual']
                self.assertIn(('visual', visual), timeline.rows)
                editor.timeline.addTrackRequested.emit()
                self.assertTrue(editor.track_menu.isVisible())
                editor.track_menu.actions()[1].trigger()
                editor.track_menu.close()
                audio, = editor.document.data['extra_tracks']['audio']
                self.assertIn(('audio', audio), timeline.rows)
                app.processEvents()
                self.assertGreaterEqual(timeline.visible_window().bottom(),
                                        timeline.row_top(timeline.rows.index(('audio', audio))) + timeline_module.ROW_HEIGHT)
                editor.undo_button.click()
                self.assertNotIn(('audio', audio), timeline.rows)
                editor.redo_button.click()
                self.assertIn(('audio', audio), timeline.rows)
                path = editor.document.path
                editor.home_button.click()
                self.assertIs(view.library_review.currentWidget(), view.home)
                shortcut.click()
                self.assertIs(view.library_review.currentWidget(), editor)
                self.assertEqual(editor.document.path, path)
                self.assertEqual(project.read_project(path)['extra_tracks'], {'visual': [visual], 'audio': [audio]})
                self.assertEqual(editor.right_tabs.currentIndex(), 2)
                editor.right_tabs.setCurrentIndex(1)
                self.assertIs(editor.right_tabs.currentWidget(), editor.subtitle_panel)
                editor.materials_minimize.click()
                editor.inspector_minimize.click()
                self.assertTrue(editor.materials.isHidden() and editor.inspector.isHidden())
                self.assertTrue(editor.materials_restore.isVisible() and editor.inspector_restore.isVisible())
                for control in (editor.home_button, editor.task_button, editor.cover_button, editor.export_button):
                    self.assertTrue(editor.screen.parentWidget().isAncestorOf(control) and control.isVisible())
                editor.materials_restore.click()
                editor.inspector_restore.click()
                self.assertTrue(editor.materials.isVisible() and editor.inspector.isVisible())
                self.assertTrue(editor.materials_restore.isHidden() and editor.inspector_restore.isHidden())
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (self.red, self.blue, self.audio, self.image)])
                point = QPoint(15, 15)
                enter = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                app.sendEvent(editor.bin.viewport(), enter)
                app.sendEvent(editor.bin.viewport(), drop)
                self.assertTrue(enter.isAccepted() and drop.isAccepted())
                until(lambda: not editor.imports)
                self.assertTrue(editor.status.isHidden())
                self.assertEqual(editor.bin.count(), 4)
                hub.entries.extend([
                    {'path': str(self.red), 'title': '录像库红色'},
                    {'path': str(self.blue), 'title': '录像库蓝色'},
                ])
                picker = RecordingPicker(editor)
                self.assertEqual(picker.recordings.count(), 2)
                picker.recordings.selectAll()
                with patch('ddcut_ranges_test.project_editor.RecordingPicker', return_value=picker), \
                     patch.object(picker, 'exec', return_value=1):
                    editor.choose_recordings()
                until(lambda: not editor.imports)
                picker.deleteLater()
                self.assertEqual(editor.bin.count(), 4)
                self.assertTrue({str(self.red), str(self.blue), str(self.audio), str(self.image)} <= set(media_paths([self.root])))
                self.assertEqual(editor.document.data['media'][str(self.red)]['title'], '录像库红色')
                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('贴纸'))
                app.processEvents()
                emoji = next(widget for widget in editor.asset_pages.currentWidget().findChildren(ActionButton)
                             if widget.accessibleName() == '添加 😀')
                emoji.click()
                sticker = editor.selected()[0]
                raster = QImage(sticker['source'])
                self.assertTrue(raster.hasAlphaChannel())
                self.assertGreater(sum(raster.pixelColor(x, y).alpha() > 0 for x in range(0, raster.width(), 4)
                                       for y in range(0, raster.height(), 4)), 80)
                editor.history(False)
                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('文字'))
                preset_name, preset = TEXT_PRESETS[1]
                style = next(widget for widget in editor.asset_pages.currentWidget().findChildren(ActionButton)
                             if widget.accessibleName() == '添加 ' + preset_name)
                style.click()
                self.assertEqual(editor.selected()[0]['color'], preset[0])
                editor.history(False)
                editor.asset_tabs.setCurrentIndex(0)

                def select_file(path):
                    item = next(editor.bin.item(i) for i in range(editor.bin.count())
                                if editor.bin.item(i).data(Qt.UserRole) == str(path))
                    editor.bin.setCurrentItem(item)
                    card = editor.bin.itemWidget(item)
                    self.assertTrue(card.property('active'))
                    self.assertEqual((card.thumbnail.width(), card.thumbnail.height()), (88, 50))
                select_file(self.red)
                self.assertTrue(editor.append_action.isEnabled())
                editor.append_action.trigger()
                first = editor.selected_id
                self.assertTrue(editor.export_button.isEnabled())
                editor.project_button.click()
                editor.chat.click()
                with self.subTest(state='change project settings with clip selected'):
                    self.assertEqual(editor.right_tabs.currentIndex(), 2)
                editor.chat.click()
                editor.right_tabs.setCurrentIndex(1)
                panel = editor.subtitle_panel
                self.assertTrue(panel.add_button.isEnabled())
                self.assertFalse(panel.text.isEnabled())
                panel.add_button.click()
                self.assertTrue(panel.text.isEnabled() and panel.export_button.isEnabled())
                self.assertEqual(panel.rows.currentItem().data(0, Qt.UserRole), editor.selected_id)
                editor.select_item(first)
                self.assertFalse(panel.text.isEnabled())
                self.assertIsNone(panel.rows.currentItem())
                editor.history(False)
                self.assertFalse(panel.export_button.isEnabled())
                self.assertIs(editor.right_tabs.currentWidget(), editor.inspector_scroll)
                editor.fields['in'].setValue(1)
                editor.fields['out'].setValue(5)
                editor.fields['speed'].setValue(2)
                editor.apply_fields()
                def videos():
                    return [row for row in editor.document.data['layers'] if row['kind'] == 'video']
                self.assertEqual(videos()[0]['duration'], 2)
                self.assertEqual(videos()[0]['volume'], 0)
                self.assertEqual([row['duration'] for row in editor.document.data['layers'] if row['kind'] == 'audio'], [2])
                select_file(self.blue)
                editor.append_selected()
                editor.select_item(first)
                editor.seek(1)
                editor.split()
                self.assertEqual(len(videos()), 3)
                editor.history(False)
                self.assertEqual(len(videos()), 2)
                editor.history(True)
                self.assertEqual(len(videos()), 3)
                # Drag the second source to a different video track, without moving its neighbors.
                timeline = editor.timeline
                timeline.reflow()
                last = next(block for block in timeline.blocks if block[0].get('source') == str(self.blue))
                target = QPoint(round(last[3].center().x()), timeline.row_top(timeline.rows.index(('visual', 2))) + 16)
                editor.debounce.stop()
                QTest.mousePress(timeline, Qt.LeftButton, pos=last[3].center().toPoint())
                QTest.mouseMove(timeline, target)
                QTest.mouseRelease(timeline, Qt.LeftButton, pos=target)
                self.assertEqual(next(row['track'] for row in videos() if row['source'] == str(self.blue)), 2)
                editor.history(False)
                editor.seek(.3)
                editor.add_text()
                self.assertEqual(editor.selected()[0]['track'], 2)
                editor.text.setPlainText('UI工程文字\n第二行')
                editor.fields['duration'].setValue(1)
                editor.apply_fields()
                select_file(self.image)
                self.assertTrue(editor.append_action.isEnabled())
                self.assertTrue(editor.overlay_actions['image'].isEnabled())
                self.assertFalse(editor.overlay_actions['audio'].isEnabled())
                editor.add_media_layer('image')
                select_file(self.audio)
                self.assertTrue(editor.append_action.isEnabled())
                self.assertTrue(editor.overlay_actions['audio'].isEnabled())
                editor.add_media_layer('audio')
                self.assertEqual(editor.selected()[0]['track'], 2)
                editor.analyze_waveform()
                until(lambda: not editor.waves)
                self.assertTrue(editor.document.data['media'][str(self.audio)]['peaks'])
                # Wait for the actual shared renderer before checking the preview player.
                until(lambda: editor.runtime is not None and editor.runtime.ready and not editor.runtime.error, timeout=30)
                editor.volume.setValue(73)
                self.assertFalse(editor.muted.isChecked())
                self.assertEqual(editor.volume_label.text(), '73%')
                self.assertEqual(editor.runtime.clock.core.volume, 73)
                normal = editor.stage.frame()
                editor.stage_scale.setCurrentIndex(editor.stage_scale.findData(1.5))
                self.assertAlmostEqual(editor.stage.frame().width(), normal.width()*1.5)
                self.assertEqual(editor.stage.frame().center(), normal.center())
                editor.stage_scale.setCurrentIndex(0)
                editor.playback_rate.setValue(3)
                self.assertEqual(editor.runtime.clock.core.speed, 2)
                editor.seek(.25)
                until(lambda: editor.runtime.ready)
                self.assertEqual(editor.runtime.clock.core.speed, 2)
                self.assertEqual(editor.runtime.clock.core.volume, 73)
                editor.playback_rate.setValue(1)
                self.assertEqual(editor.runtime.clock.core.speed, 1)
                bar = editor.timeline_scroll.horizontalScrollBar()
                point = QPointF(timeline.visible_window().left() + 200, 20)

                def wheel(modifier, delta, *, accepted=True):
                    event = QWheelEvent(point, point, QPoint(), QPoint(0, delta), Qt.NoButton,
                                        modifier, Qt.NoScrollPhase, False)
                    timeline.wheelEvent(event)
                    self.assertEqual(event.isAccepted(), accepted)

                anchor = timeline.seconds(point.x())
                playhead = editor.position
                wheel(Qt.AltModifier, 480)
                self.assertGreater(timeline.zoom, 1)
                self.assertAlmostEqual(timeline.x(anchor) - bar.value(), point.x(), delta=2)
                before_pan = bar.value()
                wheel(Qt.ShiftModifier, -120)
                self.assertGreater(bar.value(), before_pan)
                self.assertEqual(editor.position, playhead)
                view.timeline.set_wheel_modifier('zoom', '')
                before_zoom = timeline.zoom
                wheel(Qt.AltModifier, 120, accepted=False)
                wheel(Qt.NoModifier, 120, accepted=False)
                self.assertEqual(timeline.zoom, before_zoom)
                view.timeline.set_wheel_modifier('zoom', 'Ctrl')
                wheel(Qt.ControlModifier, 120)
                self.assertGreater(timeline.zoom, before_zoom)
                for _ in range(20):
                    editor.zoom_out.click()
                self.assertEqual(timeline.zoom, .5)
                self.assertFalse(editor.zoom_out.isEnabled())
                editor.zoom_fit.click()
                self.assertEqual((timeline.zoom, bar.value()), (1, 0))
                if args.native:
                    until(lambda: editor.preview.core is not None and editor.preview.core.time_pos is not None)
                    until(lambda: editor.runtime.ready)
                    editor.seek(.5)
                    until(lambda: abs(editor.preview.position()-.5) < .1)
                    frame = self.root/'native-project.png'
                    editor.preview.core.command('screenshot-to-file', str(frame), 'window')
                    picture = QImage(str(frame))
                    self.assertGreater(picture.width(), 0)
                    canvas = editor.stage.frame()
                    if args.screenshots:
                        picture.save(str(args.screenshots/'native-project-preview.png'))
                    self.assertGreater(picture.pixelColor(round(canvas.left()+canvas.width()*.7),
                        round(canvas.top()+canvas.height()*.8)).red(), 150,
                        str((canvas.getRect(),picture.size(),editor.position,
                            videos()[0]['source'],
                            editor.runtime.last_frame.pixelColor(round(editor.runtime.last_frame.width()*.7),round(editor.runtime.last_frame.height()*.8)).getRgb())))
                    if args.screenshots:
                        shutil.copyfile(frame, args.screenshots/frame.name)
                for size in ((920, 600), (1440, 900)):
                    host.resize(*size)
                    app.processEvents()
                    self.assertEqual((host.width(), host.height()), size)
                    self.assertTrue(editor.export_button.isVisible())
                    self.assertTrue(editor.rect().contains(editor.export_button.mapTo(editor, editor.export_button.rect().bottomRight())))
                    editor.playback.arrange()
                    screen_x = editor.screen.mapToGlobal(editor.screen.rect().center()).x()
                    play_x = editor.play_button.mapToGlobal(editor.play_button.rect().center()).x()
                    self.assertAlmostEqual(screen_x, play_x, delta=2)
                    self.assertLess(editor.tool_rail.mapToGlobal(editor.tool_rail.rect().topRight()).x(),
                                    editor.timeline_scroll.mapToGlobal(QPoint()).x())
                    self.assertTrue(editor.tool_rail.isAncestorOf(editor.split_button))
                    widths = [editor.subtitle_panel.tabs.tabRect(i).width() for i in range(2)]
                    self.assertTrue(all(width > 0 for width in widths))
                    if size[0] < 990:
                        self.assertTrue(editor.materials.isHidden())
                        self.assertGreater(editor.screen.width(), editor.width() // 2)
                        editor.materials_restore.click()
                        self.assertTrue(editor.materials.isVisible() and editor.inspector.isHidden())
                        editor.inspector_restore.click()
                        self.assertTrue(editor.inspector.isVisible() and editor.materials.isHidden())
                    else:
                        self.assertTrue(editor.materials.isVisible() and editor.inspector.isVisible())
                        card = editor.bin.itemWidget(editor.bin.item(0))
                        self.assertFalse(editor._panes_user_sized)
                        self.assertGreaterEqual(editor.materials.width(), editor.materials.minimumWidth())
                        self.assertGreaterEqual(editor.inspector.width(), editor.inspector.minimumWidth())
                        for shift in (30, -30):
                            editor.panes.moveSplitter(editor.panes.sizes()[0] + shift, 1)
                            app.processEvents()
                            self.assertEqual(card.geometry(), editor.bin.visualItemRect(editor.bin.item(0)))
                            self.assertLess(card.kind.mapTo(editor.bin.viewport(), card.kind.rect().bottomRight()).x(),
                                            editor.bin.viewport().width())
                        self.assertTrue(editor._panes_user_sized)
                        width = editor.materials.width()
                        host.resize(1510, 900)
                        app.processEvents()
                        self.assertAlmostEqual(editor.materials.width(), width, delta=2)
                if args.screenshots:
                    until(lambda: editor.runtime.ready and not editor.preview_hint.text())
                    host.grab().save(str(args.screenshots/'project-editor-ui.png'))
                host.resize(680, 660)
                app.processEvents()
                if editor.inspector.isHidden():
                    editor.inspector_restore.click()
                app.processEvents()
                editor.playback.arrange()
                self.assertTrue(editor.export_button.isVisible())
                for control in (editor.muted, editor.volume, editor.volume_label, editor.playback_rate):
                    self.assertTrue(control.isVisible())
                    self.assertTrue(editor.playback.rect().contains(
                        control.mapTo(editor.playback, control.rect().bottomRight())))
                self.assertAlmostEqual(editor.screen.mapToGlobal(editor.screen.rect().center()).x(),
                                       editor.play_button.mapToGlobal(editor.play_button.rect().center()).x(), delta=2)
                host.resize(1440, 900)
                app.processEvents()
                output = self.root/'ui-project.mp4'
                run_dialog = QFileDialog.exec
                shown = []

                def pick_output(dialog):
                    shown.append(dialog.testOption(QFileDialog.Option.DontUseNativeDialog))

                    def respond():
                        if len(shown) == 2:
                            dialog.selectFile(str(output))
                            dialog.accept()
                        else:
                            dialog.reject()

                    QTimer.singleShot(0, respond)
                    return run_dialog(dialog)

                with patch.object(QFileDialog, 'exec', pick_output):
                    count = len(hub.jobs)
                    editor.export_button.click()
                    self.assertEqual(len(hub.jobs), count)
                    editor.export_button.click()
                self.assertEqual(shown, [True, True])
                self.assertEqual(len(hub.jobs), count + 1)
                exported = hub.jobs[-1]
                until(lambda: exported.future.done(), timeout=30)
                self.assertEqual(exported.state, 'done', exported.message)
                self.assertEqual(len(videos()), 3)
                path = editor.document.path
                editor.leave()
                self.assertIsNone(editor.preview.core)
                view.refresh_projects()
                self.assertEqual(view.project_list.topLevelItemCount(), 1)
                view.project_list.setCurrentItem(view.project_list.topLevelItem(0))
                view.open_project_selection()
                self.assertEqual(len(videos()), 3)
                self.assertEqual(len(view.project_editor.document.data['layers']), 8)
                editor = view.project_editor
                editor.select_item(max(videos(), key=lambda row: row['at'])['id'])
                editor.duplicate()
                self.assertEqual(len(videos()), 4)
                if args.native:
                    until(lambda: not editor.preview_dirty and not editor.runtime.error, timeout=30)
                    editor.seek(7.7)
                    until(lambda: not editor.preview_dirty, timeout=30)
                    audio_clock = editor.runtime.clock
                    editor.toggle_play()
                    until(lambda: editor.playing and editor.position > 8.1, timeout=30)
                    editor.toggle_play()
                    self.assertIs(editor.runtime.clock, audio_clock)
                    self.assertFalse(any(job.kind == 'project_preview' for job in hub.jobs))
                    self.assertFalse(editor.playing)
                editor.history(False)
                view.project_editor.shutdown_preview()
                restored = project.read_project(path)
                self.assertTrue(restored['media'][str(self.audio)]['peaks'])
                self.assertTrue(self.red.is_file() and self.blue.is_file())
            finally:
                view.close()
                hub.close()
                host.close()
                host.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()

    def test_transcription_pipeline_uses_edited_mix_and_keeps_manual_cues(self):
        data = project.new_project(free_tracks=True)
        data['media'][str(self.audio)] = deepcopy(self.media_info[str(self.audio)])
        project.place_media(data, str(self.audio), 1, length=2)
        folder = self.root/'asr-model'
        for name in REQUIRED:
            path = folder/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        fake = self.root/'fake-asr.py'
        fake.write_text("""import json, sys
assert sys.argv[4:] == ['', 'Japanese']
from pathlib import Path
pcm = Path(sys.argv[2]).read_bytes()
assert len(pcm) == 3 * 16000 * 2
assert set(pcm[:24000]) == {0}
assert len(set(pcm[40000:64000])) > 16
Path(sys.argv[3]).with_suffix('.jsonl').write_bytes(
    json.dumps({'start': 1.2, 'end': 1.7, 'text': 'a'}).encode() + bytes([10]) + b'{"partial":')
Path(sys.argv[3]).write_text(json.dumps({'cues': [
    {'start': 1.2, 'end': 1.7, 'text': 'a'},
    {'start': 1.9, 'end': 4.0, 'text': 'b'},
    {'start': 4.0, 'end': 5.0, 'text': 'outside'}]}), encoding='utf-8')
""", encoding='utf-8')
        updates = []
        result = transcribe_project(media.Job('speech', 'test'), ffmpeg, data, self.root/'work',
                                    str(folder), sys.executable, worker=fake, language='Japanese', publish=updates.append)
        self.assertEqual(updates, [dict(start=1.2, end=1.7, text='a')])
        self.assertEqual([(cue['text'], cue['end']) for cue in result['cues']], [('a', 1.7), ('b', 3)])
        from ddcut_ranges_test.subtitles import set_cue
        manual = set_cue(data, '', 1.3, 1.6, 'manual')
        for _ in range(2):
            self.assertEqual(apply_transcript(data, result['cues']), 1)
            self.assertEqual([(cue['text'], cue.get('origin')) for cue in data['subtitles']],
                             [('manual', None), ('b', 'auto')])
        self.assertEqual(data['subtitles'][0]['id'], manual)

    def test_editor_knife_shortcuts_geometry_and_connected_media(self):
        hub = media.TaskHub(self.root/'follow-up-ui')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            host.move(-30000, -30000)
        ui.theme.apply('dark')
        host.setStyleSheet(ui.theme.qss())
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        with (nullcontext() if args.native else patch.object(ui.Preview, 'load', load_headless_preview)):
            view = ui.Workspace(owner)
            host.setCentralWidget(view)
            host.resize(1300, 920)
            host.show()
            try:
                data = project.new_project(free_tracks=True)
                data['media'][str(self.red)] = deepcopy(self.media_info[str(self.red)])
                video = project.append_clip(data, str(self.red))
                audio = next(row['id'] for row in data['layers'] if row['kind'] == 'audio')
                doc = project.ProjectDocument(hub.root/'projects/tools.ddcut.json', data)
                view.open_project_document(doc)
                editor = view.project_editor
                until(lambda: not editor.preview_dirty and str(self.red) in editor.timeline.waveforms)
                self.assertTrue(editor.timeline.waveforms[str(self.red)])
                self.assertGreaterEqual(editor.materials.width(), 270)
                self.assertGreaterEqual(editor.inspector.width(), 312)
                self.assertGreater(editor.screen.width(), editor.inspector.width())
                self.assertEqual(editor.asset_tabs.font().pixelSize(), theme.FONT_BODY)
                self.assertEqual(editor.fields['w'].font().pixelSize(), theme.FONT_BODY)
                card = editor.bin.itemWidget(editor.bin.item(0))
                self.assertGreaterEqual(card.thumbnail.width(), 88)
                self.assertGreaterEqual(editor.bin.visualItemRect(editor.bin.item(0)).height(), card.sizeHint().height())
                self.assertGreater(timeline_module.ROW_HEIGHT, 46)
                self.assertEqual(editor.right_tabs.currentIndex(), 2)
                self.assertEqual(editor.inspector_title.text(), '工程')
                tools = [editor.tool_rail.layout().itemAt(i).widget() for i in range(editor.tool_rail.layout().count())]
                self.assertEqual(len(tools), 7)
                original = [tool.y() for tool in tools]
                gaps = [b-a for a, b in zip(original, original[1:])]
                self.assertLessEqual(max(gaps) - min(gaps), 1)
                self.assertGreaterEqual(editor.timeline_scroll.viewport().height(),
                                        timeline_module.RULER_HEIGHT + timeline_module.ROW_HEIGHT*5)
                heights = editor.vertical.sizes()
                editor.vertical.setSizes([heights[0]-80, heights[1]+80])
                app.processEvents()
                self.assertEqual(original, [tool.y() for tool in tools])
                editor.vertical.setSizes(heights)
                editor.focus_button.click()
                self.assertTrue(editor.materials.isHidden() and editor.inspector.isHidden())
                editor.focus_button.click()
                self.assertTrue(editor.materials.isVisible() and editor.inspector.isVisible())
                editor.select_item(audio)
                self.assertTrue(editor.sound_card.isVisible())
                app.processEvents()
                field = editor.fields['volume']
                self.assertTrue(field.isVisible() and field.width() >= 64)
                self.assertTrue(editor.inspector.rect().contains(field.mapTo(editor.inspector, field.rect().bottomRight())))
                if args.screenshots:
                    host.grab().save(str(args.screenshots/'audio-controls.png'))
                self.assertFalse(editor.clip_card.isVisible())
                self.assertFalse(editor.fields['at'].isVisible())
                editor.more_button.click()
                self.assertTrue(editor.fields['at'].isVisible())
                editor.more_button.click()
                editor.select_item(video)
                self.assertTrue(editor.clip_card.isVisible())
                self.assertEqual(editor.inspector_title.text(), '画面')
                app.processEvents()
                if args.screenshots:
                    host.grab().save(str(args.screenshots/'image-controls.png'))
                self.assertTrue(editor.link_button.isChecked())
                hit = next(row for row in editor.timeline.blocks if row[0]['id'] == video)
                editor.clip_menu(hit[3].center().toPoint())
                self.assertIn('解除', editor.clip_actions.actions()[0].text())
                editor.clip_actions.actions()[0].trigger()
                editor.clip_actions.close()
                self.assertIsNone(project.linked_partner(doc.data, video))
                editor.link_button.click()
                self.assertTrue(project.linked_partner(doc.data, video))
                editor.select_items(set())
                self.assertTrue(editor.link_button.isEnabled())
                editor.link_button.click()
                self.assertIsNone(project.linked_partner(doc.data, video))
                self.assertFalse(project.read_project(doc.path)['link_new_media'])
                editor.link_button.click()
                self.assertTrue(project.linked_partner(doc.data, video))
                editor.select_item(video)
                revision = doc.revision
                slider = editor.field_rows['scale'].slider
                slider.setSliderDown(True)
                slider.setValue(1150)
                slider.setValue(1250)
                self.assertAlmostEqual(editor.inspector_draft['x'], -.125)
                slider.setSliderDown(False)
                self.assertEqual(doc.revision, revision+1)
                self.assertAlmostEqual(editor.selected()[0]['w'], 1.25)
                editor.history(False)
                self.assertEqual(editor.selected()[0]['w'], 1)
                editor.seek(1.25)
                until(lambda: not editor.preview_dirty)
                runtime = editor.runtime
                def red():
                    frame = runtime.last_frame
                    return frame.pixelColor(round(frame.width()*.8), frame.height()//2).red()
                until(lambda: red() > 200)
                original_render = doc.data['render'].copy()
                clock, revision = runtime.clock, doc.revision
                editor.preview_quality.setCurrentIndex(editor.preview_quality.findData(640))
                self.assertLessEqual(max(runtime.last_frame.width(), runtime.last_frame.height()), 640)
                self.assertIs(runtime.clock, clock)
                self.assertEqual(doc.revision, revision)
                self.assertEqual(hub.preferences['project_layout']['preview_limit'], 640)
                editor.preview_quality.setCurrentIndex(editor.preview_quality.findData(960))
                self.assertEqual(doc.data['render'], original_render)
                editor.effect_button.click()
                self.assertTrue(editor.effects.isVisible())
                editor.effects.tiles['mono'].click()
                self.assertEqual(editor.selected()[0]['effect'], 'mono')
                until(lambda: not editor.preview_dirty and 15 < red() < 180)
                editor.fields['effect_strength'].setValue(45)
                editor.flush_edits()
                self.assertAlmostEqual(editor.selected()[0]['effect_strength'], .45)
                if args.screenshots:
                    app.processEvents()
                    host.grab().save(str(args.screenshots/'video-effects.png'))
                editor.transition_button.click()
                editor.transitions.tiles['white'].click()
                editor.fields['transition_duration'].setValue(1.2)
                editor.flush_edits()
                self.assertAlmostEqual(editor.selected()[0]['transition_duration'], 1.2)
                self.assertTrue(editor.position > editor.selected()[2] - .6)
                if args.screenshots:
                    app.processEvents()
                    host.grab().save(str(args.screenshots/'video-transitions.png'))
                for _ in range(4):
                    editor.history(False)
                self.assertNotIn('effect', editor.selected()[0])
                self.assertNotIn('transition', editor.selected()[0])
                editor.transition_button.click()
                editor.seek(1.25)
                until(lambda: not editor.preview_dirty and red() > 200)
                editor.fields['x'].setValue(-56)
                until(lambda: red() < 15)
                until(lambda: editor.inspector_draft is None)
                self.assertEqual(next(row['x'] for row in project.read_project(doc.path)['layers'] if row['id'] == video), -.56)
                self.assertEqual(editor.selected()[0]['x'], -.56)

                timeline = editor.timeline
                editor.select_item('')
                self.assertTrue(editor.split_button.isEnabled())
                editor.split_button.click()
                self.assertTrue(timeline.cut_mode)
                self.assertFalse(timeline.cursor().pixmap().isNull())
                _, _, _, rect, _ = next(row for row in timeline.blocks if row[0]['id'] == audio)
                editor.seek(1.25)
                point = QPoint(round(timeline.x(timeline.position)+5), round(rect.center().y()))
                editor.timeline_scroll.ensureVisible(point.x(), point.y(), 0, 10)
                app.processEvents()
                move = QMouseEvent(QEvent.MouseMove, QPointF(point), QPointF(timeline.mapToGlobal(point)),
                                   Qt.NoButton, Qt.NoButton, Qt.NoModifier)
                app.sendEvent(timeline, move)
                self.assertIsNotNone(timeline.cut_hover, (point, rect, timeline.visible_window(), timeline.position))
                self.assertAlmostEqual(timeline.cut_hover[1], timeline.position)
                QTest.mouseClick(timeline, Qt.LeftButton, pos=point)
                self.assertEqual(len([row for row in doc.data['layers'] if row['kind'] == 'audio']), 2)
                self.assertAlmostEqual(next(row['at'] for row in doc.data['layers'] if row['kind'] == 'audio' and row['id'] != audio), 1.25, delta=.02)
                self.assertEqual(len([row for row in doc.data['layers'] if row['kind'] == 'video']), 2)
                QTest.keyClick(timeline, Qt.Key_Escape)
                self.assertFalse(timeline.cut_mode or editor.split_button.isChecked())

                if args.native:
                    editor.preview.core.command('keypress', 'c')
                    until(lambda: timeline.cut_mode)
                    editor.preview.core.command('keypress', 'v')
                    until(lambda: not timeline.cut_mode)
                    editor.preview.core.command('keypress', 'n')
                    until(lambda: not editor.snap.isChecked())
                    editor.preview.core.command('keypress', 'n')
                    until(lambda: editor.snap.isChecked())
                    editor.preview.core.command('keypress', 'Ctrl+z')
                    until(lambda: len(doc.data['layers']) == 2)
                    editor.preview.core.command('keypress', 'SPACE')
                    until(lambda: editor.playing)
                    editor.preview.core.command('keypress', 'SPACE')
                    until(lambda: not editor.playing)
                else:
                    host.activateWindow()
                    editor.volume.setFocus()
                    app.processEvents()
                    QTest.keyClick(editor.volume, Qt.Key_Z, Qt.ControlModifier)
                    self.assertEqual(len(doc.data['layers']), 2)
                    QTest.keyClick(editor.volume, Qt.Key_Space)
                    self.assertTrue(editor.playing)
                    QTest.keyClick(editor.volume, Qt.Key_Space)
                    self.assertFalse(editor.playing)
                    editor.right_tabs.setCurrentIndex(2)
                    editor.title.setFocus()
                    editor.title.setCursorPosition(len(editor.title.text()))
                    QTest.keyClick(editor.title, Qt.Key_Space)
                    self.assertTrue(editor.title.text().endswith(' '))
                    self.assertFalse(editor.playing)

                folder = self.root/'billfish'
                child = folder/'Images'
                child.mkdir(parents=True)
                (folder/'.bf').mkdir()
                shutil.copyfile(self.image, child/'sticker.png')
                shutil.copyfile(self.image, folder/'.bf'/'thumbnail.png')
                library = editor.external_library
                editor.connect_library()
                self.assertIs(editor.asset_pages.currentWidget(), library)
                picker = library.picker
                self.assertTrue(picker.testOption(QFileDialog.DontUseNativeDialog))
                self.assertTrue(picker.isVisible())
                ticks = []
                QTimer.singleShot(0, lambda: ticks.append(True))
                until(lambda: bool(ticks))
                picker.setDirectory(str(folder))
                app.processEvents()
                picker.findChild(QLineEdit, 'fileNameEdit').clear()
                picker.accept()
                until(lambda: library.picker is None)
                self.assertEqual(library.root, folder)
                gallery = library.gallery.model()
                until(lambda: not gallery.loading and gallery.rowCount() == 1)
                self.assertTrue(library.gallery.isVisible() and not library.tree.isVisible())
                self.assertEqual(gallery.index(0, 0).data(), 'sticker.png')
                until(lambda: child/'sticker.png' in gallery.cache)
                library.search.setText('thumbnail')
                self.assertEqual(gallery.rowCount(), 0)
                library.search.setText('images')
                self.assertEqual(gallery.rowCount(), 1)
                library.kind.setCurrentIndex(library.kind.findData('视频'))
                self.assertEqual(gallery.rowCount(), 0)
                library.kind.setCurrentIndex(0)
                library.search.clear()
                library.browse.click()
                self.assertTrue(library.tree.isVisible() and not library.gallery.isVisible())
                until(lambda: library.filter.rowCount(library.tree.rootIndex()) == 1)
                parent = QPersistentModelIndex(library.filter.index(0, 0, library.tree.rootIndex()))
                self.assertEqual(parent.data(), 'Images')
                library.tree.expand(QModelIndex(parent))
                until(lambda: parent.isValid() and library.filter.rowCount(QModelIndex(parent)) == 1)
                library.add_paths([library.filter.index(0, 0, QModelIndex(parent))])
                until(lambda: not editor.imports)
                self.assertIn(str(child/'sticker.png'), doc.data['media'])
                self.assertEqual(hub.preferences['project_external_library'], str(folder))
                library.disconnect_button.click()
                self.assertTrue((child/'sticker.png').is_file() and library.root is None)
                shutil.copyfile(self.red, child/'video.mp4')
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(str(child/'sticker.png'))])
                enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                app.sendEvent(library, enter)
                self.assertTrue(enter.isAccepted())
                drop = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                app.sendEvent(library, drop)
                self.assertTrue(drop.isAccepted())
                self.assertIsNone(library.root)
                for control in (library.stores, library.kind, editor.preview_quality, editor.stage_scale):
                    self.assertTrue(editor.isAncestorOf(control))
                until(lambda: library.root == folder)
                until(lambda: gallery.rowCount() == 2 and len(gallery.cache) == 2)
                self.assertEqual(Path(gallery.mimeData([gallery.index(1, 0)]).urls()[0].toLocalFile()), child/'video.mp4')
                self.assertNotIn(str(child/'video.mp4'), doc.data['media'])
                editor.asset_tabs.setCurrentIndex(0)
                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('素材库'))
                self.assertTrue(gallery.indexed)
                self.assertEqual(len(gallery.cache), 2)
                if args.screenshots:
                    host.grab().save(str(args.screenshots/'library-connected.png'))
                library.connect_folder(str(child))
                self.assertEqual(library.stores.count(), 2)
                library.stores.setCurrentIndex(library.stores.findData(str(folder)))
                self.assertEqual(library.root, folder)
                self.assertTrue(library.gallery.isVisible())

                editor.panes.setSizes([175, 800, 300])
                app.processEvents()
                self.assertEqual([editor.asset_tabs.tabText(i) for i in range(editor.asset_tabs.count())],
                                 ['素材', '文字', '贴纸', '字幕', '素材库'])
                self.assertGreater(editor.asset_tabs.tabRect(4).left(), editor.asset_tabs.tabRect(0).right())
                self.assertTrue(editor.asset_tabs.rect().contains(editor.asset_tabs.tabRect(4)))
                for page in ('贴纸', '文字'):
                    editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index(page))
                    app.processEvents()
                    choices = editor.asset_pages.currentWidget().widget()
                    self.assertTrue(all(button.geometry().right() < choices.width() for button in choices.buttons))
                    self.assertGreater(choices.buttons[-1].y(), choices.buttons[0].y())

                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('贴纸'))
                stickers = editor.asset_pages.currentWidget().widget()
                self.assertEqual(stickers.group.currentText(), '全部')
                stickers.mode.setCurrentIndex(1)
                self.assertTrue(stickers.mode.currentData())
                editor.seek(1.25)
                until(lambda: not editor.preview_dirty)
                frame = editor.stage.frame()
                native_size = editor.preview.core.osd_dimensions or {}
                drop_point = QPoint(round((frame.left()+frame.width()*.68)*editor.preview.width()
                                          /(native_size.get('w') or editor.preview.width())),
                                    round((frame.top()+frame.height()*.40)*editor.preview.height()
                                          /(native_size.get('h') or editor.preview.height())))
                mime = QMimeData()
                mime.setData(STICKER_MIME, '1:😀'.encode())
                enter = QDragEnterEvent(drop_point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                drop = QDropEvent(QPointF(drop_point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                app.sendEvent(editor.preview, enter)
                app.sendEvent(editor.preview, drop)
                self.assertTrue(enter.isAccepted() and drop.isAccepted())
                item = editor.selected()[0]
                self.assertEqual(item['sticker_motion'], 'bounce')
                self.assertAlmostEqual(item['x']+item['w']/2, .68, delta=.02)
                self.assertAlmostEqual(item['y']+item['h']/2, .40, delta=.02)
                self.assertGreater(item['track'], 1)
                editor.history(False)
                self.assertFalse(any(row['kind'] == 'image' for row in doc.data['layers']))
                editor.history(True)
                self.assertTrue(any(row.get('sticker_motion') == 'bounce' for row in project.read_project(doc.path)['layers']))

                editor.asset_tabs.setCurrentIndex(tuple(editor.asset_sections).index('字幕'))
                panel = editor.subtitle_panel
                self.assertIs(editor.asset_pages.currentWidget().widget(), panel.recognition_page)
                self.assertIs(editor.right_tabs.currentWidget(), panel)
                speech = panel.recognition_page
                self.assertTrue(speech.start.isVisible() and speech.start.isEnabled())
                self.assertTrue(editor.materials.isAncestorOf(speech.start))
                self.assertFalse(speech.target.isVisible())
                self.assertEqual(speech.language.currentData(), '')
                speech.language.setCurrentIndex(speech.language.findData('Chinese'))
                speech.output.setCurrentIndex(2)
                self.assertEqual(speech.mode, 'bilingual')
                self.assertTrue(speech.target.isVisible())
                speech.target.setCurrentIndex(speech.target.findData('ja'))
                app.processEvents()
                self.assertLessEqual(speech.width(), editor.asset_pages.currentWidget().viewport().width())
                self.assertLess(speech.output.tabRect(2).right(), speech.output.width())
                if args.screenshots:
                    app.processEvents()
                    host.grab().save(str(args.screenshots/'caption-options.png'))
                self.assertTrue(speech.source.findData(1) >= 0)
                self.assertEqual(editor.timeline.rows[0], ('subtitle', 0))
                self.assertTrue(editor.caption_menu.actions()[0].isEnabled())
                fake_result = {'cues': [{'start': .2, 'end': .9, 'text': '识别字幕'}], 'message': '已识别'}
                with patch.object(panel, 'recognition_paths', return_value=(('', ''), None)):
                    panel.update_model_label()
                    self.assertEqual(speech.start.text(), '连接同传模型')
                    with patch.object(panel, 'setup_transcription') as setup:
                        speech.start.click()
                        setup.assert_called_once()
                    self.assertIsNone(panel.recognition)
                    with patch('ddcut_ranges_test.subtitle_recognition.validate_runtime'), patch(
                            'ddcut_ranges_test.subtitle_recognition.translation_files', side_effect=ValueError):
                        panel.update_model_label()
                        self.assertEqual(speech.start.text(), '连接翻译模型')
                        speech.output.setCurrentIndex(0)
                        self.assertTrue(speech.target.isHidden())
                        self.assertFalse(speech.configure)
                        speech.output.setCurrentIndex(2)
                def stream(job, *args, publish, **kwargs):
                    publish(dict(start=.2, end=.9, text='临时原文'))
                    job.cancel.wait(6)
                    media.check_cancel(job)
                    return fake_result

                with patch('ddcut_ranges_test.subtitle_recognition.validate_runtime'), patch(
                        'ddcut_ranges_test.subtitle_recognition.translation_files', return_value=(None, Path('model.gguf'))), patch(
                        'ddcut_ranges_test.subtitle_panel.transcribe_project', side_effect=stream):
                    panel.update_model_label()
                    original = deepcopy(doc.data.get('subtitles', []))
                    speech.start.click()
                    until(lambda: panel.rows.topLevelItemCount() and panel.rows.topLevelItem(0).text(1) == '临时原文')
                    block = next(b for b in editor.timeline.blocks if b[0].get('draft'))
                    self.assertEqual(block[0]['text'], '临时原文')
                    self.assertEqual(doc.data.get('subtitles', []), original)
                    editor.timeline.captionRequested.emit(block[0]['id'])
                    self.assertEqual(panel.text.textCursor().selectedText(), '临时原文')
                    panel.text.setPlainText('逐句校对')
                    until(lambda: panel.rows.topLevelItem(0).text(1) == '逐句校对')
                    panel.draft.incoming.put(dict(start=.2, end=.9, text='临时原文\nTranslation'))
                    until(lambda: panel.text.toPlainText() == '逐句校对\nTranslation')
                    speech.cancel.click()
                    until(lambda: panel.recognition is None)
                    self.assertFalse(any(b[0].get('draft') for b in editor.timeline.blocks))
                    self.assertEqual(doc.data.get('subtitles', []), original)
                    self.assertEqual(project.read_project(doc.path).get('subtitles', []), original)
                with patch('ddcut_ranges_test.subtitle_recognition.validate_runtime'), patch(
                        'ddcut_ranges_test.subtitle_recognition.translation_files', return_value=(None, Path('Qwen3-1.7B.gguf'))), patch(
                        'ddcut_ranges_test.subtitle_panel.transcribe_project', return_value=fake_result) as recognize:
                    panel.update_model_label()
                    speech.source.setCurrentIndex(speech.source.findData(1))
                    speech.start.click()
                    self.assertIsNotNone(panel.recognition)
                    self.assertTrue(speech.progress.isVisible() and speech.cancel.isVisible())
                    self.assertFalse(speech.language.isEnabled())
                    until(lambda: panel.recognition is None)
                    self.assertTrue(speech.language.isEnabled() and speech.progress.isHidden())
                    options = dict(recognize.call_args.kwargs)
                    self.assertTrue(callable(options.pop('publish')))
                    self.assertEqual(options, {'mode': 'bilingual', 'target': 'ja', 'language': 'Chinese', 'translation': None})
                    recognized_layers = recognize.call_args.args[2]['layers']
                    self.assertTrue(any(row['kind'] == 'audio' and row['track'] == 1 and row['volume']
                                        for row in recognized_layers))
                self.assertEqual(panel.rows.topLevelItem(0).text(0), '00:00')
                self.assertGreater(panel.rows.columnWidth(0), panel.rows.fontMetrics().horizontalAdvance('00:00:00'))
                self.assertEqual(panel.rows.topLevelItem(0).text(1), '识别字幕')
                self.assertEqual(project.read_project(doc.path)['subtitles'][0]['text'], '识别字幕')
                panel.pick(panel.rows.topLevelItem(0))
                self.assertAlmostEqual(editor.position, .2, delta=.1)
                if args.screenshots:
                    app.processEvents()
                    host.grab().save(str(args.screenshots/'project-caption-editor.png'))
                panel.text.setPlainText('已校对')
                until(lambda: panel.rows.topLevelItem(0).text(1) == '已校对')
                self.assertEqual(project.read_project(doc.path)['subtitles'][0]['text'], '已校对')
                editor.history(False)
                self.assertEqual(panel.rows.topLevelItem(0).text(1), '识别字幕')
                panel.text.setPlainText('准备撤销')
                editor.history(False)
                self.assertEqual(panel.text.toPlainText(), '识别字幕')
                panel.tabs.setCurrentIndex(1)
                panel.fields['background'].setChecked(True)
                self.assertTrue(doc.data['subtitle_style']['background'])
                self.assertEqual(panel.tabs.currentIndex(), 1)
                def choose_srt_only(dialog):
                    burn = next(box for box in dialog.findChildren(QCheckBox) if box.text() == '将字幕压入视频')
                    self.assertTrue(burn.isChecked())
                    burn.setChecked(False)
                    return QFileDialog.Accepted
                with patch.object(QFileDialog, 'exec', choose_srt_only), patch.object(
                        QFileDialog, 'selectedFiles', return_value=[str(self.root/'caption-choice.mp4')]), patch.object(
                        editor, 'export_to') as export:
                    editor.export()
                export.assert_called_once_with(str(self.root/'caption-choice.mp4'), burn_subtitles=False)
                self.assertTrue(doc.data.get('burn_subtitles', True))
                editor.history(False)
                editor.history(False)
                self.assertEqual(panel.rows.topLevelItemCount(), 0)
                editor.change(lambda data: apply_transcript(data, [
                    dict(start=.15, end=.85, text='开场'), dict(start=.85, end=1.75, text='第二句'),
                    dict(start=1.75, end=2.25, text='第三句')]))
                first, second, third = [cue['id'] for cue in doc.data['subtitles']]
                editor.select_item(first)
                panel.tabs.setCurrentIndex(1)
                panel.scope.buttons['current'].click()
                panel.fields['underline'].click()
                editor.select_items({first, second})
                self.assertEqual(panel.tabs.currentIndex(), 1)
                self.assertEqual(panel.scope.value(), 'selected')
                panel.style_page.animation.setCurrentIndex(panel.style_page.animation.findData('pop'))
                cues = project.read_project(doc.path)['subtitles']
                self.assertTrue(cues[0]['style']['underline'])
                self.assertNotIn('underline', cues[1]['style'])
                self.assertTrue(all(cue['style']['animation'] == 'pop' for cue in cues[:2]))
                self.assertNotIn('style', cues[2])
                editor.history(False)
                self.assertEqual(doc.data['subtitles'][0]['style'], {'underline': True})
                self.assertNotIn('style', doc.data['subtitles'][1])
                editor.select_item(third)
                self.assertEqual(panel.tabs.currentIndex(), 1)
            finally:
                view.close()
                hub.close()
                host.close()
                host.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_new_toolbar_defaults_preserve_existing_shortcuts(self):
        from ddcut_ranges_test.shortcut_bindings import sequence
        preferences = {'keyboard_shortcuts': {'project_split': 'C'}}
        self.assertEqual(sequence(preferences, 'project_split').toString(), 'C')
        self.assertTrue(sequence(preferences, 'project_knife').isEmpty())
        self.assertEqual(sequence({}, 'project_knife').toString(), 'C')

    def test_dynamic_stickers_keep_phase_across_export(self):
        from ddcut_ranges_test.emoji_stickers import EMOJI, MOTIONS, sticker_pose
        self.assertEqual(set(EMOJI), set(MOTIONS))
        self.assertTrue(all(sticker_pose(name, .38) != sticker_pose(name, 0) for name in set(MOTIONS.values())))
        data = project.new_project(free_tracks=True)
        data.update(render={'width': 320, 'height': 180, 'fps': 25})
        data['media'][str(self.image)] = deepcopy(self.media_info[str(self.image)])
        project.place_media(data, str(self.image), 0, 2)
        data['layers'][0].update(x=.35, y=.35, w=.25, h=.25, duration=1, sticker_motion='bounce')
        graphics = engine.ProjectGraphics(data, 320, 180)
        def top_green(image):
            return next(y for y in range(image.height()) if image.pixelColor(148, y).green() > 150)
        difference = top_green(graphics.frame_at(.01))-top_green(graphics.frame_at(.36))
        self.assertGreater(difference, 6)
        output = self.root/'dynamic-sticker.mp4'
        engine.render_project(media.Job('emoji motion', 'test'), ffmpeg, data, output, self.root/'work')
        def exported(stamp):
            frame = self.root/f'motion-{stamp}.png'
            run(ffmpeg, '-v', 'error', '-ss', str(stamp), '-i', output, '-frames:v', '1', str(frame))
            return QImage(str(frame))
        self.assertAlmostEqual(top_green(exported(0))-top_green(exported(.36)), difference, delta=2)

    def test_independent_tracks_migrate_save_and_export(self):
        from ddcut_ranges_test.subtitles import placed_cues, set_cue
        data, first, second = self.document()
        set_cue(data, '', 1, 1.5, 'existing caption')
        overlay = project.add_layer(data, 'image', 2, str(self.image))
        legacy = project.placed_layers(data)[0][1:]
        project.use_free_tracks(data)
        self.assertEqual(data['clips'], [])
        self.assertEqual([(item['kind'], item['at'], item['volume']) for item in data['layers'][:3]],
                         [('video', 0, 0), ('audio', 0, 1), ('video', 4, 0)])
        self.assertEqual(placed_cues(data)[0][1:], (1, 1.5))
        self.assertEqual(next((a, b) for item, a, b in project.placed_layers(data) if item['id'] == overlay), legacy)
        path = self.root/'independent.ddcut.json'
        doc = project.ProjectDocument(path, data)
        doc.save()
        voice = next(item for item in data['layers'] if item['kind'] == 'audio')
        doc.commit(lambda _: voice.update(at=1))
        restored = project.read_project(path)
        self.assertEqual(project.placed_layers(restored)[1][1], 1)
        self.assertEqual(project.placed_layers(restored)[0][1], 0)
        output = self.root/'independent.mp4'
        result = engine.render_project(media.Job('independent', 'test'), ffmpeg, restored, output, self.root/'work')
        self.assertAlmostEqual(result['actual_duration'], 6, delta=.08)
        self.assertTrue(Path(result['subtitle_path']).is_file())
        pcm = run(ffmpeg, '-v', 'error', '-i', output, '-map', '0:a', '-ac', '1', '-ar', '8000',
                  '-f', 's16le', '-').stdout
        samples = array('h', pcm)
        self.assertLess(max(map(abs, samples[:6000])), 10)
        self.assertGreater(max(map(abs, samples[12000:16000])), 500)

    def test_hidden_muted_tracks_keep_export_length_without_picture_or_sound(self):
        from ddcut_ranges_test.project_track_state import toggle_track
        data = project.new_project(free_tracks=True)
        data['media'] = deepcopy(self.media_info)
        data['render'] = {'width': 320, 'height': 180, 'fps': 20}
        project.append_clip(data, str(self.red), 0, 1)
        audible = audio_preview.audio_signature(data)
        toggle_track(data, 'audio', 1, 'muted')
        self.assertNotEqual(audible, audio_preview.audio_signature(data))
        toggle_track(data, 'visual', 1, 'hidden')
        output = self.root/'disabled-tracks.mp4'
        result = engine.render_project(media.Job('silence', 'export'), ffmpeg, data, output, self.root/'work')
        self.assertAlmostEqual(result['actual_duration'], 1, delta=.08)
        pcm = run(ffmpeg, '-v', 'error', '-i', output, '-map', '0:a:0', '-f', 's16le', '-').stdout
        self.assertTrue(pcm)
        self.assertLess(max(map(abs, array('h', pcm))), 10)
        pixels = run(ffmpeg, '-v', 'error', '-i', output, '-frames:v', '1',
                     '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-').stdout
        self.assertLess(max(pixels), 5)

    def test_missing_media_cancel_and_no_overwrite(self):
        value, first, _ = self.document()
        copied = deepcopy(value)
        missing = str(self.root/'missing.mp4')
        copied['media'][missing] = dict(copied['media'].pop(str(self.red)), path=missing)
        copied['clips'][0]['source'] = missing
        with self.assertRaisesRegex(FileNotFoundError, '缺失'):
            engine.render_project(media.Job('missing', 'export'), ffmpeg, copied, self.root/'missing-out.mp4', self.root/'work')
        target = self.root/'keep.mp4'
        target.write_bytes(b'keep existing')
        with self.assertRaises(FileExistsError):
            engine.render_project(media.Job('overwrite', 'export'), ffmpeg, value, target, self.root/'work')
        self.assertEqual(target.read_bytes(), b'keep existing')
        job = media.Job('cancel', 'export')
        job.cancel.set()
        with self.assertRaises(media.Cancelled):
            engine.render_project(job, ffmpeg, value, self.root/'cancelled.mp4', self.root/'work')
        self.assertFalse((self.root/'cancelled.mp4').exists())
        self.assertFalse(list((self.root/'work').glob('project-*')))

    def test_rotated_visual_order_legacy_migration_and_export(self):
        value = project.new_project('混合视觉轨道')
        value['media'] = deepcopy(self.media_info)
        value['render'] = {'width': 320, 'height': 180, 'fps': 20}
        project.append_clip(value, str(self.red), 0, 1)
        project.add_layer(value, 'image', 0, str(self.image))
        image = value['layers'][-1]
        image.update(x=.2, y=.2, w=.5, h=.2, rotation=90, duration=1, track=1)
        project.add_layer(value, 'video', 0, str(self.blue))
        video = value['layers'][-1]
        video.update(x=.2, y=.2, w=.5, h=.2, rotation=90, duration=1, track=2)
        def picture(name):
            target = self.root/(name+'.mp4')
            engine.render_project(media.Job('rotated layers', 'export'), ffmpeg, value, target, self.root/'work')
            frame = self.root/(name+'.png')
            run(ffmpeg, '-y', '-v', 'error', '-ss', '0.5', '-i', target, '-frames:v', '1', frame)
            if args.screenshots:
                shutil.copyfile(frame, args.screenshots/frame.name)
            return QImage(str(frame))
        result = picture('video-over-image')
        self.assertGreater(result.pixelColor(144, 110).blue(), 180)
        self.assertGreater(result.pixelColor(90, 54).red(), 180)
        image['track'], video['track'] = 3, 2
        result = picture('image-over-video')
        self.assertGreater(result.pixelColor(144, 110).green(), 180)
        self.assertGreater(result.pixelColor(90, 54).red(), 180)
        # Graphics above and below a video must both survive in the same output.
        project.add_layer(value, 'image', 0, str(self.image))
        value['layers'][-1].update(x=.75, y=.65, w=.1, h=.1, duration=1, track=1, opacity=.5)
        result = picture('graphics-around-video')
        self.assertAlmostEqual(result.pixelColor(260, 125).green(), 128, delta=15)
        self.assertAlmostEqual(result.pixelColor(260, 125).red(), 128, delta=15)
        self.assertGreater(result.pixelColor(144, 110).green(), 180)
        legacy = deepcopy(value)
        legacy.pop('visual_order')
        legacy['layers'][0]['track'] = 1
        legacy['layers'][1]['track'] = 9
        legacy['layers'][0].pop('rotation')
        path = self.root/'legacy-layers.ddcut.json'
        project.write_project(path, legacy)
        restored = project.read_project(path)
        self.assertEqual(restored['visual_order'], 'mixed')
        self.assertGreater(restored['layers'][0]['track'], restored['layers'][1]['track'])
        self.assertEqual(restored['layers'][0].get('rotation', 0), 0)
        invalid = deepcopy(value)
        invalid['layers'][0]['rotation'] = float('nan')
        with self.assertRaises(ValueError):
            project.validate(invalid)

    def test_canvas_drag_commits_release_position_and_ignores_idle_motion(self):
        from ddcut_ranges_test.project_stage import ProjectStage
        from PySide6.QtCore import QRectF
        from PySide6.QtWidgets import QWidget

        editor = QWidget()
        editor.preview = QWidget(editor)
        editor.preview.core = None
        editor.preview_dirty = False
        editor.document = object()
        editor.snap = Mock()
        editor.snap.isChecked.return_value = False
        editor.place_item = Mock()
        stage = ProjectStage(editor)
        frame = QRectF(0, 0, 400, 300)
        item = dict(id='sticker', kind='image', x=.1, y=.2, w=.25, h=.25, rotation=0)
        origin = QPointF(100, 100)
        stage.drag = dict(item=item, draft=dict(item), origin=origin, last_point=origin, frame=frame, mode='move')
        with patch.object(stage, 'frame', return_value=frame) as read_frame, patch.object(stage, 'update') as draw:
            stage.pointer('move', origin + QPointF(10, 15))
            stage.pointer('move', origin + QPointF(20, 15))
            stage.pointer('move', origin + QPointF(40, 15))
            self.assertEqual(draw.call_count, 3)
            self.assertAlmostEqual(stage.drag['draft']['x'], .2)
            stage.pointer('move', origin + QPointF(40, 15))
            self.assertEqual(draw.call_count, 3)
            stage.pointer('up', origin + QPointF(80, 30))
            editor.place_item.assert_called_once()
            identity, values = editor.place_item.call_args.args
            self.assertEqual(identity, item['id'])
            self.assertAlmostEqual(values['x'], .3)
            self.assertAlmostEqual(values['y'], .3)
            draw.reset_mock()
            read_frame.reset_mock()
            stage.pointer('move', origin)
            draw.assert_not_called()
            read_frame.assert_not_called()
            editor.playing = True
            stage.pointer('down', origin)
            stage.pointer('up', origin)
            self.assertTrue(editor.playing)
            self.assertIsNone(stage.drag)
            self.assertEqual(editor.place_item.call_count, 1)

    def test_reopen_uses_cached_frames_and_gallery_thumbnails(self):
        from ddcut_ranges_test import project_timeline_media as film, project_library_grid as grid
        work = self.root/'preview-cache'
        job = media.Job('preview','test')
        source = self.root/'replaceable.mp4'
        shutil.copyfile(self.red, source)
        first = film.read_frame(job, ffmpeg, work, str(source), .25)
        self.assertGreater(QImage.fromData(first).pixelColor(48, 27).red(), 180)
        with patch.object(film, 'extract_frame', wraps=film.extract_frame) as decode:
            self.assertEqual(first, film.read_frame(job, ffmpeg, work, str(source), .25))
            decode.assert_not_called()
            film.read_frame(job, ffmpeg, work, str(source), .75)
            shutil.copyfile(self.blue, source)
            replaced = film.read_frame(job, ffmpeg, work, str(source), .25)
            self.assertGreater(QImage.fromData(replaced).pixelColor(48, 27).blue(), 180)
            self.assertEqual(decode.call_count, 2)
        self.assertFalse(grid.preview(job, self.image, ffmpeg, work).isNull())
        with patch.object(grid, 'QImageReader', side_effect=AssertionError('decoded twice')):
            self.assertFalse(grid.preview(job, self.image, ffmpeg, work).isNull())
        source.unlink()
        self.assertFalse(film.read_frame(job, ffmpeg, work, str(source), .25))

    def test_alignment_and_preview_controls(self):
        from ddcut_ranges_test.project_editor import ProjectEditor
        from ddcut_ranges_test.project_tools import PreviewSelect, ProjectToolButton
        item = dict(id='a', kind='video', x=.25, y=.12, w=.4, h=.28)
        editor = Mock()
        editor.selected.return_value = (item, 0, 1)
        for side, x in [('left', 0), ('right', .6)]:
            ProjectEditor.place_selected(editor, side)
            editor.place_item.assert_called_with('a', {'x': x})
        ProjectEditor.place_selected(editor, 'center')
        editor.place_item.assert_called_with('a', dict(x=.3, y=.36, w=.4, h=.28))
        self.assertEqual(len({ProjectToolButton.PATHS[k] for k in ('transition','left','center','right')}),4)
        box = PreviewSelect()
        self.addCleanup(dispose_test_widget, box)
        original = app.isEffectEnabled(Qt.UI_AnimateCombo)
        with patch.object(SelectControl, 'showPopup', side_effect=lambda: self.assertFalse(
                app.isEffectEnabled(Qt.UI_AnimateCombo))):
            box.showPopup()
        self.assertEqual(app.isEffectEnabled(Qt.UI_AnimateCombo), original)

    def test_stage_handles_submit_only_visible_bounds_including_snap_guides(self):
        from ddcut_ranges_test.project_stage import ProjectStage
        from PySide6.QtCore import QRectF
        from PySide6.QtWidgets import QWidget

        editor = QWidget()
        editor.preview = QWidget(editor)
        core = editor.preview.core = Mock(osd_dimensions={'w': 1200, 'h': 800})
        editor.playing, editor.preview_dirty, editor.runtime = False, False, None
        stage = ProjectStage(editor)
        stage.core = core
        item = dict(id='sticker', kind='image', x=.2, y=.3, w=.12, h=.1, rotation=25)
        stage.drag = dict(draft=item, frame=QRectF(0, 0, 1200, 800))
        with patch.object(stage, 'sync_shortcuts'):
            stage.update()
            args = core.overlay_add.call_args.args
            self.assertTrue(0 < args[1] < 400 and 0 < args[2] < 300)
            self.assertLess(args[6] * args[7], 1200 * 800 // 8)
            self.assertIsInstance(stage.buffer, ctypes.Array)
            self.assertEqual(args[3], '&'+str(ctypes.addressof(stage.buffer)))
            self.assertGreaterEqual(ctypes.sizeof(stage.buffer), args[7] * args[8])
            self.assertTrue(any(bytes(stage.buffer)[:args[7] * args[8]]))
            stage.drag['snap_x'] = True
            stage.update()
            args = core.overlay_add.call_args.args
            self.assertEqual((args[2], args[7]), (0, 800))
            self.assertLessEqual(args[1], 600)
            self.assertGreater(args[1] + args[6], 600)
            stage.drag['snap_x'] = False
            item['x'] = 2
            stage.update()
            core.overlay_remove.assert_called_once_with(63)
            self.assertIsNotNone(stage.drag)
            item['x'] = -.04
            stage.update()
            self.assertTrue(stage.visible)
            self.assertEqual(core.overlay_add.call_args.args[1], 0)

    def test_preview_quality_preserves_aspect_and_canvas(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtWidgets import QWidget
        editor = QWidget()
        editor.preview = QWidget(editor)
        editor.muted = SimpleNamespace(isChecked=lambda: True)
        editor.playback_rate = SimpleNamespace(rate=lambda: 1)
        self.addCleanup(dispose_test_widget, editor)
        editor.preview_quality = SelectControl(editor)
        editor.stage = SimpleNamespace(frame=lambda: QRectF(0, 0, 1920, 1080))
        runtime = preview_module.ProjectPreview(editor)
        self.addCleanup(runtime.close)
        runtime.project = project.new_project('画质')
        render = runtime.project['render'] = dict(width=1920, height=1080, fps=30)
        for limit, size in ((640, (640, 360)), (960, (960, 540)), (1920, (1920, 1080))):
            editor.preview_quality.addItem(str(limit), limit)
            editor.preview_quality.setCurrentIndex(editor.preview_quality.count()-1)
            runtime.draw()
            self.assertEqual(runtime.last_frame.size().toTuple(), size)
            self.assertEqual(render, dict(width=1920, height=1080, fps=30))
        editor.preview_quality.setCurrentIndex(0)
        render.update(width=1080, height=1920)
        runtime.draw()
        self.assertEqual(runtime.last_frame.size().toTuple(), (360, 640))

    def test_preview_overlay_keeps_its_bgra_pixels_independent_of_qimage(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtWidgets import QWidget

        editor = QWidget()
        editor.preview = QWidget(editor)
        editor.muted = SimpleNamespace(isChecked=lambda: True)
        editor.playback_rate = SimpleNamespace(rate=lambda: 1)
        editor.stage = SimpleNamespace(frame=lambda: QRectF(0, 0, 320, 180))
        runtime = preview_module.ProjectPreview(editor)
        runtime.project = project.new_project('图片预览')
        runtime.project['render'] = {'width': 320, 'height': 180, 'fps': 20}
        runtime.display = Mock(osd_dimensions={'w': 320, 'h': 180})
        runtime.draw()
        args = runtime.display.command.call_args.args
        self.assertEqual(args[:2], ('overlay-add', 61))
        self.assertIsInstance(runtime.buffer, ctypes.Array)
        self.assertEqual(args[4], '&'+str(ctypes.addressof(runtime.buffer)))
        size = args[8] * args[9]
        self.assertGreaterEqual(ctypes.sizeof(runtime.buffer), size)
        pixels = bytes(runtime.buffer)[:size]
        self.assertEqual(pixels, runtime.last_frame.constBits().tobytes())
        runtime.last_frame.fill(Qt.red)
        self.assertEqual(bytes(runtime.buffer)[:size], pixels)
        runtime.close()
        self.assertIsNone(runtime.buffer)

    @unittest.skipUnless(args.native, 'Native trim frame check is explicit')
    def test_video_edge_preview_shows_source_and_cancel_does_not_commit(self):
        source = self.root/'trim-colors.mp4'
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:size=320x180:rate=25:d=2',
            '-f', 'lavfi', '-i', 'color=green:size=320x180:rate=25:d=2',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0', '-c:v', 'libx264', '-threads', '1', source)
        hub = media.TaskHub(self.root/'trim-preview')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating)
        host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        try:
            data = project.new_project(free_tracks=True)
            data['media'][str(source)] = engine.inspect_file(media.Job('trim fixture', 'test'), ffmpeg, source, self.root/'work')
            data['render'] = {'width': 320, 'height': 180, 'fps': 25}
            item_id = project.place_media(data, str(source), 0, 1)
            doc = project.ProjectDocument(hub.root/'projects/trim.ddcut.json', data)
            doc.save()
            view.open_project_document(doc)
            editor = view.project_editor
            timeline = editor.timeline
            timeline.snap = False
            editor.seek(.6)
            until(lambda: not editor.preview_dirty)
            revision = doc.revision
            clock = editor.runtime.clock
            original = doc.path.read_bytes()

            def color():
                image = editor.runtime.last_frame
                return image.pixelColor(image.width()//2, image.height()//2)

            def send(kind, x):
                _, _, _, rect, _ = next(block for block in timeline.blocks if block[0]['id'] == item_id)
                point = QPointF(x, rect.center().y())
                QCoreApplication.sendEvent(timeline, QMouseEvent(kind, point, timeline.mapToGlobal(point),
                    Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
                    Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton, Qt.NoModifier))

            self.assertGreater(color().red(), 200)
            left = timeline.x(0) + 2
            send(QEvent.MouseButtonPress, left)
            send(QEvent.MouseMove, left + 2.4*timeline.scale)
            until(lambda: color().green() > 100)
            self.assertEqual(editor.runtime.trim[2:], ('left', 2.4))
            self.assertIn('00:00:02.400', editor.preview_hint.text())
            self.assertEqual(doc.path.read_bytes(), original)
            self.assertIs(editor.runtime.clock, clock)
            self.assertAlmostEqual(editor.position, .6, places=2)
            frame = self.root/'trim-display.png'
            editor.preview.core.command('screenshot-to-file', str(frame), 'window')
            picture = QImage(str(frame))
            self.assertFalse(picture.isNull())
            self.assertGreater(picture.pixelColor(picture.width()//2, picture.height()//2).green(), 100)
            if args.screenshots:
                picture.save(str(args.screenshots/'trim-preview-frame.png'))

            QTest.keyClick(timeline, Qt.Key_Escape)
            until(lambda: color().red() > 200)
            self.assertIsNone(editor.runtime.trim_source)
            self.assertEqual(doc.revision, revision)
            self.assertEqual(doc.path.read_bytes(), original)

            _, _, _, rect, _ = next(block for block in timeline.blocks if block[0]['id'] == item_id)
            right = rect.right()-2
            send(QEvent.MouseButtonPress, right)
            send(QEvent.MouseMove, right - 1.6*timeline.scale)
            until(lambda: color().green() > 100)
            self.assertEqual(editor.runtime.trim[2:], ('right', 2.4))
            self.assertAlmostEqual(editor.runtime.trim[1], 2.36, places=3)
            send(QEvent.MouseButtonRelease, right - 1.6*timeline.scale)
            self.assertIsNone(editor.runtime.trim_source)
            self.assertEqual(doc.revision, revision+1)
            self.assertAlmostEqual(doc.data['layers'][0]['duration'], 2.4)
            editor.history(False)
            self.assertEqual(doc.data['layers'][0]['duration'], 4)
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    @unittest.skipUnless(args.native, 'Native project stage check is explicit')
    def test_native_stage_selection_move_resize_rotate_cancel_history_and_layers(self):
        from ddcut_ranges_test.project_stage import geometry
        hub = media.TaskHub(self.root/'stage-ui')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating)
        host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        try:
            value = project.new_project('画面操作')
            value['media'] = deepcopy(self.media_info)
            value['render'] = {'width': 320, 'height': 180, 'fps': 20}
            project.append_clip(value, str(self.red), 0, 2)
            identity = project.add_layer(value, 'image', 0, str(self.image))
            value['layers'][-1].update(x=.1, y=.1, w=.3, h=.25, duration=2, rotation=25)
            doc = project.ProjectDocument(self.root/'stage.ddcut.json', value)
            doc.save()
            view.open_project_document(doc)
            editor = view.project_editor
            def ready():
                until(lambda: editor.runtime is not None and not editor.preview_dirty and not editor.runtime.error, timeout=30)
            ready()
            editor.seek(.5)
            until(lambda: abs(editor.preview.position()-.5) < .06)
            editor.select_item(identity)
            stage, core = editor.stage, editor.preview.core
            until(lambda: stage.visible)
            frame = self.root/'stage-handles.png'
            core.command('screenshot-to-file', str(frame), 'window')
            picture = QImage(str(frame))
            cyan = sum(picture.pixelColor(x, y).blue() > 150 and picture.pixelColor(x, y).green() > 120
                       and picture.pixelColor(x, y).red() < 80
                       for y in range(0, picture.height(), 2) for x in range(0, picture.width(), 2))
            self.assertGreater(cyan, 30)
            if args.screenshots:
                shutil.copyfile(frame, args.screenshots/frame.name)
            def item():
                return next(row for row in doc.data['layers'] if row['id'] == identity)
            # Route through the real libmpv mouse/key bindings, not just Qt's parent widget.
            bounds = stage.frame()
            center = geometry(item(), bounds)[0].map(QPointF())
            core.command('mouse', round(center.x()), round(center.y()))
            core.command('keydown', 'MBTN_LEFT')
            until(lambda: stage.drag is not None)
            revision = doc.revision
            core.command('mouse', round(center.x()+bounds.width()*.1), round(center.y()+bounds.height()*.1))
            until(lambda: stage.drag['draft']['x'] > .19)
            self.assertEqual(doc.revision, revision)
            core.command('keyup', 'MBTN_LEFT')
            until(lambda: doc.revision == revision+1)
            self.assertAlmostEqual(item()['x'], .2, delta=.01)
            self.assertAlmostEqual(item()['y'], .2, delta=.01)
            ready()
            # Qt input is also supported; use the actual preview surface coordinates.
            def widget_point(point):
                dim = editor.preview.core.osd_dimensions
                return QPoint(round(point.x()*editor.preview.width()/dim['w']), round(point.y()*editor.preview.height()/dim['h']))
            bounds = stage.frame()
            corners = geometry(item(), bounds)[2]
            origin, target = corners[2], corners[0]+(corners[2]-corners[0])*1.2
            revision = doc.revision
            QTest.mousePress(editor.preview, Qt.LeftButton, pos=widget_point(origin))
            QTest.mouseMove(editor.preview, widget_point(target))
            QTest.mouseRelease(editor.preview, Qt.LeftButton, pos=widget_point(target))
            self.assertEqual(doc.revision, revision+1)
            self.assertAlmostEqual(item()['w'], .36, delta=.01)
            self.assertAlmostEqual(item()['h'], .3, delta=.01)
            ready()
            bounds = stage.frame()
            transform, _, _, handle = geometry(item(), bounds)
            center = transform.map(QPointF())
            vector = handle-center
            target = center+QPointF(-vector.y(), vector.x())
            previous = deepcopy(item())
            QTest.mousePress(editor.preview, Qt.LeftButton, pos=widget_point(handle))
            QTest.mouseMove(editor.preview, widget_point(target))
            QTest.keyClick(editor.preview, Qt.Key_Escape)
            QTest.mouseRelease(editor.preview, Qt.LeftButton, pos=widget_point(target))
            self.assertEqual(item(), previous)
            QTest.mousePress(editor.preview, Qt.LeftButton, pos=widget_point(handle))
            QTest.mouseMove(editor.preview, widget_point(target))
            QTest.mouseRelease(editor.preview, Qt.LeftButton, pos=widget_point(target))
            self.assertAlmostEqual(item()['rotation'], 115, delta=2)
            editor.history(False)
            self.assertAlmostEqual(item()['rotation'], 25, delta=.01)
            editor.history(True)
            self.assertAlmostEqual(item()['rotation'], 115, delta=2)
            editor.place_selected('center')
            self.assertAlmostEqual(item()['x']+item()['w']/2, .5)
            editor.place_selected('reset')
            self.assertEqual(item()['rotation'], 0)
            pip = editor.change(lambda data: project.add_layer(data, 'video', 0, str(self.blue)))
            editor.select_item(identity)
            editor.move_visual(1)
            self.assertGreater(item()['track'], next(row['track'] for row in doc.data['layers'] if row['id'] == pip))
            editor.history(False)
            self.assertLess(item()['track'], next(row['track'] for row in doc.data['layers'] if row['id'] == pip))
            ready()
            host.resize(920, 600)
            QTest.qWait(150)
            self.assertEqual((host.width(), host.height()), (920, 600))
            self.assertTrue(stage.visible)
            loaded = project.read_project(doc.path)
            self.assertEqual(loaded['layers'], doc.data['layers'])
            editor.shutdown_preview()
            self.assertFalse(stage.visible)
            self.assertIsNone(stage.buffer)
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()

    def test_ranges_to_project_relocate_save_as_and_delete_only_project(self):
        source = self.root/'relocate-source.mp4'
        moved = self.root/'relocated-source.mp4'
        shutil.copyfile(self.red, source)
        hub = media.TaskHub(self.root/'ranges-ui')
        host = QMainWindow()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        with patch.object(ui.Preview, 'load'):
            view = ui.Workspace(owner)
            host.setCentralWidget(view)
            host.show()
            try:
                view.review({**self.media_info[str(self.red)], 'path': str(source), 'created_at': 0})
                view.add_range(1, 2)
                view.add_range(3, 4)
                view.project_from_ranges()
                until(lambda: (view.refresh_tasks() or True) and view.pending_project is None)
                editor = view.project_editor
                self.assertTrue(view.status.isHidden())
                self.assertIs(view.library_review.currentWidget(), editor)
                self.assertEqual(editor.document.data['render'], dict(width=1920, height=1080, fps=60))
                clips = [row for row in editor.document.data['layers'] if row['kind'] == 'video']
                self.assertEqual([(row['in'], row['duration'], row['at']) for row in clips], [(1, 1, 0), (3, 1, 1)])
                internal = editor.document.path
                with patch.object(view, 'review', wraps=view.review) as review:
                    editor.open_source(clips[1]['id'], 1.5)
                    self.assertEqual(review.call_args.kwargs['start'], 3.5)
                    self.assertTrue(review.call_args.kwargs['paused'])
                self.assertIs(view.library_review.currentWidget(), view.review_panel)
                view.review_back.click()
                self.assertIs(view.library_review.currentWidget(), editor)
                self.assertEqual(editor.document.path, internal)
                editor.shutdown_preview()
                source.rename(moved)
                editor.refresh()
                editor.bin.setCurrentItem(editor.bin.item(0))
                self.assertIn('缺失', editor.bin.item(0).data(Qt.AccessibleTextRole))
                with patch.object(ui.QFileDialog, 'getOpenFileName', return_value=(str(moved), '')):
                    editor.relocate()
                until(lambda: not editor.imports)
                self.assertTrue(all(row['source'] == str(moved) for row in editor.document.data['layers']))
                saved = self.root/'external-copy.ddcut.json'
                with patch.object(ui.QFileDialog, 'getSaveFileName', return_value=(str(saved), '')):
                    editor.save_as()
                self.assertTrue(saved.is_file())
                self.assertEqual(project.read_project(saved)['layers'], editor.document.data['layers'])
                editor.leave()
                item = next(view.project_list.topLevelItem(i) for i in range(view.project_list.topLevelItemCount())
                            if Path(view.project_list.topLevelItem(i).data(0, Qt.UserRole)) == internal)
                self.assertEqual(item.text(3), '2')
                view.project_list.setCurrentItem(item)
                with patch.object(ui.QMessageBox, 'question', return_value=ui.QMessageBox.Yes):
                    view.delete_project()
                self.assertFalse(internal.exists())
                self.assertTrue(saved.is_file() and moved.is_file() and self.red.is_file())
            finally:
                view.close()
                hub.close()
                host.close()
                host.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()

    def test_project_chat_burn_and_cancel_during_composite(self):
        from ddcut_ranges_test.chat import write_json, ChatReader
        value, _, _ = self.document()
        log = self.root/'project-source.danmaku.json'
        write_json(log, [{'time': 1.1, 'kind': 'super_chat', 'text': '工程弹幕', 'uname': 'Test', 'price': 30, 'duration': 2}])
        value['media'][str(self.red)]['danmaku_path'] = str(log)
        value['danmaku'] = True
        project.add_layer(value, 'text', .2, text='文字轨道')
        output = self.root/'project-burn.mp4'
        result = engine.render_project(media.Job('project burn', 'export'), ffmpeg, value, output, self.root/'work')
        self.assertTrue(result['chat_burned'])
        reader = ChatReader()
        self.assertEqual(reader.read(result['danmaku_path'])[0]['text'], '工程弹幕')
        self.assertTrue(reader.video_burned)
        job = media.Job('cancel composite', 'export')
        original = engine.run_process
        def cancel(job, command, folder, **options):
            if options.get('frames') is not None:
                frames = options['frames']
                def produce():
                    for frame in frames:
                        yield frame
                        job.cancel.set()
                options['frames'] = produce()
            return original(job, command, folder, **options)
        with patch.object(engine, 'run_process', side_effect=cancel), self.assertRaises(media.Cancelled):
            engine.render_project(job, ffmpeg, value, self.root/'cancel-composite.mp4', self.root/'work')
        self.assertFalse((self.root/'cancel-composite.mp4').exists())
        self.assertFalse(list((self.root/'work').glob('project-*')))
        self.assertFalse(any(thread.name == 'ddcut-chat-frames' for thread in threading.enumerate()))


if __name__ == '__main__':
    outcome = []
    def checks():
        result = unittest.main(argv=[sys.argv[0], *remainder], exit=False)
        outcome.append(result.result.wasSuccessful())
        app.quit()
    # Exercise native windows inside the same Qt lifecycle as the application.
    app.setQuitOnLastWindowClosed(False)
    QTimer.singleShot(0, checks)
    app.exec()
    # Destroy Qt's native platform resources while the Python runtime is still live.
    app.shutdown()
    raise SystemExit(0 if outcome and outcome[0] else 1)
