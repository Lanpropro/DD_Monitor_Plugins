"""Bounded on-demand observations of the real preview players and timeline gestures."""
from math import ceil, isfinite
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .project_timeline import HEADER_WIDTH, RULER_HEIGHT


FRAME_TIMECODE = 'video-frame-info/estimated-smpte-timecode'
PROPERTIES = ('time-pos', 'estimated-frame-number', FRAME_TIMECODE, 'container-fps', 'pause', 'seeking',
              'paused-for-cache', 'demuxer-cache-duration', 'frame-drop-count', 'decoder-frame-drop-count')
DRAG_MOVES = 20


class PlayerObservations:
    """Callbacks run on python-mpv's event thread. Only copy scalar data there."""
    def __init__(self, core):
        self.core = core
        self.values = {}
        self.restart_at = None
        if core is not None:
            for name in PROPERTIES:
                core.observe_property(name, self.observed)
            core.register_event_callback(self.event)

    def observed(self, name, value):
        if (value is None or (type(value) in (float, int, bool) and isfinite(value)) or
                (name == FRAME_TIMECODE and isinstance(value, str))):
            self.values[name] = value

    def event(self, event):
        # MPV_EVENT_PLAYBACK_RESTART follows seeks and initial buffering.
        if event.event_id.value == 21:
            self.restart_at = monotonic()

    def close(self):
        core, self.core = self.core, None
        if core is not None:
            core.unregister_event_callback(self.event)
            # terminate() clears the handle and destroys this player's event connection.
            if core.handle is not None:
                for name in PROPERTIES:
                    core.unobserve_property(name, self.observed)


def ruler(timeline, page):
    if page == 'review':
        track = timeline.track()
        left, right = track.left(), min(track.right(), timeline.x_for(timeline.duration))
        y = timeline.heat_track().top() / 2
    else:
        rect = timeline.visible_window()
        left, right = rect.left() + HEADER_WIDTH, min(rect.right(), timeline.x(timeline.length))
        y = rect.top() + RULER_HEIGHT / 2
    if right - left < 8:
        raise ValueError('no-visible-media-on-ruler')
    return QPointF(left + .2 * (right-left), y), QPointF(left + .7 * (right-left), y)


class PreviewPerformance(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.tick)
        self.capture_id = None
        self.report = None

    def start(self, view, page, seconds, drag):
        if type(seconds) is not int or not 2 <= seconds <= 30 or type(drag) is not bool:
            raise ValueError('invalid-performance-options')
        if self.timer.isActive():
            raise ValueError('performance-capture-active')
        if page == 'review' and view.current and view.preview.core:
            timeline, source = view.timeline, view.current
        elif page == 'editor' and view.project_editor.runtime and view.project_editor.timeline.length > 0:
            timeline, source = view.project_editor.timeline, view.project_editor.document
        else:
            raise ValueError('preview-player-unavailable')
        endpoints = ruler(timeline, page) if drag else None
        self.view, self.page, self.timeline, self.source = view, page, timeline, source
        self.endpoints, self.drag_step = endpoints, 0
        self.capture_id, self.report = uuid4().hex, None
        self.samples, self.gaps = [], []
        self.seconds = seconds
        self.began = self.last = monotonic()
        self.player = PlayerObservations(None)
        self.last_sample = self.began - 1
        self.release = None
        self.target = None
        self.drag_result = {'moves': 0, 'released_ms': None, 'target_s': None,
                            'target_overlay_submitted_ms_after_release': None,
                            'target_overlay_ready_before_release': None,
                            'playback_restart_ms_after_release': None} if drag else None
        self.previous_signature = self.previous_buffer = None
        self.composed = self.submitted = 0
        self.presented_stamp = None
        if page == 'editor':
            runtime = view.project_editor.runtime
            self.previous_signature, self.previous_buffer = runtime.frame_signature, runtime.buffer
        self.timer.start()
        return {'capture_id': self.capture_id}

    def result(self, capture_id):
        if not self.capture_id or capture_id != self.capture_id:
            raise ValueError('unknown-performance-capture')
        return self.report or {'status': 'running'}

    def tick(self):
        now = monotonic()
        self.gaps.append((now - self.last) * 1000)
        self.last = now
        view = self.view
        if not isValid(view) or not view.isVisible() or not self.timeline.isVisible():
            self.stop('preview-closed')
            return
        editor = view.project_editor
        runtime = editor.runtime if self.page == 'editor' else None
        if ((self.page == 'review' and view.current is not self.source) or
                (self.page == 'editor' and (runtime is None or editor.document is not self.source))):
            self.stop('preview-changed')
            return
        if self.endpoints and (QApplication.activeModalWidget() or QApplication.activePopupWidget()):
            self.stop('overlay-opened')
            return
        if runtime:
            sig, buffer = runtime.frame_signature, runtime.buffer
            if sig is not None and sig is not self.previous_signature:
                self.composed += 1
            if buffer is not None and buffer is not self.previous_buffer and sig is not None:
                self.submitted += 1
                if runtime.frame_ready:
                    self.presented_stamp = sig[1]
                    fps = runtime.project['render']['fps']
                    if (self.release is not None and abs(sig[1] - self.target) <= max(.001, 1 / fps)
                            and self.drag_result['target_overlay_submitted_ms_after_release'] is None):
                        self.drag_result['target_overlay_submitted_ms_after_release'] = round((now-self.release)*1000, 2)
            self.previous_signature, self.previous_buffer = sig, buffer
        if self.release is not None and self.player.restart_at is not None and self.player.restart_at >= self.release:
            if self.drag_result['playback_restart_ms_after_release'] is None:
                self.drag_result['playback_restart_ms_after_release'] = round((self.player.restart_at-self.release)*1000, 2)
        if now - self.last_sample >= .2:
            self.last_sample = now
            if runtime:
                position = self.timeline.position
                key = next((runtime.main_source_keys.get(item['id']) if main else runtime.layer_source_keys.get(item['id'])
                            for item, start, end, _, main in reversed(self.timeline.blocks)
                            if (main or item.get('kind') == 'video') and start <= position < end), None)
                core = getattr(runtime.sources.get(key), 'core', None)
            else:
                core = view.preview.core
            if core is not self.player.core:
                self.player.close()
                self.player = PlayerObservations(core)
            sample = {'ms': round((now-self.began)*1000), 'ui_position_s': self.timeline.position,
                      'mpv': self.player.values.copy()}
            if runtime:
                sample.update(ready=runtime.ready, frame_ready=runtime.frame_ready, want_play=runtime.want_play,
                              composed=self.composed, overlay_submitted=self.submitted,
                              last_ready_overlay_s=self.presented_stamp)
            self.samples.append(sample)
        if now - self.began >= self.seconds:
            self.stop('complete')
        elif self.endpoints and now - self.began >= .3 and self.release is None:
            self.drag(now)

    def drag(self, now):
        start, end = self.endpoints
        step = self.drag_step
        point = start + (end-start) * (min(step, DRAG_MOVES) / DRAG_MOVES)
        kind = QEvent.MouseButtonPress if step == 0 else QEvent.MouseMove
        if step == DRAG_MOVES + 1:
            kind = QEvent.MouseButtonRelease
            self.release = now
            self.target = (self.timeline.seconds_at(end.x()) if self.page == 'review'
                           else self.timeline.seconds(end.x()))
            self.drag_result.update(target_s=self.target, released_ms=round((now-self.began)*1000),
                                    ready_overlay_before_release_s=self.presented_stamp)
            if self.page == 'editor' and self.presented_stamp is not None:
                fps = self.view.project_editor.runtime.project['render']['fps']
                self.drag_result['target_overlay_ready_before_release'] = abs(self.target-self.presented_stamp) <= 1 / fps
        elif step:
            self.drag_result['moves'] += 1
        event = QMouseEvent(kind, point, self.timeline.mapToGlobal(point),
                            Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
                            Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton, Qt.NoModifier)
        self.drag_step += 1
        QApplication.sendEvent(self.timeline, event)

    def stop(self, status):
        if not self.timer.isActive():
            return
        self.timer.stop()
        self.player.close()
        if self.endpoints and self.drag_step and self.release is None and isValid(self.timeline):
            if self.page == 'review':
                self.timeline.dragging = None
            else:
                self.timeline.scrubbing = False
        ordered = sorted(self.gaps)
        self.report = {'status': status, 'page': self.page, 'elapsed_ms': round((monotonic()-self.began)*1000),
                       'heartbeat': {'count': len(ordered), 'max_ms': round(max(ordered, default=0), 2),
                                     'p95_ms': round(ordered[ceil(.95*len(ordered))-1], 2) if ordered else None,
                                     'stalls_50ms': sum(gap >= 50 for gap in ordered)},
                       'samples': self.samples, 'drag': self.drag_result}
        self.previous_buffer = self.previous_signature = self.source = self.view = self.timeline = None
