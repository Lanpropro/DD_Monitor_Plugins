"""Compact room history for the shared danmaku sidebar."""
from html import escape

from PySide6.QtCore import QDateTime, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPolygon
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from ddm import theme
from ddm.avatar_widgets import AVATAR_COLORS, circular_pixmap

from .send_design import colors
from .watch_profile import avatar_pixmap, display_name


LEFT = 46
RIGHT = 10
WRAP = Qt.AlignLeft | Qt.AlignTop | Qt.TextWrapAnywhere


def paint_avatar(painter, portrait, name, side, heading):
    if portrait is not None:
        painter.drawPixmap(11, 9, portrait)
    else:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(AVATAR_COLORS[side % len(AVATAR_COLORS)]))
        painter.drawEllipse(11, 9, 26, 26)
        painter.setFont(heading)
        painter.setPen(Qt.white)
        painter.drawText(QRect(11, 9, 26, 26), Qt.AlignCenter, name[:1])


class _MessageDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        view = self.parent()
        width = view.viewport().width()
        if index.data(Qt.UserRole)[-1] is not None:
            height = 52
        else:
            area = QRect(0, 0, max(1, width - LEFT - RIGHT), 10000)
            height = QFontMetrics(view.body).boundingRect(area, WRAP, index.data()).height()
        return QSize(width, 8 + view.heading_height + 3 + height + 8)

    def paint(self, painter, option, index):
        view = self.parent()
        c = view.palette_colors
        name, account, clock, side, own, stamp = index.data(Qt.UserRole)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipRect(option.rect)
        painter.translate(option.rect.topLeft())
        portrait = index.data(Qt.DecorationRole)
        paint_avatar(painter, portrait, name, side, view.heading)

        header = QRect(LEFT, 8, max(1, option.rect.width() - LEFT - RIGHT), view.heading_height)
        painter.setFont(view.caption)
        painter.setPen(QColor(c['secondary']))
        painter.drawText(header, Qt.AlignVCenter | Qt.AlignRight, clock)
        meta = painter.fontMetrics()
        labels = header.adjusted(0, 0, -meta.horizontalAdvance(clock) - 6, 0)
        painter.setFont(view.heading)
        title = ('我 · ' if own else '') + name
        metrics = painter.fontMetrics()
        reserve = min(meta.horizontalAdvance(account) + 6, labels.width() * 3 // 5) if account else 0
        title = metrics.elidedText(title, Qt.ElideRight, max(0, labels.width() - reserve))
        painter.setPen(QColor(c['accent'] if own else c['text']))
        painter.drawText(labels, Qt.AlignVCenter | Qt.AlignLeft, title)
        if account:
            labels.setLeft(labels.left() + metrics.horizontalAdvance(title) + 6)
            painter.setFont(view.caption)
            painter.setPen(QColor(c['secondary']))
            painter.drawText(labels, Qt.AlignVCenter | Qt.AlignLeft,
                             meta.elidedText(account, Qt.ElideMiddle, max(0, labels.width())))

        body = QRect(LEFT, header.bottom() + 4, header.width(), option.rect.height() - header.height() - 19)
        if stamp is None:
            painter.setFont(view.body)
            painter.setPen(QColor(c['text']))
            painter.drawText(body, WRAP, index.data())
        else:
            hover = bool(option.state & (QStyle.State_MouseOver | QStyle.State_HasFocus))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.mix(c['surface'], c['accent'], .22 if hover else .12)))
            painter.drawRoundedRect(body, 8, 8)
            x, y = body.left() + 22, body.center().y()
            painter.setBrush(QColor(c['accent']))
            painter.drawEllipse(QPoint(x, y), 13, 13)
            painter.setBrush(Qt.white)
            painter.drawPolygon(QPolygon([QPoint(x - 3, y - 6), QPoint(x + 6, y), QPoint(x - 3, y + 6)]))
            text = body.adjusted(44, 0, -6, 0)
            painter.setFont(view.heading)
            painter.setPen(QColor(c['text']))
            painter.drawText(text.adjusted(0, 0, 0, -17), Qt.AlignLeft | Qt.AlignVCenter,
                             metrics.elidedText(index.data(), Qt.ElideRight, text.width()))
            painter.setFont(view.caption)
            painter.setPen(QColor(c['secondary']))
            painter.drawText(text.adjusted(0, 19, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, '画中画回看')
        painter.restore()


class WatchChatView(QListWidget):
    play_requested = Signal(float, str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName('好友同看聊天记录')
        self.setObjectName('WatchChatView')
        self.setItemDelegate(_MessageDelegate(self))
        self.setResizeMode(QListWidget.Adjust)
        self.setSelectionMode(QListWidget.NoSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setMouseTracking(True)
        self.itemClicked.connect(self._play)
        self.refresh_design()

    def refresh_design(self):
        self.palette_colors = colors()
        self.setStyleSheet("QListWidget#WatchChatView {background: transparent; border: none;}")
        self.viewport().setAutoFillBackground(False)
        self.heading, self.body, self.caption = (QFont(self.font()) for _ in range(3))
        self.heading.setPixelSize(theme.FONT_CONTROL)
        self.heading.setWeight(QFont.DemiBold)
        self.body.setPixelSize(theme.FONT_BODY)
        self.caption.setPixelSize(theme.FONT_CAPTION)
        self.heading_height = QFontMetrics(self.heading).height()
        self.doItemsLayout()

    def at_bottom(self):
        bar = self.verticalScrollBar()
        return bar.value() >= bar.maximum() - 2

    def append_message(self, profile, side, text, server_ms, stamp=None, own=False, reference=None):
        name = display_name(profile) if profile else f'访客 {side + 1}'
        account = f"ID {profile['id']}" if profile and profile.get('nickname') else ''
        clock = QDateTime.fromMSecsSinceEpoch(server_ms).toString('HH:mm:ss')
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, (name, account, clock, side, own, stamp))
        if stamp is not None:
            item.setData(Qt.UserRole + 1, reference)
        item.setData(Qt.AccessibleTextRole, f'{name} {account} {clock} {text}')
        if profile:
            item.setToolTip(f'<qt>{escape(name)} {escape(account)}</qt>')
        portrait = avatar_pixmap(profile)
        if not portrait.isNull():
            item.setData(Qt.DecorationRole, circular_pixmap(portrait, 26))
        bar = self.verticalScrollBar()
        follow = not self.count() or self.at_bottom()
        position = bar.value()
        if self.count() >= 200:
            position -= self.sizeHintForRow(0)
            self.takeItem(0)
        self.addItem(item)
        if follow:
            self.scrollToBottom()
        elif position != bar.value():
            bar.setValue(max(0, position))
        return item

    def _play(self, item):
        stamp = item.data(Qt.UserRole)[-1]
        if stamp is not None:
            self.play_requested.emit(stamp, item.text(), item.data(Qt.UserRole + 1))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return) and self.currentItem():
            self._play(self.currentItem())
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        active = item is not None and item.data(Qt.UserRole)[-1] is not None
        self.viewport().setCursor(Qt.PointingHandCursor if active else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            painter = QPainter(self.viewport())
            painter.setPen(QColor(self.palette_colors['secondary']))
            painter.drawText(self.viewport().rect(), Qt.AlignCenter, '还没有房间消息')
            painter.end()
