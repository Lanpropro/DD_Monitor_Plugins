"""Room conversation and the live chat share the existing right sidebar."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QPushButton,
                               QSplitter, QTabBar, QVBoxLayout, QWidget)

from .panels import ConsoleIconButton
from .send_design import colors, style_compose, tab_style
from .watch_bubbles import FriendBubbles
from .watch_chat_view import WatchChatView
from .watch_moments import SharedMoments


ROOM_CARD = '__watch_chat__'


def _chat_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colors()['accent']))
    painter.drawEllipse(0, 0, 64, 64)
    painter.setBrush(Qt.white)
    painter.drawRoundedRect(13, 16, 38, 28, 10, 10)
    painter.drawChord(17, 32, 18, 20, 180 * 16, 100 * 16)
    painter.setBrush(QColor(colors()['accent']))
    for x in (21, 30, 39):
        painter.drawEllipse(x, 28, 4, 4)
    painter.end()
    return pixmap


class ChatComposer(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        audience = QLabel('仅同看房间可见')
        audience.setObjectName('RoomAudience')
        layout.addWidget(audience)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('发给房间好友')
        self.edit.setAccessibleName('同看房间消息')
        self.send = QPushButton('发送')
        self.send.setProperty('sendPrimary', True)
        self.send.setAutoDefault(False)
        row.addWidget(self.edit, 1)
        row.addWidget(self.send)
        layout.addLayout(row)
        self.share = QPushButton('分享精彩片段')
        self.share.setAutoDefault(False)
        self.share.setToolTip('从回看时间线选择热点，好友可点击消息打开画中画')
        layout.addWidget(self.share, 0, Qt.AlignLeft)
        layout.addStretch(1)

    def refresh_design(self):
        style_compose(self.edit, self.send)
        self.send.setToolTip('发送房间消息')
        self.send.setAccessibleName('发送房间消息')
        self.setStyleSheet(f"QLabel#RoomAudience {{ color: {colors()['accent']}; }}")


class RoomChat(QSplitter):
    def __init__(self, viewer):
        super().__init__(Qt.Vertical, viewer.chat_pane)
        self.viewer = viewer
        self.console = console = viewer.send_console
        self.moments = SharedMoments(viewer)
        self.split = bool(viewer.context.setting('watch_chat_split', False))
        self.card = None
        self.ready = False
        self.unread = 0
        self.setChildrenCollapsible(False)
        self.setHandleWidth(5)
        self.addWidget(viewer.panel)
        self.room = QWidget()
        layout = QVBoxLayout(self.room)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = header = QWidget()
        header.setFixedHeight(32)
        bar = QHBoxLayout(header)
        bar.setContentsMargins(10, 0, 10, 0)
        self.title = QLabel('房间聊天')
        bar.addWidget(self.title)
        bar.addStretch()
        self.switch = QPushButton('发消息')
        self.switch.clicked.connect(lambda: self.select(True))
        bar.addWidget(self.switch)
        self.minimize = ConsoleIconButton('minimize', '最小化聊天栏', header)
        self.minimize.clicked.connect(lambda: viewer.set_chat_visible(False))
        bar.addWidget(self.minimize)
        layout.addWidget(header)
        self.messages = WatchChatView(self.room)
        self.messages.play_requested.connect(self.play)
        layout.addWidget(self.messages, 1)
        self.room.setMinimumHeight(90)
        self.addWidget(self.room)
        self.setSizes([300, 300])
        self.tabs = QTabBar(viewer.panel.header)
        self.tabs.setObjectName('ConsoleTabs')
        self.tabs.setAccessibleName('侧栏内容')
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.addTab('弹幕')
        self.tabs.addTab('聊天室')
        self.tabs.currentChanged.connect(lambda index: self.select(index == 1))
        self.dot = viewer.panel.header.findChild(QLabel, 'DanmakuDot')
        self.bubbles = FriendBubbles(viewer.panel)
        scroll = self.messages.verticalScrollBar()
        scroll.valueChanged.connect(self.read_if_visible)
        scroll.rangeChanged.connect(self.read_if_visible)
        self.composer = ChatComposer(console.work)
        console.work.layout().insertWidget(0, self.composer, 1)
        self.composer.hide()
        self.composer.edit.returnPressed.connect(self.send_text)
        self.composer.send.clicked.connect(self.send_text)
        self.composer.share.clicked.connect(
            lambda: self.moments.share_menu(self.composer.share, self.send, self.notice))
        viewer.watch_room.chat_event.connect(self.handle)
        self.refresh_design()
        self.refresh()

    def refresh_design(self, background='palette(base)'):
        c = colors()
        self.room.setObjectName('WatchChat')
        self.room.setAttribute(Qt.WA_StyledBackground)
        self.room.setStyleSheet(f"#WatchChat {{ background: {background}; color: {c['text']}; }}")
        self.setStyleSheet(f"QSplitter::handle:vertical {{ background: {c['inset']}; }}")
        self.tabs.setStyleSheet(tab_style())
        self.switch.setCursor(Qt.PointingHandCursor)
        self.switch.setStyleSheet(f"QPushButton {{color: {c['accent']}; background: transparent; border: 0; padding: 3px 6px;}}"
                                  f"QPushButton:hover {{background: {c['input']}; border-radius: 5px;}}")
        self.messages.refresh_design()
        self.composer.refresh_design()
        if self.card is not None:
            self.card.setData(Qt.DecorationRole, _chat_icon())

    def set_split(self, value):
        self.split = value
        self.viewer.context.set_setting('watch_chat_split', value)
        self.refresh()
        if value and self.card is not None:
            self.setSizes([300, 300])

    def selected(self):
        return self.card is not None and self.card.checkState() == Qt.Checked

    def select(self, active):
        if self.card is None or not self.console.rooms.isEnabled():
            return
        self.card.setCheckState(Qt.Checked if active else Qt.Unchecked)
        if active:
            self.console.console_tabs.setCurrentIndex(0)
            self.console.set_collapsed(False)
            self.console.rooms.scrollToItem(self.card)
            self.composer.edit.setFocus()

    def _card(self, enabled):
        console = self.console
        if enabled and self.card is None:
            self.card = QListWidgetItem('同看房间\n仅好友可见')
            self.card.setData(Qt.UserRole, ROOM_CARD)
            self.card.setData(Qt.DecorationRole, _chat_icon())
            self.card.setToolTip('同看房间 · 只发给房间成员')
            self.card.setCheckState(Qt.Unchecked)
            console.rooms.insertItem(0, self.card)
        elif not enabled and self.card is not None:
            console.rooms.itemDelegate().forget(ROOM_CARD)
            console.rooms.takeItem(console.rooms.row(self.card))
            self.card = None
        else:
            return
        console._update_selection()

    def read_if_visible(self):
        if self.unread and self.room.isVisible() and self.messages.at_bottom():
            self.unread = 0
            self.update_labels()

    def update_labels(self):
        suffix = f' ({self.unread})' if self.unread else ''
        self.tabs.setTabText(1, '聊天室' + suffix)
        status = f'{len(self.viewer.watch_room.members)} 人' if self.ready else '重连中'
        self.title.setText('房间聊天 · ' + status + suffix)
        self.tabs.setTabToolTip(1, '房间聊天 · ' + status)

    def refresh(self):
        active = self.selected()
        visible = not self.viewer.chat_collapsed
        show_chat = self.card is not None and (active or self.split)
        self.viewer.panel.setVisible(visible and (not active or self.split))
        self.room.setVisible(visible and show_chat)
        self.setVisible(visible)
        tabbed = self.card is not None and not self.split
        self.viewer.panel.title.setVisible(not tabbed)
        self.dot.setVisible(not tabbed)
        self.title.setVisible(self.split)
        self.minimize.setVisible(not self.split)
        self.switch.setVisible(self.split and not active)
        if tabbed:
            header = self.header if active else self.viewer.panel.header
            if header.layout().indexOf(self.tabs) < 0:
                header.layout().insertWidget(0, self.tabs)
            with QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(int(active))
        self.tabs.setVisible(tabbed)
        self.read_if_visible()
        self.update_labels()
        self.composer.setVisible(active)
        self.composer.setEnabled(self.ready)
        self.console.saved_texts.setVisible(not active)

    def notice(self, text):
        self.viewer.notice.setText(text)

    def send(self, text, moment=None):
        link = self.viewer.watch_room.link
        if not text or not self.selected() or not self.ready or not link:
            return False
        if len(text) > 200:
            self.notice('每条房间消息最多 200 个字')
            return False
        if not link.send_chat(text, moment):
            self.notice('房间消息未发送，请检查连接或稍后再试')
            return False
        return True

    def send_text(self):
        if self.send(self.composer.edit.text().strip()):
            self.composer.edit.clear()

    def play(self, stamp, title, reference):
        if self.viewer.alignment.reference != reference:
            self.notice('主画面已切换，请切回分享时的直播间')
            return
        if getattr(self.viewer, 'watch_clip', None) is None:
            from .watch_clip import WatchClip
            self.viewer.watch_clip = WatchClip(self.viewer)
        if not self.viewer.watch_clip.play(stamp, title):
            self.notice('这段画面已过期或未缓存')

    def handle(self, msg):
        kind = msg['type']
        if kind == 'chat':
            side = msg['side']
            room = self.viewer.watch_room
            profile = next((m['profile'] for m in room.members if m['side'] == side), None)
            moment = msg.get('moment')
            stamp = self.moments.local_time(moment) if moment else None
            text = msg['text']
            if moment and stamp is None:
                text += '（未同步或片段已过期）'
            item = self.messages.append_message(profile, side, text, msg['server_ms'], stamp, side == room.side,
                                                self.viewer.alignment.reference)
            if side != room.side:
                self.bubbles.push(self.viewer.panel if self.viewer.panel.isVisible() else self.room, item)
                if not self.room.isVisible() or not self.messages.at_bottom():
                    self.unread = min(99, self.unread + 1)
                    self.update_labels()
            return
        if kind == 'chat_error':
            self.notice({'rate_limited': '房间消息发送太快，请稍后再试',
                         'invalid': '请发送 1 至 200 字的单行消息'}.get(msg['reason'], '房间消息发送失败'))
            return
        if kind == 'measurement':
            self.moments.lock(msg.get('locked', False))
            return
        if kind in ('state', 'network', 'leave'):
            self.moments.lock(False)
        if kind == 'chat_ready':
            self.ready = msg['enabled']
            if self.ready:
                self._card(True)
        if kind in ('leave', 'network'):
            self.ready = False
        if kind == 'leave':
            self.composer.edit.clear()
            self.bubbles.clear()
            self.messages.clear()
            self._card(False)
            self.unread = 0
            if getattr(self.viewer, 'watch_clip', None) is not None:
                self.viewer.watch_clip.close()
        self.refresh()
