"""End-card actions against the real page and offline remove / undo requests."""
import unittest
from check_bili_watchlater import APP, http_api, plugin_module
import check_bili_watchlater_removal as removals
from ddm_plugin_bili_watchlater.watch_order import WatchOrder
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget


class EndedRemovalTests(unittest.TestCase):
    def setUp(self):
        removals.RemovalTests.setUp(self)
        self.plugin = plugin = plugin_module.BiliWatchLaterPlugin()
        plugin.context = self.context
        plugin.page = self.page
        plugin.order_sidebar = None
        plugin.watch_order = WatchOrder(self.context)
        plugin._watch_items_changed(self.items)
        self.page.items_changed.connect(plugin._watch_items_changed)
        self.tile = QWidget()
        self.addCleanup(self.tile.deleteLater)
        self.tile.resize(720, 405)
        self.tile.room = {'watchlater_bvid': self.items[1].bvid}
        self.tile.show()
        self.binding = binding = plugin_module._VodBinding(self.items[1], 0, self.tile)
        plugin._bindings[binding.bvid] = binding
        plugin.presentation.ensure_tile_widgets(binding)
        self.card = binding.card
        binding.state = 'ended'
        self.card.show_ended()
        APP.processEvents()

    def actions(self):
        QTest.mouseClick(self.card.remove_button, Qt.LeftButton)
        menu = self.card.removal_menu
        self.assertTrue(menu.isVisible())
        actions = menu.actions()
        menu.hide()
        return actions

    def test_local_removal_keeps_account_and_next_video(self):
        local, account = self.actions()
        self.assertIn('本机播放列表', local.text())
        self.assertIn('B 站稍后再看', account.text())
        local.trigger()
        self.assertFalse(self.sent)
        self.assertEqual(self.page.items_snapshot(), self.items)
        self.assertNotIn(self.items[1], self.plugin.watch_order.snapshot())
        self.assertEqual(self.plugin.watch_order.next_after(self.binding.bvid), self.items[2])
        self.assertFalse(self.actions()[0].isEnabled())

    def test_account_removal_and_undo_target_only_the_ended_video(self):
        removals.RemovalTests.remove(self, self.items[0])
        self.actions()[1].trigger()
        self.assertEqual(self.sent[-1].aid, self.items[1].aid)
        self.assertIn(self.items[1], self.page.items_snapshot())
        self.sent[-1].success()
        self.assertNotIn(self.items[1], self.page.items_snapshot())
        undo = self.actions()[1]
        self.assertIn('撤回', undo.text())
        undo.trigger()
        self.assertEqual(self.sent[-1].aid, self.items[1].aid)
        self.sent[-1].success()
        self.assertEqual(self.page.items_snapshot(), self.items[1:])

    def test_stale_menu_or_invalid_session_cannot_mutate_lists(self):
        local, account = self.actions()
        self.tile.room = {}
        local.trigger()
        account.trigger()
        self.tile.room = {'watchlater_bvid': self.binding.bvid}
        self.page._generation += 1
        local.trigger()
        account.trigger()
        self.assertEqual(self.plugin.watch_order.snapshot(), self.items)
        self.page._has_csrf = False
        self.assertFalse(self.actions()[1].isEnabled())
        self.assertFalse(self.sent)

    def test_failed_delete_or_expired_undo_does_not_change_another_video(self):
        self.actions()[1].trigger()
        self.sent[-1].failure(http_api.BiliAPIError('fixture failure'))
        self.assertEqual(self.page.items_snapshot(), self.items)
        self.actions()[1].trigger()
        self.sent[-1].success()
        undo = self.actions()[1]
        self.page.removal_undo.clear()
        undo.trigger()
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn(self.items[1], self.page.items_snapshot())

    def test_replay_and_replacement_invalidate_open_menu(self):
        local, account = self.actions()
        self.binding.state = 'playing'
        local.trigger()
        account.trigger()
        self.binding.state = 'ended'
        self.plugin._bindings.pop(self.binding.bvid)
        local.trigger()
        account.trigger()
        self.assertFalse(self.sent)
        self.assertEqual(self.plugin.watch_order.snapshot(), self.items)

    def test_removal_requires_last_part_and_disappears_on_error(self):
        self.binding.item.videos = 2
        self.card.show_ended()
        self.assertTrue(self.card.remove_button.isHidden())
        self.binding.part = 1
        self.card.show_ended(False)
        self.assertTrue(self.card.remove_button.isVisible())
        self.assertFalse(self.card.next_button.isEnabled())
        self.card.show_error('fixture')
        self.assertTrue(self.card.remove_button.isHidden())

    def test_narrow_wall_cell_uses_icons_and_restores_labels(self):
        for width in (280, 720):
            self.tile.resize(width, 210)
            self.card.sync_geometry(self.tile)
            APP.processEvents()
            for button in (self.card.primary_button, self.card.next_button,
                           self.card.browser_button, self.card.remove_button):
                self.assertTrue(self.tile.rect().contains(button.geometry()))
                self.assertFalse(button.icon().isNull())
                self.assertEqual(bool(button.text()), width == 720)


if __name__ == '__main__':
    unittest.main()
