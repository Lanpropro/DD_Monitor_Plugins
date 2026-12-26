"""One draft, identity timer and in-flight request per tile."""
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget
from ddm import theme
from .interaction_control import Request
from .interaction_input import DanmakuEdit, style_button
from .interaction_models import LoginRequired


class TextComposer(QWidget):
    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner, self.room = owner, {}
        self.pending = None
        self.closing = False
        self.identity_timer = QTimer(self)
        self.identity_timer.setInterval(250)
        self.identity_timer.timeout.connect(self.check_identity)
        self.setFixedHeight(26)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setObjectName("DanmakuComposer")
        self.setStyleSheet(f"QLineEdit {{padding:3px 6px; font-size:{theme.FONT_CONTROL}px; "
                          f"color:{theme.TEXT1}; placeholder-text-color:{theme.TEXT3};}}")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.edit = DanmakuEdit()
        self.edit.setPlaceholderText(f"输入{self.label}弹幕，Enter 发送")
        self.edit.setAccessibleName(f"发送到当前{self.label}直播间的弹幕")
        self.edit.setMaxLength(100)
        self.edit.setMinimumWidth(0)
        self.edit.returnPressed.connect(self.send_text)
        row.addWidget(self.edit, 1)
        self.send = QPushButton("发送")
        style_button(self.send)
        self.send.setFocusPolicy(Qt.NoFocus)
        self.send.setFixedSize(44, 26)
        self.send.clicked.connect(self.send_text)
        row.addWidget(self.send)
        self.edit.textChanged.connect(self.update_controls)
        self.update_controls()
        self.hide()

    def update_controls(self):
        busy = self.pending is not None
        self.edit.setReadOnly(busy)
        self.send.setEnabled(not busy and bool(self.edit.text().strip()))
        self.send.setText("…" if busy else "发送")

    def resizeEvent(self, event):
        self.send.setVisible(self.width() >= 176)
        super().resizeEvent(event)

    def snapshot(self):
        jar = self.owner.platform._playback_cookies()
        identity = tuple(sorted((c.domain, c.path, c.name, c.value) for c in jar))
        return self.room.get("room_id", ""), identity

    def set_room(self, room):
        if room != self.room:
            if self.pending:
                self.pending.cancelled.set()
            self.room_changing()
            self.edit.clear()
        self.room = dict(room)

    def room_changing(self):
        pass

    def start(self, kind, operation, *, key=None):
        if self.closing or self.pending is not None:
            return
        if self.owner.sending and kind in ("text", "gift"):
            self.feedback("已有发送请求正在处理，请等待结果")
            return
        key = key or self.snapshot()
        if kind in ("text", "gift"):
            self.owner.sending = True
        request = Request((key, kind, self.edit.text(), dict(self.room)), operation)
        self.pending = request
        self.owner.requests.add(request)
        self.update_controls()
        self.request_started(kind)
        request.result.connect(self.completed)
        request.phase.connect(self.progress)
        request.finished.connect(lambda: self.owner.retire(request), Qt.QueuedConnection)
        self.identity_timer.start()
        request.start()
        return request

    def progress(self, request, stage):
        if self.closing or self.pending is not request:
            return
        log = getattr(self.owner.context, "log", None)
        if callable(log):
            room = request.key[0][0]
            log(f"[{self.room.get('platform', 'douyu')}互动] 房间={room} 阶段={stage} 耗时={time.monotonic() - request.started_at:.2f}s")
        label = {"account": "确认账号", "gateway": "获取网关", "connect": "连接网关",
                 "login": "确认互动身份", "wait_ack": "等待发送回执", "ack": "收到发送回执",
                 "prepare_web": "正在加载抖音官网并准备发送", "wait_web_broadcast": "已执行官网发送，等待弹幕广播",
                 "wait_broadcast": "接口已受理，等待弹幕广播", "broadcast": "已收到弹幕广播"}.get(stage)
        if label:
            self.edit.setToolTip(label)
            self.send.setText({"prepare_web": "加载", "wait_ack": "等待", "wait_web_broadcast": "等待",
                               "wait_broadcast": "等待"}.get(stage, "…"))

    def check_identity(self):
        if self.pending is not None and self.pending.key[0] != self.snapshot():
            self.pending.cancelled.set()

    def completed(self, request, info, value):
        key, kind, draft, room = info
        if kind in ("text", "gift"):
            self.owner.sending = False
        if self.pending is request:
            self.pending = None
            self.identity_timer.stop()
        if self.closing:
            return
        self.update_controls()
        self.request_finished()
        if key != self.snapshot():
            if kind in ("text", "gift"):
                self.owner.context.notify(f"【{room.get('room_id', '')}】账号或房间已变化，请在原直播间核对发送结果", rooms=(room,))
            return
        self.handle_result(request, info, value)
        return not isinstance(value, Exception)

    def request_started(self, kind):
        pass

    def request_finished(self):
        pass

    def handle_result(self, request, info, value):
        key, kind, _, _ = info
        if isinstance(value, Exception):
            log = getattr(self.owner.context, "log", None)
            if callable(log):
                log(f"[{self.room.get('platform', 'douyu')}互动] 房间={key[0]} 阶段=failed 耗时={time.monotonic() - request.started_at:.2f}s")
            self.feedback(str(value), login_required=isinstance(value, LoginRequired))
        else:
            self.edit.setToolTip("")
            if kind == "text":
                self.text_completed(request, info, value)

    def text_completed(self, request, info, value):
        if self.edit.text() == info[2]:
            self.edit.clear()

    def interaction_active(self):
        return self.edit.hasFocus()

    def shutdown(self):
        self.closing = True
        self.identity_timer.stop()
        if self.pending:
            self.pending.cancelled.set()
