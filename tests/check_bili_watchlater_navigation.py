"""Native single-window navigation, keyboard return and settings presentation."""
from contextlib import contextmanager
import unittest
from unittest.mock import Mock, patch
import check_bili_watchlater_page_controls as controls
from check_bili_watchlater import APP, models
from PySide6.QtCore import QAbstractAnimation, QPoint, Qt
from PySide6.QtGui import QWindow
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QFrame, QPushButton
from ddm import theme
from ddm.ui import SettingsSurface
from ddm_plugin_bili_watchlater.page_shell import background_color, card_color
from ddm_plugin_bili_watchlater.preferences import DEFAULTS


class NavigationTests(unittest.TestCase):
    setUp = controls.PageControlsTests.setUp
    tearDown = controls.PageControlsTests.tearDown

    @contextmanager
    def shown(self):
        with patch.object(self.page, '_load'), patch.object(self.page, '_cache_fresh', return_value=True), \
                patch.object(self.page, '_apply_saved_geometry', return_value=True), patch.object(self.page, '_start_entrance'):
            self.page.resize(980, 700)
            opened = QSignalSpy(self.page._open_timer.timeout)
            self.page.show()
            self.page.activateWindow()
            self.assertTrue(opened.count() or opened.wait(2000))
            APP.processEvents()
            yield

    def test_first_visible_skeleton_precedes_loading_and_hidden_open_is_cancelled(self):
        page = self.page
        frames = []
        paint = page.loading_view.paintEvent
        def painted(event):
            paint(event)
            frames.append(page.windowOpacity())
        with patch.object(page, '_load') as load, patch.object(page, '_apply_saved_geometry', return_value=True), \
                patch.object(page.loading_view, 'paintEvent', painted):
            page.show()
            self.assertFalse(load.called)
            page.hide()
            APP.processEvents()
            load.assert_not_called()
            frames.clear()
            at_load = []
            load.side_effect = lambda **kw: at_load.append(list(frames))
            opened = QSignalSpy(page._open_timer.timeout)
            page.show()
            self.assertTrue(opened.count() or opened.wait(2000))
            load.assert_called_once_with(manual=False)
            self.assertTrue(at_load[0])
            self.assertGreater(at_load[0][0], 0)
            self.assertTrue(page.loading_view.isVisible())
            self.assertEqual(page.loading_view._anim.state(), QAbstractAnimation.Running)
            self.assertTrue(page.stack.rect().contains(page.loading_view.caption.geometry()))
            page.preferences['grid_columns'] = 6
            page.loading_view.grab()
            self.assertEqual(page.loading_view._columns, 6)
            page._on_view_mode_changed('list')
            self.assertEqual(page.loading_view.mode(), 'list')

    def test_loading_caption_sweeps_with_cards_and_yields_to_footer(self):
        page = self.page
        view = page.loading_view
        original = theme.is_light()
        self.addCleanup(theme.apply, 'light' if original else 'dark')
        with self.shown():
            page._show_loading()
            view._anim.pause()
            for mode in ('dark', 'light'):
                theme.apply(mode)
                APP.processEvents()
                self.assertTrue(view.caption.isVisible())
                self.assertTrue(view.caption.font().bold())
                self.assertGreater(view.caption.font().pixelSize(), page.footer_hint.font().pixelSize())
                self.assertFalse(page.footer_hint.isVisible())
                view._anim.setCurrentTime(0)
                start = view.caption.grab().toImage()
                view._anim.setCurrentTime(view._anim.duration() // 2)
                self.assertNotEqual(start, view.caption.grab().toImage())
                view._anim.setCurrentTime(view._anim.duration())
                self.assertEqual(start, view.caption.grab().toImage())
            page._on_multi_delete_clicked()
            self.assertTrue(page.status_label.isVisible())
            page._clear_status()
            self.assertTrue(page.multi_cancel_button.isVisible())
            page._cancel_multiselect()
            self.assertFalse(page.fab_bar.isVisible())
            page.stack.setCurrentWidget(page.grid_scroll)
            self.assertEqual(view._anim.state(), QAbstractAnimation.Stopped)
            self.assertTrue(page.footer_hint.isVisible())

    def test_hidden_refresh_publishes_to_sidebar_but_keeps_deep_cards_for_reopen(self):
        from dataclasses import replace
        page = self.page
        items = [replace(self.item, bvid=f'BV{i:010d}', aid=i + 1, title=f'标题{i}') for i in range(42)]
        page._items, page._loaded_once = items, True
        with self.shown():
            page._render_limit = len(items)
            page._render(keep_position=True)
            APP.processEvents()
            page._restore_anchor(items[30].key)
            page.hide()
            key = page.browse_state.saved['key']
            card = page._cards_by_key[key]
            updated = [replace(item, title='刷新' + item.title) for item in items]
            published = Mock()
            page.items_changed.connect(published)
            c = page.list_controller
            with patch.object(page.renderer, 'rebuild_cards', wraps=page.renderer.rebuild_cards) as build:
                c.list_completed(c.request_seq, c.generation, models.WatchLaterSnapshot(items=updated))
                published.assert_called_once_with(updated)
                build.assert_not_called()
                opened = QSignalSpy(page._open_timer.timeout)
                page.show()
                self.assertTrue(page.loading_view.isVisible())
                self.assertTrue(opened.count() or opened.wait(2000))
                APP.processEvents()
                self.assertIs(page._cards_by_key[key], card)
                self.assertTrue(card.item.title.startswith('刷新'))
                self.assertEqual(page._visible_anchor_key(), key)
                self.assertTrue(page.grid_scroll.isVisible())
                page.hide()
                build.reset_mock()
                opened = QSignalSpy(page._open_timer.timeout)
                page.show()
                self.assertTrue(opened.count() or opened.wait(2000))
                build.assert_not_called()
                self.assertEqual(page._visible_anchor_key(), key)

    def test_main_window_has_custom_chrome_and_keeps_one_native_handle(self):
        with self.shown():
            page = self.page
            self.assertTrue(page.windowFlags() & Qt.FramelessWindowHint)
            self.assertFalse(page.windowFlags() & Qt.WindowMinimizeButtonHint)
            self.assertTrue(page.testAttribute(Qt.WA_TranslucentBackground))
            self.assertTrue(page.window_header.breadcrumb.isHidden())
            handle = page.winId()
            page._open_settings()
            settings = page._settings_dialog
            self.assertFalse(settings.isWindow())
            self.assertIs(settings.window(), page)
            self.assertTrue(page.window_header.breadcrumb.isVisible())
            self.assertIs(page.navigation.currentWidget(), settings)
            self.assertFalse(page.browser_view.isVisible())
            self.assertFalse(page._refresh_shortcut.isEnabled())
            page._schedule_visible_covers()
            self.assertFalse(page._cover_scroll_timer.isActive())
            settings.reject()

            page.stack.setCurrentWidget(page.grid_scroll)
            page._select_item(self.item)
            picker = page._placement_picker
            APP.processEvents()
            self.assertIs(picker.window(), page)
            self.assertTrue(picker.isVisible())
            self.assertIs(page.navigation.currentWidget(), page.browser_view)
            self.assertTrue(page.grid_scroll.isVisible())
            self.assertGreater(page.grid_scroll.viewport().height(), 0)
            self.assertTrue(page.window_header.breadcrumb.isHidden())
            self.assertTrue(page._refresh_shortcut.isEnabled())
            self.assertEqual(page.winId(), handle)
            picker.reject()
            self.assertIsNone(page._placement_picker)

    def test_back_and_escape_keep_autosaved_settings_without_closing_browser(self):
        with self.shown():
            self.page._open_settings()
            self.page._settings_dialog.autoplay.setChecked(True)
            QTest.mouseClick(self.page.window_header.back, Qt.LeftButton)
            self.assertIsNone(self.page._settings_dialog)
            self.assertEqual(self.values, dict(autoplay=True))
            self.assertTrue(self.page.isVisible())
            self.page._select_item(self.item)
            choice = self.page._placement_picker.map.buttons[5]
            choice.setFocus()
            QTest.keyClick(choice, Qt.Key_Escape)
            self.assertIsNone(self.page._placement_picker)
            self.handler.assert_not_called()
            self.assertFalse(self.page.window_header.back.isVisible())

    def test_back_preserves_deep_list_scroll_search_and_sort(self):
        page = self.page
        page._items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}', title=f'视频{i}',
                                           view_count=0, danmaku_count=0) for i in range(100)]
        page._loaded_once = True
        with self.shown():
            page.search.setText('视频')
            page._search_timer.stop()
            page.sort_combo.setCurrentIndex(1)
            page._on_view_mode_changed('list')
            page._render_limit = 100
            page._render(keep_position=True)
            APP.processEvents()
            bar = page.list_scroll.verticalScrollBar()
            bar.setValue(bar.maximum() // 2)
            value, key = bar.value(), page._visible_anchor_key()
            page._open_settings()
            page._settings_dialog.auto_play.setChecked(False)
            page._back_to_browser()
            APP.processEvents()
            self.assertEqual(page._view_mode, 'list')
            self.assertEqual(page.search.text(), '视频')
            self.assertEqual(page.sort_combo.currentIndex(), 1)
            self.assertEqual(bar.value(), value)
            self.assertEqual(page._visible_anchor_key(), key)

    def test_fold_header_keeps_filters_position_and_inline_placement(self):
        page = self.page
        page._items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}', title=f'视频{i}',
                                           view_count=0, danmaku_count=0) for i in range(30)]
        page._loaded_once = True
        with self.shown():
            page.search.setText('视频')
            page._search_timer.stop()
            page.sort_combo.setCurrentIndex(1)
            APP.processEvents()
            self.assertTrue(page.grid_widget.autoFillBackground())
            self.assertEqual(page.grid_widget.palette().window().color().name(), background_color())
            bar = page.grid_scroll.verticalScrollBar()
            bar.setValue(bar.maximum() // 2)
            anchor = page._visible_anchor_key()
            height = page.grid_scroll.viewport().height()
            fold = page.window_header.fold
            QTest.mouseClick(fold, Qt.LeftButton)
            APP.processEvents()
            self.assertGreater(page.grid_scroll.viewport().height(), height + 90)
            self.assertFalse(page.search.isVisible())
            self.assertTrue(page.filter_tabs.isVisible())
            self.assertFalse(page.layout_hint.isVisible())
            self.assertEqual(page._visible_anchor_key(), anchor)
            page.set_pick_target('第 3 格')
            self.assertTrue(page.pick_banner.isVisible())
            page.set_pick_target(None)
            page._select_item(page._cards[0].item)
            self.assertTrue(page._placement_picker.isVisible())
            page._cancel_placement()
            self.assertFalse(page.layout_hint.isVisible())
            page._open_settings()
            self.assertFalse(fold.isVisible())
            page._back_to_browser()
            self.assertTrue(fold.isVisible())
            self.assertFalse(page.search.isVisible())
            QTest.mouseClick(fold, Qt.LeftButton)
            APP.processEvents()
            self.assertEqual(page.grid_scroll.viewport().height(), height)
            self.assertTrue(page.search.isVisible())
            self.assertTrue(page.layout_hint.isVisible())
            self.assertEqual(page.search.text(), '视频')
            self.assertEqual(page.sort_combo.currentIndex(), 1)
            self.assertEqual(page._visible_anchor_key(), anchor)

    def test_folded_title_controls_share_state_and_fit_at_minimum_width(self):
        page = self.page
        page._items = [self.item]
        page._loaded_once = True
        page._has_session = True
        with self.shown():
            page.resize(720, 520)
            page.window_header.fold.click()
            APP.processEvents()
            widgets = (page.window_header.breadcrumb, page.filter_tabs, page.fab_refresh,
                       page.settings_button, page.window_header.fold, page.window_header.maximize,
                       page.window_header.close_button)
            right = 0
            for widget in widgets:
                self.assertTrue(widget.isVisible())
                self.assertTrue(page.window_header.isAncestorOf(widget))
                left = widget.mapTo(page, QPoint()).x()
                self.assertGreaterEqual(left, right)
                right = left + widget.width()
            self.assertLessEqual(right, 720)
            page.filter_tabs.buttons[models.FILTER_UNFINISHED].click()
            self.assertEqual(page.filter_combo.currentData(), models.FILTER_UNFINISHED)
            states = []
            page.refreshing_changed.connect(states.append)
            page._set_refreshing(True)
            self.assertFalse(page.fab_refresh.isEnabled())
            page._set_refreshing(False)
            self.assertEqual(states[-2:], [True, False])
            page.fab_refresh.click()
            page._load.assert_called_with(manual=True)
            page.settings_button.click()
            self.assertIsNotNone(page._settings_dialog)
            self.assertFalse(page.filter_tabs.isVisible())
            page._back_to_browser()
            self.assertTrue(page.settings_button.isVisible())
            page.window_header.fold.click()
            APP.processEvents()
            self.assertEqual(page.filter_tabs.value(), models.FILTER_UNFINISHED)
            for widget in (page.filter_tabs, page.fab_refresh, page.settings_button):
                self.assertTrue(page.browser_toolbar.isAncestorOf(widget))
                self.assertTrue(widget.isVisible())

    def test_sidebar_sort_notifications_exclude_search_and_watch_filters(self):
        page = self.page
        orders = []
        page.sort_changed.connect(lambda: orders.append(page.sort_combo.currentIndex()))
        page.filter_tabs.buttons[models.FILTER_UNFINISHED].click()
        page.search.setText('测试')
        self.assertFalse(orders)
        page.sort_combo.setCurrentIndex(1)
        self.assertEqual(orders, [1])
        page._clear_filters()
        page._clear_filters()
        self.assertEqual(orders, [1, 0])

    def test_map_covers_only_its_own_thumbnail_without_moving_gallery(self):
        page = self.page
        page._items = [models.WatchLaterItem(aid=i+1, bvid=f'fixture{i}', title=f'视频{i}',
                                           view_count=0, danmaku_count=0) for i in range(24)]
        page._loaded_once = True
        with self.shown():
            for mode in ('grid', 'list'):
                page._on_view_mode_changed(mode)
                APP.processEvents()
                cards = page._cards if mode == 'grid' else page._rows
                scroll = page._active_scroll()
                card = cards[1]
                before = (scroll.geometry(), scroll.verticalScrollBar().value(), card.geometry(),
                          card.cover.mapTo(page, QPoint()))
                QTest.mouseClick(card.play_button, Qt.LeftButton)
                APP.processEvents()
                picker = page._placement_picker
                self.assertIs(picker.parentWidget(), card.cover)
                self.assertTrue(picker.isVisible())
                self.assertEqual(picker.geometry(), card.cover.rect())
                self.assertEqual(before, (scroll.geometry(), scroll.verticalScrollBar().value(),
                                          card.geometry(), card.cover.mapTo(page, QPoint())))
                self.assertFalse(picker.map.buttons[3].isEnabled())
                QTest.mouseClick(page.search, Qt.LeftButton)
                self.assertIsNone(page._placement_picker)
                self.assertIsNone(page._selected_key)
                self.handler.assert_not_called()
                QTest.mouseClick(card.cover, Qt.LeftButton)
                choice = page._placement_picker.map.buttons[5]
                QTest.keyClick(choice, Qt.Key_Escape)
                self.assertIsNone(page._placement_picker)
                QTest.mouseClick(card.play_button, Qt.LeftButton)
                QTest.mouseClick(cards[0].play_button, Qt.LeftButton)
                self.assertIs(page._placement_picker.parentWidget(), cards[0].cover)
                QTest.mouseClick(page._placement_picker.map.buttons[5], Qt.LeftButton)
                self.handler.assert_called_once_with(cards[0].item, self.tiles[5])
                self.handler.reset_mock()

    def test_placement_tracks_resized_cover_and_closes_when_filtered_out(self):
        page = self.page
        page._items = [self.item]
        page._loaded_once = True
        with self.shown():
            card = page._cards[0]
            QTest.mouseClick(card.cover, Qt.LeftButton)
            page.resize(720, 520)
            page._fit_grid()
            APP.processEvents()
            self.assertEqual(page._placement_picker.geometry(), card.cover.rect())
            page.search.setText('不匹配')
            page._search_timer.stop()
            page._render(reset_scroll=True)
            APP.processEvents()
            self.assertIsNone(page._placement_picker)
            self.handler.assert_not_called()

    def test_opening_other_detail_releases_previous_and_never_places(self):
        with self.shown():
            self.page._open_settings()
            old = self.page._settings_dialog
            self.page._select_item(self.item)
            self.assertTrue(old._finished)
            self.assertIsNone(self.page._settings_dialog)
            self.assertEqual(self.page.navigation.count(), 2)
            self.page._open_settings()
            self.assertIsNone(self.page._placement_picker)
            self.assertEqual(self.page.navigation.count(), 2)
            self.handler.assert_not_called()

    def test_hiding_browser_releases_details_and_reopens_list(self):
        with self.shown():
            for open_panel in (self.page._open_settings, lambda: self.page._select_item(self.item)):
                open_panel()
                self.page.hide()
                self.assertIsNone(self.page._settings_dialog)
                self.assertIsNone(self.page._placement_picker)
                self.assertIsNone(self.page._inline_panel)
                self.assertEqual(self.page.navigation.count(), 2)
                self.page.show()
                APP.processEvents()
                self.assertIs(self.page.navigation.currentWidget(), self.page.browser_view)

    def test_no_reset_or_apply_button_and_retains_prefetch_dependency(self):
        self.page._open_settings()
        panel = self.page._settings_dialog
        self.assertFalse(any(button.text() in ('恢复默认', '应用', '取消') for button in panel.findChildren(QPushButton)))
        panel.autoplay.setChecked(True)
        panel.prefetch_next.setChecked(True)
        panel.autoplay.setChecked(False)
        self.assertFalse(panel.prefetch_next.isEnabled())
        self.assertFalse(panel.prefetch_next.isChecked())
        self.assertEqual(controls.read_preferences(self.context), DEFAULTS)

    def test_flat_material_tracks_host_settings_in_both_themes(self):
        from ddm.settings_material import BASE_COLORS
        original = theme.is_light()
        try:
            for mode in ('dark', 'light'):
                theme.apply(mode)
                self.assertEqual(background_color(), BASE_COLORS[theme.is_light()]['background'])
                self.assertTrue(self.page.grid_widget.autoFillBackground())
                self.assertEqual(self.page.grid_widget.palette().window().color().name(), background_color())
                self.assertEqual(card_color(), BASE_COLORS[theme.is_light()]['card'])
                self.page._open_settings()
                panel = self.page._settings_dialog
                self.assertTrue(panel.window().property('settingsGlassContent'))
                self.assertEqual(len(panel.findChildren(SettingsSurface)), 3)
                self.assertEqual(panel.default_quality.currentText(), '1080P')
                self.assertEqual(panel.hold_speed.currentData(), 3.)
                self.assertTrue(panel.sync_history.isChecked())
                self.assertEqual(len(panel.findChildren(QFrame, 'WatchLaterSettingsDivider')), 12)
                panel.reject()
        finally:
            theme.apply('light' if original else 'dark')

    def test_window_header_maximize_restore_and_close(self):
        with self.shown():
            header = self.page.window_header
            with patch.object(self.page, 'showMaximized') as maximize, \
                    patch.object(self.page, 'showNormal') as restore:
                header.toggle_maximize()
                maximize.assert_called_once()
                with patch.object(self.page, 'isMaximized', return_value=True):
                    header.toggle_maximize()
                restore.assert_called_once()
            self.page._open_settings()
            QTest.mouseClick(header.close_button, Qt.LeftButton)
            self.assertFalse(self.page.isVisible())
            self.assertIsNone(self.page._settings_dialog)

    def test_edges_and_corners_intercept_child_pages_and_dispatch_native_resize(self):
        with self.shown():
            page = self.page
            for open_panel in (lambda: None, page._open_settings, lambda: page._select_item(self.item)):
                open_panel()
                APP.processEvents()
                for handle in page._resize_handles:
                    point = handle.mapTo(page, handle.rect().center())
                    self.assertIs(page.childAt(point), handle)
                    self.assertTrue(handle.isVisible())
                    with patch.object(QWindow, 'startSystemResize', return_value=True) as resize:
                        QTest.mouseClick(handle, Qt.LeftButton)
                        resize.assert_called_once_with(handle.edges)
                page._back_to_browser()
            self.assertEqual(page._resize_handles[0].cursor().shape(), Qt.SizeHorCursor)
            self.assertEqual(page._resize_handles[2].cursor().shape(), Qt.SizeVerCursor)
            self.assertEqual(page._resize_handles[-1].cursor().shape(), Qt.SizeFDiagCursor)

    def test_resize_handles_follow_geometry_and_hide_when_maximized_or_embedded(self):
        with self.shown():
            page = self.page
            page.resize(860, 620)
            APP.processEvents()
            corner = page._resize_handles[-1]
            self.assertEqual(corner.geometry().bottomRight(), QPoint(859, 619))
            with patch.object(page, 'isMaximized', return_value=True):
                page._sync_resize_handles()
                self.assertTrue(all(handle.isHidden() for handle in page._resize_handles))
            with patch.object(page, 'isWindow', return_value=False):
                page._sync_resize_handles()
                self.assertTrue(all(handle.isHidden() for handle in page._resize_handles))
            page._sync_resize_handles()
            self.assertTrue(all(handle.isVisible() for handle in page._resize_handles))

    def test_resized_dimensions_restore_using_existing_geometry_store(self):
        store = {}
        from types import SimpleNamespace
        self.page._geometry_settings = SimpleNamespace(value=lambda key:store.get(key),
            setValue=lambda key,value:store.__setitem__(key,value))
        with self.shown():
            self.page.resize(740, 540)
            APP.processEvents()
            self.page._save_geometry_now()
            self.page.resize(980, 700)
            from ddm_plugin_bili_watchlater.page import WatchLaterPage
            self.assertTrue(WatchLaterPage._apply_saved_geometry(self.page))
            self.assertEqual((self.page.width(), self.page.height()), (740, 540))

    def test_delete_starts_directly_without_leaving_browser(self):
        self.page._has_session = self.page._has_csrf = True
        with self.shown(), patch.object(self.page, '_begin_remove') as remove:
            self.page._confirm_remove(self.item)
            remove.assert_called_once_with(self.item)
            self.assertIsNone(self.page._inline_panel)
            self.assertIs(self.page.navigation.currentWidget(), self.page.browser_view)
            self.assertTrue(self.page.window_header.breadcrumb.isHidden())
            self.assertEqual(self.page.navigation.count(), 1)

    def test_close_cancels_inline_clear_confirmation(self):
        self.page._has_session = self.page._has_csrf = True
        self.page._items = [self.item]
        with self.shown(), patch.object(self.page, '_begin_clear') as clear:
            self.page._confirm_clear()
            self.assertIsNotNone(self.page._inline_panel)
            self.page.close()
            self.assertIsNone(self.page._inline_panel)
            clear.assert_not_called()

    def test_detail_pages_fit_existing_narrow_window_without_forcing_resize(self):
        with self.shown():
            self.page.resize(720, 520)
            APP.processEvents()
            self.assertEqual(self.page.width(), 720)
            self.page.stack.setCurrentWidget(self.page.list_scroll)
            for open_panel, field in ((self.page._open_settings, '_settings_dialog'),
                                      (lambda: self.page._select_item(self.item), '_placement_picker')):
                open_panel()
                APP.processEvents()
                self.assertEqual(self.page.width(), 720)
                self.assertEqual(self.page.height(), 520)
                panel = getattr(self.page, field)
                self.assertLessEqual(panel.width(), 720)
                if field == '_placement_picker':
                    self.assertTrue(self.page.list_scroll.isVisible())
                    self.assertGreater(self.page.list_scroll.viewport().height(), 0)
                self.page._back_to_browser()

    def test_settings_trace_is_bounded_and_contains_only_numeric_timings(self):
        with self.shown(), patch.object(self.page, '_log') as log:
            for _ in range(4):
                self.page._open_settings()
                APP.processEvents()
                self.page._back_to_browser()
            records = [call.args[0] for call in log.call_args_list]
            self.assertEqual(sum('phase=construct ' in record for record in records), 1)
            self.assertEqual(sum('phase=reuse ' in record for record in records), 2)
            self.assertTrue(all(record.startswith('settings timing phase=') for record in records))
            self.assertTrue(all('elapsed_ms=' in record and 'stage_ms=' in record for record in records))


if __name__ == '__main__':
    unittest.main()
