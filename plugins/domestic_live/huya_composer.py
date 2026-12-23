"""Huya text and account feedback."""
from .interaction_composer import TextComposer
from .interaction_input import SendDetailsDialog


class HuyaComposer(TextComposer):
    label = "虎牙"

    def set_room(self, room):
        super().set_room(room)
        supported = room.get("platform") == "huya"
        try:
            self.owner.platform.normalize(room.get("room_id", ""))
        except ValueError:
            supported = False
        self.setVisible(supported)

    def feedback(self, message, *, login_required=False):
        room = dict(self.room)
        action = (lambda: self.owner.context.request_login("huya", reauthenticate=True)) if login_required else lambda: self.show_failure_details(message)
        self.owner.context.notify(f"【{room.get('uname') or '虎牙'}（{room.get('room_id', '')}）】{message}",
            rooms=(room,), kind="warning" if login_required else "info", on_click=action)
        self.edit.setToolTip(message)

    def show_failure_details(self, message):
        dialog = SendDetailsDialog(dict(self.room), message, self)
        dialog.exec()

    def send_text(self):
        from .huya_interaction import HuyaAPI
        text = self.edit.text().strip()
        if not text:
            return
        key = self.snapshot()
        client = HuyaAPI(self.owner.platform, self.owner.platform._playback_cookies())
        self.start("text", lambda cancelled, progress: client.send_text(key[0], text, cancelled, progress=progress), key=key)
