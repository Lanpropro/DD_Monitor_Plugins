"""Worker cancellation and the per-platform owner of tile controls."""
import threading
import time
import weakref

import requests
from PySide6.QtCore import Qt, QThread, Signal
from ddm import plugins as api
from .interaction_models import InteractionError


class Request(QThread):
    result = Signal(object, object, object)
    phase = Signal(object, str)

    def __init__(self, key, operation):
        super().__init__()
        self.key, self.operation = key, operation
        self.cancelled = threading.Event()
        self.started_at = time.monotonic()

    def run(self):
        try:
            value = self.operation(self.cancelled.is_set, lambda stage: self.phase.emit(self, stage))
        except Exception as error:
            room = self.key[-1] if isinstance(self.key, tuple) and self.key and isinstance(self.key[-1], dict) else {}
            platform = {"douyu": "斗鱼", "huya": "虎牙", "douyin": "抖音"}.get(room.get("platform"), "斗鱼")
            value = error if isinstance(error, InteractionError) else InteractionError(
                f"{platform}网络请求失败，请稍后重试" if isinstance(error, requests.RequestException)
                else f"{platform}互动请求失败，请刷新后重试")
        self.result.emit(self, self.key, value)

class PlatformInteraction:
    def __init__(self, context, platform, *, composer_class, control_id):
        self.context, self.platform = context, platform
        self.composer_class = composer_class
        self.controls = weakref.WeakSet()
        self.requests = set()
        self.sending = False
        context.register_tile_control(control_id, self.make_control, priority=100)

    def make_control(self, context):
        class Control(api.TileControl):
            def set_room(self, room):
                self.widget.set_room(room)
                context.invalidate_layout()

            def interaction_active(self):
                return self.widget.interaction_active()

            def focus_input(self):
                if not self.widget.isVisible() or not self.widget.isEnabled():
                    return False
                self.widget.edit.setFocus(Qt.ShortcutFocusReason)
                return True

            def shutdown(self):
                self.widget.shutdown()

        widget = self.composer_class(self, context.parent)
        self.controls.add(widget)
        return Control(widget, minimum_width=90, preferred_width=240)

    def retire(self, request):
        request.wait()
        self.requests.discard(request)
        request.deleteLater()

    def shutdown(self):
        for widget in tuple(self.controls):
            widget.shutdown()
        for request in tuple(self.requests):
            request.cancelled.set()
        for request in tuple(self.requests):
            request.wait()
        self.requests.clear()
