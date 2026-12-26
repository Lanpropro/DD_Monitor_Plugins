"""Removal feedback and real re-add semantics, using only offline API substitutes."""
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock,patch
from check_bili_watchlater import APP,models,http_api
import check_bili_watchlater_page_controls as controls
from ddm_plugin_bili_watchlater import page as pages,removal_undo,workers,undo_notice
from ddm_plugin_bili_watchlater.watch_order import WatchOrder
from PySide6.QtCore import QEvent,QObject,QTimer,Qt
from PySide6.QtTest import QTest


class Request(Future):
    def __init__(self,controller,worker):
        super().__init__()
        self.set_running_or_notify_cancel()
        self.controller,self.aid=controller,getattr(worker,'aid',None)
    def success(self):
        self.set_result({})
        self.controller._finish_write()
    def failure(self,error):
        self.set_exception(error)
        self.controller._finish_write()


class WriteLifecycleTests(unittest.TestCase):
    def setUp(self):
        controls.PageControlsTests.setUp(self)
        self.addCleanup(self.dispose_page)
        self.controller=self.page.list_controller
        self.controller.has_session=self.controller.has_csrf=True
        self.controller.cookies={'SESSDATA':'fixture','bili_jct':'fixture'}
        self.items=[models.WatchLaterItem(aid=i+1,bvid=f'fixture{i}',title=f'视频{i}') for i in range(8)]
        self.controller.items=list(self.items)
        api=patch.object(workers,'BiliWatchLaterAPI')
        self.api=api.start().return_value
        self.addCleanup(api.stop)

    def dispose_page(self):
        if self.page is not None:
            controls.PageControlsTests.tearDown(self)
            self.page=None

    def settle(self):
        for _ in range(400):
            QTest.qWait(5)
            if not self.controller.busy_operation and not self.controller.remove_queue:
                return
        self.fail('write queue did not settle')

    def test_missing_aid_resolves_once_then_deletes_and_undo_uses_same_id(self):
        item = replace(self.item, aid=0)
        self.controller.items = [item, *self.items]
        threads = []
        def lookup(bvid, *, with_view):
            threads.append(threading.get_ident())
            return SimpleNamespace(item=replace(item, aid=92, title='详情页标题'))
        with patch.object(http_api, 'video_stat', side_effect=lookup) as stat:
            self.page._confirm_remove(item)
            self.page._confirm_remove(item)
            self.settle()
            stat.assert_called_once_with(item.bvid, with_view=True)
            self.assertNotEqual(threads, [threading.get_ident()])
            self.api.remove.assert_called_once()
            self.assertEqual(self.api.remove.call_args.args[1], 92)
            self.assertEqual(self.controller.items, self.items)
            self.page.removal_undo.undo(item.key)
            self.settle()
            self.api.add.assert_called_once()
            self.assertEqual(self.api.add.call_args.args[1], 92)
            self.assertEqual(self.controller.items[0], replace(item, aid=92))
            self.page._confirm_remove(self.controller.items[0])
            self.settle()
            self.assertEqual(stat.call_count, 1)

    def test_missing_aid_rejects_mismatch_missing_or_failed_lookup_before_batch_write(self):
        item = replace(self.item, aid=0)
        self.controller.items = [item, *self.items]
        for result in (None, item, replace(self.item, bvid='BV1m8Saz1EHU'), http_api.BiliAPIError('失败', code=-101)):
            with self.subTest(result=result), patch.object(http_api, 'video_stat') as stat:
                if isinstance(result, Exception):
                    stat.side_effect = result
                else:
                    stat.return_value = SimpleNamespace(item=result)
                self.controller.remove_many([item, self.items[0]])
                self.settle()
                stat.assert_called_once()
                self.api.remove.assert_not_called()
                self.assertTrue(self.controller.has_session)
                self.assertIn(item, self.controller.items)
                self.assertFalse(self.page.removal_undo.entries)

    def test_lookup_result_cannot_delete_after_replacing_item_or_switching_accounts(self):
        item = replace(self.item, aid=0)
        with patch.object(http_api, 'video_stat', return_value=SimpleNamespace(item=self.item)):
            for switch in (False, True):
                self.controller.items = [item]
                self.page._confirm_remove(item)
                self.controller._write_future.result(timeout=3)
                if switch:
                    self.controller.on_account_changed()
                else:
                    self.controller.items = [replace(item)]
                self.controller._finish_write()
                self.settle()
                self.api.remove.assert_not_called()

    def test_local_or_unknown_item_never_looks_up_or_writes(self):
        with patch.object(http_api, 'video_stat') as stat:
            for item in (replace(self.item, link_only=True), replace(self.item, aid=0, bvid='bad')):
                self.controller.items = [item]
                self.page._confirm_remove(item)
                self.settle()
            stat.assert_not_called()
            self.api.remove.assert_not_called()

    def test_real_card_clicks_and_undo_reuse_one_thread_outside_ui(self):
        threads,publications=[],[]
        self.api.remove.side_effect=self.api.add.side_effect=lambda *a,**kw: threads.append(threading.get_ident())
        self.page.items_changed.connect(lambda _: publications.append(threading.get_ident()))
        self.page._view_mode="grid"
        self.page._render()
        for _ in range(5):
            button=self.page._cards[0].remove_button
            button.click()
            self.assertTrue(self.controller.busy_operation)
            self.assertNotIsInstance(self.controller.active_operation,QObject)
            self.settle()
        self.assertEqual(len(self.controller.items),3)
        self.page.removal_undo.notice.undo.click()
        self.settle()
        self.assertEqual(self.controller.items,self.items)
        self.assertEqual(self.api.remove.call_count,5)
        self.assertEqual(self.api.add.call_count,5)
        self.assertEqual(self.api.close.call_count,10)
        self.assertEqual(len(set(threads)),1)
        self.assertNotIn(threading.get_ident(),threads)
        self.assertEqual(publications,[threading.get_ident()]*10)
        self.assertFalse(self.controller._write_timer.isActive())

    def test_result_waits_for_rebuild_and_cannot_reach_deleted_page(self):
        self.api.remove.return_value={}
        with patch.object(self.page,'_publish_to_wall') as publish:
            self.page._confirm_remove(self.items[0])
            self.controller._write_future.result(timeout=3)
            with patch.object(self.page.renderer,'_building_rows',True):
                self.controller._finish_write()
                self.assertEqual(len(self.controller.items),8)
                publish.assert_not_called()
            self.settle()
            publish.assert_called_once()
            self.assertEqual(len(self.controller.items),7)

        entered,release=threading.Event(),threading.Event()
        def late(*a,**kw):
            entered.set()
            release.wait(3)
            return {}
        self.api.add.side_effect=late
        self.page.removal_undo.undo()
        future=self.controller._write_future
        try:
            self.assertTrue(entered.wait(2))
            self.page.shutdown()
            self.assertFalse(self.controller._write_timer.isActive())
            self.dispose_page()
            self.assertFalse(future.done())
        finally:
            release.set()
        future.result(timeout=3)
        APP.processEvents()
        self.assertFalse(self.controller.items)
        self.assertIsNone(self.controller._write_callbacks)


class RemovalTests(unittest.TestCase):
    def setUp(self):
        controls.PageControlsTests.setUp(self)
        self.items=[models.WatchLaterItem(aid=i+1,bvid=f'fixture{i}',title=f'视频{i}') for i in range(4)]
        self.page._items=list(self.items)
        self.page._has_session=self.page._has_csrf=True
        self.page._cookies={'SESSDATA':'fixture','bili_jct':'fixture-csrf'}
        self.page._generation=3
        self.sent=[]
        def submit(run):
            request=Request(self.page.list_controller,run.__self__)
            self.sent.append(request)
            return request
        self.patches=[patch.object(self.page.list_controller._writes,'submit',side_effect=submit),
            patch.object(self.page,'_render_after_remove'),patch.object(self.page,'_render')]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda:controls.PageControlsTests.tearDown(self))

    def remove(self,item):
        self.page._confirm_remove(item)
        worker=self.sent[-1]
        worker.success()
        return worker

    @contextmanager
    def shown(self):
        with patch.object(self.page,'_load'),patch.object(self.page,'_cache_fresh',return_value=True), \
                patch.object(self.page,'_apply_saved_geometry',return_value=True),patch.object(self.page,'_start_entrance'):
            self.page.resize(980,700)
            self.page.show()
            APP.processEvents()
            yield

    def test_expanded_entries_supply_accessible_text_without_a_wall(self):
        details=self.page.removal_undo.notice.details
        details.model().replace(self.items)
        self.assertEqual(details.model().data(details.model().index(0,0), Qt.AccessibleTextRole),
                         self.items[0].title+' · '+self.items[0].owner_name)

    def test_account_change_cancels_queued_deletes_even_for_matching_keys(self):
        self.page.list_controller.remove_many(self.items[:2])
        self.sent[-1].success()
        self.page.on_account_changed()
        self.page._items=list(self.items)
        self.page._has_session=self.page._has_csrf=True
        APP.processEvents()
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.page._multi_remove_queue)

    def test_account_reset_during_card_batch_discards_unpublished_widgets(self):
        self.check_interrupted_build('grid')

    def test_account_reset_during_row_batch_discards_unpublished_widgets(self):
        self.check_interrupted_build('list')

    def check_interrupted_build(self,mode):
        from ddm_plugin_bili_watchlater import gallery_renderer as gallery
        renderer=self.page.renderer
        items=[models.WatchLaterItem(aid=i+1,bvid=f'item{i}',title=str(i)) for i in range(70)]
        self.page._items=items
        self.page._visible=True
        self.page._view_mode=mode
        renderer._render_limit=len(items)
        observed=[]
        def reset():
            observed.append(renderer._building_rows)
            self.page.list_controller.clear_account_data()
        QTimer.singleShot(0,renderer,reset)
        if mode=='grid':
            renderer.rebuild_cards(items[:])
        else:
            renderer.rebuild_rows(items[:])
        self.assertEqual(observed,[True])
        self.assertFalse(renderer._cards or renderer._rows)
        self.assertFalse(renderer._cards_by_key or renderer._rows_by_key)
        APP.sendPostedEvents(None,QEvent.DeferredDelete)
        self.assertFalse(self.page.findChildren(gallery.GridCard))
        self.assertFalse(self.page.findChildren(gallery.RowCard))

    def test_shutdown_during_clear_render_stops_publication(self):
        self.page._render.side_effect=self.page.shutdown
        with patch.object(self.page,'_publish_to_wall') as publish, patch.object(self.page,'_flash_status') as flash:
            self.page.list_controller.begin_clear()
            self.sent[-1].success()
            publish.assert_not_called()
            flash.assert_not_called()

    def test_shutdown_during_remove_render_stops_publication(self):
        controller=self.page.list_controller
        self.page._render_after_remove.side_effect=self.page.shutdown
        with patch.object(self.page,'_publish_to_wall') as publish:
            self.remove(self.items[0])
            publish.assert_not_called()
        self.assertTrue(controller.closing)

    def test_reused_undo_button_cannot_restore_a_different_or_missing_item(self):
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=False):
            self.remove(self.items[0])
            self.remove(self.items[1])
            notice=self.page.removal_undo.notice
            notice.toggle_details()
            APP.processEvents()
            button=notice.details._undo_buttons[0]
            QTest.mousePress(button,Qt.LeftButton)
            notice.set_items([self.items[1],self.items[0]])
            QTest.mouseRelease(button,Qt.LeftButton)
            self.assertEqual(len(self.sent),2)
            button.setProperty('itemKey',None)
            button.click()
            self.assertEqual(len(self.sent),2)

    def test_no_confirmation_success_shows_one_in_window_undo_action(self):
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=False):
            self.page._confirm_remove(self.items[1])
            self.assertIsNone(self.page._inline_panel)
            self.assertTrue(self.page.removal_undo.notice.isHidden())
            self.assertIn(self.items[1],self.page._items)
            self.sent[-1].success()
            notice=self.page.removal_undo.notice
            self.assertTrue(notice.isVisible())
            self.assertFalse(notice.isWindow())
            self.assertTrue(notice.undo.isEnabled())
            self.assertIn('已移除 1',notice.message.text())
            self.assertTrue(self.page.rect().contains(notice.geometry()))
            QTest.mouseClick(notice.undo,Qt.LeftButton)
            self.assertEqual(self.sent[-1].aid,self.items[1].aid)
            self.assertEqual(self.page._busy_operation,'restore')

    def test_undo_waits_for_server_success_then_restores_original_canonical_position(self):
        self.remove(self.items[1])
        undo=self.page.removal_undo
        undo.undo()
        self.assertNotIn(self.items[1],self.page._items)
        self.sent[-1].success()
        self.assertEqual(self.page._items,self.items)
        self.assertFalse(undo.entries)
        self.assertEqual(undo.notice.message.text(),'已撤回移除')
        self.assertFalse(self.page._busy_operation)

    def test_repeated_removals_and_batch_undo_restore_all_once_and_keep_order(self):
        self.remove(self.items[1])
        self.remove(self.items[2])
        undo=self.page.removal_undo
        undo.undo()
        count=len(self.sent)
        undo.undo()
        self.assertEqual(len(self.sent),count)
        self.sent[-1].success()
        self.assertEqual(self.page._busy_operation,'restore')
        APP.processEvents()
        self.assertEqual(self.sent[-1].aid,self.items[2].aid)
        self.sent[-1].success()
        self.assertEqual(self.page._items,self.items)

    def test_partial_multiselect_failure_can_undo_only_successful_deletions(self):
        self.page._multi_remove_queue=[item.key for item in self.items[:2]]
        self.page._pump_multi_remove()
        self.sent[-1].success()
        self.assertFalse(self.page.removal_undo.notice.undo.isEnabled())
        APP.processEvents()
        self.sent[-1].failure(http_api.BiliAPIError('fixture failure'))
        self.assertFalse(self.page._multi_remove_queue)
        self.assertTrue(self.page.removal_undo.notice.undo.isEnabled())
        self.assertEqual(list(self.page.removal_undo.entries),[self.items[0].key])
        self.page.removal_undo.undo()
        self.sent[-1].success()
        self.assertEqual(self.page._items,self.items)

    def test_failed_delete_keeps_item_and_has_no_success_notice(self):
        self.page._confirm_remove(self.items[0])
        self.sent[-1].failure(http_api.BiliAPIError('fixture failure'))
        self.assertEqual(self.page._items,self.items)
        self.assertFalse(self.page.removal_undo.entries)
        self.assertTrue(self.page.removal_undo.notice.isHidden())

    def test_failed_restore_keeps_undo_and_explicit_retry_has_one_new_post(self):
        self.remove(self.items[0])
        undo=self.page.removal_undo
        undo.undo()
        count=len(self.sent)
        self.sent[-1].failure(http_api.BiliAPIError('fixture failure'))
        APP.processEvents()
        self.assertEqual(len(self.sent),count)
        self.assertNotIn(self.items[0],self.page._items)
        self.assertTrue(undo.notice.undo.isEnabled())
        undo.undo()
        self.assertEqual(len(self.sent),count+1)
        self.sent[-1].success()
        self.assertEqual(self.page._items,self.items)

    def test_account_switch_and_shutdown_reject_late_restore(self):
        for shutdown in (False,True):
            self.remove(self.items[0])
            undo=self.page.removal_undo
            undo.undo()
            worker=self.sent[-1]
            if shutdown:
                self.page.shutdown()
            else:
                self.page.on_account_changed()
            worker.success()
            self.assertFalse(undo.entries)
            self.assertNotIn(self.items[0],self.page._items)
            if not shutdown:
                self.page._has_session=self.page._has_csrf=True
                self.page._items=list(self.items)

    def test_timeout_never_sends_network_and_hover_or_keyboard_focus_pauses_expiry(self):
        with self.shown():
            self.remove(self.items[0])
            undo=self.page.removal_undo
            count=len(self.sent)
            with patch.object(undo.notice,'underMouse',return_value=True):
                undo.expire()
                self.assertTrue(undo.entries)
            with patch.object(undo.notice,'underMouse',return_value=False), \
                    patch.object(removal_undo.QApplication,'focusWidget',return_value=undo.notice.undo):
                undo.expire()
                self.assertTrue(undo.entries)
            with patch.object(undo.notice,'underMouse',return_value=False), \
                    patch.object(removal_undo.QApplication,'focusWidget',return_value=None):
                undo.expire()
            self.assertFalse(undo.entries)
            self.assertEqual(len(self.sent),count)

    def test_saved_playback_order_is_restored_after_readd(self):
        order=WatchOrder(self.context)
        order.update(self.items,'fixture')
        order.move(self.items[1].bvid,self.items[0].bvid)
        keys=list(order.keys)
        self.page.items_changed.connect(lambda items:order.update(items,'fixture'))
        self.page.removal_undo.snapshot_order=lambda:list(order.keys)
        self.page.removal_undo.restore_order=order.restore
        self.remove(self.items[1])
        self.assertNotIn(self.items[1].bvid,order.keys)
        self.page.removal_undo.undo()
        self.sent[-1].success()
        self.assertEqual(order.keys,keys)

    def test_single_undo_preserves_reorder_made_after_removal_and_during_restore(self):
        order=WatchOrder(self.context)
        order.update(self.items,'fixture')
        order.move(self.items[2].bvid,self.items[0].bvid)
        self.page.items_changed.connect(lambda items:order.update(items,'fixture'))
        self.page.removal_undo.snapshot_order=lambda:list(order.keys)
        self.page.removal_undo.restore_order=order.restore
        self.remove(self.items[1])
        self.page.removal_undo.undo(self.items[1].key)
        order.move(self.items[3].bvid,self.items[2].bvid)
        self.sent[-1].success()
        self.assertEqual(order.keys,[self.items[i].bvid for i in (3,2,0,1)])

    def test_all_undo_inserts_removed_items_without_reordering_survivors(self):
        order=WatchOrder(self.context)
        order.update(self.items,'fixture')
        self.page.items_changed.connect(lambda items:order.update(items,'fixture'))
        self.page.removal_undo.snapshot_order=lambda:list(order.keys)
        self.page.removal_undo.restore_order=order.restore
        self.remove(self.items[1])
        self.remove(self.items[2])
        order.move(self.items[3].bvid,self.items[0].bvid)
        self.page.removal_undo.undo()
        self.sent[-1].success()
        APP.processEvents()
        self.sent[-1].success()
        self.assertEqual(order.keys,[self.items[i].bvid for i in (3,0,1,2)])

    def test_undo_order_uses_following_anchor_or_end_if_predecessor_is_missing(self):
        order=WatchOrder(self.context)
        order.update(self.items,'fixture')
        baseline=list(order.keys)
        order.move(self.items[0].bvid)
        order.restore(baseline,self.items[0].bvid)
        self.assertEqual(order.keys,baseline)
        order.update(self.items[:1],'fixture')
        self.assertFalse(order.restore(baseline,self.items[0].bvid))

    def test_notice_identifies_video_and_receives_uploader_avatar_from_shared_cache(self):
        from PySide6.QtGui import QPixmap
        from ddm_plugin_bili_watchlater.card_presentation import avatar_thumbnail
        self.items[0].owner_name='测试UP'
        self.items[0].owner_face='https://i0.hdslb.com/bfs/face/fixture.jpg'
        with self.shown(),patch.object(self.page.covers,'get',return_value=None):
            self.remove(self.items[0])
            notice=self.page.removal_undo.notice
            self.assertEqual(notice.title.full_text(),self.items[0].title)
            self.assertEqual(notice.pile.avatars[0].accessibleName(),'测试UP的头像')
            pixmap=QPixmap(32,32)
            pixmap.fill(Qt.red)
            url=avatar_thumbnail(self.items[0].owner_face)
            self.page.covers._cache[url]=pixmap
            self.page.covers.image_ready.emit(url)
            self.assertIs(notice.pile.avatars[0]._pixmap,pixmap)

    def test_batch_avatars_overlap_and_expansion_grows_upward_using_configured_rows(self):
        many=[models.WatchLaterItem(aid=i+1,bvid=f'batch{i}',title=f'已移除标题{i}',owner_name=f'UP{i}') for i in range(12)]
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=False):
            self.page.resize(980,1000)
            notice=self.page.removal_undo.notice
            self.page.preferences['undo_expand_rows']=8
            notice.set_items(many)
            notice.present('已移除 12 个视频',enabled=True)
            APP.processEvents()
            self.assertEqual(notice.undo.text(),'全部撤回')
            self.assertEqual(len(notice.pile.items),3)
            self.assertLess(notice.pile.avatars[1].x(),notice.pile.avatars[0].width())
            bottom=notice.geometry().bottom()
            notice.toggle_details()
            APP.processEvents()
            self.assertEqual(notice.geometry().bottom(),bottom)
            self.assertEqual(notice.details.height(),8*notice.details.row_height())
            self.assertEqual(notice.details.model().rowCount(),12)
            self.assertGreater(notice.details.verticalScrollBar().maximum(),0)
            self.page.resize(980,480)
            APP.processEvents()
            self.assertLess(notice.details.height(),8*notice.details.row_height())
            self.assertGreaterEqual(notice.details.height(),notice.details.row_height())
            self.page.resize(980,1000)
            APP.processEvents()
            self.assertEqual(notice.details.height(),8*notice.details.row_height())
            notice.toggle_details()
            self.assertEqual(notice.details.height(),0)
            self.assertEqual(notice.geometry().bottom(),bottom)
            notice.dismiss(animated=False)
            self.assertFalse(notice.items)
            self.assertEqual(notice.details.model().rowCount(),0)

    def test_expand_row_setting_autosaves_and_invalid_values_use_default(self):
        from ddm_plugin_bili_watchlater.preferences import read_preferences
        self.page._open_settings()
        control=self.page._settings_dialog.undo_expand_rows
        control.setCurrentIndex(control.findData(7))
        self.assertEqual(self.values['undo_expand_rows'],7)
        self.assertEqual(self.page.preferences['undo_expand_rows'],7)
        for invalid in (True,0,11,'4',None):
            self.values['undo_expand_rows']=invalid
            self.assertEqual(read_preferences(self.context)['undo_expand_rows'],4)

    def test_row_button_restores_only_its_video_then_all_restores_remaining(self):
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=False):
            for item in self.items[:3]:
                self.remove(item)
            undo=self.page.removal_undo
            notice=undo.notice
            notice.toggle_details()
            APP.processEvents()
            button=next(button for button in notice.details._undo_buttons
                if button.isVisible() and button.property('itemKey') == self.items[1].key)
            self.assertIn(self.items[1].title,button.accessibleName())
            count=len(self.sent)
            QTest.mouseClick(button,Qt.LeftButton)
            self.assertEqual(len(self.sent),count+1)
            self.assertEqual(self.sent[-1].aid,self.items[1].aid)
            self.assertFalse(notice.undo.isEnabled())
            self.assertTrue(all(not button.isEnabled() for button in notice.details._undo_buttons))
            self.sent[-1].success()
            self.assertEqual(self.page._items,[self.items[1],self.items[3]])
            self.assertEqual(list(undo.entries),[self.items[0].key,self.items[2].key])
            self.assertEqual(notice.details.model().rowCount(),2)
            self.assertTrue(notice.undo.isEnabled())
            QTest.mouseClick(notice.undo,Qt.LeftButton)
            self.sent[-1].success()
            APP.processEvents()
            self.sent[-1].success()
            self.assertEqual(self.page._items,self.items)
            self.assertFalse(undo.entries)
            self.assertTrue(all(button.property('itemKey') is None for button in notice.details._undo_buttons))

    def test_row_buttons_are_bounded_and_follow_scrolled_identity_with_keyboard_access(self):
        many=[models.WatchLaterItem(aid=i+10,bvid=f'row{i}',title=f'视频{i}') for i in range(100)]
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=False):
            self.page._items=list(many)
            undo=self.page.removal_undo
            for item in many:
                undo.record(item)
            self.page._items=[]
            undo.show_result()
            notice=undo.notice
            notice.toggle_details()
            APP.processEvents()
            view=notice.details
            view.verticalScrollBar().setValue(view.verticalScrollBar().maximum())
            APP.processEvents()
            self.assertLessEqual(len(view._undo_buttons),self.page.preferences['undo_expand_rows']+2)
            button=next(button for button in view._undo_buttons
                if button.isVisible() and button.property('itemKey') == many[-1].key)
            button.setFocus(Qt.TabFocusReason)
            QTest.keyClick(button,Qt.Key_Space)
            self.assertEqual(self.sent[-1].aid,many[-1].aid)
            self.sent[-1].success()
            self.assertEqual(self.page._items,[many[-1]])
            self.assertEqual(len(undo.entries),99)
            self.assertGreater(view.verticalScrollBar().value(),0)

    def test_failed_single_undo_keeps_other_rows_and_does_not_auto_retry(self):
        self.remove(self.items[0])
        self.remove(self.items[1])
        undo=self.page.removal_undo
        undo.undo(self.items[1].key)
        count=len(self.sent)
        self.sent[-1].failure(http_api.BiliAPIError('fixture failure'))
        APP.processEvents()
        self.assertEqual(len(self.sent),count)
        self.assertEqual(set(undo.entries),{self.items[0].key,self.items[1].key})
        self.assertEqual(self.page._items,self.items[2:])
        undo.undo('expired-key')
        self.assertEqual(len(self.sent),count)
        undo.undo(self.items[1].key)
        self.sent[-1].success()
        self.assertEqual(list(undo.entries),[self.items[0].key])

    def test_expand_animation_can_reverse_without_moving_bottom_anchor(self):
        with self.shown(),patch.object(undo_notice.motion,'enabled',return_value=True):
            notice=self.page.removal_undo.notice
            notice.set_items(self.items)
            notice.present('已移除 4 个视频',enabled=True)
            notice.animation.setCurrentTime(notice.animation.duration())
            bottom=notice.geometry().bottom()
            notice.toggle_details()
            notice.details_animation.setCurrentTime(60)
            current=notice.detail_height
            self.assertGreater(current,0)
            notice.toggle_details()
            self.assertEqual(notice.details_animation.startValue(),current)
            notice.details_animation.setCurrentTime(notice.details_animation.duration())
            self.assertEqual(notice.detail_height,0)
            self.assertEqual(notice.geometry().bottom(),bottom)

    def test_add_protocol_posts_once_with_csrf_and_does_not_follow_redirects(self):
        session=Mock()
        session.post.return_value=SimpleNamespace(status_code=200,json=lambda:{'code':0,'data':{}})
        api=http_api.BiliWatchLaterAPI(session)
        api.add(self.page._cookies,123)
        session.post.assert_called_once()
        call=session.post.call_args
        self.assertEqual(call.args[0],http_api.ADD_ENDPOINT)
        self.assertEqual(call.kwargs['data'],{'aid':'123','csrf':'fixture-csrf'})
        self.assertFalse(call.kwargs['allow_redirects'])
        session.post.reset_mock()
        session.post.return_value=SimpleNamespace(status_code=412)
        with self.assertRaises(http_api.BiliAPIError): api.add(self.page._cookies,123)
        session.post.assert_called_once()

    def test_add_worker_clears_cookie_snapshot_on_success_failure_and_cancel(self):
        for fail,cancel in ((False,False),(True,False),(False,True)):
            worker=workers.AddRequest(self.page._cookies,3,1,123)
            self.assertNotIsInstance(worker,QObject)
            if cancel: worker.cancel()
            with patch.object(workers,'BiliWatchLaterAPI') as api:
                if fail: api.return_value.add.side_effect=http_api.BiliAPIError('fixture failure')
                if fail and not cancel:
                    with self.assertRaises(http_api.BiliAPIError):
                        worker.run()
                else:
                    worker.run()
                self.assertFalse(worker.cookies)
                self.assertEqual(api.return_value.add.call_count,int(not cancel))
                self.assertEqual(api.return_value.close.call_count,int(not cancel))


if __name__=='__main__': unittest.main()
