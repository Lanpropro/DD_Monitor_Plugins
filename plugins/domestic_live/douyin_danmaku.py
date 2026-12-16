"""Add sender identity before forwarding the host's Douyin receive events."""

from PySide6.QtCore import QThread, Signal, Slot

from ddm.live_danmaku import LiveDanmakuClient


class DouyinDanmakuClient(QThread):
    message = Signal(dict)
    local_echo = Signal(dict)
    status = Signal(str)

    def __init__(self, room_id, platform, parent=None):
        super().__init__(parent)
        self._receiver = LiveDanmakuClient(room_id, platform, self)
        self.room_id = self._receiver.room_id
        self._delivery = platform._chat_delivery
        self._receiver.message.connect(self._forward)
        self.connection = None
        self._receiver.status.connect(self._status)
        self.started.connect(self._started)
        self.finished.connect(self._finished)

    @Slot()
    def _started(self):
        if self.isRunning():
            self._delivery.receivers.add(self)

    @Slot()
    def _finished(self):
        self.connection = None
        self._delivery.receivers.discard(self)

    @Slot(str)
    def _status(self, text):
        # A reconnect can replay history, even when it happens between two sender polls.
        self.connection = object() if text == "已连接" else None
        self.status.emit(text)

    def run(self):
        # Run the existing receiver on this worker so the host owns one thread lifecycle.
        self._receiver.run()

    def stop(self):
        self._finished()
        self._receiver.stop()

    @Slot(dict)
    def _forward(self, event):
        self._delivery.observe(self.room_id, event)
        self.message.emit(event)
