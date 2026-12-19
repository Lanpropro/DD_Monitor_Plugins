"""Main/overlay conversion, carried anchors and real timeline drag/export checks."""
from copy import deepcopy
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import check_ddcut_projects as fixtures
from check_ddcut_projects import app, args, remainder, engine, media, project, run, ffmpeg, ui, until
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QShortcut, QWheelEvent
from PySide6.QtWidgets import QMainWindow, QScrollArea
from PySide6.QtTest import QTest

tracks = importlib.import_module('ddcut_ranges_test.project_tracks')
captions = importlib.import_module('ddcut_ranges_test.subtitles')
timeline_ui = importlib.import_module('ddcut_ranges_test.project_timeline')


class TrackTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ProjectTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ProjectTests.tearDownClass.__func__)
    document = fixtures.ProjectTests.document

    def test_conversion_carries_visible_anchors_drops_hidden_and_preserves_source_sound(self):
        data, first, second = self.document()
        data['clips'][0].update(speed=2, volume=.4)
        kept = project.add_layer(data, 'text', .4, text='随片段移动')
        late = project.add_layer(data, 'text', 1.8, text='落在新主轨之后')
        hidden = project.add_layer(data, 'text', .1, text='被裁掉的锚点')
        data['layers'][-1]['source_at'] = 5.5
        captions.set_cue(data, '', .2, 1.5, '随片段移动的字幕')
        doc = project.ProjectDocument(self.root/'conversion.ddcut.json', data)
        before = deepcopy(data)
        video_id = doc.commit(lambda value: tracks.clip_to_overlay(value, first, 1))
        self.assertEqual(len(doc.data['clips']), 1)
        video = next(item for item in doc.data['layers'] if item['id'] == video_id)
        self.assertEqual((video['source'], video['in'], video['speed'], video['duration'], video['volume']),
                         (str(self.red), 1, 2, 2, .4))
        self.assertFalse(any(item['id'] in (late, hidden) for item in doc.data['layers']))
        carried = next(row for row in project.placed_layers(doc.data) if row[0]['id'] == kept)
        self.assertAlmostEqual(carried[1], 1.4)
        cue = captions.placed_cues(doc.data)[0]
        self.assertAlmostEqual(cue[1], 1.2)
        self.assertAlmostEqual(cue[2], 2)
        doc.undo()
        self.assertEqual(doc.data['clips'], before['clips'])
        self.assertEqual(doc.data['layers'], before['layers'])
        doc.redo()
        clip_id = doc.commit(lambda value: tracks.overlay_to_clip(value, video_id, 0))
        clip = next(item for item in doc.data['clips'] if item['id'] == clip_id)
        self.assertEqual((clip['start'], clip['end'], clip['speed'], clip['volume']), (1, 5, 2, .4))
        self.assertNotIn('opacity', clip)
        self.assertEqual(project.read_project(doc.path)['clips'], doc.data['clips'])
        single = project.new_project()
        single['media'] = deepcopy(self.media_info)
        only = project.append_clip(single, str(self.red))
        copy = deepcopy(single)
        with self.assertRaises(ValueError):
            tracks.clip_to_overlay(single, only, 0)
        self.assertEqual(single, copy)

    def test_copied_and_split_text_styles_have_independent_ownership(self):
        data, first, _ = self.document()
        original = project.add_layer(data, 'text', .5)
        duplicate = project.duplicate_item(data, original)
        data['layers'][1]['text_style']['background'] = '#112233'
        self.assertEqual(data['layers'][0]['text_style']['background'], '')
        project.split_clip(data, first, 2)
        pieces = [item for item in data['layers'] if item['id'] not in (original, duplicate)]
        self.assertTrue(pieces)
        pieces[0]['text_style']['bold'] = True
        self.assertFalse(data['layers'][0]['text_style']['bold'])
        project.validate(data)

    def test_ruler_stays_visible_and_drag_previews_without_committing(self):
        data, first, _ = self.document()
        for track in range(1, 6):
            project.add_layer(data, 'text', 1)
            data['layers'][-1]['track'] = track
        scroll = QScrollArea()
        scroll.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            scroll.move(-30000, -30000)
        scroll.setWidgetResizable(True)
        timeline = timeline_ui.ProjectTimeline()
        scroll.setWidget(timeline)
        scroll.viewport().installEventFilter(timeline)
        for bar in (scroll.horizontalScrollBar(), scroll.verticalScrollBar()):
            bar.valueChanged.connect(lambda _: timeline.update())
        scroll.resize(590, 170)
        scroll.show()
        timeline.set_project(data)
        app.processEvents()
        try:
            _, start, end, original, _ = next(block for block in timeline.blocks if block[0]['id'] == first)
            scroll.verticalScrollBar().setValue(round(original.top()) - timeline_ui.RULER_HEIGHT - 10)
            app.processEvents()
            before = deepcopy(data)
            edits, seeks = [], []
            timeline.editRequested.connect(edits.append)
            timeline.seekRequested.connect(seeks.append)
            pointer = original.center().toPoint()
            destination = pointer + QPoint(round(timeline.scale), 0)
            QTest.mousePress(timeline, Qt.LeftButton, pos=pointer)
            QTest.mouseMove(timeline, destination)
            self.assertAlmostEqual(timeline.drag_rect(original).left(), timeline.x(start + 1), delta=2)
            self.assertEqual(data, before)
            self.assertEqual(edits, [])
            QTest.keyClick(timeline, Qt.Key_Escape)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=destination)
            self.assertIsNone(timeline.drag)
            self.assertEqual(edits, [])

            pointer = QPoint(round(original.right()) - 2, round(original.center().y()))
            destination = pointer - QPoint(round(timeline.scale), 0)
            QTest.mousePress(timeline, Qt.LeftButton, pos=pointer)
            QTest.mouseMove(timeline, destination)
            self.assertAlmostEqual(timeline.drag_rect(original).right(), timeline.x(end - 1), delta=2)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=destination)
            self.assertEqual(len(edits), 1)
            self.assertEqual(edits[0]['edge'], 'right')
            self.assertEqual(data, before)

            timeline.zoom = 2
            timeline.reflow()
            scroll.horizontalScrollBar().setValue(90)
            app.processEvents()
            visible = timeline.visible_window()
            self.assertGreater(visible.left(), 0)
            self.assertGreater(visible.top(), 0)
            ruler = QPoint(round(timeline.x(2)), round(visible.top()) + 6)
            later = QPoint(round(timeline.x(3)), ruler.y())
            QTest.mousePress(timeline, Qt.LeftButton, pos=ruler)
            QTest.mouseMove(timeline, later)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=later)
            self.assertAlmostEqual(seeks[0], 2, delta=.03)
            self.assertAlmostEqual(seeks[-1], 3, delta=.03)
            self.assertEqual(len(edits), 1)
            zooms = []
            timeline.zoomRequested.connect(lambda factor, anchor: zooms.append((factor, anchor)))
            wheel = QWheelEvent(QPointF(later), QPointF(timeline.mapToGlobal(later)), QPoint(), QPoint(0, 120),
                                Qt.NoButton, Qt.AltModifier, Qt.NoScrollPhase, False)
            app.sendEvent(timeline, wheel)
            self.assertEqual(zooms[0][0], 1.25)
            self.assertAlmostEqual(zooms[0][1], 3, delta=.03)
            for mode in ('dark', 'light'):
                ui.theme.apply(mode)
                picture = scroll.viewport().grab().toImage()
                ruler = ui.theme.CONTENT_HOVER if mode == 'light' else '#373c44'
                self.assertEqual(picture.pixelColor(2, 2), ui.theme.qcolor(ruler))
        finally:
            scroll.close()
            scroll.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_sticker_track_drag_composites_before_release_and_undoes_once(self):
        if not args.native:
            preview = patch.object(ui.Preview, 'load', fixtures.load_headless_preview)
            preview.start()
            self.addCleanup(preview.stop)
        hub = media.TaskHub(self.root/'sticker-track')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        data = project.new_project('贴纸拖动', free_tracks=True)
        data['render'] = {'width': 320, 'height': 180, 'fps': 20}
        data['media'] = {str(self.image): self.media_info[str(self.image)]}
        sticker = project.add_layer(data, 'image', 2, str(self.image))
        project.add_layer(data, 'text', .5)
        data['layers'][-1]['opacity'] = 0
        doc = project.ProjectDocument(hub.root/'projects/sticker.ddcut.json', data)
        try:
            doc.save()
            view.open_project_document(doc)
            editor = view.project_editor
            timeline = editor.timeline
            editor.seek(1)
            until(lambda: editor.runtime and editor.runtime.ready and editor.runtime.last_frame is not None)
            runtime = editor.runtime
            def green():
                frame = runtime.last_frame
                return frame.pixelColor(frame.width()//4, frame.height()//4).green()
            self.assertEqual(green(), 0)
            block = next(block for block in timeline.blocks if block[0]['id'] == sticker)
            start = block[3].center().toPoint()
            over_head = start - QPoint(round(timeline.scale*2), 0)
            audio = QPoint(over_head.x(), timeline.row_top(timeline.rows.index(('audio', 1))) + 15)
            occupied = QPoint(over_head.x(), timeline.row_top(timeline.rows.index(('visual', data['layers'][-1]['track']))) + 15)
            before = deepcopy(doc.data)
            QTest.mousePress(timeline, Qt.LeftButton, pos=start)
            QTest.mouseMove(timeline, over_head)
            self.assertGreater(green(), 200)
            self.assertEqual(editor.stage.current()['id'], sticker)
            visible_frame = runtime.last_frame
            QTest.mouseMove(timeline, over_head + QPoint(round(timeline.scale/2), 0))
            self.assertAlmostEqual(editor.stage.current()['at'], .5)
            self.assertIs(runtime.last_frame, visible_frame)
            QTest.mouseMove(timeline, start)
            self.assertEqual(green(), 0)
            QTest.mouseMove(timeline, over_head)
            self.assertGreater(green(), 200)
            QTest.keyClick(timeline, Qt.Key_Escape)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=over_head)
            self.assertEqual(green(), 0)
            self.assertEqual(doc.data, before)
            QTest.mousePress(timeline, Qt.LeftButton, pos=start)
            QTest.mouseMove(timeline, over_head)
            QTest.mouseMove(timeline, occupied)
            self.assertEqual(green(), 0)
            QTest.mouseMove(timeline, over_head)
            self.assertGreater(green(), 200)
            QTest.mouseMove(timeline, audio)
            self.assertEqual(green(), 0)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=audio)
            self.assertIn('同类轨道', editor.status.text())
            self.assertEqual(doc.data, before)
            QTest.mousePress(timeline, Qt.LeftButton, pos=start)
            QTest.mouseMove(timeline, over_head)
            self.assertEqual(len(doc.undo_stack), 0)
            samples = []
            draw = runtime.draw
            def record(*args):
                draw(*args)
                samples.append(green())
            with patch.object(runtime, 'draw', side_effect=record):
                QTest.mouseRelease(timeline, Qt.LeftButton, pos=over_head)
            self.assertTrue(samples)
            self.assertGreater(min(samples), 200)
            self.assertEqual(doc.data['layers'][0]['at'], 0)
            self.assertEqual(len(doc.undo_stack), 1)
            editor.history(False)
            until(lambda: green() == 0)
            self.assertEqual(doc.data['layers'], before['layers'])
            # An animated sticker shifts phase even while both placements cover the playhead.
            editor.change(lambda data: data['layers'][0].update(sticker_motion='bounce'))
            until(lambda: runtime.project['layers'][0].get('sticker_motion') == 'bounce')
            QTest.mousePress(timeline, Qt.LeftButton, pos=start)
            QTest.mouseMove(timeline, over_head)
            first_pose = runtime.last_frame.copy()
            QTest.mouseMove(timeline, over_head + QPoint(round(timeline.scale * .35), 0))
            self.assertNotEqual(first_pose, runtime.last_frame)
            QTest.keyClick(timeline, Qt.Key_Escape)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=over_head)
            self.assertEqual(green(), 0)
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_marquee_selection_delete_focus_and_single_undo(self):
        if not args.native:
            preview = patch.object(ui.Preview, 'load', fixtures.load_headless_preview)
            preview.start()
            self.addCleanup(preview.stop)
        hub = media.TaskHub(self.root/'selection-ui')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        data = project.new_project(free_tracks=True)
        data['media'] = deepcopy(self.media_info)
        video = project.place_media(data, str(self.red), 1, length=2)
        audio = data['layers'][-1]['id']
        cue = captions.set_cue(data, '', 1.1, 2.1, '字幕')
        sticker = project.place_media(data, str(self.image), 5, track=2)
        doc = project.ProjectDocument(hub.root/'projects/selection.ddcut.json', data)
        doc.save()
        view.open_project_document(doc)
        editor, timeline = view.project_editor, view.project_editor.timeline
        try:
            editor.vertical.setSizes([440, 360])
            app.processEvents()
            def center(identity):
                return next(row[3].center().toPoint() for row in timeline.blocks if row[0]['id'] == identity)

            start = QPoint(round(timeline.x(.4)), center(cue).y())
            end = QPoint(round(timeline.x(3.5)), center(audio).y())
            wanted = {video, audio, cue}
            for origin, target in ((start, end), (end, start)):
                editor.select_item('')
                QTest.mousePress(timeline, Qt.LeftButton, pos=origin)
                QTest.mouseMove(timeline, target)
                self.assertEqual(timeline.box_selection(), wanted)
                self.assertEqual(editor.position, 0)
                QTest.mouseRelease(timeline, Qt.LeftButton, pos=target)
                self.assertEqual(timeline.selection, wanted)
                self.assertTrue(editor.remove_button.isEnabled())
                self.assertFalse(editor.duplicate_button.isEnabled())
            QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, center(sticker))
            self.assertEqual(timeline.selection, wanted | {sticker})
            QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, center(sticker))
            self.assertEqual(timeline.selection, wanted)
            editor.select_item(sticker)
            QTest.mousePress(timeline, Qt.LeftButton, Qt.ControlModifier, start)
            QTest.mouseMove(timeline, end)
            QTest.mouseRelease(timeline, Qt.LeftButton, Qt.ControlModifier, end)
            self.assertEqual(timeline.selection, wanted | {sticker})
            QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, center(sticker))
            QTest.mousePress(timeline, Qt.LeftButton, pos=end)
            QTest.mouseMove(timeline, center(sticker))
            QTest.keyClick(timeline, Qt.Key_Escape)
            QTest.mouseRelease(timeline, Qt.LeftButton, pos=center(sticker))
            self.assertEqual(timeline.selection, wanted)

            global_delete = QShortcut(QKeySequence('Delete'), host)
            global_calls = []
            global_delete.activated.connect(lambda: global_calls.append(True))
            QTest.keyClick(timeline, Qt.Key_Delete)
            self.assertFalse(global_calls)
            self.assertEqual(len(doc.undo_stack), 1)
            self.assertEqual([row['id'] for row in doc.data['layers']], [sticker])
            self.assertFalse(doc.data['subtitles'])
            self.assertEqual(project.read_project(doc.path)['layers'], doc.data['layers'])
            self.assertEqual(doc.data['media'], data['media'])
            QTest.keyClick(timeline, Qt.Key_Delete)
            self.assertEqual(len(doc.undo_stack), 1)
            editor.history(False)
            self.assertEqual({row[0]['id'] for row in timeline.blocks}, wanted | {sticker})
            global_delete.setEnabled(False)
            editor.select_item(sticker)
            editor.project_button.click()
            editor.title.setFocus()
            editor.title.setText('AB')
            editor.title.setCursorPosition(0)
            QTest.keyClick(editor.title, Qt.Key_Delete)
            self.assertEqual(editor.title.text(), 'B')
            editor.bin.setFocus()
            QTest.keyClick(editor.bin, Qt.Key_Delete)
            self.assertEqual(timeline.selection, {sticker})
            view.keyboard.set_sequence('project_remove', QKeySequence('Ctrl+K'))
            timeline.setFocus()
            QTest.keyClick(timeline, Qt.Key_Delete)
            self.assertEqual(timeline.selection, {sticker})
            editor.select_item('')
            until(lambda: not editor.preview_dirty)
            editor.seek(5.5)
            until(lambda: not editor.preview_dirty)
            QTest.mouseClick(editor.preview, Qt.LeftButton, pos=editor.preview.rect().center())
            self.assertEqual(timeline.selection, {sticker}, (editor.position, editor.stage.frame(),
                editor.stage.picture_point(editor.preview.rect().toRectF().center()), editor.stage.layers()))
            # The native regression window runs in the background. Check its local focus target.
            self.assertIs(host.focusWidget(), editor.preview)
            QTest.keyClick(editor.preview, Qt.Key_K, Qt.ControlModifier)
            self.assertEqual({row[0]['id'] for row in timeline.blocks}, wanted)
            editor.history(False)
            editor.select_item(sticker)
            until(lambda: not editor.preview_dirty and 'Ctrl+k' in editor.stage.native_keys)
            self.assertNotIn('DEL', editor.stage.native_keys)
            editor.preview.core.command('keypress', 'Ctrl+k')
            until(lambda: {row[0]['id'] for row in timeline.blocks} == wanted)
            QTest.mouseClick(timeline, Qt.LeftButton, pos=start)
            self.assertFalse(timeline.selection)
            self.assertAlmostEqual(editor.position, .4, delta=.06)
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_real_qt_independent_track_drag_history_and_export(self):
        if not args.native:
            preview = patch.object(ui.Preview, 'load', fixtures.load_headless_preview)
            preview.start()
            self.addCleanup(preview.stop)
        hub = media.TaskHub(self.root/'track-ui')
        host = QMainWindow()
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        ui.theme.apply('dark')
        host.setStyleSheet(ui.theme.qss())
        if args.native:
            host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'ffmpeg': ffmpeg}),
            preview_server=SimpleNamespace(source_url=lambda path: path))
        view = ui.Workspace(owner)
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        data, first, _ = self.document()
        doc = project.ProjectDocument(hub.root/'projects/tracks.ddcut.json', data)
        doc.save()
        view.open_project_document(doc)
        editor, timeline = view.project_editor, view.project_editor.timeline
        try:
            self.assertFalse(any(row[0] == 'main' for row in timeline.rows))
            editor.select_item(first)
            revision = doc.revision
            def drag_to(item_id, track):
                block = next(block for block in timeline.blocks if block[0]['id'] == item_id)
                destination = QPoint(round(block[3].center().x()), timeline.row_top(timeline.rows.index(track))+20)
                QTest.mousePress(timeline, Qt.LeftButton, pos=block[3].center().toPoint())
                QTest.mouseMove(timeline, destination)
                QTest.mouseRelease(timeline, Qt.LeftButton, pos=destination)
            drag_to(first, ('visual', 2))
            self.assertEqual(doc.revision, revision+1)
            self.assertEqual(editor.selected()[0]['track'], 2)
            editor.history(False)
            self.assertEqual(editor.selected()[0]['track'], 1)
            editor.history(True)
            self.assertEqual(editor.selected()[0]['track'], 2)
            drag_to(first, ('audio', 1))
            self.assertEqual(editor.selected()[0]['track'], 2)
            self.assertIn('同类轨道', editor.status.text())
            drag_to(first, ('visual', 1))
            self.assertEqual(editor.selected()[0]['track'], 1)
            editor.add_track('audio')
            audio_id = editor.change(lambda value: project.add_layer(value, 'audio', .2, str(self.audio)))
            drag_to(audio_id, ('audio', max(track for lane, track in timeline.rows if lane == 'audio')))
            self.assertGreater(editor.selected()[0]['track'], 2)
            until(lambda: editor.preview.core is not None and not editor.preview_dirty, timeout=30)
            output = self.root/'converted.mp4'
            engine.render_project(media.Job('converted', 'export'), ffmpeg, doc.data,
                                  output, self.root/'work', begin=0, length=.7)
            frame = self.root/'converted.png'
            run(ffmpeg, '-y', '-v', 'error', '-i', output, '-frames:v', '1', frame)
            image = QImage(str(frame))
            self.assertGreater(image.pixelColor(160, 90).red(), 180)
            self.assertGreater(image.pixelColor(256, 144).red(), 180)
            for size in [(1440,900),(920,600)]:
                host.resize(*size)
                app.processEvents()
                self.assertEqual((host.width(),host.height()),size)
                self.assertTrue(editor.export_button.isVisible())
            # The host's sidebar leaves the embedded editor less space than an isolated 920px window.
            editor.resize(568, 472)
            app.processEvents()
            self.assertTrue(editor.timeline_scroll.parentWidget().rect().contains(editor.timeline_scroll.geometry()))
            self.assertLess(editor.preview_hint.mapTo(editor, editor.preview_hint.rect().bottomLeft()).y(),
                            editor.preview.mapTo(editor, editor.preview.rect().topLeft()).y())
            if args.screenshots:
                args.screenshots.mkdir(parents=True,exist_ok=True)
                image.save(str(args.screenshots/'converted.png'))
                host.grab().save(str(args.screenshots/'track-editor.png'))
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
            app.processEvents()


if __name__ == '__main__':
    results=[]
    def checks():
        result=unittest.main(argv=[sys.argv[0],*remainder],exit=False)
        results.append(result.result.wasSuccessful())
        app.quit()
    app.setQuitOnLastWindowClosed(False)
    QTimer.singleShot(0,checks)
    app.exec()
    app.shutdown()
    raise SystemExit(0 if results and results[0] else 1)
