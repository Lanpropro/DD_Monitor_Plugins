"""Short-lived friend messages anchored to the visible sidebar, outside its scroll area."""
from time import monotonic

from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QWidget

from ddm import motion, theme
from .send_design import colors
from .watch_chat_view import paint_avatar


class FriendBubbles(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.pending = []
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        self.hide()

    def push(self, anchor, item):
        if not anchor.isVisible():
            return
        if self.parentWidget() is not anchor:
            self.clear()
            self.setParent(anchor)
        if not self.pending:
            anchor.installEventFilter(self)
        name, _, _, side, *_ = item.data(Qt.UserRole)
        self.pending = self.pending[-2:] + [(monotonic(), name, side, item.data(Qt.DecorationRole), item.text())]
        self.place()
        self.show()
        self.raise_()
        self.advance()

    def clear(self):
        self.timer.stop()
        self.pending.clear()
        self.parentWidget().removeEventFilter(self)
        self.hide()

    def place(self):
        parent = self.parentWidget()
        width = max(1, min(310, parent.width() - 24))
        height = max(1, min(78 * len(self.pending), parent.height() - 46))
        self.setGeometry(parent.width() - width - 12, parent.height() - height - 10, width, height)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.place()
        elif event.type() == QEvent.Hide:
            self.clear()
        return False

    def advance(self):
        now = monotonic()
        self.pending = [entry for entry in self.pending if now - entry[0] < 4]
        if not self.pending:
            self.clear()
            return
        self.update()
        # Sleep between the entrance and fade instead of repainting throughout the hold.
        oldest, newest = now - self.pending[0][0], now - self.pending[-1][0]
        delay = 16 if newest < .24 or oldest >= 3.35 else int((3.35 - oldest) * 1000)
        self.timer.start(max(16, delay))

    def paintEvent(self, event):
        c = colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        body = self.font()
        body.setPixelSize(theme.FONT_BODY)
        heading = self.font()
        heading.setPixelSize(theme.FONT_CONTROL)
        heading.setBold(True)
        now = monotonic()
        bottom = self.height()
        for birth, name, side, avatar, text in reversed(self.pending):
            age = now - birth
            rise = min(1, age / .24) if motion.enabled() else 1
            painter.setOpacity(max(0, min(rise, (4 - age) / .65)))
            width = self.width()
            y = bottom - 64 + round(16 * (1 - rise) ** 2)
            painter.setBrush(QColor(c['raised']))
            painter.setPen(theme.qcolor(theme.BORDER_STRONG))
            painter.drawRoundedRect(1, y + 1, width - 2, 62, 12, 12)
            painter.save()
            painter.translate(0, y + 9)
            paint_avatar(painter, avatar, name, side, heading)
            painter.restore()
            for offset, font, color, value in ((10, heading, c['accent'], name), (33, body, c['text'], text)):
                painter.setFont(font)
                painter.setPen(QColor(color))
                rect = QRect(46, y + offset, width - 58, 21)
                painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter,
                                 QFontMetrics(font).elidedText(value, Qt.ElideRight, rect.width()))
            bottom -= 71
