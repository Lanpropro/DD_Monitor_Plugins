"""Install the live-recording marker in the host's managed tile controls."""
from collections import defaultdict
import time
from weakref import WeakSet

from PySide6.QtCore import QByteArray, QPoint, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QToolTip

from ddm.playback_controls import TileButton
from ddm.plugins import TileControl
from ddm.room_artwork import room_platform
from ddm.sidebar_navigation import PATHS

from .shortcut_bindings import sequence


LABEL = '添加切片录制标记'


def room_key(room):
    room_id = str(room.get('room_id') or '')
    return (room.get('platform') or room_platform(room), room_id) if room_id else None


class LiveMarkerControls:
    def __init__(self, preferences, enabled=False):
        self.preferences = preferences
        self.enabled = enabled
        self.controls = WeakSet()
        self.sessions = WeakSet()
        self.completed = []

    def make_control(self, context):
        control = LiveMarkerControl(context, self)
        self.controls.add(control)
        return control

    def sync(self):
        sessions = defaultdict(list)
        if self.enabled and self.controls:
            for session in self.sessions:
                key = room_key(session.room)
                if key is not None and session.can_add_live_marker():
                    sessions[key].append(session)
        for control in tuple(self.controls):
            available = sessions.get(control.room, ())
            control.show_button(len(available) == 1)

    def mark(self, room):
        if not self.enabled:
            return
        timestamp = time.time()
        sessions = [session for session in self.sessions
                    if room_key(session.room) == room and session.can_add_live_marker()]
        if len(sessions) != 1:
            self.sync()
            return
        return sessions[0].add_live_marker(timestamp)


class LiveMarkerButton(TileButton):
    def __init__(self):
        super().__init__()
        self.setObjectName('TileCtrl')
        self.setProperty('tileButton', True)
        self.setProperty('ddcutLiveMarker', True)
        self.setFixedSize(26, 26)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(LABEL)
        self.setToolTip(LABEL)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        self._scale_press(painter)
        center = QRectF(self.rect()).center()
        color = self.icon_color() if hasattr(TileButton, 'icon_color') else self.palette().buttonText().color()
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
               f'{PATHS["pin"]}</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(center.x() - 9, center.y() - 9, 18, 18))

    def show_feedback(self, number):
        anchor = self.mapToGlobal(QPoint(self.width() // 2, -32))
        QToolTip.showText(anchor, f'已添加标记 {number}', self, self.rect(), 1200)


class LiveMarkerControl(TileControl):
    placement = 'before_recording'

    def __init__(self, context, controller):
        button = LiveMarkerButton()
        button.hide()
        super().__init__(button, minimum_width=button.width(), preferred_width=button.width())
        self.context = context
        self.controller = controller
        self.room = room_key(context.room)
        button.clicked.connect(self.mark)

    def set_room(self, room):
        self.room = room_key(room)
        self.controller.sync()

    def show_button(self, visible):
        if self.widget.isHidden() == visible:
            self.widget.setVisible(visible)
            self.context.invalidate_layout()

    def mark(self):
        if self.room is None:
            return
        number = self.controller.mark(self.room)
        if number is not None:
            self.widget.show_feedback(number)

    def shortcut_sequence(self):
        return sequence(self.controller.preferences, 'live_mark')

    def activate_shortcut(self):
        self.widget.click()

    def shutdown(self):
        self.controller.controls.discard(self)
