"""Local DDCut MCP regression. Uses only the test process's offscreen workspace and pipe."""
import argparse
import asyncio
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


async def verify_sdk(pid):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / 'tools/ddcut_mcp/server.py')])
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = await session.list_tools()
        assert {tool.name for tool in tools.tools} == {
            'list_instances', 'get_state', 'inspect_controls', 'capture_page', 'open_page',
            'settings_section', 'open_material', 'import_material', 'inspector_tab', 'seek', 'select_clip',
            'capture_preview_performance', 'press_control', 'scroll_recent_materials'}
        scroll_args = {'pid': pid, 'delta': -1}
        closed = await session.call_tool('scroll_recent_materials', scroll_args)
        assert closed.isError and 'open-home-first' in closed.content[0].text, closed
        state = await session.call_tool('get_state', {'pid': pid})
        assert not state.isError and json.loads(state.content[0].text)['page'] == 'closed', state
        opened = await session.call_tool('open_page', {'pid': pid, 'page': 'home'})
        assert not opened.isError, opened
        scrolled = await session.call_tool('scroll_recent_materials', scroll_args)
        assert not scrolled.isError, scrolled
        report = json.loads(scrolled.content[0].text)
        assert report['before'] < report['after'] <= report['maximum'], report
        fine = await session.call_tool('scroll_recent_materials', {'pid': pid, 'delta': 4, 'unit': 'pixels'})
        assert not fine.isError, fine
        pixel_report = json.loads(fine.content[0].text)
        assert pixel_report['before'] == report['after'] and pixel_report['after'] == report['after'] - 4, pixel_report
        state = await session.call_tool('get_state', {'pid': pid})
        assert not state.isError and json.loads(state.content[0].text)['page'] == 'home', state
        picture = await session.call_tool('capture_page', {'pid': pid})
        assert not picture.isError and picture.content[0].mimeType == 'image/png', picture.isError
        valid = await session.call_tool('open_page', {'pid': pid, 'page': 'library'})
        assert not valid.isError, valid
        unavailable = await session.call_tool('scroll_recent_materials', scroll_args)
        assert unavailable.isError and 'action-unavailable-on-page' in unavailable.content[0].text, unavailable
        missing = await session.call_tool('capture_preview_performance', {'pid': pid, 'seconds': 2})
        assert missing.isError and 'preview-player-unavailable' in missing.content[0].text, missing
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory) / 'notes.txt'
            other.touch()
            for path in (Path(directory) / 'missing.mp4', other):
                result = await session.call_tool('import_material', {'pid': pid, 'path': str(path)})
                assert result.isError and 'invalid-local-video' in result.content[0].text, result
        invalid = await session.call_tool('press_control', {'pid': pid, 'button': 'split'})
        assert invalid.isError, invalid


if __name__ == '__main__' and sys.argv[1:2] == ['--sdk-client']:
    asyncio.run(verify_sdk(int(sys.argv[2])))
    sys.exit(0)

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--sdk-python', type=Path, help='Python with the MCP SDK installed')
args, remainder = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ.update(QT_QPA_PLATFORM='offscreen', DDM_NO_SAVE='1')
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QImage
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialog, QKeySequenceEdit, QMainWindow, QMenu, QPlainTextEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget, QWidgetAction)

spec = importlib.util.spec_from_file_location('ddcut_mcp_test', ROOT / 'plugins/DDCut_Replay/plugin.py')
plugin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = plugin
spec.loader.exec_module(plugin)
from ddcut_mcp_test.workspace_mcp import WorkspaceMcp
from ddcut_mcp_test.workspace import Preview
from ddcut_mcp_test.review_timeline import ReviewTimeline
from ddcut_mcp_test.project_timeline import ProjectTimeline
from ddcut_mcp_test.preview_performance import PreviewPerformance, PROPERTIES

APP = QApplication.instance() or QApplication([])


class PreviewPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.window = QWidget()
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.resize(900, 250)
        self.probe = PreviewPerformance(self.window)
        self.window.project_editor = SimpleNamespace(runtime=None)

    def tearDown(self):
        self.probe.stop('test-ended')
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def test_review_drag_events_and_bounded_observers(self):
        window = self.window
        window.current = {'duration': 100}
        timeline = window.timeline = ReviewTimeline()
        QVBoxLayout(window).addWidget(timeline)
        timeline.set_duration(100)
        positions, observers, events = [], {}, []
        timeline.seekRequested.connect(positions.append)
        core = SimpleNamespace(handle=True, observe_property=observers.__setitem__,
                               unobserve_property=lambda name, callback: observers.pop(name),
                               register_event_callback=events.append, unregister_event_callback=events.remove)
        window.preview = SimpleNamespace(core=core)
        window.show()
        for seconds, drag in ((1, True), (31, False), (True, False), (2, 'false')):
            with self.assertRaisesRegex(ValueError, 'invalid-performance-options'):
                self.probe.start(window, 'review', seconds, drag)
        ticket = self.probe.start(window, 'review', 2, True)['capture_id']
        self.assertEqual(self.probe.result(ticket), {'status': 'running'})
        with self.assertRaisesRegex(ValueError, 'unknown-performance-capture'):
            self.probe.result('invalid')
        with self.assertRaisesRegex(ValueError, 'performance-capture-active'):
            self.probe.start(window, 'review', 2, False)
        QTest.qWait(250)
        self.assertEqual(set(observers), set(PROPERTIES))
        observers['time-pos']('time-pos', 70.)
        QTest.qWait(1950)
        report = self.probe.result(ticket)
        self.assertEqual(report['status'], 'complete')
        self.assertEqual(report['drag']['moves'], 20)
        self.assertAlmostEqual(positions[0], 20)
        self.assertAlmostEqual(positions[-1], 70)
        self.assertIsNone(timeline.dragging)
        self.assertGreater(report['heartbeat']['count'], 20)
        self.assertTrue(any(s['mpv'].get('time-pos') == 70 for s in report['samples']))
        self.assertIsNone(report['drag']['target_overlay_submitted_ms_after_release'])
        self.assertEqual((observers, events), ({}, []))

    def test_project_ready_frame_and_interruption(self):
        window = self.window
        timeline = ProjectTimeline()
        QVBoxLayout(window).addWidget(timeline)
        runtime = SimpleNamespace(frame_signature=(1, 0), buffer=object(), frame_ready=True, ready=True,
                                  want_play=False, project={'render': {'fps': 30}}, sources={})
        editor = window.project_editor = SimpleNamespace(timeline=timeline, runtime=runtime, document=object())
        window.show()
        timeline.length, timeline.scale = 10, 50
        ticket = self.probe.start(window, 'editor', 2, True)['capture_id']
        self.probe.release, self.probe.target = time.monotonic(), 7.0
        timeline.position, runtime.frame_signature = 7.0, (1, 7.0)
        self.probe.tick()
        self.assertIsNone(self.probe.drag_result['target_overlay_submitted_ms_after_release'])
        runtime.frame_ready, runtime.buffer = False, object()
        self.probe.tick()
        self.assertIsNone(self.probe.drag_result['target_overlay_submitted_ms_after_release'])
        runtime.frame_ready, runtime.buffer = True, object()
        self.probe.tick()
        self.assertIsNotNone(self.probe.drag_result['target_overlay_submitted_ms_after_release'])
        editor.document = object()
        self.probe.tick()
        self.assertEqual(self.probe.result(ticket)['status'], 'preview-changed')


class WorkspaceMcpTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.host = QMainWindow()
        self.host.setAttribute(Qt.WA_DontShowOnScreen)
        self.hub = plugin.TaskHub(Path(self.directory.name))
        self.owner = SimpleNamespace(context=SimpleNamespace(window=self.host), hub=self.hub,
            action=QAction(self.host), service=SimpleNamespace(sources=lambda: [], options=lambda: {}),
            preview_server=SimpleNamespace(source_url=lambda path: path), open=self.host.show,
            independent_window_enabled=lambda: False)
        self.view = self.owner.workspace = plugin.Workspace(self.owner)
        self.host.setCentralWidget(self.view)
        self.host.resize(1440, 900)
        self.endpoint = WorkspaceMcp(self.owner)

    def tearDown(self):
        self.endpoint.close()
        self.view.close()
        self.host.close()
        self.host.deleteLater()
        APP.processEvents()
        self.hub.close()
        self.directory.cleanup()

    def populate_recent(self):
        self.hub.entries[:] = [dict(path=str(Path(self.directory.name) / f'{i}.mp4'),
                                    title=f'素材 {i}', duration=3, created_at=i) for i in range(20)]
        self.view.refresh_home()

    def test_scroll_recent_materials_sends_wheel_to_visible_grid(self):
        dispatch = self.endpoint.dispatch
        self.populate_recent()
        self.host.show()
        APP.processEvents()
        grid = self.view.home.assets
        scroll = {'op': 'scroll_recent_materials', 'unit': 'notches', 'delta': -1}
        events = []
        wheel = grid.wheelEvent
        def record(event):
            events.append((event.pixelDelta().y(), event.angleDelta().y()))
            wheel(event)
        with patch.object(grid, 'wheelEvent', side_effect=record):
            moved = dispatch(scroll)
            self.assertEqual(moved['before'], moved['minimum'])
            self.assertGreater(moved['after'], moved['before'])
            self.assertLessEqual(moved['after'], moved['maximum'])
            self.assertEqual(moved['after'], grid.verticalScrollBar().value())
            fine = dispatch({**scroll, 'unit': 'pixels', 'delta': 4})
            self.assertEqual(fine['before'], moved['after'])
            self.assertEqual(fine['after'], moved['after'] - 4)
            self.assertEqual(fine['after'], grid.verticalScrollBar().value())
            self.assertEqual(events, [(0, -120), (4, 0)])
        for unit, value in [('notches', True), ('pixels', 1.5), ('lines', 1), ('notches', 2**31)]:
            with self.assertRaisesRegex(ValueError, 'invalid-scroll-delta'):
                dispatch({**scroll, 'unit': unit, 'delta': value})
        grid.hide()
        with self.assertRaisesRegex(ValueError, 'control-unavailable'):
            dispatch(scroll)
        self.assertIs(self.view.library_review.currentWidget(), self.view.home)

    def test_closed_page_and_command_whitelist(self):
        dispatch = self.endpoint.dispatch
        self.assertEqual(dispatch({'op': 'state'}), {'page': 'closed'})
        for request in ([], {}, {'op': 'other'}, {'op': 'press', 'button': 'play', 'path': 'extra'}):
            with self.assertRaisesRegex(ValueError, 'invalid-request'):
                dispatch(request)
        with self.assertRaisesRegex(ValueError, 'open-home-first'):
            dispatch({'op': 'page', 'page': 'library'})
        dispatch({'op': 'page', 'page': 'home'})
        with self.assertRaisesRegex(ValueError, 'unknown-page'):
            dispatch({'op': 'page', 'page': 'unknown'})
        with self.assertRaisesRegex(ValueError, 'action-unavailable-on-page'):
            dispatch({'op': 'press', 'button': 'split'})
        for index in (-1, 0, True):
            with self.assertRaisesRegex(ValueError, 'index-out-of-range'):
                dispatch({'op': 'material', 'index': index})

    def test_review_bounds_and_control_availability(self):
        self.host.show()
        waiting = {'source_id': 'test', 'session_id': 'test-session', 'room': {}}
        self.view.show_waiting_recording(waiting, '等待可读素材')
        dispatch = self.endpoint.dispatch
        with self.assertRaisesRegex(ValueError, 'control-unavailable'):
            dispatch({'op': 'seek', 'seconds': 1})
        with patch.object(Preview, 'load'):
            self.view.review(dict(path=str(Path(self.directory.name) / 'local.mp4'), title='素材', duration=3))
        self.assertIn('ReviewTimeline', [row['type'] for row in dispatch({'op': 'controls'})])
        for index in (-1, self.view.tools.count(), '1'):
            with self.assertRaisesRegex(ValueError, 'index-out-of-range'):
                dispatch({'op': 'tab', 'index': index})
        for value in (-1, float('inf'), float('nan'), True, '2'):
            with self.assertRaisesRegex(ValueError, 'invalid-time'):
                dispatch({'op': 'seek', 'seconds': value})
        with self.assertRaisesRegex(ValueError, 'control-unavailable'):
            dispatch({'op': 'press', 'button': 'create_project'})
        dispatch({'op': 'seek', 'seconds': 1.5})
        self.assertEqual(dispatch({'op': 'state'})['position'], 1.5)
        with self.assertRaisesRegex(ValueError, 'no-dismissible-overlay'):
            dispatch({'op': 'page', 'page': 'dismiss'})
        dispatch({'op': 'page', 'page': 'tasks'})
        self.assertTrue(dispatch({'op': 'state'})['tasks'])
        dispatch({'op': 'page', 'page': 'close_tasks'})
        self.assertFalse(dispatch({'op': 'state'})['tasks'])
        dispatch({'op': 'press', 'button': 'chat_options'})
        self.assertEqual(dispatch({'op': 'state'})['blocking'], 'popup')
        dispatch({'op': 'page', 'page': 'dismiss'})
        self.assertFalse(self.view.review_chat_popup.isVisible())
        self.view.cut_export.open()
        self.assertEqual(dispatch({'op': 'state'})['blocking'], 'modal')
        dispatch({'op': 'page', 'page': 'dismiss'})
        self.assertFalse(self.view.cut_export.isVisible())
        dispatch({'op': 'page', 'page': 'settings'})
        with self.assertRaisesRegex(ValueError, 'close-settings-first'):
            dispatch({'op': 'tab', 'index': 0})
        with self.assertRaisesRegex(ValueError, 'index-out-of-range'):
            dispatch({'op': 'settings_section', 'category': 0, 'section': -1})

    def test_settings_island_and_capture_share_coordinates(self):
        dispatch = self.endpoint.dispatch
        self.host.show()
        dispatch({'op': 'page', 'page': 'settings'})
        settings = self.view.findChild(QDialog, 'replayPluginSettings')
        self.assertTrue(settings.directory.isVisible())
        dispatch({'op':'settings_section', 'category': 2, 'section': 0})
        self.assertEqual(settings.directory.currentItem().text(), '素材预览')
        settings.resize(760, 620)
        settings.move(160, 10)
        APP.processEvents()
        controls = {row['label']: row['rect'] for row in dispatch({'op': 'controls'})}
        category = controls[settings.navigation.accessibleName()]
        section = controls[settings.subnavigation.accessibleName()]
        offset = settings.subnavigation.mapToGlobal(QPoint()) - settings.navigation.mapToGlobal(QPoint())
        self.assertAlmostEqual(section[0] - category[0], offset.x(), delta=1)
        self.assertAlmostEqual(section[1] - category[1], offset.y(), delta=1)
        image = QImage.fromData(base64.b64decode(dispatch({'op': 'snapshot'})))
        self.assertGreater(image.width(), settings.width())
        for x, y, width, height in (category, section):
            self.assertGreaterEqual(min(x, y), 0)
            self.assertLessEqual(x + width, image.width())
            self.assertLessEqual(y + height, image.height())

    def test_blocked_modal_and_popup_inspect_visible_foreground(self):
        dispatch = self.endpoint.dispatch
        self.host.show()
        modal = QDialog(self.view)
        layout = QVBoxLayout(modal)
        notes = QPlainTextEdit()
        notes.setAccessibleName('字幕正文')
        notes.setPlainText('private subtitle contents')
        layout.addWidget(notes)
        keys = QKeySequenceEdit()
        keys.setAccessibleName('分割快捷键')
        layout.addWidget(keys)
        scroll = QScrollArea()
        scroll.setFixedSize(300, 100)
        layout.addWidget(scroll)
        content = QWidget()
        content.setFixedSize(250, 400)
        scroll.setWidget(content)
        partial = QPushButton('部分可见', content)
        partial.setGeometry(0, 0, 90, 40)
        below = QPushButton('卷出窗口', content)
        below.setGeometry(0, 300, 90, 40)
        modal.open()
        APP.processEvents()
        scroll.verticalScrollBar().setValue(15)
        try:
            self.assertEqual(dispatch({'op': 'state'})['blocking'], 'modal')
            with self.assertRaisesRegex(ValueError, 'close-modal-first'):
                dispatch({'op': 'page', 'page': 'library'})
            with self.assertRaisesRegex(ValueError, 'close-modal-first'):
                dispatch({'op': 'page', 'page': 'dismiss'})
            rows = {r['label']: r for r in dispatch({'op': 'controls'})}
            self.assertEqual(rows['字幕正文']['type'], 'QPlainTextEdit')
            self.assertEqual(rows['分割快捷键']['type'], 'QKeySequenceEdit')
            self.assertNotIn('private subtitle contents', str(rows))
            self.assertNotIn('卷出窗口', rows)
            self.assertEqual(rows['部分可见']['rect'][3], 25)
            self.assertNotIn(self.view.home.import_button.accessibleName(), rows)
            menu = QMenu(modal)
            action = QWidgetAction(menu)
            action.setDefaultWidget(QPushButton('菜单内按钮', menu))
            menu.addAction(action)
            menu.popup(notes.mapToGlobal(QPoint()))
            APP.processEvents()
            try:
                self.assertEqual(dispatch({'op': 'state'})['blocking'], 'popup')
                with self.assertRaisesRegex(ValueError, 'close-popup-first'):
                    dispatch({'op': 'page', 'page': 'library'})
                with self.assertRaisesRegex(ValueError, 'close-popup-first'):
                    dispatch({'op': 'page', 'page': 'dismiss'})
                labels = [r['label'] for r in dispatch({'op': 'controls'})]
                self.assertIn('菜单内按钮', labels)
                self.assertNotIn('字幕正文', labels)
            finally:
                menu.close()
        finally:
            modal.close()
        dispatch({'op': 'page', 'page': 'library'})
        self.assertIs(self.view.library_review.currentWidget(), self.view.listing)

    def test_visible_control_metadata_and_real_pipe(self):
        self.host.show()
        self.view.show_library()
        self.view.search.setText('private field contents')
        server = self.endpoint.server
        self.assertEqual(server.socketOptions(), QLocalServer.UserAccessOption)
        socket = QLocalSocket()
        socket.connectToServer(server.serverName())
        self.assertTrue(socket.waitForConnected(2000), socket.errorString())
        socket.write(b'{"op":"controls"}\n')
        socket.flush()
        deadline = time.monotonic() + 4
        while not socket.canReadLine() and time.monotonic() < deadline:
            QTest.qWait(5)
        result = json.loads(bytes(socket.readLine()))['result']
        self.assertTrue(result)
        self.assertNotIn('private field contents', json.dumps(result))
        for control in result:
            self.assertEqual(set(control), {'label', 'style', 'type', 'enabled', 'rect'})
            self.assertEqual(len(control['rect']), 4)
        self.assertNotIn(self.view.review_in.accessibleName(), [control['label'] for control in result])
        png = self.endpoint.dispatch({'op': 'snapshot'})
        self.assertTrue(base64.b64decode(png).startswith(b'\x89PNG\r\n\x1a\n'))

    @unittest.skipUnless(args.sdk_python and os.name == 'nt', 'requires Windows and --sdk-python')
    def test_real_stdio_tools(self):
        self.populate_recent()
        with subprocess.Popen([str(args.sdk_python), __file__, '--sdk-client', str(os.getpid())],
                              creationflags=subprocess.CREATE_NO_WINDOW) as client:
            end = time.monotonic() + 35
            while client.poll() is None and time.monotonic() < end:
                QTest.qWait(15)
            if client.poll() is None:
                client.kill()
                self.fail('SDK client timeout')
            self.assertEqual(client.returncode, 0)
        self.assertIs(self.view.library_review.currentWidget(), self.view.listing)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
