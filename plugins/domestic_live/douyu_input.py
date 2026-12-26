"""Douyu text, receipt relay and gift coordination."""
from .interaction_composer import TextComposer
from .douyu_gift_models import GiftPanel, room_number
from .douyu_gifts import GiftButton, GiftPopup
from .interaction_models import InteractionError


class DouyuComposer(TextComposer):
    label = "斗鱼"

    def __init__(self, owner, parent=None):
        from .douyu_danmaku import relay_for
        self.chat_relay = relay_for(owner.platform)
        self.popup = None
        super().__init__(owner, parent)
        self.gifts = GiftButton()
        self.gifts.setToolTip("选择斗鱼礼物并确认赠送")
        self.gifts.clicked.connect(self.open_gifts)
        self.layout().insertWidget(1, self.gifts)

    def room_changing(self):
        if self.popup:
            self.popup.hide()
            self.popup.set_panel(GiftPanel((), ()))

    def set_room(self, room):
        super().set_room(room)
        supported = room.get("platform") == "douyu"
        try:
            room_number(room.get("room_id"))
        except InteractionError:
            supported = False
        self.setVisible(supported)

    def feedback(self, message, *, login_required=False):
        room = dict(self.room)
        action = None
        if login_required:
            action = lambda: self.owner.context.request_login("douyu", reauthenticate=True)
        self.owner.context.notify(f"【{room.get('uname') or '斗鱼'}（{room.get('room_id', '')}）】{message}",
                                  rooms=(room,), kind="warning" if login_required else "info", on_click=action)
        self.edit.setToolTip(message)
        if self.popup:
            self.popup.status.setText(message)

    def request_started(self, kind):
        self.gifts.setEnabled(False)
        if self.popup:
            self.popup.send.setEnabled(False)
            self.popup.spinner.set_busy(kind in ("catalog", "wallet"))
            if kind == "catalog":
                self.popup.wallet = None
                self.popup.wallet_label.setText("余额：读取中…")

    def request_finished(self):
        self.gifts.setEnabled(True)
        if self.popup:
            self.popup.spinner.set_busy(False)

    def handle_result(self, request, info, value):
        kind = info[1]
        if kind == "wallet":
            if self.popup:
                self.popup.set_wallet(None, str(value)) if isinstance(value, Exception) else self.popup.set_wallet(value)
        elif isinstance(value, Exception):
            super().handle_result(request, info, value)
            if kind == "catalog" and self.popup:
                self.popup.wallet_label.setText("余额：未知")
        elif kind == "catalog":
            self.popup.set_panel(value)
        elif kind == "gift":
            self.edit.setToolTip("")
            if self.popup:
                self.popup.status.setText("礼物已赠送")
        else:
            super().handle_result(request, info, value)
        if self.popup:
            self.popup.update_total()
            if kind == "gift" and not isinstance(value, Exception) and self.popup.isVisible():
                self.refresh_wallet()

    def text_completed(self, request, info, value):
        from .interaction_models import ChatReceipt
        key, _, draft, _ = info
        if isinstance(value, ChatReceipt) and self.chat_relay is not None:
            self.chat_relay.confirmed.emit(key[0], value)
        if self.edit.text() == draft:
            self.edit.clear()

    def send_text(self):
        text = self.edit.text().strip()
        if not text:
            return
        key = self.snapshot()
        from .douyu_interaction import DouyuAPI
        client = DouyuAPI(self.owner.platform._playback_cookies())
        self.start("text", lambda cancelled, progress: client.send_text(key[0], text, cancelled, progress=progress), key=key)

    def open_gifts(self):
        if self.popup is None:
            self.popup = GiftPopup(self)
        self.popup.open_at(self.gifts)
        self.load_gifts()

    def load_gifts(self):
        key = self.snapshot()
        from .douyu_interaction import DouyuAPI
        client = DouyuAPI(self.owner.platform._playback_cookies())
        self.start("catalog", lambda cancelled, progress: client.gift_panel(key[0], cancelled), key=key)

    def refresh_wallet(self):
        key = self.snapshot()
        from .douyu_interaction import DouyuAPI
        client = DouyuAPI(self.owner.platform._playback_cookies())
        self.start("wallet", lambda cancelled, progress: client.wallet(key[0], cancelled), key=key)

    def send_gift(self, gift, count, key):
        if key != self.snapshot():
            return
        from .douyu_interaction import DouyuAPI
        client = DouyuAPI(self.owner.platform._playback_cookies())
        self.start("gift", lambda cancelled, progress: client.send_gift(key[0], gift, count, cancelled), key=key)

    def interaction_active(self):
        return self.edit.hasFocus() or bool(self.popup and self.popup.isVisible())

    def hideEvent(self, event):
        if self.popup:
            self.popup.hide()
        super().hideEvent(event)

    def shutdown(self):
        super().shutdown()
        if self.popup:
            self.popup.shutdown()
            self.popup = None
