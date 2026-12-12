"""Input routing and Qt lifetime contracts; no accounts, media or external network."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,call,patch
from check_bili_watchlater import APP,plugin_module
from ddm_plugin_bili_watchlater import playback_input,preferences
from PySide6.QtCore import QEvent,QPointF,Qt,Signal
from PySide6.QtGui import QKeyEvent,QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit,QMenu,QWidget


class Tile(QWidget):
    pauseToggled=Signal(object)
    fullscreenRequested=Signal(object)
    def __init__(self):
        super().__init__()
        self.room={'watchlater_bvid':'fixture'}
        self.video=QWidget(self)


class InputTests(unittest.TestCase):
    def setUp(self):
        self.plugin=plugin_module.BiliWatchLaterPlugin()
        self.input=self.plugin.input
        self.tile=Tile()
        self.binding=plugin_module._VodBinding(SimpleNamespace(bvid='fixture'),None,self.tile)
        self.binding.state='playing'
        self.player=Mock()
        self.player._prop.side_effect=lambda key,default=None:self.player._set.call_args.args[1]
        self.plugin._host_player=lambda tile:self.player
        self.plugin._bindings['fixture']=self.binding
        self.pause=Mock()
        self.fullscreen=Mock()
        self.tile.pauseToggled.connect(self.pause)
        self.tile.fullscreenRequested.connect(self.fullscreen)

    def tearDown(self):
        # on_unload normally releases media; this fixture contains no media objects.
        self.plugin._bindings.clear()
        self.plugin.on_unload()
        self.tile.deleteLater()
        APP.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_one_state_owner_and_legacy_filter_class_identity(self):
        self.assertIs(plugin_module._VodKeyFilter,playback_input._VodKeyFilter)
        self.assertIs(plugin_module._PipClickFilter,playback_input._PipClickFilter)
        self.assertIs(self.plugin._click_timers,self.input.click_timers)
        pressed={int(Qt.Key_Space)}
        self.plugin._key_down=pressed
        self.assertIs(self.input.key_down,pressed)
        self.assertNotIn('_key_down',self.plugin.__dict__)
        self.assertNotIn('_click_timers',self.plugin.__dict__)

    def test_single_click_waits_250ms_then_pauses_once(self):
        self.plugin._on_vod_click(self.tile,self.binding)
        timer=self.plugin._click_timers[id(self.tile)]
        self.assertIsNone(timer.parent())
        self.assertEqual(timer.interval(),250)
        self.assertTrue(timer.isSingleShot())
        self.pause.assert_not_called()
        QTest.qWait(300)
        self.pause.assert_called_once_with(self.tile.room)
        self.assertEqual(self.input.click_timers,{})

    def test_double_click_cancels_pause_and_requests_fullscreen_once(self):
        self.plugin._on_vod_click(self.tile,self.binding)
        timer=self.input.click_timers[id(self.tile)]
        self.plugin._on_vod_click(self.tile,self.binding)
        self.assertFalse(timer.isActive())
        self.fullscreen.assert_called_once_with(self.tile)
        QTest.qWait(300)
        self.pause.assert_not_called()

    def test_late_click_ignores_replaced_binding_and_shutdown(self):
        self.plugin._bindings['fixture']=SimpleNamespace(tile=self.tile)
        self.plugin._single_vod_click(self.tile,self.binding)
        self.pause.assert_not_called()
        self.plugin._bindings['fixture']=self.binding
        self.plugin._shutting_down=True
        self.plugin._single_vod_click(self.tile,self.binding)
        self.pause.assert_not_called()
        self.plugin._shutting_down=False

    def test_key_filter_claims_press_release_without_button_click(self):
        key_filter=playback_input._VodKeyFilter(self.plugin)
        action=('space',self.tile,self.binding)
        with patch.object(self.input,'vod_key_action',return_value=action):
            override=QKeyEvent(QEvent.ShortcutOverride,Qt.Key_Space,Qt.NoModifier)
            self.assertTrue(key_filter.eventFilter(self.tile,override))
            press=QKeyEvent(QEvent.KeyPress,Qt.Key_Space,Qt.NoModifier)
            self.assertTrue(key_filter.eventFilter(self.tile,press))
            self.assertIn(int(Qt.Key_Space),self.input.key_down)
            self.pause.assert_called_once_with(self.tile.room)
            release=QKeyEvent(QEvent.KeyRelease,Qt.Key_Space,Qt.NoModifier)
            self.assertTrue(key_filter.eventFilter(self.tile,release))
            self.assertNotIn(int(Qt.Key_Space),self.input.key_down)
            self.assertFalse(key_filter.eventFilter(self.tile,release))

    def test_editor_focus_preserves_space_and_cursor_keys(self):
        edit=QLineEdit()
        self.addCleanup(edit.deleteLater)
        with patch.object(self.input,'key_window_ok',return_value=True), \
                patch.object(playback_input.QApplication,'focusWidget',return_value=edit):
            for key in (Qt.Key_Space,Qt.Key_Left,Qt.Key_Right):
                event=QKeyEvent(QEvent.KeyPress,key,Qt.NoModifier)
                self.assertIsNone(self.plugin._vod_key_action(event,edit))

    def prepare_keys(self, *, mock_seek=True):
        self.tile.setProperty('fullscreen',True)
        self.tile.show()
        self.tile.activateWindow()
        APP.processEvents()
        self.plugin._host_tiles=lambda:[self.tile]
        if mock_seek:
            self.plugin._seek_binding_relative=Mock()
        self.plugin._host_window=lambda:self.tile
        self.input.ensure_seek_shortcuts()
        self.input.bump_key_filter()

    def test_right_tap_seeks_on_release_playing_or_paused(self):
        self.prepare_keys()
        for state in ('playing','paused'):
            self.binding.state=state
            self.input.key_dedup.clear()
            self.plugin._seek_binding_relative.reset_mock()
            QTest.keyPress(self.tile,Qt.Key_Right)
            self.plugin._seek_binding_relative.assert_not_called()
            QTest.keyRelease(self.tile,Qt.Key_Right)
            self.plugin._seek_binding_relative.assert_called_once_with(self.binding,5.)
        self.player._set.assert_not_called()

    def paused_video(self):
        self.tile.paused=True
        self.binding.state='paused'
        self.binding.resume_paused=True
        self.binding.progress=20.
        self.binding.duration=100.
        self.tile.pauseToggled.connect(lambda _room:setattr(self.tile,'paused',not self.tile.paused))

    def test_forward_key_and_shortcut_resume_after_successful_seek_only(self):
        self.prepare_keys(mock_seek=False)
        self.paused_video()
        QTest.keyClick(self.tile,Qt.Key_Left)
        self.pause.assert_not_called()
        with patch.object(self.plugin.playback,'mpv_command',return_value=False):
            QTest.keyClick(self.tile,Qt.Key_Right)
        self.pause.assert_not_called()
        self.input.key_dedup.clear()
        QTest.keyClick(self.tile,Qt.Key_Right)
        self.pause.assert_called_once_with(self.tile.room)
        self.assertFalse(self.tile.paused)
        self.assertFalse(self.binding.resume_paused)
        self.assertEqual(self.binding.state,'playing')
        self.tile.paused=True  # next UI action arrives before the periodic state sync
        self.input.key_dedup.clear()
        self.input.seek_by_keys(5.,self.tile)
        self.assertFalse(self.tile.paused)
        self.assertEqual(self.pause.call_count,2)

    def test_paused_hold_plays_at_temporary_rate_then_keeps_playing(self):
        self.prepare_keys()
        self.plugin._watch_tile(self.tile)
        self.paused_video()
        self.input.set_speed(self.binding,1.5)
        self.pause.assert_not_called()
        for key in (True,False):
            self.tile.paused=True
            if key:
                QTest.keyPress(self.tile,Qt.Key_Right)
            else:
                QTest.mousePress(self.tile.video,Qt.LeftButton)
            self.assertTrue(self.tile.paused)
            QTest.qWait(520)
            self.assertFalse(self.tile.paused)
            self.assertTrue(self.input.hold_active)
            self.assertEqual(self.binding.state,'playing')
            self.assertFalse(self.binding.resume_paused)
            self.player._set.assert_called_with('file-local-options/speed',3.)
            if key:
                QTest.keyRelease(self.tile,Qt.Key_Right)
            else:
                QTest.mouseRelease(self.tile.video,Qt.LeftButton)
            self.assertFalse(self.input.click_timers)
            self.player._set.assert_called_with('file-local-options/speed',1.5)
            self.assertFalse(self.tile.paused)
        self.plugin._seek_binding_relative.assert_not_called()
        self.assertEqual(self.pause.call_count,2)

    def test_timeline_uses_actual_paused_clock_not_stale_progress(self):
        self.paused_video()
        self.player._prop.side_effect=lambda key,default=None:30. if key=='time-pos' else default
        self.plugin._seek_tile_vod(self.tile,25.)
        self.plugin._seek_tile_vod(self.tile,30.)
        self.pause.assert_not_called()
        self.binding.progress=90.
        self.plugin._seek_tile_vod(self.tile,45.)
        self.assertFalse(self.tile.paused)
        self.pause.assert_called_once_with(self.tile.room)

    def test_restore_and_backward_drag_leave_pending_pause_intact(self):
        self.paused_video()
        self.binding.pending_seek=80.
        self.player._prop.side_effect=lambda key,default=None:0. if key=='time-pos' else default
        self.plugin._seek_tile_vod(self.tile,60.)
        self.assertTrue(self.tile.paused)
        self.assertTrue(self.binding.resume_paused)
        self.assertEqual(self.binding.pending_seek,0.)
        self.pause.assert_not_called()

    def test_keyboard_hold_survives_auto_repeat_and_mouse_motion_then_restores(self):
        self.prepare_keys()
        self.input.set_speed(self.binding,1.5)
        QTest.keyPress(self.tile,Qt.Key_Right)
        self.plugin._sync_pip_filter()
        self.assertEqual(self.input.hold_timer.interval(),450)
        QTest.qWait(520)
        for kind in (QEvent.KeyRelease,QEvent.KeyPress):
            APP.sendEvent(self.tile,QKeyEvent(kind,Qt.Key_Right,Qt.NoModifier,'',True))
        self.input.key_filter.eventFilter(self.tile,self.mouse(QEvent.MouseMove,10,Qt.NoButton))
        self.assertTrue(self.input.hold_active)
        self.assertTrue(self.input.speed_hint.isVisible())
        QTest.keyRelease(self.tile,Qt.Key_Right)
        self.assertIsNone(self.input.speed_hint)
        self.assertEqual(self.player._set.call_args_list,
                         [call('file-local-options/speed',s) for s in (1.5,3.,1.5)])
        self.plugin._seek_binding_relative.assert_not_called()
        self.pause.assert_not_called()

    def test_speed_hint_geometry_feedback_and_shortcut_lifetime(self):
        self.tile.resize(800,500)
        self.tile.video.setGeometry(40,10,720,405)
        self.prepare_keys()
        self.input.set_speed(self.binding,1.5)
        hint=self.input.speed_hint
        self.assertEqual(hint.accessibleName(),'播放倍速 1.5×')
        QTest.qWait(1050)
        self.assertIsNone(self.input.speed_hint)
        QTest.keyPress(self.tile,Qt.Key_Right)
        self.assertIsNone(self.input.speed_hint)
        self.input._activate_hold()
        hint=self.input.speed_hint
        self.assertEqual(hint.accessibleName(),'倍速播放中')
        self.assertEqual(hint.focusPolicy(),Qt.NoFocus)
        self.assertTrue(hint.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(hint.testAttribute(Qt.WA_NativeWindow))
        self.assertEqual(hint.geometry().getRect(),(335,28,130,34))
        APP.processEvents()
        image=hint._image
        self.assertFalse(image.isNull())
        self.assertEqual(image.pixelColor(0,0).alpha(),0)
        ratio=image.devicePixelRatio()
        sample=lambda x:image.pixelColor(round(x*ratio),round(17*ratio))
        self.assertTrue(0<sample(8).alpha()<255)
        self.assertTrue(sample(8).red()<sample(19).red()<sample(29).red()<sample(40).red())
        self.tile.video.setGeometry(0,0,120,80)
        self.assertTrue(self.tile.video.geometry().contains(hint.geometry()))
        QTest.keyRelease(self.tile,Qt.Key_Right)
        self.assertTrue(hint.isHidden())
        self.assertIsNone(self.input.speed_hint)

    def test_close_and_swap_dismiss_active_speed_hint(self):
        self.prepare_keys()
        self.plugin._watch_tile(self.tile)
        for reason in ('swap','close'):
            self.input.begin_hold(self.tile)
            self.input._activate_hold()
            hint=self.input.speed_hint
            if reason=='swap':
                with patch('ddm_plugin_bili_watchlater.tile_swap.swap_tiles_preserving_players',
                           return_value=True):
                    self.plugin.presentation.swap_video_tiles(self.tile,Tile())
            else:
                self.tile.close()
            self.assertIsNone(self.input.speed_hint)
            self.assertTrue(hint.isHidden())
            self.assertFalse(self.input.hold_active)

    def test_speed_hint_requires_confirmed_rate_and_clears_on_reload(self):
        self.prepare_keys()
        self.player._prop.side_effect=None
        self.player._prop.return_value=1.
        self.input.begin_hold(self.tile)
        self.input._activate_hold()
        self.assertIsNone(self.input.speed_hint)
        self.player._prop.return_value=3.
        self.input.apply_speed(self.binding,self.player)
        hint=self.input.speed_hint
        self.assertTrue(hint.isVisible())
        self.input.cancel_hold(self.binding,restore=False)
        self.assertTrue(hint.isHidden())
        self.assertIsNone(self.input.speed_hint)

    def test_speed_hint_tracks_host_background_opacity_without_fading_text(self):
        self.tile.controls=QWidget(self.tile)
        self.tile.video.setGeometry(0,0,600,340)
        self.prepare_keys()
        self.input.begin_hold(self.tile)
        self.input._activate_hold()
        hint=self.input.speed_hint
        with patch('ddm_plugin_bili_watchlater.speed_hint._push_layered_alpha',return_value=True) as upload:
            self.tile.controls.setProperty('playbackGlassOpacity',40)
            upload.assert_called_once_with(hint,hint._image)
            self.assertEqual(hint._image.pixelColor(8,16).alpha(),102)
        for opacity in (30,80,0,100,None):
            self.tile.controls.setProperty('playbackGlassOpacity',opacity)
            APP.processEvents()
            image=hint._image
            self.assertFalse(image.isNull())
            self.assertEqual(image.pixelColor(8,16).alpha(),round(255*(65 if opacity is None else opacity)/100))
            self.assertTrue(any(image.pixelColor(x,y).red()>245 and image.pixelColor(x,y).alpha()>245
                                for x in range(image.width()//2,image.width())
                                for y in range(image.height())))

    def test_right_key_cancel_does_not_seek_or_change_replacement(self):
        self.prepare_keys()
        for reason in ('focus','pause','replace'):
            self.input.key_dedup.clear()
            QTest.keyPress(self.tile,Qt.Key_Right)
            self.input._activate_hold()
            self.assertTrue(self.input.hold_active)
            if reason=='focus':
                self.input.key_filter.eventFilter(self.tile,QEvent(QEvent.FocusOut))
            elif reason=='pause':
                QTest.keyClick(self.tile,Qt.Key_Space)
            else:
                self.tile.room={'room_id':'123'}
            QTest.keyRelease(self.tile,Qt.Key_Right)
            self.assertFalse(self.input.hold_active)
            self.assertIsNone(self.input.speed_hint)
            self.player._set.assert_called_with('file-local-options/speed',3. if reason=='replace' else 1.)
        self.plugin._seek_binding_relative.assert_not_called()
        self.pause.assert_called_once()

    def test_in_main_fullscreen_targets_new_tile_instead_of_first_vod(self):
        main=QWidget()
        self.addCleanup(main.deleteLater)
        other=Tile()
        other.setParent(main)
        other.room={'watchlater_bvid':'other'}
        self.tile.setParent(main)
        self.tile.setProperty('fullscreen',True)
        self.tile.bottom=QWidget(self.tile,Qt.Dialog)
        self.plugin._host_tiles=lambda:[other,self.tile]
        self.plugin._host_window=lambda:main
        main.setWindowState(Qt.WindowFullScreen)
        self.assertIs(self.input.active_vod_tile(),self.tile)
        with patch.object(playback_input.QApplication,'activeWindow',return_value=self.tile.bottom):
            self.assertTrue(self.input.key_window_ok(self.tile.bottom))
        main.hide()

    def mouse(self,kind,x,buttons):
        return QMouseEvent(kind,QPointF(x,10),QPointF(x,10),
                           Qt.LeftButton if kind!=QEvent.MouseMove else Qt.NoButton,
                           buttons,Qt.NoModifier)

    def test_speed_menu_and_long_press_restore_selected_speed_without_pause(self):
        settings={}
        self.plugin.context=SimpleNamespace(setting=settings.get,set_setting=settings.__setitem__)
        self.input.set_speed(self.binding,1.5)
        def select_speed(menu,_pos):
            speeds=next(a.menu() for a in menu.actions() if a.text()=='长按倍速')
            self.assertEqual([a.text() for a in speeds.actions() if a.isChecked()],['3×'])
            next(a for a in speeds.actions() if a.text()=='2.5×').trigger()
        from ddm_plugin_bili_watchlater import tile_presentation
        class Menu(QMenu):
            exec=select_speed
        with patch.object(tile_presentation,'QMenu',Menu):
            self.plugin._show_vod_tile_menu(self.tile,self.tile.pos())
        self.assertEqual(self.binding.speed,1.5)
        self.assertEqual(preferences.read_preferences(self.plugin.context)['hold_speed'],2.5)
        self.plugin._watch_tile(self.tile)
        QTest.mousePress(self.tile.video,Qt.LeftButton)
        QTest.qWait(520)
        self.assertTrue(self.input.hold_active)
        self.assertEqual(self.input.speed_hint.accessibleName(),'倍速播放中')
        QTest.mouseRelease(self.tile.video,Qt.LeftButton)
        self.assertIsNone(self.input.speed_hint)
        self.assertEqual(self.player._set.call_args_list,
                         [call('file-local-options/speed',s) for s in (1.5,2.5,1.5)])
        self.assertEqual(self.input.click_timers,{})
        self.pause.assert_not_called()

    def test_drag_pause_and_unwatch_cancel_speed_without_a_late_click(self):
        watcher=plugin_module._TileEventFilter(self.plugin)
        for cancel in ('drag','pause','unwatch','deactivate'):
            watcher.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton))
            self.input._activate_hold()
            self.player._set.assert_called_with('file-local-options/speed',3.)
            if cancel=='drag':
                watcher.eventFilter(self.tile.video,self.mouse(QEvent.MouseMove,20+APP.startDragDistance(),Qt.LeftButton))
            elif cancel=='pause':
                self.input.toggle_pause(self.tile,self.binding)
            elif cancel=='unwatch':
                self.plugin._unwatch_tile(self.tile)
            else:
                playback_input._VodKeyFilter(self.plugin).eventFilter(APP,QEvent(QEvent.ApplicationDeactivate))
            self.assertFalse(self.input.hold_timer.isActive())
            self.assertIsNone(self.input.speed_hint)
            self.player._set.assert_called_with('file-local-options/speed',1.)
            watcher.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonRelease,10,Qt.NoButton))
            self.assertEqual(self.input.click_timers,{})
        self.pause.assert_called_once()

    def test_pip_hold_releases_host_gesture_and_cannot_speed_up_replacement_live_room(self):
        watcher=playback_input._PipClickFilter(self.plugin)
        for replace in (False,True):
            self.player.reset_mock()
            watcher.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton))
            self.input._activate_hold()
            self.player._set.assert_called_once_with('file-local-options/speed',3.)
            if replace:
                self.tile.room={'room_id':'123'}
            self.assertFalse(watcher.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonRelease,10,Qt.NoButton)))
            if replace:
                self.input.set_speed(self.binding,2.)
                self.assertEqual(self.player._set.call_count,1)
            else:
                self.player._set.assert_called_with('file-local-options/speed',1.)
            APP.processEvents()
            self.pause.assert_not_called()

    def test_wheel_focus_loss_and_lost_button_do_not_leave_a_boost_or_consume_input(self):
        watcher=playback_input._VodKeyFilter(self.plugin)
        tile_filter=plugin_module._TileEventFilter(self.plugin)
        for event in (QEvent(QEvent.Wheel),QEvent(QEvent.WindowDeactivate),
                      self.mouse(QEvent.MouseMove,12,Qt.NoButton)):
            tile_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton))
            self.input._activate_hold()
            self.assertFalse(watcher.eventFilter(self.tile,event))
            self.assertFalse(self.input.hold_active)
            self.player._set.assert_called_with('file-local-options/speed',1.)
            self.assertNotIn(id(self.tile),self.input.vod_press)
        self.pause.assert_not_called()

    def test_pip_drag_after_hold_and_interrupted_mouse_grab_restore_without_click(self):
        pip=self.input.pip_filter=playback_input._PipClickFilter(self.plugin)
        key=playback_input._VodKeyFilter(self.plugin)
        for event in (self.mouse(QEvent.MouseMove,20+APP.startDragDistance(),Qt.LeftButton),
                      QEvent(QEvent.UngrabMouse)):
            self.assertFalse(pip.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton)))
            self.input._activate_hold()
            self.assertFalse(pip.eventFilter(self.tile,event))
            self.assertFalse(key.eventFilter(self.tile,event))
            self.assertFalse(self.input.hold_active)
            self.assertIsNone(pip._press)
            self.assertFalse(pip.eventFilter(self.tile,self.mouse(QEvent.MouseButtonRelease,10,Qt.NoButton)))
            self.player._set.assert_called_with('file-local-options/speed',1.)
            APP.processEvents()
            self.pause.assert_not_called()

    def test_silent_write_failure_gets_one_retry_and_reports_the_actual_rate(self):
        self.player._prop.side_effect=None
        self.player._prop.return_value=1.
        self.plugin._notify_warning=Mock()
        self.input.set_speed(self.binding,1.75)
        self.assertTrue(self.binding.speed_pending)
        self.input.apply_speed(self.binding,self.player)
        self.assertFalse(self.binding.speed_pending)
        self.assertEqual(self.binding.speed,1.)
        self.assertEqual(self.player._set.call_count,2)
        self.plugin._notify_warning.assert_called_once()

    def test_reloaded_session_reapplies_user_speed_once_after_loading(self):
        from check_bili_watchlater_playback_startup import StartupTests
        owner,binding,tile,player,props=StartupTests().make_playback(position=None,duration=0.)
        owner._bindings[binding.bvid]=binding
        binding.stream.is_dash=False
        binding.speed=1.75
        binding.audio_session='old'
        player.play_session='new'
        owner.playback.tick_binding(binding,[tile])
        player._set.assert_not_called()
        props['time-pos']=0.
        props['speed']=1.75
        owner.playback.tick_binding(binding,[tile])
        owner.playback.tick_binding(binding,[tile])
        player._set.assert_called_once_with('file-local-options/speed',1.75)

    def test_pip_click_and_drag_both_release_host_mouse_gesture(self):
        click_filter=playback_input._PipClickFilter(self.plugin)
        self.assertFalse(click_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton)))
        self.assertFalse(click_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonRelease,10,Qt.NoButton)))
        APP.processEvents()
        self.pause.assert_called_once_with(self.tile.room)
        self.pause.reset_mock()
        self.assertFalse(click_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonPress,10,Qt.LeftButton)))
        moved=10+APP.startDragDistance()+5
        self.assertFalse(click_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseMove,moved,Qt.LeftButton)))
        self.assertIsNone(click_filter._press)
        self.assertFalse(click_filter.eventFilter(self.tile.video,self.mouse(QEvent.MouseButtonRelease,moved,Qt.NoButton)))
        APP.processEvents()
        self.pause.assert_not_called()

    def test_shortcut_parent_and_unload_cancel_timer_and_filters(self):
        main,floating=QWidget(),QWidget()
        self.addCleanup(main.deleteLater)
        self.addCleanup(floating.deleteLater)
        with patch.object(self.plugin.host,'window',return_value=main):
            self.plugin._ensure_space_shortcut()
            self.plugin._ensure_seek_shortcuts()
        self.assertIs(self.input.space_shortcut.parent(),main)
        self.plugin._sync_shortcut_hosts(floating)
        self.assertIs(self.input.space_shortcut.parent(),floating)
        self.assertIs(self.input.seek_left.parent(),floating)
        self.assertIsNone(self.input.danmaku_shortcut)
        self.plugin._bump_key_filter()
        self.assertIsNone(self.input.key_filter.parent())
        self.plugin._on_vod_click(self.tile,self.binding)
        timer=self.input.click_timers[id(self.tile)]
        self.input.key_down.add(int(Qt.Key_Space))
        self.plugin._bindings.clear()
        self.plugin.on_unload()
        self.assertFalse(timer.isActive())
        self.assertEqual(self.input.click_timers,{})
        self.assertIsNone(self.input.key_filter)
        self.assertIsNone(self.input.space_shortcut)
        self.assertIsNone(self.input.seek_left)
        self.assertEqual(self.input.key_down,set())
        QTest.qWait(300)
        self.pause.assert_not_called()

    def test_pip_transition_reinstalls_key_filter_before_click_filter(self):
        floating=object()
        window=SimpleNamespace(picture_in_picture=SimpleNamespace(active=lambda:True,floating=floating))
        app=Mock()
        with patch.object(self.plugin.host,'window',return_value=window), \
                patch.object(playback_input.QApplication,'instance',return_value=app):
            self.plugin._sync_pip_filter()
            self.assertEqual([call[0] for call in app.method_calls],
                             ['removeEventFilter','installEventFilter','installEventFilter'])
            self.assertIs(app.method_calls[1].args[0],self.input.key_filter)
            self.assertIs(app.method_calls[2].args[0],self.input.pip_filter)
            app.reset_mock()
            self.plugin._sync_pip_filter()
            app.installEventFilter.assert_not_called()
            self.plugin._bindings.clear()
            self.plugin._sync_pip_filter()
            self.assertIsNone(self.input.pip_filter)


class FullscreenInputTests(unittest.TestCase):
    def test_new_drop_keeps_space_during_fullscreen_quality_change(self):
        from check_bili_watchlater import HostTests,streams
        from ddm_plugin_bili_watchlater import workers
        host=HostTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        self.addCleanup(host.tearDown)
        tile,plugin=host.tile,host.plugin
        plugin._ensure_page().list_controller.items=[host.item]
        playback=plugin.playback
        player=Mock()
        player._prop.side_effect=lambda key,default=None:1. if key=='time-pos' else default
        stream=streams.VodStream(url='https://a.bilivideo.com/v.mp4',cid=101)
        with patch('ddm.app.TilePlayer',return_value=player), \
                patch.object(workers.VodResolveRequest,'start'),patch.object(workers.DanmakuRequest,'start'):
            plugin._on_video_dropped(tile,host.item.bvid)
            binding=plugin._bindings[host.item.bvid]
            playback.on_vod_completed(binding.request_id,playback.account_generation,stream)
            host.window._on_fullscreen(tile)
            self.addCleanup(host.window._exit_fullscreen)
            if binding.state!='resolving':
                plugin._switch_quality(binding,64)
            self.assertEqual(binding.state,'resolving')
            for expected in (True,False,True):
                plugin.input.key_dedup.clear()
                QTest.keyClick(tile,Qt.Key_Space)
                self.assertEqual(tile.paused,expected)
                player.set_paused.assert_called_with(expected)
                playback.tick_binding(binding,[tile])
                self.assertEqual(binding.state,'resolving')
                self.assertEqual(binding.resume_paused,expected)
            with patch.object(plugin,'_notify_warning'):
                playback.on_vod_failed(binding.request_id,playback.account_generation,None)
            self.assertEqual(binding.state,'paused')
            self.assertTrue(tile.paused)
            self.assertFalse(binding.resume_paused)
            plugin._switch_quality(binding,64)
            playback.on_vod_completed(binding.request_id,playback.account_generation,stream)
            self.assertEqual(binding.state,'paused')


if __name__=='__main__':unittest.main()
