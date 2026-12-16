"""Exercise picture controls on the opt-in F1 diagnostic workspace."""
from math import isfinite
from importlib import import_module
from time import perf_counter

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QDialogButtonBox


def send_drag_event(widget, kind, point):
    moving = kind == QEvent.MouseMove
    released = kind == QEvent.MouseButtonRelease
    event = QMouseEvent(kind, point, widget.mapToGlobal(point),
                        Qt.NoButton if moving else Qt.LeftButton,
                        Qt.NoButton if released else Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


class PictureDiagnostics:
    def __init__(self, bridge):
        self.viewer = bridge.viewer
        self.click = bridge.buttons.click
        self.native_replay = bridge.tools.native_replay
        self.alignment = bridge.tools.native_alignment
        package = type(self.viewer).__module__.rsplit('.', 1)[0]
        self.selections = import_module(f'{package}.floating_control').CropSelections

    def state(self):
        view = self.viewer
        sources = []
        for row in view.rows.values():
            crops = view.floating_crops.get(row.room_id, {})
            sources.append(dict(main=view.main.currentData() == row.room_id,
                                native=row is view.native_main, delay=row.delay.value(),
                                paused=row.paused, volume=row.volume.value(),
                                clock_enabled=row.clock_button.isEnabled(),
                                crop_editor=row.crop_editor is not None,
                                crops=[dict(slot=i, geometry=c.geometry().getRect(),
                                            frame=c.frame_key) for i, c in crops.items()]))
        return dict(sources=sources, info=view.stream_info_dialog is not None,
                    recording_enabled=view.picture.recording_button.isEnabled(),
                    automatic_enabled=view.automatic.isEnabled(), alignment=self.alignment.diagnostics(),
                    native_replay=self.native_replay.state(), replay_active=view.replay.active,
                    replay_enabled=view.replay_bar.slider.isEnabled())

    def dispatch(self, request):
        if request == {'command': 'picture_state'}:
            return self.state()
        command = request['command']
        field = {'picture_action': 'value', 'crop_action': 'slot'}[command]
        if request.keys() != {'command', 'source', 'action', field}:
            raise ValueError('Unexpected picture request')
        source = request['source']
        if type(source) is not int or not 0 <= source < len(self.viewer.rows):
            raise ValueError('Unknown source')
        row = tuple(self.viewer.rows.values())[source]
        start = perf_counter()
        observation = {}
        if command == 'picture_action':
            observation = self.change_picture(request['action'], row, request['value']) or {}
        else:
            self.change_crop(request['action'], row, request['slot'])
        elapsed = round((perf_counter() - start) * 1000, 3)
        return dict(action=request['action'], dispatch_ms=elapsed, **observation, **self.state())

    def change_picture(self, action, row, value):
        view = self.viewer
        if type(value) not in (float, int) or not isfinite(value):
            raise ValueError('Invalid picture value')
        if action == 'select_main':
            view.main.setCurrentIndex(view.main.findData(row.room_id))
        elif action in ('delay', 'volume'):
            control = row.volume if action == 'volume' else row.delay
            if not control.isEnabled() or not control.minimum() <= value <= control.maximum():
                raise ValueError('Source control unavailable or value out of range')
            if action == 'volume' and not float(value).is_integer():
                raise ValueError('Volume needs an integer')
            control.setValue(int(value) if action == 'volume' else value)
        elif action == 'info':
            view.picture.streamInfoRequested.emit()
        elif action == 'reload' and row is view.rows.get(view.main.currentData()) and view.running:
            view.picture.set_controls_visible(True)
            self.click(view.picture.reload_button)
        elif action == 'replay_back' and row is view.native_main:
            slider = view.replay_bar.slider
            target = slider.maximum() - round(value * 1000)
            if not slider.isEnabled() or value <= .2 or target < slider.minimum():
                raise ValueError('Requested position is outside the replay window')
            slider.setSliderDown(True)
            slider.setValue(target)
            slider.setSliderDown(False)
        elif action == 'drag_replay' and row is view.native_main:
            view.picture.set_controls_visible(True)
            bar = view.replay_bar
            slider = bar.slider
            if not slider.isEnabled() or slider.width() < 10 or not .2 < value <= slider.maximum() / 1000:
                raise ValueError('Requested position is outside the replay window')
            x = (slider.width() - 1) * (1 - value * 1000 / slider.maximum())
            point = QPointF(x, slider.height() / 2)
            start = point + QPointF(5 if x < slider.width() / 2 else -5, 0)
            send_drag_event(slider, QEvent.MouseButtonPress, start)
            try:
                send_drag_event(slider, QEvent.MouseMove, point)
                preview = self.native_replay.preview.state()
            finally:
                send_drag_event(slider, QEvent.MouseButtonRelease, point)
            return dict(preview=preview)
        elif action == 'return_live' and row is view.native_main and view.replay_bar.back.isEnabled():
            view.picture.set_controls_visible(True)
            self.click(view.replay_bar.back)
        elif action == 'clock_open' and view.native_main is not None and self.alignment.dialog is None:
            self.click(row.clock_button)
        elif action == 'clock_close' and self.alignment.dialog is not None:
            self.alignment.dialog.reject()
        elif action == 'info_close' and view.stream_info_dialog is not None:
            view.stream_info_dialog.close()
        else:
            raise ValueError('Picture action unavailable')

    def change_crop(self, action, row, slot):
        if type(slot) is not int or not 0 <= slot < 16:
            raise ValueError('Invalid crop slot')
        crops = self.viewer.floating_crops.get(row.room_id, {})
        if action == 'open':
            self.click(row.floating_button)
            return
        if action in ('edit', 'close'):
            crop = crops.get(slot)
            if crop is None or not crop.isVisible():
                raise ValueError('Crop unavailable')
            point = QPointF((crop.adjust_rect() if action == 'edit' else crop.close_rect()).center())
            send_drag_event(crop, QEvent.MouseButtonPress, point)
            if action == 'edit':
                send_drag_event(crop, QEvent.MouseButtonRelease, point)
            return
        dialog = row.crop_editor
        if dialog is None or not dialog.isVisible():
            raise ValueError('Crop editor unavailable')
        if action in ('apply', 'cancel'):
            buttons = dialog.findChild(QDialogButtonBox)
            self.click(buttons.button(QDialogButtonBox.Ok if action == 'apply' else QDialogButtonBox.Cancel))
            return
        picker = dialog.findChild(self.selections)
        if action == 'add':
            self.click(picker.add_button)
        elif action == 'draw':
            if slot != picker.active:
                self.click(picker.buttons[slot])
            canvas = picker.canvas
            rect = canvas.image_rect
            if rect.isEmpty():
                raise ValueError('A visible frame is required')
            if canvas.selection_ready:
                # Move an existing selection toward the side with more space.
                start = QPointF(canvas.selection_rect().center())
                dx = .08 if canvas.crop.center().x() < .5 else -.08
                end = start + QPointF(rect.width() * dx, 0)
            else:
                x = rect.x() + rect.width() * (.1 if slot % 2 == 0 else .55)
                start = QPointF(x, rect.y() + rect.height() * .12)
                end = start + QPointF(rect.width() * .3, rect.height() * .55)
            send_drag_event(canvas, QEvent.MouseButtonPress, start)
            send_drag_event(canvas, QEvent.MouseMove, end)
            send_drag_event(canvas, QEvent.MouseButtonRelease, end)
            if not canvas.selection_ready:
                raise ValueError('Canvas did not accept the selection')
        elif action == 'layout':
            if not picker.arrangement_toggle.isChecked():
                self.click(picker.arrangement_toggle)
            self.click(picker.arrangements.buttons[16])
        else:
            raise ValueError('Unknown crop action')
