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
        self.animate = True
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
            self.animate = motion.enabled()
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
        width = min(300, round(parent.width() * .72))
        height = min(256, parent.height() - 44)
        self.setGeometry(parent.width() - width - 10, parent.height() - height - 8,
                         max(1, width), max(1, height))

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
        self.timer.start(20)

    def paintEvent(self, event):
        c = colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = self.font()
        font.setPixelSize(theme.FONT_BODY)
        body = QFontMetrics(font)
        heading = self.font()
        heading.setPixelSize(theme.FONT_CONTROL)
        heading.setBold(True)
        label = QFontMetrics(heading)
        fill = QColor(c['raised'])
        fill.setAlpha(238)
        outline = QColor(c['accent'])
        outline.setAlpha(86)
        now = monotonic()
        travel = min(134, max(0, self.height() - 50))
        shift = 0
        for birth, name, side, avatar, text in reversed(self.pending):
            age = max(0, now - birth)
            enter = min(1, age / .24) if self.animate else 1
            ease = 1 - (1 - enter) ** 3
            # Each arrival lifts older bubbles smoothly, including simultaneous messages.
            rise = travel * age / 4 + 16 * ease - 12 if self.animate else 0
            y = self.height() - 36 - rise - shift
            shift += 42 * ease
            opacity = max(0, min(enter, (4 - age) / 1.65, (y + 18) / 24))
            if not opacity:
                continue
            name = label.elidedText(name, Qt.ElideRight, max(1, self.width() // 4))
            name_width = label.horizontalAdvance(name)
            text = body.elidedText(text, Qt.ElideRight, max(1, self.width() - 54 - name_width))
            width = 54 + name_width + body.horizontalAdvance(text)
            painter.save()
            painter.translate(self.width() - width, y)
            painter.setOpacity(opacity)
            painter.setBrush(fill)
            painter.setPen(outline)
            painter.drawRoundedRect(1, 1, width - 2, 34, 17, 17)
            painter.save()
            painter.translate(-5, -4)
            paint_avatar(painter, avatar, name, side, heading)
            painter.restore()
            painter.setFont(heading)
            painter.setPen(QColor(c['accent']))
            painter.drawText(QRect(37, 0, name_width, 36), Qt.AlignVCenter, name)
            painter.setFont(font)
            painter.setPen(QColor(c['text']))
            painter.drawText(QRect(43 + name_width, 0, width - 43 - name_width, 36), Qt.AlignVCenter, text)
            painter.restore()
