"""Install the live-recording marker in the host's managed tile controls."""
from collections import defaultdict
import time
from weakref import WeakSet

from ddm.plugins import TileControl
from ddm.room_artwork import room_platform

from .home_review import ReviewToolButton


LABEL = '添加切片录制标记'


def room_key(room):
    room_id = str(room.get('room_id') or '')
    return (room.get('platform') or room_platform(room), room_id) if room_id else None


class LiveMarkerControls:
    def __init__(self, notify, enabled=False):
        self.notify = notify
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
        sessions[0].add_live_marker(timestamp)
        self.notify('已添加切片录制标记')


class LiveMarkerControl(TileControl):
    def __init__(self, context, controller):
        button = ReviewToolButton(LABEL, 'pin')
        button.setProperty('ddcutLiveMarker', True)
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
        if self.room is not None:
            self.controller.mark(self.room)

    def shutdown(self):
        self.controller.controls.discard(self)
