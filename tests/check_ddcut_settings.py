"""Actual Qt workspace foundation and host recording settings regression."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--screenshots', type=Path)
args = parser.parse_args()
if args.screenshots:
    args.screenshots.mkdir(parents=True, exist_ok=True)
ROOT = Path(__file__).resolve().parents[1] if Path(__file__).parent.name == 'tests' else Path('F:/CodexAppManager/Code/DD_Monitor_Plugins')
sys.path.insert(0, str(args.host.resolve()))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['DDM_NO_SAVE'] = '1'
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QBoxLayout, QDialog, QMainWindow, QPushButton, QStyle, QVBoxLayout,
                               QStyleOptionViewItem, QWidget)
from ddm import theme
from ddm.config import DEFAULT_SETTINGS
from ddm.dialogs import SettingsDialog
from ddm.workspace_pages import WorkspacePages

spec = importlib.util.spec_from_file_location('ddcut_settings_check', ROOT/'plugins/DDCut_Replay/plugin.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
APP = QApplication.instance() or QApplication([])


class SettingsTests(unittest.TestCase):
    def test_island_follows_proposed_native_position_and_reconciles_after_drag(self):
        import ctypes
        from ctypes import wintypes
        from unittest.mock import Mock

        follower_module = sys.modules['ddcut_settings_check.settings_island_follow']
        user = Mock()
        user.MonitorFromRect.return_value = 1
        user.SetWindowPos.return_value = True

        def work_area(_monitor, info):
            info._obj.work = wintypes.RECT(-1440, 0, 0, 900)
            return True

        user.GetMonitorInfoW.side_effect = work_area
        with patch.object(ctypes, 'WinDLL', return_value=user, create=True):
            follower = follower_module.NativeIslandFollow()
        owner = SimpleNamespace(navigation_island=Mock(), devicePixelRatioF=lambda: 1.5,
                                width=lambda: 660, height=lambda: 540, ISLAND_OVERHANG=64,
                                island_vertical_offset=lambda: 130, sync_navigation_island=Mock())
        owner.navigation_island.isVisible.return_value = True
        owner.navigation_island.winId.return_value = 17

        def dispatch(event, position=None):
            native = wintypes.MSG()
            native.message = event
            if position is not None:
                native.lParam = ctypes.addressof(position)
            follower.handle(owner, ctypes.addressof(native))

        move = follower_module.WM_WINDOWPOSCHANGING
        position = follower_module.WindowPos(x=-1400, y=40, cx=990, cy=810, flags=0)
        dispatch(move, position)
        user.SetWindowPos.assert_not_called()
        dispatch(follower_module.WM_ENTERSIZEMOVE)
        dispatch(move, position)
        user.SetWindowPos.assert_called_once_with(17, None, -1440, 235, 0, 0, 0x15)
        self.assertTrue(follower.moved)
        position.x = -1200
        dispatch(move, position)
        user.SetWindowPos.assert_called_with(17, None, -1296, 235, 0, 0, 0x15)
        position.cx = 1020
        dispatch(move, position)
        self.assertFalse(follower.moved)
        self.assertEqual(user.SetWindowPos.call_count, 2)
        dispatch(follower_module.WM_EXITSIZEMOVE)
        self.assertFalse(follower.dragging)
        owner.sync_navigation_island.assert_called_once()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ddcut-settings-')
        self.owner = module.DDCutReplay()
        self.host = QMainWindow()
        self.host.setAttribute(Qt.WA_DontShowOnScreen)
        self.owner.context = SimpleNamespace(name='ddcut_replay', window=self.host)
        self.owner.hub = module.TaskHub(Path(self.temp.name))
        self.busy = False
        self.backend = False
        def set_backend(value):
            if self.busy:
                raise RuntimeError('请先停止当前录制和缓存，再切换录制方式')
            self.backend = value
        def select_for_new_sessions(factory=None):
            self.backend = factory is not None
        self.owner.service = SimpleNamespace(set_backend_enabled=set_backend,
            sources=lambda: [], options=lambda: {}, select_backend=lambda factory=None: set_backend(factory is not None),
            select_backend_for_new_sessions=select_for_new_sessions)
        self.owner.preview_server = SimpleNamespace(source_url=lambda path: path)

    def tearDown(self):
        self.owner.hub.close()
        self.host.close()
        self.host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.temp.cleanup()

    def test_load_without_startup_dialog_defaults_to_native_and_preserves_preferences(self):
        from PySide6.QtTest import QTest
        from ddm import images
        from ddm.plugins import PluginContext, PluginManager
        from ddm.recording import RecordingManager, RecordingSession
        self.host.settings = dict(DEFAULT_SETTINGS)
        self.host.wall = SimpleNamespace(tiles=[])
        self.host.capture_control = SimpleNamespace()
        self.host.recorder = RecordingManager(self.host.settings)
        for saved in (None, 'clip', 'both'):
            folder = Path(self.temp.name) / (saved or 'unset')
            if saved:
                hub = module.TaskHub(folder / 'ddcut_replay')
                hub.preferences['capture_mode'] = saved
                hub.save()
                hub.close()
            plugin = module.DDCutReplay()
            manager = PluginManager(window=self.host, plugins_dir=str(folder/'plugins'), enabled=[])
            with patch.dict(os.environ), patch.object(module.config, 'data_root', return_value=str(folder)), \
                    patch.object(images, 'REPO', str(folder)), patch.object(QDialog, 'open') as opened:
                os.environ.pop('DDM_NO_SAVE', None)  # Exercise real startup, without the old test-only suppression.
                try:
                    plugin.on_load(PluginContext(manager, 'ddcut_replay'))
                    QTest.qWait(650)
                    self.assertFalse(opened.called)
                    self.assertEqual(plugin.capture_mode, 'original')
                    self.assertIs(self.host.recorder.session_factory, RecordingSession)
                    self.assertEqual(plugin.hub.preferences.get('capture_mode'), saved)
                    if saved is not None:
                        plugin.set_recording_settings_takeover(True)
                        self.assertEqual(plugin.capture_mode, saved)
                        self.assertIs(self.host.recorder.session_factory, plugin.backends[saved == 'both'])
                finally:
                    plugin.on_unload()
        self.host.recorder.shutdown()

    def test_workspace_matches_host_wall_veil_at_real_sizes_and_restores(self):
        from ddm.skin_background import BackgroundLayer
        container = QWidget()
        container.setObjectName('Root')
        self.host.setCentralWidget(container)
        image = QImage(160, 90, QImage.Format_RGB32)
        painter = QPainter(image)
        painter.fillRect(0, 0, 80, 90, QColor('#f04e2a'))
        painter.fillRect(80, 0, 80, 90, QColor('#2785ee'))
        painter.end()
        path = Path(self.temp.name) / 'background.png'
        self.assertTrue(image.save(str(path)))
        layer = BackgroundLayer(container, self.host)
        layer.load(str(path))
        layer.mask = 35
        self.host.show()
        pages = WorkspacePages(container)
        view = self.owner.workspace = module.Workspace(self.owner)
        reference = QWidget(container)
        reference.setObjectName('Tile')
        reference.setAttribute(Qt.WA_StyledBackground)
        try:
            theme.set_skin_active(True)
            for mode in ('dark', 'light'):
                theme.apply(mode)
                self.host.setStyleSheet(theme.qss())
                for width, height in ((920, 600), (3840, 2160)):
                    self.host.resize(width, height)
                    APP.processEvents()
                    reference.setGeometry(container.rect())
                    for mask in (0, 35, 80, 100):
                        layer.mask = mask
                        layer.update()
                        reference.show()
                        reference.raise_()
                        APP.processEvents()
                        origin = container.mapTo(self.host, QPoint())
                        # Compare fully composited window pixels. Child grabs retain alpha.
                        expected = self.host.grab().toImage().copy(origin.x(), origin.y(), container.width(), container.height())
                        reference.hide()
                        pages.show_page('ddcut_replay', view)
                        APP.processEvents()
                        actual = self.host.grab().toImage().copy(origin.x(), origin.y(), container.width(), container.height())
                        behind = layer.grab().toImage()
                        # Sample the flat side margins, outside Tile's rounded corners and text.
                        points = ((3, actual.height()//2), (actual.width()-4, actual.height()//2))
                        for x, y in points:
                            pixel = actual.pixelColor(x, y)
                            wall = expected.pixelColor(x, y)
                            self.assertTrue(all(abs(a-b) <= 1 for a, b in zip(pixel.getRgb(), wall.getRgb())),
                                (mode, width, mask, pixel.name(), wall.name()))
                            if mask < 100:
                                self.assertNotEqual(pixel, behind.pixelColor(x, y), 'Page must retain the host veil')
                                self.assertNotEqual(pixel, theme.qcolor(theme.BG), 'Wallpaper must remain visible')
                            else:
                                self.assertEqual(pixel, theme.qcolor(theme.BG))
                        if mask < 100:
                            self.assertNotEqual(actual.pixelColor(*points[0]), actual.pixelColor(*points[1]))
                        if args.screenshots and width == 3840 and mask == 35:
                            self.assertTrue(self.host.grab().save(str(args.screenshots/f'workspace-wallpaper-{mode}.png')))
                        self.assertTrue(pages.close_active())
                        APP.processEvents()
                        self.assertIsNone(pages.active)
                        restored = self.host.grab().toImage().copy(origin.x(), origin.y(), container.width(), container.height())
                        self.assertEqual(restored.pixelColor(*points[0]), behind.pixelColor(*points[0]))
        finally:
            reference.hide()
            view.close()
            layer.load('')
            theme.set_skin_active(False)

    def test_recording_page_saves_syncs_rejects_busy_and_unloads(self):
        from ddcut_settings_check.home_settings import HomeSettings
        from ddm.ui import SelectControl
        view = self.owner.workspace = module.Workspace(self.owner)
        dialog = HomeSettings(view)
        try:
            self.assertFalse(self.owner.settings_panels)
            dialog.show_recording_settings()
            panel, = tuple(self.owner.settings_panels)
            self.assertTrue(panel.segment_stepper.minus.isEnabled())
            panel.segment_stepper.minus.click()
            self.assertEqual(self.owner.clip_options()['segment_seconds'], 1)
            self.assertFalse(panel.segment_stepper.minus.isEnabled())
            self.assertIs(dialog.settings_pages.currentWidget(), panel)
            self.assertFalse(panel.takeover.isEnabled())
            self.assertIsInstance(panel.mode, SelectControl)
            self.assertEqual(panel.mode.height(), theme.CONTROL_HEIGHT)
            self.assertIn('边录边看', panel.mode.itemData(panel.mode.findData('clip'), Qt.ToolTipRole))
            QTest.keyClick(panel.mode, Qt.Key_Down)
            self.assertTrue(self.backend)
            self.assertEqual(self.owner.hub.preferences['capture_mode'], 'clip')
            self.assertFalse(hasattr(view, 'capture_switch'))
            self.owner.set_capture_mode('original')
            self.assertFalse(self.backend)
            self.assertEqual(panel.mode.currentData(), 'original')
            panel.mode.setCurrentIndex(panel.mode.findData('both'))
            self.assertEqual(self.owner.capture_mode, 'both')
            self.assertEqual(self.owner.hub.preferences['capture_mode'], 'both')
            panel.segment.setValue(3)
            panel.danmaku.setChecked(False)
            self.assertEqual(self.owner.clip_options()['segment_seconds'], 3)
            self.assertFalse(self.owner.clip_options()['danmaku'])
            self.owner.set_capture_mode('original')
            self.busy = True
            panel.mode.setCurrentIndex(panel.mode.findData('clip'))
            self.assertEqual(panel.mode.currentData(), 'original')
            self.assertIn('停止当前录制', panel.status.text())
            panel.mode.setCurrentIndex(panel.mode.findData('both'))
            self.assertEqual(panel.mode.currentData(), 'original')
            self.assertEqual(self.owner.capture_mode, 'original')
            self.assertEqual(len(self.owner.settings_panels), 1)
            self.assertEqual(panel.mode.currentData(), 'original')
            APP.setStyleSheet(theme.qss())
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.show()
            APP.processEvents()
            if args.screenshots:
                dialog.grab().save(str(args.screenshots/'recording-settings.png'))
            self.owner.service.close = lambda: None
            self.owner.preview_server.close = lambda: None
            self.owner.on_unload()
            self.assertFalse(panel.isEnabled())
            self.assertIsNone(panel.owner)
        finally:
            dialog.close()
            dialog.deleteLater()
            view.close()

    def test_mouse_navigation_shows_live_settings_without_a_faded_snapshot(self):
        from ddcut_settings_check.home_settings import HomeSettings
        view = self.owner.workspace = module.Workspace(self.owner)
        dialog = HomeSettings(view)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        try:
            APP.processEvents()
            rail = dialog.directory
            stack = dialog.settings_pages
            with patch('ddm.motion.enabled', return_value=True):
                for key, item in rail.pages.items():
                    rail.scrollToItem(item)
                    point = rail.visualItemRect(item).center()
                    QTest.mouseClick(rail.viewport(), Qt.LeftButton, pos=point)
                    self.assertEqual((dialog.navigation.currentRow(), dialog.subnavigation.currentRow()), key)
                    self.assertIsNone(stack.graphicsEffect(), key)
                    self.assertTrue(stack.currentWidget().isVisible())
                    self.assertTrue(stack.currentWidget().isEnabled())
                    if key == (1, 0):
                        before = dialog.super_chat.isChecked()
                        QTest.mouseClick(dialog.super_chat, Qt.LeftButton)
                        self.assertEqual(self.owner.hub.preferences['home_sc_enabled'], not before)
            self.assertEqual(len(rail.pages), 9)
        finally:
            dialog.close()
            dialog.deleteLater()
            view.close()

    def test_switching_material_syncs_stepper_bounds_without_writing_preferences(self):
        from ddcut_settings_check.home_settings import HomeSettings
        view = self.owner.workspace = module.Workspace(self.owner)
        dialog = HomeSettings(view)
        try:
            with patch.object(view, 'set_material_chat_option') as chat, patch.object(view, 'set_material_heat_option') as heat:
                view.current = {'chat_size': 72, 'chat_opacity': 60, 'heat_threshold': 50}
                view.review_source_changed.emit()
                size = dialog.material_chat['chat_size'].parentWidget()
                opacity = dialog.material_chat['chat_opacity'].parentWidget()
                threshold = dialog.heat_threshold.parentWidget()
                self.assertTrue(size.minus.isEnabled())
                self.assertFalse(size.plus.isEnabled())
                self.assertTrue(opacity.minus.isEnabled() and opacity.plus.isEnabled())
                self.assertFalse(threshold.minus.isEnabled())
                view.current = {'chat_size': 18, 'heat_threshold': 80}
                view.review_source_changed.emit()
                self.assertFalse(size.minus.isEnabled())
                self.assertTrue(size.plus.isEnabled())
                self.assertTrue(threshold.minus.isEnabled())
                chat.assert_not_called()
                heat.assert_not_called()
                size.plus.click()
                threshold.minus.click()
                chat.assert_called_once_with('chat_size', 19)
                heat.assert_called_once_with('heat_threshold', 79)
        finally:
            view.current = None
            dialog.close()
            view.close()

    def test_glass_shares_one_static_blur_and_preserves_opaque_panels(self):
        from ddm import ui
        from ddcut_settings_check.home_settings import HomeSettings
        if not hasattr(ui, 'frosted_pixmap'):
            self.skipTest('Host does not publish static wallpaper blur')
        image = QImage(1280, 720, QImage.Format_RGB32)
        image.fill(Qt.black)
        with QPainter(image) as painter:
            painter.fillRect(640, 0, 640, 720, Qt.white)
        self.owner.context.workspace_background_image = lambda: image
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.resize(1360, 900)
        self.host.show()
        home = view.home
        dialog = HomeSettings(view)
        try:
            calendar_style = home.calendar_panel.styleSheet()
            tasks_style = view.task_panel.styleSheet()
            solid_directory = dialog.directory.styleSheet()
            with patch.object(ui, 'frosted_pixmap', wraps=ui.frosted_pixmap) as blur:
                dialog.material.setCurrentIndex(dialog.material.findData('glass'))
                dialog.opacity.setValue(57)
                home.dashboard.grab()
                dialog.sample.grab()
                self.assertEqual(blur.call_count, 1)
                cache = home.card_material.image
                self.assertEqual(cache.width(), 960)
                self.assertTrue(0 < cache.toImage().pixelColor(474, 240).red() < 255)
                self.assertIs(dialog.sample_watch.material, home.card_material)
                self.assertNotEqual(dialog.directory.styleSheet(), solid_directory)
                self.assertEqual(home.calendar_panel.styleSheet(), calendar_style)
                self.assertEqual(view.task_panel.styleSheet(), tasks_style)
                image.fill(Qt.blue)
                home.card_material.refresh_background()
                self.assertEqual(blur.call_count, 2)
                self.assertEqual(home.card_material.image.toImage().pixelColor(480, 270), QColor(Qt.blue))
                dialog.opacity.setValue(100)
                self.assertTrue(home.card_material.image.isNull())
                self.owner.context.workspace_background_image = QImage
                dialog.opacity.setValue(64)
                self.assertTrue(home.card_material.image.isNull())
                self.assertEqual(blur.call_count, 2)
                dialog.material.setCurrentIndex(dialog.material.findData('solid'))
                self.assertEqual(dialog.directory.styleSheet(), solid_directory)
                self.assertEqual(blur.call_count, 2)
        finally:
            dialog.close()
            view.close()

    def test_overview_settings_navigation_and_swap_preserve_the_player(self):
        from ddcut_settings_check.home_settings import HomeSettings
        background = QImage(128, 72, QImage.Format_RGB32)
        background.fill(QColor('#3292b1'))
        self.owner.context.workspace_background_image = lambda: background
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.resize(1000, 730)
        self.host.show()
        dialog = HomeSettings(view)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.resize(640, 530)
        dialog.show()
        try:
            APP.processEvents()
            self.assertTrue(dialog.windowFlags() & Qt.FramelessWindowHint)
            self.assertFalse(dialog.navigation.viewport().autoFillBackground())
            self.assertIs(dialog.placement.parentWidget(), dialog.visible.parentWidget())
            self.assertIs(dialog.sample.parentWidget(), dialog.visible.parentWidget())
            self.assertIsNot(dialog.material.parentWidget(), dialog.visible.parentWidget())
            self.assertNotIn('完成', [button.text() for button in dialog.findChildren(QPushButton)])
            self.assertEqual([dialog.navigation.item(i).text() for i in range(dialog.navigation.count())],
                             ['录制', '总览', '创作', '通用'])
            for i in range(dialog.navigation.count()):
                icon = dialog.navigation.item(i).icon().pixmap(QSize(18, 18)).toImage()
                width, height = icon.width(), icon.height()
                edge_pixels = [icon.pixelColor(x, y).alpha()
                               for x, y in ((0, height // 2), (width // 2, 0),
                                            (width - 1, height // 2), (width // 2, height - 1))]
                self.assertFalse(any(edge_pixels), 'A category glyph must fit inside its icon box')
                self.assertTrue(any(icon.pixelColor(x, y).alpha() for x in range(width) for y in range(height)))
            dialog.navigation.setCurrentRow(1)
            self.assertEqual(dialog.subnavigation.currentItem().text(), '快捷回看')
            self.assertEqual(dialog.settings_pages.currentWidget().horizontalScrollBar().maximum(), 0)
            home = view.home
            preview = home.watch.preview
            self.assertEqual(home.lower.direction(), QBoxLayout.RightToLeft)
            home.stats_toggle.click()
            APP.processEvents()
            dialog.navigation.setCurrentRow(3)
            dialog.subnavigation.setCurrentRow(1)
            self.assertEqual(dialog.subnavigation.currentItem().text(), '外观')
            self.assertTrue(dialog.material.isVisible())
            self.assertFalse(dialog.opacity.isEnabled())
            dashboard = home.dashboard
            title = dashboard.layout().itemAt(0).geometry()
            tile = home.tiles[0].geometry().translated(home.stats_panel.pos())
            clear_points = ((title.center().x(), title.center().y()), (tile.right() + 4, tile.center().y()))
            card_point = (tile.right() - 34, tile.bottom() - 12)

            def dashboard_pixels():
                image = dashboard.grab().toImage()
                scale = image.devicePixelRatio()
                return [image.pixelColor(round(x * scale), round(y * scale))
                        for x, y in (*clear_points, card_point)]

            follow = dashboard_pixels()
            controls = (home.shortcuts.buttons[0], home.import_button)

            def control_pixels():
                return [control.grab().toImage().pixelColor(13, 6) for control in controls]

            dialog.material.setCurrentIndex(dialog.material.findData('glass'))
            self.assertTrue(dialog.opacity.isEnabled())
            dialog.opacity.setValue(0)
            bare_glass = dashboard_pixels()
            self.assertEqual(bare_glass[:2], follow[:2])
            for actual, expected in zip(bare_glass[-1].getRgb(), background.pixelColor(0, 0).getRgb()):
                self.assertAlmostEqual(actual, expected, delta=1)
            glass_controls = control_pixels()
            dialog.opacity.setValue(41)
            self.assertEqual(home.card_material.opacity, 41)
            self.assertTrue(dialog.property('settings_glass_enabled'))
            self.assertEqual(dialog.property('settings_glass_opacity'), 41)
            self.assertFalse(home.card_material.image.isNull())
            tinted_glass = dashboard_pixels()
            self.assertEqual(tinted_glass[:2], follow[:2])
            self.assertNotEqual(tinted_glass[-1], bare_glass[-1])
            dialog.material.setCurrentIndex(dialog.material.findData('solid'))
            solid = dashboard_pixels()
            self.assertEqual(solid[:2], follow[:2])
            self.assertIn(solid[-1], (theme.qcolor(theme.CONTENT if theme.is_light() else '#25292f'), theme.qcolor(theme.CONTENT_HOVER)))
            self.assertTrue(all(a != b for a, b in zip(glass_controls, control_pixels())))
            self.assertTrue(home.card_material.image.isNull())
            self.assertFalse(dialog.property('settings_glass_enabled'))
            dialog.material.setCurrentIndex(dialog.material.findData('glass'))
            self.assertEqual(dialog.property('settings_glass_opacity'), 41)
            dialog.navigation.setCurrentRow(1)
            self.assertTrue(dialog.placement.isVisible())
            dialog.placement.setCurrentIndex(dialog.placement.findData('library'))
            self.assertEqual(home.lower.direction(), QBoxLayout.LeftToRight)
            self.assertIs(home.watch.preview, preview)
            self.assertEqual(json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']['home_placement'], 'library')
            dialog.visible.setChecked(False)
            self.assertFalse(dialog.placement.isEnabled())
            self.assertTrue(home.watch.isHidden())
            dialog.visible.setChecked(True)
            self.assertTrue(dialog.placement.isEnabled())
            self.assertEqual(home.lower.direction(), QBoxLayout.LeftToRight)
            dialog.super_chat.setChecked(False)
            self.assertFalse(json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']['home_sc_enabled'])
            dialog.volume.setValue(61)
            dialog.window_header.close_button.click()
            self.assertFalse(dialog.isVisible())
            self.assertEqual(json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']['home_volume'], 61)
        finally:
            dialog.close()
            view.close()

    def test_shortcut_editor_rebinds_the_running_workspace_and_persists(self):
        self.owner.action = QAction(self.host)
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.show()
        try:
            view.home.plugin_settings.click()
            dialog = view.findChild(QDialog, 'replayPluginSettings')
            self.assertIsNone(dialog.shortcut_options)
            view.open_plugin_settings(shortcuts='editor')
            APP.processEvents()
            page = dialog.settings_pages.currentWidget()
            editor_position = page.verticalScrollBar().value()
            self.assertGreater(editor_position, 0)
            view.open_plugin_settings(shortcuts='cover')
            APP.processEvents()
            self.assertGreater(page.verticalScrollBar().value(), editor_position)
            dialog.subnavigation.setCurrentRow(1)
            dialog.subnavigation.setCurrentRow(2)
            self.assertIs(dialog.settings_pages.currentWidget(), page)
            self.assertEqual(dialog.subnavigation.currentItem().text(), '快捷键')
            edit = page.edits['mark']
            self.assertEqual(edit.objectName(), 'ShortcutEdit')
            self.assertEqual(edit.keySequence(), QKeySequence('M'))
            edit.setFocus()
            QTest.keyClick(edit, Qt.Key_J)
            QTest.qWait(10)
            self.assertEqual(edit.keySequence(), QKeySequence('J'))
            self.assertEqual([target.key().toString() for target in view.keyboard.targets['mark']], ['J', 'J'])
            page.edits['in'].setKeySequence(QKeySequence('J'))
            self.assertEqual(page.edits['in'].keySequence(), QKeySequence('I'))
            self.assertIn('添加标记', page.feedback.text())
            page.edits['open'].setKeySequence(QKeySequence('Ctrl+Alt+J'))
            self.assertEqual(self.owner.action.shortcut(), QKeySequence('Ctrl+Alt+J'))
            page.edits['cover_remove_alt'].clear()
            self.assertIsNone(view.cover_editor)
            saved = json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']
            from ddcut_settings_check.shortcut_bindings import sequence
            self.assertEqual(sequence(saved, 'mark'), QKeySequence('J'))
            self.assertTrue(sequence(saved, 'cover_remove_alt').isEmpty())
            next(button for button in page.findChildren(QPushButton)
                 if button.accessibleName() == '恢复快捷回看与素材预览的添加标记快捷键').click()
            self.assertEqual(edit.keySequence(), QKeySequence('M'))
            self.assertEqual(view.keyboard.targets['mark'][0].key(), QKeySequence('M'))
            dialog.close()
            view.open_cover()
            self.assertTrue(view.keyboard.targets['cover_remove_alt'][0].key().isEmpty())
        finally:
            view.close()

    def test_task_popover_preserves_layout_and_retries_only_transient_exports(self):
        from ddcut_settings_check.media import Job, TaskHub

        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.resize(1380, 860)
        self.host.show()
        hub = self.owner.hub
        target = hub.root / '本地成品.mp4'
        attempts = []

        def export(job, data):
            attempts.append(data['name'])
            if len(attempts) == 1:
                raise ValueError('first attempt')
            target.touch()
            job.output = str(target)

        try:
            APP.processEvents()
            original = view.tabs.geometry()
            request = {'name': '导出'}
            failed = hub.submit('工程导出', 'export', export, request)
            failed.future.result(timeout=3)
            request['name'] = '别的工程'
            self.assertEqual(failed.state, 'failed')
            view.task_button.click()
            APP.processEvents()
            panel = view.task_panel
            self.assertTrue(panel.isWindow() and panel.isVisible())
            self.assertTrue(view.task_button.isChecked())
            self.assertEqual(view.tabs.geometry(), original)
            item, row = panel.rows[failed.id]
            panel.filter.setValue('active')
            self.assertTrue(item.isHidden())
            panel.filter.setValue('stopped')
            self.assertTrue(row.action.isVisible())
            row.action.click()
            replacement = hub.jobs[-1]
            replacement.future.result(timeout=3)
            self.assertEqual(attempts, ['导出', '导出'])
            view.refresh_tasks()
            self.assertNotIn(failed.id, panel.rows)
            self.assertEqual(panel.rows[replacement.id][1].state.text(), '已完成')
            panel.clear.click()
            self.assertTrue(target.exists())
            self.assertTrue(panel.empty.isVisible())
            self.assertNotIn(replacement.id, panel.rows)
            for job in (failed, replacement, Job('移除', 'library_delete', state='failed'),
                        Job('已写入部分', 'export', state='failed', result={'outputs': [1]}, retry=(export, (), {}))):
                with self.assertRaises(ValueError):
                    hub.retry_export(job)
            restored = TaskHub(hub.root)
            try:
                self.assertTrue(all(job.dismissed and job.retry is None for job in restored.jobs))
            finally:
                restored.close()
            QTest.keyClick(panel, Qt.Key_Escape)
            self.assertFalse(panel.isVisible())
            self.assertFalse(view.task_button.isChecked())
            self.assertEqual(view.tabs.geometry(), original)
        finally:
            view.close()

    def test_project_filter_and_task_selection_keep_actions_on_visible_targets(self):
        from ddcut_settings_check.project import ProjectDocument, new_project
        from ddcut_settings_check.media import Job

        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        try:
            folder = self.owner.hub.root
            document = ProjectDocument(folder / 'projects' / 'alpha.ddcut.json', new_project('Alpha'))
            document.save()
            view.show_projects()
            self.assertFalse(view.delete_project_button.isEnabled())
            self.assertIs(view.project_views.currentWidget(), view.project_grid)
            view.project_grid.setCurrentIndex(view.project_grid.model().index(0, 0))
            self.assertEqual(view.selected_project().data(0, Qt.UserRole), str(document.path))
            view.project_list_button.click()
            self.assertIs(view.project_views.currentWidget(), view.project_list)
            view.project_list.setCurrentItem(view.project_list.topLevelItem(0))
            self.assertTrue(view.open_project_button.isEnabled())
            view.project_search.setText('Beta')
            self.assertTrue(view.project_grid.isRowHidden(0))
            self.assertFalse(view.project_empty.isHidden())
            self.assertFalse(view.open_project_button.isEnabled())
            self.assertFalse(view.delete_project_button.isEnabled())
            with patch.object(view, 'open_project_document') as opened, patch('ddcut_settings_check.workspace.QMessageBox.question') as confirm:
                view.open_project_selection()
                view.delete_project()
                opened.assert_not_called()
                confirm.assert_not_called()
            view.project_search.clear()
            view.project_list.setCurrentItem(view.project_list.topLevelItem(0))
            with patch.object(view, 'open_project_document') as opened:
                QTest.keyClick(view.project_list, Qt.Key_Return)
                self.assertEqual(opened.call_args.args[0].path, document.path)

            job = Job('导出回归', 'export', state='running')
            self.owner.hub.jobs.append(job)
            view.toggle_tasks(True)
            self.assertFalse(view.cancel_task_button.isEnabled())
            view.tasks.setCurrentItem(view.tasks.topLevelItem(0))
            self.assertTrue(view.cancel_task_button.isEnabled())
            self.assertFalse(view.open_result_button.isEnabled())
            job.state = 'cancelling'
            view.refresh_tasks()
            self.assertFalse(view.cancel_task_button.isEnabled())
            target = folder / '成品.mp4'
            target.touch()
            job.state, job.output = 'done', str(target)
            view.refresh_tasks()
            self.assertTrue(view.open_result_button.isEnabled())
            with patch.object(view, 'open_folder') as opened:
                view.open_result_button.click()
                opened.assert_called_once_with(str(target))
            view.tasks.clearSelection()
            self.assertFalse(view.open_result_button.isEnabled())
        finally:
            view.close()

    def test_overview_settings_stays_modeless_and_draws_no_native_focus_box(self):
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.show()
        try:
            view.home.plugin_settings.click()
            dialog = view.findChild(QDialog, 'replayPluginSettings')
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.windowModality(), Qt.NonModal)
            self.assertIsNone(APP.activeModalWidget())
            view.review_settings.click()
            self.assertEqual(view.findChildren(QDialog, 'replayPluginSettings'), [dialog])
            self.assertEqual(dialog.navigation.currentItem().text(), '创作')

            self.assertTrue(dialog.directory.isVisible())
            self.assertFalse(dialog.navigation_island.isVisible())
            self.assertEqual(dialog.directory.currentItem().text(), '素材预览')
            entry = dialog.directory.pages[3, 1]
            QTest.mouseClick(dialog.directory.viewport(), Qt.LeftButton, pos=dialog.directory.visualItemRect(entry).center())
            self.assertEqual(dialog.subnavigation.currentItem().text(), '外观')
            dialog.resize(760, 580)
            APP.processEvents()
            self.assertFalse(dialog.directory.isVisible())
            self.assertTrue(dialog.navigation_island.isVisible())
            nav = dialog.navigation
            self.assertTrue(nav.property('customItemSurface'))
            QTest.mouseClick(nav.viewport(), Qt.LeftButton, pos=nav.visualItemRect(nav.item(1)).center())
            self.assertEqual(nav.currentRow(), 1)
            QTest.keyClick(nav, Qt.Key_Down)
            self.assertEqual(nav.currentRow(), 2)
            index = nav.currentIndex()
            images = []
            for state in (QStyle.State_Selected, QStyle.State_Selected | QStyle.State_HasFocus):
                image = QImage(136, 39, QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                option = QStyleOptionViewItem()
                option.rect = QRect(0, 0, image.width(), image.height())
                option.state = state
                painter = QPainter(image)
                nav.itemDelegate().paint(painter, option, index)
                painter.end()
                images.append(image)
            self.assertEqual(images[0], images[1])
            self.assertEqual(images[0].pixelColor(0, 0).alpha(), 0)
            self.assertEqual(images[0].pixelColor(120, 19).alpha(), theme.qcolor(theme.TEXT1).alpha())

            nav.set_expanded(False, animate=False)
            item = nav.item(1)
            index = nav.indexFromItem(item)
            rect = nav.visualItemRect(item)
            compact = QImage(rect.size(), QImage.Format_ARGB32_Premultiplied)
            compact.fill(Qt.transparent)
            option.rect = compact.rect()
            option.state = QStyle.State_Selected
            painter = QPainter(compact)
            nav.itemDelegate().paint(painter, option, index)
            painter.end()
            fill = theme.qcolor(theme.TEXT1).red()
            stroke = theme.qcolor(theme.BG).red()
            threshold = abs(stroke - fill) * .25
            columns = [
                x for x in range(7, compact.width() - 7)
                if any(abs(compact.pixelColor(x, y).red() - fill) > threshold
                       for y in range(8, compact.height() - 8))
            ]
            self.assertTrue(columns)
            self.assertAlmostEqual((min(columns) + max(columns)) / 2, (compact.width() - 1) / 2, delta=1)
            view.close()
            self.assertFalse(dialog.isVisible())
        finally:
            if view.isVisible():
                view.close()

    def test_creation_subpages_open_existing_workspaces(self):
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.show()
        try:
            for index, title, entry in ((1, '剪辑工程', 'open_recent_project'), (2, '封面制作', 'open_cover')):
                with patch.object(view, entry) as open_workspace:
                    view.home.plugin_settings.click()
                    dialog = next(widget for widget in view.findChildren(QDialog, 'replayPluginSettings')
                                  if widget.isVisible())
                    dialog.navigation.setCurrentRow(2)
                    dialog.subnavigation.setCurrentRow(index)
                    button, = dialog.settings_pages.currentWidget().findChildren(QPushButton)
                    self.assertEqual(button.text(), '打开' + title)
                    button.click()
                    self.assertFalse(dialog.isVisible())
                    open_workspace.assert_called_once_with()
        finally:
            view.close()

    def test_auto_collapse_follow_only_on_enabled_embedded_open(self):
        from unittest.mock import Mock
        from ddm.plugins import PluginContext, PluginManager
        container = QWidget()
        QVBoxLayout(container)
        self.host.setCentralWidget(container)
        self.host._content = container
        self.host.sidebar = SimpleNamespace(set_collapsed=Mock())
        self.host.show()
        manager = PluginManager(window=self.host, plugins_dir=str(Path(self.temp.name)/'plugins'), enabled=[])
        self.owner.context = PluginContext(manager, 'ddcut_replay')
        self.owner.action = QAction(self.host, checkable=True)
        collapse = self.host.sidebar.set_collapsed

        with patch.object(module.Workspace, 'scan'):
            self.owner.open()
            view = self.owner.workspace
            try:
                collapse.assert_called_once_with(True, animate=False)
                self.owner.open()
                self.assertEqual(collapse.call_count, 1)
                view.home.plugin_settings.click()
                dialogue = view.findChild(QDialog, 'replayPluginSettings')
                self.assertTrue(dialogue.collapse_follow.isChecked())
                dialogue.collapse_follow.click()
                self.assertFalse(self.owner.hub.preferences['auto_collapse_follow'])
                saved = json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']
                self.assertFalse(saved['auto_collapse_follow'])
                dialogue.close()
                view.close()
                self.owner.open()
                self.assertEqual(collapse.call_count, 1)
                view.home.plugin_settings.click()
                dialogue = next(item for item in view.findChildren(QDialog, 'replayPluginSettings') if item.isVisible())
                self.assertFalse(dialogue.collapse_follow.isChecked())
                dialogue.collapse_follow.click()
                dialogue.close()
                view.close()
                self.owner.hub.preferences['independent_window'] = True
                self.owner.open()
                self.assertTrue(view.isWindow())
                self.assertEqual(collapse.call_count, 1)
                view.close()
                self.owner.hub.preferences['independent_window'] = False
                self.owner.open()
                self.assertEqual(collapse.call_count, 2)
            finally:
                view.close()
                view.deleteLater()

    def test_independent_window_switch_restores_wall_and_keeps_a_single_workspace(self):
        container = QWidget()
        wall = QWidget()
        QVBoxLayout(container).addWidget(wall)
        self.host.setCentralWidget(container)
        self.host.show()
        pages = WorkspacePages(container)
        self.owner.context.show_workspace = lambda widget: pages.show_page('ddcut_replay', widget)
        self.owner.action = QAction(self.host, checkable=True)

        with patch.object(module.Workspace, 'scan'):
            self.owner.open()
            view = self.owner.workspace
            try:
                self.assertTrue(wall.isHidden())
                self.assertFalse(view.isWindow())
                view.home.plugin_settings.click()
                dialog = view.findChild(QDialog, 'replayPluginSettings')
                self.assertFalse(dialog.independent_window.isChecked())
                reparent = view.setParent
                attached_settings = []
                def observe_reparent(parent, flags):
                    attached_settings.append(view.findChild(QDialog, 'replayPluginSettings') is not None)
                    reparent(parent, flags)
                with patch.object(view, 'setParent', side_effect=observe_reparent):
                    dialog.independent_window.setChecked(True)
                    APP.processEvents()
                self.assertEqual(attached_settings, [False])
                self.assertIs(self.owner.workspace, view)
                self.assertTrue(view.isWindow() and view.isVisible())
                self.assertIsNone(view.parentWidget())
                self.assertTrue(wall.isVisible())
                self.assertIsNone(pages.active)
                self.assertTrue(self.owner.action.isChecked())
                saved = json.loads(view.hub.state_file.read_text(encoding='utf-8'))['preferences']
                self.assertTrue(saved['independent_window'])

                view.close()
                self.assertFalse(self.owner.action.isChecked())
                self.assertTrue(wall.isVisible())
                self.owner.open()
                self.assertTrue(view.isWindow() and view.isVisible())
                view.setWindowFlags(view.windowFlags() | Qt.NoDropShadowWindowHint)
                view.show()
                self.owner.set_independent_window(False)
                APP.processEvents()
                self.assertIs(self.owner.workspace, view)
                self.assertIs(view.parentWidget(), container)
                self.assertFalse(view.isWindow())
                self.assertTrue(wall.isHidden())
                self.owner.set_independent_window(True)
                APP.processEvents()
                self.assertTrue(view.isWindow() and view.isVisible())
                self.assertTrue(view.windowFlags() & Qt.NoDropShadowWindowHint)
            finally:
                view.close()
                view.deleteLater()

    def test_plugin_settings_uses_host_material_and_detented_wheel_speed(self):
        from ddm.plugins import PluginContext, PluginManager
        if not hasattr(PluginContext, 'settings_presentation'):
            self.skipTest('Host does not publish settings presentation preferences')
        self.host.settings = dict(DEFAULT_SETTINGS, settings_glass_enabled=True,
                                  settings_glass_opacity=35, settings_no_shadows=True, settings_wheel_speed=3)
        manager = PluginManager(window=self.host, plugins_dir=str(Path(self.temp.name) / 'plugins'), enabled=[])
        self.owner.context = PluginContext(manager, 'ddcut_replay')
        view = self.owner.workspace = module.Workspace(self.owner)
        self.host.setCentralWidget(view)
        self.host.show()
        native = SettingsDialog(self.host.settings, {}, preview=True)
        native.nav.setCurrentRow(native.PAGE_INDEX['recording'])
        native.resize(760, 470)
        native.show()
        view.home.plugin_settings.click()
        plugin = view.findChild(QDialog, 'replayPluginSettings')
        plugin.resize(700, 470)
        try:
            APP.processEvents()
            for key in ('skinPart', 'settings_glass_enabled', 'settings_glass_opacity',
                        'settings_no_shadows', 'settings_wheel_speed'):
                self.assertEqual(plugin.property(key), native.property(key), key)
            self.assertEqual(plugin.material.currentData(), 'follow')
            plugin.material.setCurrentIndex(plugin.material.findData('solid'))
            self.assertEqual(plugin.property('settings_glass_opacity'), 35)
            self.assertFalse(plugin.property('settings_glass_enabled'))
            self.assertTrue(native.property('settings_glass_enabled'))
            plugin.show_recording_settings()
            APP.processEvents()
            movements = []
            for scroll in (native.recording_page.scroll, plugin.recording_options.page):
                bar = scroll.verticalScrollBar()
                self.assertGreaterEqual(bar.maximum(), bar.singleStep() * 3)
                bar.setValue(0)
                wheel = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(), QPoint(0, -120),
                                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
                APP.sendEvent(scroll.viewport(), wheel)
                movements.append(bar.value())
            self.assertEqual(movements[0], movements[1])
            self.assertGreater(movements[0], 0)

            self.host.settings['settings_wheel_speed'] = 4
            self.host.settings['settings_glass_enabled'] = False
            with patch.object(plugin, 'isActiveWindow', return_value=True):
                APP.sendEvent(plugin, QEvent(QEvent.ActivationChange))
            self.assertEqual(plugin.property('settings_wheel_speed'), 4)
            self.assertFalse(plugin.property('settings_glass_enabled'))
            self.assertEqual(plugin.material.currentData(), 'solid')
            self.host.settings.update(settings_glass_enabled=True, settings_glass_opacity=56)
            plugin.material.setCurrentIndex(plugin.material.findData('follow'))
            self.assertTrue(plugin.property('settings_glass_enabled'))
            self.assertEqual(plugin.property('settings_glass_opacity'), 56)
        finally:
            plugin.close()
            native.close()
            native.deleteLater()
            view.close()

    def test_disabling_takeover_restores_host_recording_and_keeps_plugin_preference(self):
        from ddm.plugins import PluginContext, PluginManager
        from ddcut_settings_check.home_settings import HomeSettings
        if not hasattr(PluginContext, 'create_recording_preferences_editor'):
            self.skipTest('Host does not support plugin recording preferences editors')
        self.host.settings = dict(DEFAULT_SETTINGS, recording_dir='native-output')
        self.host.state = {}
        self.host.current_state = lambda: {'settings': dict(self.host.settings)}
        self.host._sync_recording_switch = lambda: None
        self.host._sync_replay_scope = lambda: None
        manager = PluginManager(window=self.host, plugins_dir=str(Path(self.temp.name) / 'plugins'), enabled=[])
        self.owner.context = PluginContext(manager, 'ddcut_replay')
        manager.plugins.append(self.owner)
        self.owner.hub.preferences['takeover_recording_settings'] = True
        view = self.owner.workspace = module.Workspace(self.owner)
        settings = HomeSettings(view)
        dialog = SettingsDialog(self.host.settings, {}, preview=True, plugin_manager=manager)
        try:
            page = dialog.recording_page
            self.assertIsNone(page.findChild(QWidget, 'replayRecordingOptions'))
            self.assertTrue(page.directory.isEnabled())
            settings.show_recording_settings()
            panel = settings.recording_options
            self.assertFalse(panel.takeover.isChecked())
            self.assertFalse(panel.editor.directory.isEnabled())
            self.assertFalse(panel.mode.isEnabled())
            with self.assertRaisesRegex(RuntimeError, '启用接管'):
                self.owner.set_capture_mode('clip')
            panel.takeover.setChecked(True)
            self.owner.set_capture_mode('clip')
            self.busy = True
            APP.processEvents()
            locked = dialog.recording_page
            self.assertTrue(locked.scroll.isAncestorOf(locked.directory))
            self.assertFalse(locked.directory.isEnabled())
            self.assertIsNone(locked.findChild(QWidget, 'replayRecordingOptions'))
            self.assertTrue(panel.editor.directory.isEnabled())

            with patch('ddm.recording_preferences.config.save') as save:
                panel.editor.directory.setText('plugin-output')
                panel.editor.bitrate.setValue(7500)
                QTest.qWait(320)
                save.assert_called_once()
                self.assertEqual(save.call_args.args[0]['settings']['recording_dir'], 'plugin-output')
            self.assertEqual(locked.directory.text(), 'plugin-output')
            self.assertEqual(self.host.settings['recording_codec'], 'h264')
            locked.reset()
            self.assertEqual(locked.directory.text(), 'plugin-output')

            panel.takeover.setChecked(False)
            native = dialog.recording_page
            self.assertTrue(native.directory.isEnabled())
            self.assertEqual(native.directory.text(), 'plugin-output')
            self.assertFalse(panel.editor.directory.isEnabled())
            saved = json.loads(self.owner.hub.state_file.read_text(encoding='utf-8'))['preferences']
            self.assertFalse(saved['manage_host_recording_settings'])
            self.assertEqual(saved['capture_mode'], 'clip')
            self.assertEqual(self.owner.capture_mode, 'original')
            self.assertEqual(panel.mode.currentData(), 'original')
            self.assertFalse(panel.mode.isEnabled())
            self.assertFalse(self.backend)
            panel.takeover.setChecked(True)
            self.assertEqual(self.owner.capture_mode, 'clip')
            self.assertTrue(panel.mode.isEnabled())
            self.assertTrue(self.backend)
        finally:
            settings.close()
            settings.deleteLater()
            dialog.deleteLater()
            view.close()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]])
