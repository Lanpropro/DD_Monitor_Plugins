"""Douyin preload, emoticons, website review and explicit submission."""
from PySide6.QtCore import QEvent, Qt, QTimer
from .interaction_composer import TextComposer
from .interaction_input import SendDetailsDialog, style_button


class DouyinComposer(TextComposer):
    label = "抖音"

    def __init__(self, owner, parent=None):
        self.emote_popup = self.emote_button = None
        super().__init__(owner, parent)
        self.edit.setMaxLength(50)
        from .douyin_emoticons import EmoticonButton
        self.emote_button = EmoticonButton()
        style_button(self.emote_button, diameter=24)
        self.emote_button.setAccessibleName("选择抖音表情")
        self.emote_button.setToolTip("插入抖音表情，可连续选择")
        self.emote_button.setFocusPolicy(Qt.TabFocus)
        self.emote_button.clicked.connect(self.toggle_emoticons)
        self.layout().insertWidget(1, self.emote_button)
        self.browser_chat = None
        self._site_review = None
        self._preload_source = None
        self._preload_timer = QTimer(self)
        self._preload_timer.setSingleShot(True)
        self._preload_timer.timeout.connect(self._preload)
        self.edit.textEdited.connect(self._draft_edited)
        self.edit.installEventFilter(self)

    def toggle_emoticons(self):
        if self.closing or self.pending is not None:
            return
        if self.emote_popup is None:
            from .douyin_emoticons import EmoticonPopup
            self.emote_popup = EmoticonPopup(self)
        if self.emote_popup.isVisible():
            self.emote_popup.hide()
        else:
            self.emote_popup.open_at(self.emote_button)

    def update_controls(self):
        super().update_controls()
        if self.emote_button is not None:
            self.emote_button.setEnabled(self.pending is None)

    def interaction_active(self):
        return super().interaction_active() or bool(self.emote_popup and self.emote_popup.isVisible())

    def hideEvent(self, event):
        if self.emote_popup:
            self.emote_popup.hide()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.edit and not self.closing and self.pending is None:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                # A focus change alone never opens a page. Blur or a room switch cancels this timer.
                self._preload_source = 'click'
                self._preload_timer.start(0)
            elif event.type() == QEvent.FocusOut and self._preload_source and not self.edit.text().strip():
                self._discard_idle()
        return super().eventFilter(watched, event)

    def _browser(self):
        if self.browser_chat is None:
            from .douyin_browser import BrowserChat
            bridge = BrowserChat(self.owner.platform, self.owner.context, self)
            bridge.seen_on_site.connect(self._confirm_seen_on_site)
            self.browser_chat = bridge
        return self.browser_chat

    def _discard_idle(self):
        self._preload_source = None
        self._preload_timer.stop()
        self._preload_timer.setInterval(0)
        discard = getattr(self.browser_chat, 'discard_idle', None)
        if discard is not None:
            discard()

    def _draft_edited(self, text):
        if self.closing or self.pending is not None or self.room.get('platform') != 'douyin':
            return
        if not text.strip():
            self._discard_idle()
        elif not self._preload_timer.isActive():
            # Defer the first load to the event loop, then coalesce idle refreshes.
            self._preload_source = 'typing'
            self._preload_timer.start()

    def _preload(self, request=None):
        room_id = self.room.get('room_id')
        if self.closing or self.pending is not request or self.room.get('platform') != 'douyin' or not room_id:
            return
        if request is not None:
            self._preload_source = 'send'
        if self._preload_source == 'click':
            if not self.edit.hasFocus():
                return
        elif not self.edit.isModified() or not self.edit.text().strip():
            return
        if ((request is None and self.owner.sending)
                or (request is not None and request.cancelled.is_set())):
            return
        log = getattr(self.owner.context, 'log', None)
        try:
            opened = self._browser().preload(room_id)
        except Exception as error:
            # Warming the page is optional. The send button can still open it on demand.
            self._discard_idle()
            if callable(log):
                log(f'[douyin互动] 阶段=preload_failed 错误={type(error).__name__}')
        else:
            if opened is True and callable(log):
                log(f'[douyin互动] 阶段=preload_{self._preload_source}')
        self._preload_timer.setInterval(350)

    def set_room(self, room):
        if room.get('room_id') != self.room.get('room_id'):
            self._site_review = None
            self._discard_idle()
            if self.emote_popup:
                self.emote_popup.hide()
        super().set_room(room)
        self.setVisible(room.get("platform") == "douyin")

    def feedback(self, message, *, login_required=False):
        room = dict(self.room)
        if login_required:
            def action():
                if self.browser_chat is not None:
                    self.browser_chat.reauthenticate()
                else:
                    self.owner.context.request_login("douyin", reauthenticate=True)
        else:
            def action():
                if self.browser_chat is None or not self.browser_chat.show_review(room.get('room_id')):
                    SendDetailsDialog(room, message, self).exec()
        self.owner.context.notify(f"【{room.get('uname') or '抖音'}（{room.get('room_id', '')}）】{message}",
            rooms=(room,), kind="warning" if login_required else "info", on_click=action)
        self.edit.setToolTip(message)

    def completed(self, request, info, value):
        from .douyin_interaction import DeliveryUnconfirmed, PreparationUnavailable
        current = self.pending is request
        if current and isinstance(value, DeliveryUnconfirmed):
            self._site_review = (request.cancelled.is_set, info[0][0], info[2])
        succeeded = super().completed(request, info, value)
        if current and not self.closing and (not succeeded or request.cancelled.is_set()):
            # False means a failed request for this identity. None means the room/account changed.
            if (succeeded is False and isinstance(value, PreparationUnavailable) and not request.cancelled.is_set()
                    and self.edit.isModified() and self.edit.text() == info[2] and self.browser_chat is not None
                    and self.browser_chat.has_unused_preload()):
                return  # Keep the existing timeout. Only an explicit retry may submit the draft.
            self._discard_idle()

    def text_completed(self, request, info, value):
        from .douyin_interaction import OfficialAcceptance
        # The same room and draft may already belong to a new visit.
        if request.cancelled.is_set():
            return
        super().text_completed(request, info, value)
        if isinstance(value, OfficialAcceptance):
            self._site_review = None
            platform = self.owner.platform
            if platform.normalize(info[0][0]) == value.room_id:
                images = self.emote_popup.emoticons if self.emote_popup else None
                platform._chat_delivery.echo_accepted(value, images)

    def _confirm_seen_on_site(self, cancelled):
        if self._site_review is None:
            return
        expected, room_id, draft = self._site_review
        if expected != cancelled:
            return
        self._site_review = None
        if self.closing or cancelled() or room_id != self.room.get('room_id'):
            return
        if self.edit.text() == draft:
            self.edit.clear()
        room = dict(self.room)
        message = '已记录你在抖音官网看到这条弹幕。监控室尚未确认收到直播间广播。'
        self.edit.setToolTip(message)
        self.owner.context.notify(f"【{room.get('uname') or '抖音'}（{room_id}）】{message}",
                                  rooms=(room,), kind='info')

    def send_text(self):
        text = self.edit.text().strip()
        if not text:
            return
        if self.emote_popup:
            self.emote_popup.hide()
        self._preload_timer.stop()
        try:
            from .douyin_interaction import DouyinAPI, DeliveryUnconfirmed
            bridge = self._browser()
        except (ImportError, OSError) as error:
            self.owner.context.log(f'[douyin互动] 阶段=prepare_failed 错误={type(error).__name__}')
            self.feedback('抖音弹幕发送组件无法加载，请重新安装抖音直播插件后重试。')
            return
        key = self.snapshot()
        platform = self.owner.platform
        cookies = platform._playback_cookies()
        def send(cancelled, progress):
            def transport(room, params, is_cancelled):
                return bridge.request(room, params, is_cancelled, on_submit=lambda: progress('wait_web_broadcast'))

            client = DouyinAPI(platform, cookies, transport=transport)
            unconfirmed = False
            try:
                return client.send_text(key[0], text, cancelled, progress=progress)
            except DeliveryUnconfirmed:
                unconfirmed = True
                raise
            finally:
                bridge.finish(cancelled, delivery_unconfirmed=unconfirmed)
        request = self.start("text", send, key=key)
        if request is not None:
            # A quick Enter or an unchanged retry may have no warm page yet.
            self._preload(request)


    def shutdown(self):
        if self.emote_popup:
            self.emote_popup.shutdown()
            self.emote_popup = None
        self._preload_timer.stop()
        if self.browser_chat is not None:
            self.browser_chat.shutdown()
        super().shutdown()
