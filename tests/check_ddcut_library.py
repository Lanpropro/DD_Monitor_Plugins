"""Real temporary files and Qt library management; never touches user recordings."""
from datetime import date, datetime
import importlib
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import sys

from check_ddcut_ranges_chat import app, args, remainder, media, module, ui, until
from PySide6.QtCore import QCoreApplication, QDate, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow, QMessageBox, QTreeWidgetItem

data = importlib.import_module('ddcut_ranges_test.library_data')
tools_module = importlib.import_module('ddcut_ranges_test.library_tools')
project = importlib.import_module('ddcut_ranges_test.project')


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='ddcut-library-')
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def entry(self, name='sample', size=17, **extra):
        path = self.root / (name + '.mp4')
        path.write_bytes(b'v' * size)
        return dict(path=str(path), title=name, kind='recording',
                    created_at=datetime(2026, 11, 8, 23, 59, 50).timestamp(), duration=20, **extra)

    def archive(self):
        folder = self.root / 'DDCut_Replay/owned'
        folder.mkdir(parents=True)
        path = folder / 'source.m3u8'
        path.write_text('#EXTM3U', encoding='utf-8')
        (folder / 'part.ts').write_bytes(b't' * 101)
        entry = dict(path=str(path), title='archive', kind='recording', index_format='hls',
                     created_at=datetime(2026, 11, 9, 0, 10).timestamp(), duration=30)
        (folder / 'recording.json').write_text(json.dumps(entry), encoding='utf-8')
        return entry

    def test_recording_poll_reuses_cards_and_refreshes_changed_rows_on_return(self):
        hub = media.TaskHub(self.root / 'poll')
        hub.add_entry(self.entry('first'))
        host = QMainWindow()
        owner = SimpleNamespace(context=SimpleNamespace(window=host), hub=hub,
                                service=SimpleNamespace(sources=lambda: [], options=lambda: {}),
                                preview_server=SimpleNamespace(source_url=str))
        view = ui.Workspace(owner)
        try:
            view.show_library()
            view.library.setCurrentRow(0)
            card = view.library.itemWidget(view.library.item(0))
            view.refresh_sources(periodic=True)
            self.assertIs(view.library.itemWidget(view.library.item(0)), card)
            self.assertEqual(view.library.currentRow(), 0)
            view.library_review.setCurrentWidget(view.review_panel)
            hub.add_entry(self.entry('second'))
            with patch.object(view, 'fill_identity', wraps=view.fill_identity) as build:
                view.refresh_sources(periodic=True)
                build.assert_not_called()
            self.assertEqual(len(view.review_assets.entries['archive']), 2)
            view.show_library()
            self.assertEqual(view.library.count(), 2)
            hub.entries[0]['title'] = 'renamed'
            view.refresh_sources(periodic=True)
            self.assertTrue(any('renamed' in view.library.item(i).toolTip() for i in range(2)))
        finally:
            view.close()
            host.close()
            hub.close()

    def test_library_projects_and_chat_search_share_host_pinyin_matching(self):
        hub = media.TaskHub(self.root / 'pinyin')
        for entry in [self.entry('中文录播', room={'uname': '小明', 'room_id': '123'}),
                      self.entry('English Archive')]:
            hub.add_entry(entry)
        host = QMainWindow()
        owner = SimpleNamespace(context=SimpleNamespace(window=host, notify=lambda *a, **k: None), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'directory': str(self.root)}),
            preview_server=SimpleNamespace(source_url=lambda path: path), _ticks=0, inputs=None, links=None)
        view = ui.Workspace(owner)
        owner.workspace = view
        host.setCentralWidget(view)
        try:
            view.category.setValue('archive')
            for query, expected in [('中文', 1), ('zhongwen', 1), ('zwlb', 1), ('XM 123', 1),
                                    ('english ARCHIVE', 1), ('', 2), ('没有匹配', 0)]:
                view.search.setText(query)
                self.assertEqual(sum(not view.library.item(n).isHidden() for n in range(view.library.count())),
                                 expected, query)
            view.search.setText('xm 123')
            view.library_tools.date_filter.setChecked(True)
            view.library_tools.date.setDate(QDate(2026, 11, 10))
            self.assertTrue(all(view.library.item(n).isHidden() for n in range(view.library.count())))
            view.library_tools.date_filter.setChecked(False)
            self.assertEqual(sum(not view.library.item(n).isHidden() for n in range(view.library.count())), 1)
            view.category.setValue('clip')
            self.assertEqual(view.library.count(), 0, 'Search must not pull recordings into the clip category')
            view.category.setValue('archive')
            self.assertEqual(sum(not view.library.item(n).isHidden() for n in range(view.library.count())), 1)

            for columns in [('中文工程', '', '', '', '比赛备注 123'), ('Demo', '', '', '', 'English note')]:
                QTreeWidgetItem(view.project_list, list(columns))
            for query, expected in [('中文', 1), ('zhongwen', 1), ('zwgc', 1), ('BS 123', 1),
                                    ('ENGLISH demo', 1), ('', 2), ('没有匹配', 0)]:
                view.project_search.setText(query)
                self.assertEqual(sum(not view.project_list.topLevelItem(n).isHidden()
                                     for n in range(view.project_list.topLevelItemCount())), expected, query)

            view.chat_model.events = [dict(kind='danmaku', time=1, uname='小明', text='测试弹幕 123'),
                                      dict(kind='super_chat', time=2, uname='Another', text='醒目留言'),
                                      dict(kind='danmaku', time=3, uname='English', text='HELLO')]
            for query, expected in [('弹幕', 1), ('ceshi', 1), ('csdm', 1), ('xm 123', 1),
                                    ('english hello', 1), ('', 3), ('没有匹配', 0)]:
                view.chat_search.setText(query)
                self.assertEqual(view.chat_model.rowCount(), expected, query)
            view.chat_search.setText('xingmu')
            view.chat_kind.setCurrentIndex(view.chat_kind.findData('super_chat'))
            self.assertEqual(view.chat_model.rowCount(), 1)
            view.chat_kind.setCurrentIndex(view.chat_kind.findData('danmaku'))
            self.assertEqual(view.chat_model.rowCount(), 0)
        finally:
            view.close()
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()

    def test_physical_accounting_unique_files_unknown_missing_and_calendar_midnight(self):
        entry, archive = self.entry(), self.archive()
        sidecar = Path(entry['path']).with_suffix('.danmaku.json')
        sidecar.write_bytes(b'{}')
        copy = dict(entry, kind='clip')
        missing = dict(path=str(self.root/'missing.ts'), title='missing')
        result = data.collect_stats(media.Job('stats', 'test'), [entry, archive, copy, missing], self.root)
        actual = sum(path.stat().st_size for path in self.root.rglob('*') if path.is_file())
        self.assertEqual(sum(row['bytes'] for row in result['categories'].values()), actual)
        self.assertEqual(result['categories']['recording']['unknown'], 1)
        self.assertTrue(result['entries'][data.identity(missing['path'])]['missing'])
        self.assertGreater(result['disk']['free'], 0)
        self.assertTrue(data.on_date(entry, date(2026, 11, 8)))
        self.assertTrue(data.on_date(entry, date(2026, 11, 9)))
        self.assertFalse(data.on_date(entry, date(2026, 11, 10)))
        entry['ended_at'] = datetime(2026, 11, 9).timestamp()
        self.assertFalse(data.on_date(entry, date(2026, 11, 9)))

    def test_delete_plan_active_project_shared_and_real_sidecar_deletion(self):
        entry, archive = self.entry(), self.archive()
        for protected, references in [([entry['path']], []), ([], [entry['path']])]:
            with self.assertRaises(ValueError):
                data.deletion_plan([entry], [entry], protected, references)
        # Same-path alias is one identity, while another HLS record sharing parts is rejected.
        other = dict(archive, path=str(Path(archive['path']).with_name('alias.m3u8')))
        Path(other['path']).write_text('#EXTM3U', encoding='utf-8')
        with self.assertRaises(ValueError):
            data.deletion_plan([archive], [archive, other])
        Path(other['path']).unlink()
        pictures = Path(entry['path']).with_suffix('.danmaku.images')
        pictures.mkdir()
        (pictures/'image.png').write_bytes(b'image')
        Path(entry['path']).with_suffix('.danmaku.json').write_text('{}')
        unrelated = self.root/'keep.txt'
        unrelated.write_text('keep')
        plans = data.deletion_plan([entry, archive], [entry, archive])
        result = data.delete_files(media.Job('delete', 'library_delete'), plans)
        self.assertEqual(set(result['removed']), {entry['path'], archive['path']})
        self.assertFalse(result['errors'])
        self.assertTrue(unrelated.is_file())
        self.assertFalse(any(Path(name).exists() for plan in plans for name in plan['files']))
        foreign = self.root/'foreign.m3u8'
        foreign.write_text('#EXTM3U')
        with self.assertRaises(ValueError):
            data.deletion_plan([dict(path=str(foreign))], [])
        self.assertTrue(foreign.exists())

    def test_moved_archive_owns_only_scanned_copy(self):
        original = self.archive()
        original['recording'] = True
        a = Path(original['path']).parent
        original.update(segments=[dict(path=str(a/'part.ts'), duration=30, init=str(a/'init.mp4'))],
                        cover_path=str(a/'cover.png'), danmaku_path=str(a/'danmaku.jsonl'))
        for name in ('init.mp4', 'cover.png', 'danmaku.jsonl'):
            (a/name).touch()
        (a/'recording.json').write_text(json.dumps(original), encoding='utf8')
        b = self.root/'副本'/'DDCut_Replay'/'owned'
        shutil.copytree(a, b)
        clip = self.entry()
        target = b.parents[1]/'sample.mp4'
        shutil.copyfile(clip['path'], target)
        target.with_suffix('.mp4.recording.json').write_text(json.dumps(clip), encoding='utf8')
        for moved in (False, True):
            if moved:
                a.rename(a.with_name('offline'))
            with self.subTest(moved=moved):
                rows = media.scan_directory(media.Job('scan','test'), b.parents[1])
                self.assertEqual(len(rows), 2)
                plans = data.deletion_plan(rows, rows)
                self.assertEqual({Path(plan['path']) for plan in plans}, {target, b/'source.m3u8'})
                self.assertTrue(all(Path(name).resolve().is_relative_to(b.parents[1])
                                    for plan in plans for name in plan['files']))
                item = next(x for x in rows if x.get('index_format') == 'hls')
                self.assertEqual(Path(item['segments'][0]['path']), b/'part.ts')
                self.assertEqual(Path(item['segments'][0]['init']), b/'init.mp4')
                self.assertEqual(Path(item['cover_path']), b/'cover.png')
                self.assertEqual(Path(item['danmaku_path']), b/'danmaku.jsonl')
                with self.assertRaises(ValueError):
                    data.deletion_plan([item], rows, references=[b/'part.ts'])
        (b/'source.m3u8').unlink()
        self.assertEqual([entry['path'] for entry in media.scan_directory(
            media.Job('scan','test'), b.parents[1])], [str(target)])

    def test_archive_rejects_external_segment_and_mismatched_playlist(self):
        entry = self.archive()
        folder = Path(entry['path']).parent
        metadata = folder/'recording.json'
        for bad in (dict(segments=[dict(path=str(folder/'..'/'outside.ts'))]),
                    dict(path=str(folder/'missing.m3u8'))):
            metadata.write_text(json.dumps(dict(entry, recording=True, **bad)), encoding='utf8')
            self.assertEqual(media.scan_directory(media.Job('scan','test'), self.root), [])
            with self.assertRaises(ValueError):
                data.deletion_plan([entry], [entry])

    def test_hls_delete_can_retry_after_a_file_is_locked(self):
        archive = self.archive()
        playlist = Path(archive['path'])
        metadata = playlist.with_name('recording.json')
        part = playlist.with_name('part.ts')
        unlink = Path.unlink

        def remove(path, **kwargs):
            if path == locked:
                raise PermissionError('file is in use')
            unlink(path, **kwargs)

        for locked in (playlist, metadata):
            with self.subTest(locked=locked.name):
                plans = data.deletion_plan([archive], [archive])
                with patch.object(Path, 'unlink', remove):
                    result = data.delete_files(media.Job('delete', 'library_delete'), plans)
                self.assertTrue(result['errors'])
                self.assertFalse(result['removed'])
                self.assertTrue(metadata.is_file())
                self.assertEqual(playlist.is_file(), locked == playlist)
                self.assertFalse(part.is_file())

        plans = data.deletion_plan([archive], [archive])
        result = data.delete_files(media.Job('retry', 'library_delete'), plans)
        self.assertEqual(result['removed'], [archive['path']])
        self.assertFalse(result['errors'])
        self.assertFalse(metadata.exists())

    def test_cancel_failure_retains_unfinished_entries_and_reimport_survives_restart(self):
        first, second = self.entry('one'), self.entry('two')
        hub = media.TaskHub(self.root/'hub')
        hub.add_entry(first)
        hub.add_entry(second)
        try:
            hub.forget_entries([first['path']])
            self.assertTrue(Path(first['path']).exists())
            hub.close()
            hub = media.TaskHub(self.root/'hub')
            self.assertTrue(hub.is_forgotten(first['path']))
            self.assertEqual([row['path'] for row in hub.entries], [second['path']])
            hub.add_entry(first)
            self.assertFalse(hub.is_forgotten(first['path']))
            plans = data.deletion_plan([first, second], hub.entries)
            job = media.Job('delete', 'library_delete')
            original = Path.unlink
            def remove(path, **kwargs):
                if str(path) == first['path']:
                    original(path, **kwargs)
                    job.cancel.set()
                else:
                    original(path, **kwargs)
            with patch.object(Path, 'unlink', remove), self.assertRaises(media.Cancelled):
                data.delete_files(job, plans)
            hub.jobs.append(job)
            hub.apply_library_delete(job)
            self.assertEqual(job.result['removed'], [first['path']])
            self.assertTrue(Path(second['path']).is_file())
            # Explicitly importing a recreated file clears its tombstone, including after restart.
            Path(first['path']).write_bytes(b'new')
            hub.add_entry(first)
            hub.close()
            hub = media.TaskHub(self.root/'hub')
            self.assertFalse(hub.is_forgotten(first['path']))
            self.assertEqual(len(hub.entries), 2)
            failure = data.delete_files(media.Job('failure', 'test'), [dict(path='bad', files=[str(self.root)])])
            self.assertTrue(failure['errors'])
            self.assertFalse(failure['removed'])
        finally:
            hub.close()

    def test_qt_multi_select_filters_calendar_stats_remove_and_delete_poll(self):
        entries = [self.entry('alpha'), self.entry('bravo'), self.archive()]
        hub = media.TaskHub(self.root/'ui')
        for entry in entries:
            hub.add_entry(entry)
        host = QMainWindow()
        ui.theme.apply('dark')
        host.setStyleSheet(ui.theme.qss())
        host.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            host.move(-30000, -30000)
        owner = SimpleNamespace(context=SimpleNamespace(window=host, notify=lambda *a, **k: None), hub=hub,
            service=SimpleNamespace(sources=lambda: [], options=lambda: {'directory': str(self.root)}),
            preview_server=SimpleNamespace(source_url=lambda path: path), _ticks=0, inputs=None, links=None,
            live_marker_controls=None)
        view = ui.Workspace(owner)
        owner.workspace = view
        host.setCentralWidget(view)
        host.resize(1440, 900)
        host.show()
        view.show_library()
        controls = view.library_tools
        try:
            header = view.filters
            for width in (1440, 720, 1440):
                host.resize(width, 900)
                app.processEvents()
                self.assertTrue(header.rect().contains(header.new_project.geometry()))
                self.assertTrue(header.rect().contains(header.list_button.geometry()))
                self.assertLess(header.back.x(), header.task_button.x())
                self.assertLess(header.task_button.x(), header.import_button.x())
                self.assertLess(header.import_button.x(), header.new_project.x())
                self.assertGreater(header.search.y(), header.back.y())
                self.assertFalse(header.search.geometry().intersects(header.category.geometry()))
                if width == 720:
                    self.assertGreater(header.search.y(), header.category.y())
            header.list_button.click()
            app.processEvents()
            self.assertEqual(view.library.itemWidget(view.library.item(0)).image.height(), 54)
            self.assertGreater(view.library.visualItemRect(view.library.item(1)).top(),
                               view.library.visualItemRect(view.library.item(0)).top())
            header.grid_button.click()
            app.processEvents()
            self.assertGreater(view.library.itemWidget(view.library.item(0)).image.height(), 100)
            header.back.click()
            self.assertIs(view.library_review.currentWidget(), view.home)
            view.show_library()
            self.assertEqual(view.category.value(), 'archive')
            QTest.keyClick(view.category.buttons['material'], Qt.Key_Space)
            self.assertEqual(view.category.value(), 'material')
            self.assertEqual(view.library.count(), 1)
            QTest.keyClick(view.category.buttons['archive'], Qt.Key_Space)
            self.assertEqual(view.category.value(), 'archive')
            self.assertFalse(controls.manage_button.isEnabled())
            ui.theme.configure_appearance({'appearance_accent': '#ef618d'})
            ui.theme.apply('dark')
            host.setStyleSheet(ui.theme.qss())
            app.processEvents()
            button = header.new_project.grab().toImage()
            self.assertEqual(button.pixelColor(12, button.height() // 2).name(), ui.theme.ACCENT.lower())
            self.assertTrue(controls.select_all_box.isVisible())
            view.search.setText('alpha')
            QTest.keyClick(view.library, Qt.Key_A, Qt.ControlModifier)
            self.assertTrue(controls.batch.isChecked())
            self.assertEqual([e['title'] for e in controls.selected()], ['alpha'])
            self.assertTrue(controls.select_all_box.isChecked())
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.No) as question:
                QTest.keyClick(view.search, Qt.Key_A, Qt.ControlModifier)
                QTest.keyClick(view.search, Qt.Key_Delete)
                question.assert_not_called()
                self.assertEqual(view.search.text(), '')
                self.assertFalse(controls.select_all_box.isChecked())
                QTest.keyClick(view.library, Qt.Key_Delete)
                self.assertIn('永久删除 1 项', question.call_args.args[2])
                self.assertEqual(question.call_args.args[-1], QMessageBox.No)
            self.assertTrue(Path(entries[0]['path']).is_file())
            controls.clear()
            with patch.object(view, 'open_selected') as opened:
                item = view.library.item(0)
                QTest.mouseClick(view.library.viewport(), Qt.LeftButton, pos=view.library.visualItemRect(item).center())
                self.assertFalse(opened.called)
            controls.select_all_box.click()
            self.assertEqual(len(controls.selected()), 3)
            self.assertTrue(controls.delete_button.isVisible())
            if args.screenshots:
                args.screenshots.mkdir(parents=True, exist_ok=True)
                for width in (1242, 920, 1440):
                    host.resize(width, 675)
                    QTest.qWait(100)
                    self.assertEqual(host.width(), width)
                    self.assertTrue(header.rect().contains(header.search.geometry()))
                    self.assertFalse(header.category.geometry().intersects(header.search.geometry()))
                    self.assertTrue(host.grab().save(str(args.screenshots/f'library-batch-{width}.png')))
            ui.theme.configure_appearance({'appearance_accent': ''})
            ui.theme.apply('dark')
            host.setStyleSheet(ui.theme.qss())
            self.assertTrue(controls.manage_button.isEnabled())
            self.assertFalse(view.folder_button.isEnabled())
            view.refresh_library()
            self.assertEqual(len(controls.selected()), 3)
            view.search.setText('alpha')
            self.assertEqual(len(controls.selected()), 1)
            self.assertTrue(view.folder_button.isEnabled())
            self.assertEqual(view.selected_entry()['title'], 'alpha')
            view.search.clear()
            controls.date.setDate(QDate(2026, 11, 9))
            controls.calendar_toggle.setChecked(True)
            app.processEvents()
            self.assertEqual(len(controls.calendar.entries), 3)
            controls.calendar.grab()
            self.assertTrue(controls.calendar.hits)
            controls.span.setCurrentIndex(0)
            self.assertEqual(controls.calendar.hours, 12)
            self.assertFalse(controls.calendar.entries)
            self.assertIs(view.library_stack.currentWidget(), controls.calendar_scroll)
            controls.calendar.move(-1)
            self.assertEqual(len(controls.calendar.entries), 3)
            controls.calendar.move(-1)
            self.assertEqual(len(controls.calendar.entries), 3)
            controls.calendar.move(-1)
            self.assertEqual(len(controls.calendar.entries), 2)
            begin = controls.calendar.bounds()[0]
            count = len(controls.selected())
            QTest.mousePress(controls.calendar, Qt.LeftButton, pos=QPoint(250, 10))
            QTest.mouseMove(controls.calendar, QPoint(300, 10))
            QTest.mouseRelease(controls.calendar, Qt.LeftButton, pos=QPoint(300, 10))
            self.assertLess(controls.calendar.bounds()[0], begin)
            self.assertEqual(len(controls.selected()), count)
            begin = controls.calendar.bounds()[0]
            wheel = QWheelEvent(QPointF(250, 10), QPointF(250, 10), QPoint(), QPoint(120, 0),
                                Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            app.sendEvent(controls.calendar, wheel)
            self.assertGreater(controls.calendar.bounds()[0], begin)
            controls.span.setCurrentIndex(1)
            controls.date.setDate(QDate(2026, 11, 9))
            controls.date_changed()
            controls.calendar.grab()
            controls.calendar.selected.emit(entries[0]['path'], False)
            self.assertEqual(view.library.currentItem().data(Qt.UserRole), entries[0]['path'])
            controls.request_stats()
            until(lambda: controls.stats is not None)
            self.assertIn('切片归档', controls.summary.text())
            controls.sort.setCurrentIndex(3)
            self.assertEqual(view.library.item(0).data(Qt.UserRole), entries[2]['path'])
            for size in [(1440, 900), (920, 600)]:
                host.resize(*size)
                app.processEvents()
                self.assertEqual((host.width(), host.height()), size)
                self.assertTrue(view.rect().contains(controls.actions.mapTo(view, controls.actions.rect().bottomRight())))
                if args.screenshots:
                    args.screenshots.mkdir(parents=True, exist_ok=True)
                    host.grab().save(str(args.screenshots/f'library-{size[0]}.png'))
            controls.date.setDate(QDate(2026, 11, 10))
            self.assertIs(view.library_stack.currentWidget(), controls.calendar_scroll)
            self.assertFalse(controls.calendar.entries)
            controls.date_filter.setChecked(False)
            controls.clear()
            item = next(view.library.item(i) for i in range(3) if view.library.item(i).data(Qt.UserRole) == entries[0]['path'])
            item.setSelected(True)
            reference = project.new_project('registered reference')
            reference['media'][entries[0]['path']] = {'path': entries[0]['path'], 'duration': 20}
            project_path = self.root/'external.ddcut.json'
            project.write_project(project_path, reference)
            hub.preferences['project_paths'] = [str(project_path)]
            before = len(hub.jobs)
            controls.remove(True)
            self.assertEqual(len(hub.jobs), before)
            self.assertIn('工程引用', view.status.text())
            self.assertTrue(Path(entries[0]['path']).exists())
            hub.preferences['project_paths'] = []
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.No):
                controls.manage_button.menu().actions()[0].trigger()
            self.assertEqual(len(hub.entries), 3)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
                controls.remove(False)
            self.assertEqual(len(hub.entries), 2)
            self.assertTrue(Path(entries[0]['path']).exists())
            # A finished scan must not resurrect an explicitly removed record.
            scan = media.Job('scan', 'scan', state='done', result=entries)
            from concurrent.futures import Future
            scan.future = Future()
            scan.future.set_result(entries)
            hub.jobs.append(scan)
            module.DDCutReplay.poll(owner)
            self.assertEqual(len(hub.entries), 2)
            controls.select_all()
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
                controls.delete_button.click()
            job = hub.jobs[-1]
            until(lambda: job.future.done())
            module.DDCutReplay.poll(owner)
            self.assertEqual(job.state, 'done', job.message)
            self.assertFalse(hub.entries)
            self.assertFalse(Path(entries[1]['path']).exists())
            self.assertFalse(Path(entries[2]['path']).exists())
        finally:
            view.close()
            self.assertFalse(controls.timer.isActive())
            hub.close()
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()

    def test_hidden_export_not_restored_by_history_but_new_export_can_restore(self):
        entry = self.entry('output')
        hub = media.TaskHub(self.root/'exports')
        result = dict(output=entry['path'], source='external', actual_duration=20)
        job = media.Job('export', 'export', state='done', result=result, delivered=True)
        hub.jobs.append(job)
        hub.add_export(job, restore=True)
        hub.forget_entries([entry['path']])
        hub.close()
        hub = media.TaskHub(self.root/'exports')
        try:
            self.assertFalse(hub.entries)
            self.assertTrue(Path(entry['path']).exists())
            hub.add_export(media.Job('new export', 'export', result=result), restore=True)
            self.assertFalse(hub.is_forgotten(entry['path']))
            self.assertEqual(len(hub.entries), 1)
        finally:
            hub.close()


if __name__ == '__main__':
    results = []
    def checks():
        result = unittest.main(argv=[sys.argv[0], *remainder], exit=False)
        results.append(result.result.wasSuccessful())
        app.quit()
    app.setQuitOnLastWindowClosed(False)
    QTimer.singleShot(0, checks)
    app.exec()
    app.shutdown()
    raise SystemExit(0 if results and results[0] else 1)
