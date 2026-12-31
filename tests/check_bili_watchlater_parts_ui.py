"""Multi-part controls against real Qt tiles, without a player, network or account."""
import unittest
from unittest.mock import Mock, patch

from check_bili_watchlater import APP, models, plugin_module
from ddm import ui
from ddm.plugin_controls import TileControls
from ddm.tile_widgets import Tile
from ddm_plugin_bili_watchlater import tile_presentation
from ddm_plugin_bili_watchlater.playback_binding import VodBinding
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QListView, QMenu


class PartMenuTests(unittest.TestCase):
    def setUp(self):
        self.plugin = plugin_module.BiliWatchLaterPlugin()
        self.tile = Tile({'room_id': 'BV1xx411c7mD', 'live': False})
        self.tile.setAttribute(Qt.WA_ShowWithoutActivating)
        self.tile.move(-10000, -10000)
        self.tile.resize(820, 400)
        self.controls = self.tile._plugin_controls = TileControls(self.tile)
        self.presentation = self.plugin.presentation
        self.controls.add('bili_watchlater', 'parts', self.presentation.make_parts_control, 59, 0)
        self.button = self.presentation._parts_controls[id(self.tile)]['widget']
        pages = tuple(models.VideoPage(cid=i, title=f'第{i}话', duration=70) for i in range(1, 101))
        self.item = models.WatchLaterItem(bvid='BV1xx411c7mD', videos=100, pages=pages)
        self.binding = VodBinding(self.item, None, self.tile)
        self.binding.state = 'paused'
        self.binding.part = 76
        self.plugin._binding_for_tile = Mock(return_value=self.binding)
        self.plugin.playback.select_part = Mock()
        self.tile.show()
        self.sync()

    def sync(self):
        self.presentation.sync_subtitle_control(self.tile)
        self.controls.invalidate()
        APP.processEvents()

    def tearDown(self):
        self.controls.shutdown()
        self.tile.close()
        self.tile.deleteLater()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_only_multi_part_video_shows_a_button(self):
        self.assertTrue(self.button.isVisible())
        self.assertEqual(self.button.text(), '选集')
        self.assertIn('P77', self.button.toolTip())
        self.binding.state = 'resolving'
        self.sync()
        self.assertFalse(self.button.isEnabled())
        self.binding.state = 'playing'
        self.item.videos = 1
        self.item.pages = ()
        self.sync()
        self.assertTrue(self.button.isHidden())
        self.plugin._binding_for_tile.return_value = None
        self.sync()
        self.assertTrue(self.button.isHidden())
        self.controls.shutdown()
        self.assertNotIn(id(self.tile), self.presentation._parts_controls)

    def test_long_menu_scrolls_to_current_title_and_selects_once(self):
        with patch.object(QMenu, 'popup'):
            self.button.click()
        menu = self.button.findChild(QMenu)
        self.assertTrue(self.controls.interaction_active())
        menu.setAttribute(Qt.WA_DontShowOnScreen)
        menu.show()
        APP.processEvents()
        view = menu.findChild(QListView)
        self.assertEqual(view.currentIndex().row(), 76)
        self.assertIn('第77话', view.currentIndex().data())
        self.assertGreater(view.verticalScrollBar().maximum(), 0)
        self.assertTrue(view.viewport().rect().contains(view.visualRect(view.currentIndex())))
        view.scrollToBottom()
        target = view.visualRect(view.model().index(99, 0)).center()
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=target)
        self.plugin.playback.select_part.assert_called_once_with(self.binding, 99)
        self.assertFalse(self.controls.interaction_active())
        self.assertTrue(menu.isHidden())

    @unittest.skipUnless(hasattr(ui, 'paint_playback_popup'), 'host lacks rounded popup material')
    def test_parts_menus_follow_host_material_and_keep_transparent_corners(self):
        from PySide6.QtGui import QImage, QPainter

        self.item.pages = self.item.pages[:2]
        self.item.videos = 2
        self.binding.part = 0
        self.tile.settings = dict(settings_glass_enabled=True, settings_glass_opacity=50)
        self.plugin._host_window = Mock(return_value=self.tile)
        parent = QMenu(self.tile)
        for anchor in (self.button, parent):
            menu = self.presentation._parts_menu(anchor, self.tile, self.binding)
            if anchor is parent:
                parent.addMenu(menu)
            menu.setAttribute(Qt.WA_DontShowOnScreen)
            menu.show()
            APP.processEvents()
            self.assertFalse(menu.property('settings_glass_enabled'))
            for opacity in (50, 100):
                with self.subTest(submenu=anchor is parent, opacity=opacity):
                    self.tile.settings['settings_glass_opacity'] = opacity
                    image = menu.grab().toImage()
                    rect = image.rect()
                    for point in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
                        self.assertEqual(image.pixelColor(point).alpha(), 0)
                    # CE 1.1.8 uses a solid context submenu. The toolbar picker
                    # still follows opacity on both current and older hosts.
                    reference = QImage(100, 40, QImage.Format_ARGB32_Premultiplied)
                    reference.fill(Qt.transparent)
                    with QPainter(reference) as painter:
                        ui.paint_playback_popup(menu, painter, reference.rect().toRectF(), 8)
                    # Sample the padding below the list, away from the selected row.
                    color = image.pixelColor(rect.center().x(), rect.bottom() - round(3 * image.devicePixelRatio()))
                    self.assertEqual(color, reference.pixelColor(50, 20))
                    if opacity == 100:
                        self.assertEqual(color.alpha(), 255)
                    elif anchor is self.button:
                        self.assertTrue(0 < color.alpha() < 255)
            menu.close()

    def test_narrow_tile_context_falls_back_to_numbers_and_rejects_stale_selection(self):
        self.tile.resize(250, 160)
        self.item.pages = ()
        self.binding.state = 'ended'
        self.sync()
        self.assertFalse(self.button.isVisible())

        def choose(menu, _point):
            submenu = next(a.menu() for a in menu.actions() if a.text() == '选集')
            view = submenu.findChild(QListView)
            self.assertEqual(view.model().index(3, 0).data(), 'P4')
            view.clicked.emit(view.model().index(3, 0))

        class Menu(QMenu):
            exec = choose

        with patch.object(tile_presentation, 'QMenu', Menu):
            self.presentation.show_vod_tile_menu(self.tile, QPoint())
            self.plugin.playback.select_part.assert_called_once_with(self.binding, 3)

        with patch.object(QMenu, 'popup'):
            self.binding.state = 'playing'
            self.tile.resize(820, 400)
            self.sync()
            self.button.click()
        view = self.button.findChild(QListView)
        self.plugin._binding_for_tile.return_value = None
        view.clicked.emit(view.model().index(5, 0))
        self.assertEqual(self.plugin.playback.select_part.call_count, 1)


if __name__ == '__main__':
    unittest.main()
