"""Opt-in, same-user diagnostics for the visible F1 workspace."""
from collections import Counter
from importlib import import_module
import os
from threading import Lock
from time import monotonic

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QWidget
from shiboken6 import isValid


def install(tools):
    if os.environ.get('DDM_F1_MONITOR') != '1':
        return None
    match = tools.match
    package = type(match).__module__.rsplit('.', 1)[0]
    stock = import_module(f'{package}.monitor_bridge').MonitorBridge

    class F1Monitor(F1Controls, stock):
        pass

    bridge = F1Monitor(tools)
    match.monitor_bridge = bridge
    return bridge


class F1PanelProbe(QObject):
    """Observe and dismiss only the panel opened by this probe."""
    def __init__(self, bridge):
        super().__init__(bridge)
        self.bridge = bridge
        self.tower = bridge.tools.live_tower
        self.result = {'pending': False}
        self.panel = None
        self.trial = None
        self.timeout = QTimer(self, singleShot=True, interval=1800)
        self.timeout.timeout.connect(self.finish)

    def start(self, action, control):
        if self.result['pending'] or QApplication.activeModalWidget() or QApplication.activePopupWidget():
            raise ValueError('Another panel is open')
        self.action = action
        self.result = {'action': action, 'pending': True}
        self.started = monotonic()
        QApplication.instance().installEventFilter(self)
        self.timeout.start()

        def open_panel():
            if not self.result['pending']:
                return
            if not self.bridge.viewer.isVisible() or not control.isVisible() or not control.isEnabled():
                self.finish()
            elif action == 'telemetry_menu':
                control.showPopup()
            else:
                self.bridge.buttons.click(control)
                if action == 'telemetry_apply_trial':
                    applied = self.result.get('accepted', False) and self.tower.manual is not None
                    self.result['applied'] = applied
                    if applied:
                        self.trial = (self.tower.owner, self.tower.manual)

        QTimer.singleShot(0, self, open_panel)
        return dict(self.result)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and self.panel is None:
            match = self.bridge.viewer
            if ((self.action == 'telemetry_menu' and obj is self.tower.source.view().window())
                    or (self.action == 'picture_fullscreen' and obj is match.fullscreen_dialog)
                    or (self.action == 'picture_danmaku_settings' and obj is match.picture.danmaku_settings_menu)
                    or (self.action in ('telemetry_crop', 'telemetry_apply_trial', 'telemetry_zoom') and isinstance(obj, QDialog)
                        and obj.parentWidget() is self.tower)):
                self.panel = obj
                self.result['show_ms'] = round((monotonic() - self.started) * 1000, 2)
        if self.panel is not None and event.type() == QEvent.Paint and 'first_paint_ms' not in self.result:
            # A fullscreen native surface can leave all Qt painting to its
            # children. Record which widget painted without treating it as a video frame.
            if obj is self.panel or (self.action == 'picture_fullscreen' and isinstance(obj, QWidget)
                                     and self.panel.isAncestorOf(obj)):
                self.result['first_paint_ms'] = round((monotonic() - self.started) * 1000, 2)
                self.result['paint_widget'] = type(obj).__name__
                QTimer.singleShot(0, self, lambda: self.finish(after_paint=True))
        return False

    def finish(self, *, after_paint=False):
        if not self.result['pending']:
            return
        self.timeout.stop()
        QApplication.instance().removeEventFilter(self)
        panel, self.panel = self.panel, None
        if panel is not None and isValid(panel) and panel.isVisible():
            if self.action == 'telemetry_menu':
                self.tower.source.hidePopup()
            elif self.action.startswith('picture_'):
                panel.close()
            elif self.action == 'telemetry_apply_trial' and after_paint:
                from .monitor_picture import send_drag_event
                canvas = panel.findChild(self.tower.playback.canvas)
                buttons = panel.findChild(QDialogButtonBox)
                if canvas is not None and buttons is not None and not canvas.image_rect.isEmpty():
                    rect = canvas.image_rect
                    start = rect.topLeft() + QPointF(rect.width() * .02, rect.height() * .02)
                    end = rect.bottomRight() - QPointF(rect.width() * .02, rect.height() * .02)
                    send_drag_event(canvas, QEvent.MouseButtonPress, start)
                    send_drag_event(canvas, QEvent.MouseMove, end)
                    send_drag_event(canvas, QEvent.MouseButtonRelease, end)
                    ok = buttons.button(QDialogButtonBox.Ok)
                    if canvas.selection_ready and ok.isEnabled():
                        self.result['accepted'] = True
                        self.bridge.buttons.click(ok)
                if panel.isVisible():
                    panel.reject()
            else:
                panel.reject()
        self.result.update(pending=False, observed=panel is not None)


class NativeCounters:
    """Collect libmpv property-change events for one core during a sample."""
    properties = {'frame-drop-count': 'display_drops', 'decoder-frame-drop-count': 'decoder_drops',
                  'paused-for-cache': 'paused_for_cache'}

    def __init__(self, player, core):
        self.player, self.core = player, core
        self.lock = Lock()
        self.first = {'display_drops': None, 'decoder_drops': None}
        self.last = dict(self.first)
        self.cache_paused = self.cache_entries = None
        self.closed = False
        self.observed = []
        for prop in self.properties:
            try:
                core.observe_property(prop, self.changed)
                self.observed.append(prop)
            except (RuntimeError, ValueError):
                continue
        player.stateChanged.connect(self.state_changed)

    def changed(self, prop, value):
        with self.lock:
            if self.closed:
                return
            if prop == 'paused-for-cache' and type(value) is bool:
                self.cache_entries = (self.cache_entries or 0) + int(value and self.cache_paused is not True)
                self.cache_paused = value
            elif prop in self.properties and type(value) is int and value >= 0 and prop != 'paused-for-cache':
                key = self.properties[prop]
                if self.first[key] is None:
                    self.first[key] = value
                self.last[key] = value

    def snapshot(self):
        with self.lock:
            return dict(start=dict(self.first), end=dict(self.last), paused_for_cache=self.cache_paused,
                        cache_entries=self.cache_entries)

    def state_changed(self, state):
        if state == 'idle':
            self.close()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
        # TilePlayer emits idle before destroying its core. A core which has
        # already terminated has destroyed its event handle and has no observers.
        if vars(self.core).get('handle', True) is not None and not vars(self.core).get('_core_shutdown'):
            for prop in self.observed:
                try:
                    self.core.unobserve_property(prop, self.changed)
                except (RuntimeError, ValueError):
                    continue
        if isValid(self.player):
            self.player.stateChanged.disconnect(self.state_changed)


class PlaybackSample(QObject):
    """Sample cached presentation observations and watch counters on demand."""
    def __init__(self, bridge):
        super().__init__(bridge)
        self.bridge = bridge
        self.timer = QTimer(self, interval=100, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.result = {'pending': False}
        self.counters = None

    def start(self, seconds):
        if self.timer.isActive() or type(seconds) is not int or not 1 <= seconds <= 60:
            raise ValueError('Invalid or overlapping sample')
        self.started = self.last_tick = monotonic()
        self.deadline = self.started + seconds
        self.owner = None
        self.previous = None
        self.phases = Counter()
        self.result = dict(pending=True, samples=0, position_advances=0, position_rewinds=0,
                           longest_tick_ms=0., max_progress_age_ms=None, source_changes=0,
                           mpv_segments=None)
        self.tick()
        self.timer.start()
        return self.result

    def tick(self):
        now = monotonic()
        state = self.bridge.playback_state()
        player = self.bridge.viewer.native_picture.player if state['backend'] == 'libmpv' else None
        core = getattr(player, 'player', None)
        owner = (self.bridge.viewer.main.currentData(), state['epoch'])
        if self.counters is not None and (self.counters.core is not core or owner != self.owner or self.counters.closed):
            self.finish_counters()
        if owner != self.owner:
            self.result['source_changes'] += int(self.owner is not None)
            self.owner, self.previous = owner, None
        if (self.counters is None and isinstance(player, QObject) and state['native_state'] != 'idle'
                and callable(getattr(type(core), 'observe_property', None))
                and callable(getattr(type(core), 'unobserve_property', None))):
            self.counters = NativeCounters(player, core)
            if self.result['mpv_segments'] is None:
                self.result['mpv_segments'] = []
            self.result['mpv_segments'].append({})
        if self.counters is not None:
            self.result['mpv_segments'][-1] = self.counters.snapshot()
        position = state['position']
        if self.previous is not None and position is not None:
            self.result['position_advances'] += int(position > self.previous)
            self.result['position_rewinds'] += int(position < self.previous)
        self.previous = position
        self.phases[state['phase']] += 1
        self.result['samples'] += 1
        self.result['last'] = state
        self.result['phase_samples'] = dict(self.phases)
        self.result['longest_tick_ms'] = max(self.result['longest_tick_ms'], round((now-self.last_tick)*1000, 2))
        if state['phase'] == 'playing' and state['progress_age_ms'] is not None:
            self.result['max_progress_age_ms'] = max(self.result['max_progress_age_ms'] or 0., state['progress_age_ms'])
        self.last_tick = now
        self.result['elapsed_s'] = round(now - self.started, 3)
        if now >= self.deadline or not self.bridge.viewer.isVisible():
            self.stop()

    def stop(self):
        self.timer.stop()
        self.finish_counters()
        self.result['pending'] = False

    def finish_counters(self):
        if self.counters is not None:
            self.counters.close()
            self.result['mpv_segments'][-1] = self.counters.snapshot()
            self.counters = None


class F1Controls:
    def __init__(self, tools):
        from .monitor_picture import PictureDiagnostics
        self.tools = tools
        self.presentation = None
        self.closed = False
        super().__init__(tools.match)
        self.picture = PictureDiagnostics(self)
        self.telemetry_probe = F1PanelProbe(self)
        self.sample = PlaybackSample(self)
        # A stopped QLocalServer has no signal requesting a new listen().
        self.listener_check = QTimer(self, interval=1000)
        self.listener_check.timeout.connect(self.listen)
        self.listener_check.start()

    def available(self):
        return (not self.closed and os.environ.get('DDM_F1_MONITOR') == '1'
                and self.viewer.isVisible() and not self.viewer.window().isMinimized())

    def listen(self):
        if not self.available():
            if self.server.isListening():
                self.server.close()
        elif not self.server.isListening():
            self.server.listen(f'ddm-f1-monitor-{os.getpid()}')

    def eventFilter(self, watched, event):
        if watched is self.viewer and event.type() == QEvent.Hide:
            self.sample.stop()
            self.telemetry_probe.finish()
        return super().eventFilter(watched, event)

    def close(self):
        self.closed = True
        self.listener_check.stop()
        self.sample.stop()
        self.telemetry_probe.finish()
        self.viewer.removeEventFilter(self)
        if self.viewer.monitor_bridge is self:
            del self.viewer.monitor_bridge
        self.server.close()
        self.deleteLater()

    def playback_state(self):
        match = self.viewer
        native = match.native_picture
        player = native.player
        main = match.rows.get(match.main.currentData())
        is_native = match.native_main is not None
        paused = main is not None and main.paused
        state = player.state if is_native and player is not None else None
        position = native.position if is_native else getattr(main, 'actual_position', None)
        progress_age = monotonic() - native.progress_at if is_native and native.position is not None else None
        return dict(backend='libmpv' if is_native else 'match', running=match.running,
                    phase='idle' if not match.running else 'paused' if paused else state or 'unknown',
                    native_state=state, paused=paused, position=position, epoch=native.epoch if is_native else None,
                    progress_age_ms=round(1000 * progress_age, 1) if progress_age is not None else None,
                    replay=match.replay.active, replay_delay_s=match.replay.delay)

    def state(self):
        match, tools = self.viewer, self.tools
        tower = tools.live_tower
        tile, comparison = match.picture, match.comparison_panel
        viewport = tile.video
        window = tile.window()
        geometry = dict(window=window.frameGeometry().getRect(),
                        viewport=(*viewport.mapToGlobal(QPoint()).toTuple(), viewport.width(), viewport.height()),
                        visible=viewport.isVisible(), minimized=window.isMinimized(),
                        exposed=bool(window.windowHandle() and window.windowHandle().isExposed()))
        controls = dict(trophy=tools.toggle, telemetry_menu=tower.source, telemetry_crop=tower.pick,
                        telemetry_zoom=tower.zoom, telemetry_enhance=tower.enhance, telemetry_restore=tower.auto,
                        replay=match.replay_bar.slider, return_live=match.replay_bar.back,
                        recording=match.picture.recording_button, automatic=match.automatic)
        controls.update(picture_fullscreen=tile.fullscreen_button, picture_danmaku=tile.danmaku_button,
                        picture_danmaku_settings=tile.danmaku_settings_button, picture_muted=tile.volume_button,
                        comparison_zoom=comparison.zoom, comparison_close=comparison.close_button)
        return dict(workspace='f1_play', pid=os.getpid(), visible=match.isVisible(), playback=self.playback_state(),
                    linked_clock=self.linked_clock(),
                    controls={name: dict(visible=widget.isVisible(), enabled=widget.isEnabled())
                              for name, widget in controls.items()},
                    mode=tools.mode, trophy=tools.toggle.isChecked(), telemetry_enhance=tower.enhance.isChecked(),
                    telemetry_manual=tower.manual is not None, telemetry_source=tower.source.currentIndex(),
                    telemetry_sources=tower.source.count(), main_slot=match.main.currentIndex(), main_count=match.main.count(),
                    comparison=match.compare.isChecked(), comparison_zoom=comparison.zoom.isChecked(),
                    fullscreen=match.fullscreen_dialog is not None, danmaku=tile.danmaku_button.isChecked(),
                    muted=tile.muted, geometry=geometry, playback_panel=match.settings_panel.isVisible(),
                    comments_panel=match.panel.isVisible(), sender_panel=match.send_console.isVisible(),
                    rows=[dict(audio=row.audible.isChecked(), left=row.channel.left.isChecked(),
                               right=row.channel.right.isChecked(), chat=row.show_chat.isChecked(),
                               assist=row.assist.isChecked(), assist_enabled=row.assist.isEnabled(),
                               assist_visible=row.assist.isVisible(), main=key == match.main.currentData(),
                               actual_position=row.actual_position, comparison_frame=(comparison.cards[key][2].frame_key
                                   if key in comparison.cards else None), independent=key in match.independent_playback)
                          for key, row in match.rows.items()])

    def linked_clock(self):
        match, native = self.viewer, self.viewer.native_picture
        now = monotonic()
        sample = self.presentation if match.running else None
        if sample is not None and sample[0] != match.generation:
            sample = None
        clock, shifts = (sample[2], sample[3]) if sample is not None else (None, {})
        rows = []
        for key, row in match.rows.items():
            target = clock + shifts[key] if key in shifts else None
            decoder = row.decoder
            history = getattr(decoder, 'history', None)
            reader = getattr(decoder, 'pictures', None)
            bounds = None
            if history is not None and history.lock.acquire(blocking=False):
                try:
                    bounds = history.bounds()
                finally:
                    history.lock.release()
            arrival = getattr(decoder, 'last_frame_received', None)
            crops = [dict(frame=crop.frame_key, cache_status=crop.f1_cache_badge.text()
                          if hasattr(crop, 'f1_cache_badge') else '')
                     for crop in match.floating_crops.get(key, {}).values()]
            rows.append(dict(target=target, history_bounds=bounds, arrival_age_s=now-arrival if arrival else None,
                             ahead_s=target-bounds[1] if bounds is not None and target is not None else None,
                             history_origin=getattr(history, 'origin', None), delay=row.delay.value(),
                             reader_active=getattr(reader, 'active', None), reader_bytes=getattr(reader, 'byte_limit', None),
                             actual=row.actual_position, independent=key in match.independent_playback, crops=crops))
        return dict(monotonic_s=now, presentation_clock=clock, age_s=now-sample[1] if sample else None,
                    native_epoch=native.epoch, native_origin=native.origin, native_position=native.position,
                    native_scene=native.scene_time(now) if native.position is not None else None,
                    native_delay=native.delay, buffer_s=match.alignment.buffer_seconds, rows=rows,
                    telemetry_target=self.tools.playback.target,
                    telemetry_frame=self.tools.playback.sample[0] if self.tools.playback.sample else None)

    def dispatch(self, request):
        if not isinstance(request, dict) or not self.available():
            raise ValueError('F1 workspace unavailable')
        command = request.get('command')
        if command in ('picture_state', 'picture_action', 'crop_action'):
            return self.picture.dispatch(request)
        if request == {'command': 'f1_state'}:
            return self.state()
        if request == {'command': 'f1_probe_result'}:
            return dict(self.telemetry_probe.result)
        if request == {'command': 'f1_sample_result'}:
            return dict(self.sample.result)
        if command == 'f1_sample' and set(request) == {'command', 'seconds'}:
            return self.sample.start(request['seconds'])
        tower = self.tools.live_tower
        if command == 'f1_select' and set(request) == {'command', 'control', 'index'}:
            index = request['index']
            if request['control'] == 'row_main':
                rows = tuple(self.viewer.rows.values())
                if type(index) is not int or not 0 <= index < len(rows):
                    raise ValueError('Source unavailable')
                before = next((i for i, row in enumerate(rows) if row.room_id == self.viewer.main.currentData()), -1)
                timing = self.buttons.click(rows[index].main_button) if index != before else None
                return dict(before=before, index=next((i for i, row in enumerate(rows)
                                 if row.room_id == self.viewer.main.currentData()), -1), timing=timing)
            combo = {'telemetry_source': tower.source, 'main': self.viewer.main}[request['control']]
            if type(index) is not int or not 0 <= index < combo.count() or not combo.isVisible() or not combo.isEnabled():
                raise ValueError('Option unavailable')
            if combo.itemData(index) not in self.viewer.rows and not (
                    combo is tower.source and index == 0 and combo.itemData(index) is None):
                raise ValueError('Expected workspace source')
            before = combo.currentIndex()
            started = monotonic()
            if index != before:
                combo.setCurrentIndex(index)
                combo.activated.emit(index)
            return dict(before=before, index=combo.currentIndex(), handler_ms=round((monotonic()-started)*1000, 2))
        if command == 'f1_action':
            action = request.get('action')
            tile, comparison = self.viewer.picture, self.viewer.comparison_panel
            toggles = dict(trophy=self.tools.toggle, automatic=self.viewer.automatic,
                           telemetry_enhance=tower.enhance, comparison_zoom=comparison.zoom,
                           picture_danmaku=tile.danmaku_button, picture_muted=tile.volume_button)
            if action in toggles and set(request) == {'command', 'action', 'enabled'}:
                button = toggles[action]
                if type(request['enabled']) is not bool:
                    raise ValueError('Expected boolean')
                if action.startswith('picture_') and not button.isVisible():
                    tile.set_controls_visible(True)
                before = tile.muted if action == 'picture_muted' else button.isChecked()
                timing = self.buttons.click(button) if request['enabled'] != before else None
                return dict(before=before, checked=tile.muted if action == 'picture_muted' else button.isChecked(), timing=timing)
            if set(request) == {'command', 'action'}:
                if action == 'comparison_close':
                    timing = self.buttons.click(comparison.close_button)
                    return dict(opened=self.viewer.compare.isChecked(), timing=timing)
                if action == 'telemetry_clear_trial':
                    if self.telemetry_probe.trial is None or self.telemetry_probe.trial != (tower.owner, tower.manual):
                        raise ValueError('No matching trial selection')
                    timing = self.buttons.click(tower.auto)
                    self.telemetry_probe.trial = None
                    return dict(cleared=tower.manual is None, timing=timing)
                if action == 'telemetry_restore':
                    saved = tower.manual
                    try:
                        timing = self.buttons.click(tower.auto)
                        cleared = tower.manual is None
                    finally:
                        if saved is not None:
                            tower.manual = saved
                            tower.auto.setEnabled(True)
                            tower.refresh_mode()
                    return dict(cleared=cleared, restored=tower.manual == saved, timing=timing)
                if action == 'telemetry_apply_trial' and tower.manual is not None:
                    raise ValueError('Manual selection already in use')
                if action == 'picture_fullscreen' and (self.viewer.fullscreen_dialog is not None or not self.viewer.rows):
                    raise ValueError('Fullscreen probe unavailable')
                control = {'telemetry_menu': tower.source, 'telemetry_crop': tower.pick, 'telemetry_apply_trial': tower.pick,
                           'picture_fullscreen': tile.fullscreen_button, 'picture_danmaku_settings': tile.danmaku_settings_button,
                           'telemetry_zoom': tower.zoom}.get(action)
                if control is not None and action.startswith('picture_') and not control.isVisible():
                    tile.set_controls_visible(True)
                if control is not None and control.isVisible() and control.isEnabled():
                    return self.telemetry_probe.start(action, control)
        if command == 'probe_panel' and request.get('action') == 'clock':
            self.panels.panels = dict(self.panels.panels, clock='NativeClockDialog' if self.viewer.native_main else 'ClockDialog')
        if (command in ('inventory', 'buttons', 'sources', 'crops', 'comparison', 'console', 'independent',
                        'row_toggle', 'pause_picture', 'panel_result', 'finish_panel')
                or command == 'probe_panel' and request.get('action') in ('pip', 'pip_volume', 'region', 'clock', 'plugin_settings')):
            return super().dispatch(request)
        if command == 'sound_calibration' and request.get('action') == 'state':
            result = super().dispatch(request)
            return {key: value for key, value in result.items() if key != 'text'}
        raise ValueError('Unknown F1 diagnostic command')
