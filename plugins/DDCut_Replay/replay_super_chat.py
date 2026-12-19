"""Interactive Super Chat cards on a Qt surface above home replay."""
from bisect import bisect_left, bisect_right
import math
import time

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QVBoxLayout, QWidget

from ddm.super_chat_animation import SuperChatPresentation
from ddm.super_chat_model import order_super_chats
from ddm.super_chat_widgets import SuperChatCard


class ReplaySuperChats(QWidget):
    def __init__(self, preview):
        super().__init__(preview, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        self.preview = preview
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAccessibleName('快捷回看醒目留言')
        self.enabled = True
        self.events = []
        self.starts = []
        self.max_duration = 0
        self.dismissed = set()
        self.cards = {}
        self.card_states = {}
        self.presentation = SuperChatPresentation(self)
        self.collapsed = frozenset()
        self.active = ()
        self.second = None
        self.width_used = 0
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet('QScrollArea {background: transparent; border: 0;}')
        holder = QWidget()
        holder.setStyleSheet('background: transparent;')
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(5)
        self.rows.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(holder)
        box.addWidget(self.scroll)
        self.hide()

    def set_events(self, events):
        self.events = []
        for index, item in enumerate(events):
            start = float(item['time'])
            duration = max(0, float(item.get('duration', 60)))
            if duration:
                key = str(item.get('id') or item.get('super_chat_id') or f'{start}:{index}')
                self.events.append({**item, 'id': key, 'super_chat_id': key,
                                    'start_time': start, 'finish': start + duration})
        self.events.sort(key=lambda item: item['start_time'])
        self.starts = [item['start_time'] for item in self.events]
        self.max_duration = max((item['finish'] - item['start_time'] for item in self.events), default=0)
        self.active = ()

    def reset(self):
        self.set_events(())
        self.presentation.set_events(())
        self.active = ()
        self.collapsed = frozenset()
        self.dismissed.clear()
        self.replace_cards((), 0, 1)
        self.hide()

    def dismiss(self, key):
        self.dismissed.add(key)
        card = self.cards.get(key)
        if card is not None:
            card.hide()
        if all(key in self.dismissed for key in self.cards):
            self.hide()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            card = watched.parentWidget()
            if isinstance(card, SuperChatCard) and self.presentation.is_collapsed(card.chat_id):
                self.presentation.expand(card.chat_id)
                return True
        return super().eventFilter(watched, event)

    def video_bounds(self):
        preview = self.preview
        bounds = preview.visibleRegion().boundingRect()
        dimensions = preview.core.osd_dimensions or {}
        native_width, native_height = dimensions.get('w', 0), dimensions.get('h', 0)
        if native_width and native_height:
            sx, sy = preview.width() / native_width, preview.height() / native_height
            content = preview.rect().adjusted(round(dimensions.get('ml', 0) * sx),
                round(dimensions.get('mt', 0) * sy), -round(dimensions.get('mr', 0) * sx),
                -round(dimensions.get('mb', 0) * sy))
            bounds = bounds.intersected(content)
        return bounds.adjusted(8, 8, -8, -8)

    def update_at(self, stamp):
        if (not self.enabled or not self.events or not self.preview.isVisible()
                or self.preview.window().isMinimized() or QApplication.activeModalWidget()):
            self.hide()
            return
        first = bisect_left(self.starts, stamp - self.max_duration)
        last = bisect_right(self.starts, stamp)
        rows = order_super_chats([item for item in self.events[first:last]
                                  if stamp < item['finish'] and item['id'] not in self.dismissed])
        if not rows:
            if self.presentation.ids:
                self.presentation.set_events(())
            self.active = ()
            self.second = None
            self.hide()
            return
        bounds = self.video_bounds()
        if bounds.width() < 150 or bounds.height() < 80:
            self.hide()
            return
        active = tuple(item['id'] for item in rows)
        if active != self.active:
            self.presentation.set_events(rows)
        collapsed = frozenset(self.presentation.collapsed_ids)
        width = min(bounds.width(), max(190, min(335, round(bounds.width() * .38))))
        if active != self.active or width != self.width_used or collapsed != self.collapsed:
            self.replace_cards(rows, stamp, width)
            self.active, self.width_used, self.second = active, width, None
            self.collapsed = collapsed
        if math.floor(stamp) != self.second:
            self.second = math.floor(stamp)
            wall = time.time()
            for item in rows:
                self.cards[item['id']].tick({'end_time': wall + max(0, item['finish'] - stamp)})
        height = min(bounds.height(), self.rows.sizeHint().height())
        origin = self.preview.mapToGlobal(QPoint(bounds.right() - width + 1, bounds.top()))
        geometry = QRect(origin, QSize(width, height))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        if self.isHidden():
            self.show()
            self.raise_()

    def replace_cards(self, rows, stamp, width):
        ids = {item['id'] for item in rows}
        for key in self.cards.keys() - ids:
            card = self.cards.pop(key)
            self.card_states.pop(key, None)
            self.rows.removeWidget(card)
            card.hide()
            card.deleteLater()
        # Leave space beside the card for a scrollbar when the stack is tall.
        card_width = max(1, width - self.scroll.verticalScrollBar().sizeHint().width())
        for index, item in enumerate(rows):
            key = item['id']
            card = self.cards.get(key)
            if card is None:
                card = self.cards[key] = SuperChatCard(self.scroll.widget())
                card.dismissed.connect(self.dismiss)
                card.header.installEventFilter(self)
            if self.rows.indexOf(card) != index:
                self.rows.removeWidget(card)
                self.rows.insertWidget(index, card)
            collapsed = self.presentation.is_collapsed(key)
            state = item, card_width, collapsed
            if self.card_states.get(key) != state:
                self.card_states[key] = state
                card.setFixedWidth(card_width)
                card.configure(1.0, collapsed)
                card.header.setCursor(Qt.PointingHandCursor if collapsed else Qt.ArrowCursor)
                card.header.setToolTip('点击展开醒目留言' if collapsed else '')
                card.set_event({**item, 'end_time': time.time() + max(0, item['finish'] - stamp)})
                card.show()
