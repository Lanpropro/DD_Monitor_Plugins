"""Scoped, opaque sending-workspace styling and recipient rendering."""
from PySide6.QtCore import QEvent, QModelIndex, QObject, QPersistentModelIndex, QPoint, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QListWidget, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QWidget

from ddm import motion, theme
from .panels import console_button_style, console_hover_color, use_link_cursor


def colors():
    surface = theme.qcolor(theme.CONTENT).name()
    text = theme.qcolor(theme.TEXT1).name()
    secondary = theme.qcolor(theme.TEXT2)
    background = QColor(surface)
    secondary = QColor(*(round(secondary.alphaF() * value + (1 - secondary.alphaF()) * base)
                         for value, base in zip(secondary.getRgb()[:3], background.getRgb()[:3])))
    return dict(surface=surface, inset=theme.mix(surface, theme.qcolor(theme.BG).name(), .35),
                raised=theme.qcolor(theme.ELEVATED).name(), input=theme.qcolor(theme.CONTENT_HOVER).name(),
                text=text, secondary=secondary.name(), accent=theme.qcolor(theme.ACCENT).name(), ink=text)


INPUT_HEIGHT = 32
SEND_WIDTH = 32
ACCESSORY_WIDTH = 60


class SendIconFace(QObject):
    def __init__(self, button):
        super().__init__(button)
        self.reveal = QTimer(self)
        self.reveal.setSingleShot(True)
        self.reveal.timeout.connect(button.show)

    def eventFilter(self, button, event):
        if event.type() == QEvent.Hide and button.isHidden():
            # Native tile composers hide this below 176px. This workspace has
            # a separate action row, so retain its explicit send action.
            self.reveal.start(0)
        if event.type() != QEvent.Paint:
            return False
        painter = QPainter(button)
        painter.setRenderHint(QPainter.Antialiasing)
        if button.isEnabled() and (button.underMouse() or button.isDown()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(console_hover_color()))
            painter.drawRoundedRect(QRectF(button.rect()).adjusted(1, 1, -1, -1), 6, 6)
        painter.translate(button.width() / 2, button.height() / 2)
        painter.setPen(QPen(theme.qcolor(theme.TEXT1 if button.isEnabled() else theme.TEXT4), 1.5))
        path = QPainterPath()
        path.moveTo(7, -7)
        path.lineTo(-7, -2)
        path.lineTo(-1, 1)
        path.lineTo(2, 7)
        path.closeSubpath()
        path.moveTo(-1, 1)
        path.lineTo(7, -7)
        painter.drawPath(path)
        return True


def style_compose(editor, send):
    c = colors()
    use_link_cursor(send)
    editor.setMinimumWidth(0)
    editor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    editor.setFixedHeight(INPUT_HEIGHT)
    editor_style = f'''QLineEdit {{background: {c['input']}; color: {c['text']};
        border: 1px solid {theme.BORDER_STRONG}; border-radius: {theme.RADIUS_MD}px; padding: 4px 8px;
        font-size: {theme.FONT_CONTROL}px;}}
        QLineEdit:focus {{background: {c['raised']};}}'''
    if editor.styleSheet() != editor_style:
        editor.setStyleSheet(editor_style)
    send.setFixedSize(SEND_WIDTH if send.property('sendPrimary') else 60, INPUT_HEIGHT)
    if send.property('sendPrimary') and not hasattr(send, '_match_sync_face'):
        send._match_sync_face = SendIconFace(send)
        send.installEventFilter(send._match_sync_face)
        send.setAccessibleName('发送弹幕')
        send.setToolTip('发送弹幕')
    send_style = ('QPushButton {background: transparent; border: none; padding: 0;}'
                  if send.property('sendPrimary') else console_button_style('QPushButton'))
    if send.styleSheet() != send_style:
        send.setStyleSheet(send_style)
    if send.property('sendPrimary'):
        send.show()


def align_composer(widget, console=None):
    """Arrange the existing platform widgets without replacing their send handlers."""
    layout = widget.layout()
    if not isinstance(layout, QHBoxLayout):
        return
    editors = [w for w in widget.findChildren(QLineEdit) if w.window() is widget.window()]
    sends = [w for w in widget.findChildren(QPushButton)
             if w.window() is widget.window() and (w.text() == '发送' or w.property('sendPrimary'))]
    if len(editors) != 1 or len(sends) != 1:
        return
    editor, send = editors[0], sends[0]
    send.setProperty('sendPrimary', True)
    if not widget.property('sendRowAligned'):
        widgets = [layout.itemAt(index).widget() for index in range(layout.count())]
        if editor not in widgets or send not in widgets:
            return
        for child in widgets:
            if child is not None:
                layout.removeWidget(child)
        accessories = QWidget(widget)
        accessories.setFixedWidth(ACCESSORY_WIDTH)
        extras = QHBoxLayout(accessories)
        extras.setContentsMargins(0, 0, 0, 0)
        extras.setSpacing(4)
        extras.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for child in widgets:
            if child is not None and child not in (editor, send):
                child.hide()
        if console is not None:
            extras.addWidget(console.make_interactions(accessories))
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(editor, 1)
        actions = QWidget(widget)
        actions.setFixedHeight(INPUT_HEIGHT)
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(4)
        action_layout.addWidget(accessories)
        action_layout.addWidget(send)
        if console is not None and console.save_text in widgets:
            action_layout.addWidget(console.save_text)
            console.save_text.show()
        widget._match_actions = actions
        layout.addWidget(actions, 0, Qt.AlignRight)
        widget.setFixedHeight(40)
        widget.setProperty('sendRowAligned', True)
    style_compose(editor, send)
    # Dark-mode icons use dark hover strokes; light-mode icons retain accent ink.
    for button in widget.findChildren(QPushButton):
        if button is not send and button.window() is widget.window():
            if not button.property('sendIconStyled'):
                button.setProperty('sendIconBaseStyle', button.styleSheet())
            button.setStyleSheet(button.property('sendIconBaseStyle') + f'''
                QPushButton#TileCtrl:hover, QPushButton#TileCtrl[hovered="true"] {{
                    background: {console_hover_color()};
                    border: none; border-radius: 6px; padding: 0;
                }}''')
            button.setProperty('sendIconStyled', True)


def tab_style():
    c = colors()
    selected = theme.mix(c['surface'], c['accent'], .14)
    return f'''
        #ConsoleTabs::tab {{
            color: {c['secondary']}; background: {c['inset']};
            border: 1px solid {theme.BORDER_STRONG}; border-top: 2px solid transparent;
            border-top-left-radius: 7px; border-top-right-radius: 7px;
            margin-right: 2px; padding: 3px 9px 4px;
        }}
        #ConsoleTabs::tab:!selected:hover {{background: {c['input']}; color: {c['text']};}}
        #ConsoleTabs::tab:selected {{
            color: {c['text']}; background: {selected};
            border-top-color: {c['accent']}; border-bottom-color: {selected};
        }}
    '''


def stylesheet():
    c = colors()
    return f'''
        #MatchSyncSendConsole {{background: transparent; border: none;}}
        #MatchSyncSendConsole QLabel {{color: {c['text']}; background: transparent; border: none;}}
        {tab_style()}
        #MatchSyncSendConsole #SendToolbar {{border-bottom: 1px solid {theme.BORDER_STRONG};}}
        #MatchSyncSendConsole #SendContext {{font-weight: 600;}}
        #MatchSyncSendConsole #SendFeedback {{color: {c['secondary']};}}
        #MatchSyncSendConsole QStackedWidget, #MatchSyncSendConsole QFrame {{border: none;}}
        #MatchSyncSendConsole QScrollArea, #MatchSyncSendConsole QScrollArea > QWidget,
        #MatchSyncSendConsole QScrollArea > QWidget > QWidget {{background: transparent; border: none;}}
        #MatchSyncSendConsole QListWidget {{background: transparent; border: none; border-radius: 8px;}}
        #MatchSyncSendConsole #SavedTextList {{background: transparent;}}
        #MatchSyncSendConsole QLineEdit {{background: {c['input']}; color: {c['text']};
            border: 1px solid {theme.BORDER_STRONG}; border-radius: {theme.RADIUS_MD}px; padding: 6px 8px;}}
        #MatchSyncSendConsole QLineEdit:focus {{background: {c['raised']};}}
        #MatchSyncSendConsole QPushButton {{background: {c['raised']}; color: {c['text']};
            border: 1px solid {theme.BORDER_STRONG}; border-radius: {theme.RADIUS_MD}px; padding: 5px 10px; min-height: 18px;}}
        #MatchSyncSendConsole QPushButton:hover {{background: {console_hover_color()}; border-color: {c['accent']};}}
        #MatchSyncSendConsole QPushButton:pressed {{background: {c['inset']};}}
        #MatchSyncSendConsole QPushButton:focus {{outline: none;}}
        #MatchSyncSendConsole QPushButton[sendPrimary="true"],
        #MatchSyncSendConsole QPushButton[sendPrimary="true"]:disabled {{background: transparent; border: none;}}
        #MatchSyncSendConsole QPushButton:disabled {{background: {c['raised']}; color: {c['secondary']};}}
        #MatchSyncSendConsole #SendMinimize {{background: transparent;}}
    '''


class SavedTextList(QListWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self._pressed = None
        self._dragging = False
        self._position = QPoint()
        self._start = QPoint()
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(450)
        self._hold.timeout.connect(self._begin_drag)
        self._scroll = QTimer(self)
        self._scroll.setInterval(60)
        self._scroll.timeout.connect(self._move_drag)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)

    def mousePressEvent(self, event):
        position = event.position().toPoint()
        item = self.itemAt(position)
        if event.button() == Qt.RightButton:
            if item is not None:
                item.setData(Qt.UserRole + 4, not item.data(Qt.UserRole + 4))
            event.accept()
            return
        if event.button() == Qt.LeftButton and item is not None:
            rect = self.visualItemRect(item)
            if item.data(Qt.UserRole + 4) and SavedTextDelegate.delete_rect(rect).contains(position):
                self.takeItem(self.row(item))
                self.changed.emit()
                event.accept()
                return
            self._pressed = item
            self._start = self._position = position
            self._hold.start()
        super().mousePressEvent(event)

    def _begin_drag(self):
        if self._pressed is not None:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            self._scroll.start()

    def _move_drag(self):
        if not self._dragging:
            return
        bar = self.verticalScrollBar()
        if self._position.y() < 20:
            bar.setValue(bar.value() - 12)
        elif self._position.y() > self.viewport().height() - 20:
            bar.setValue(bar.value() + 12)
        target = self.itemAt(self._position)
        if target is not None and target is not self._pressed:
            row = self.row(target)
            self.takeItem(self.row(self._pressed))
            self.insertItem(row, self._pressed)
            self.doItemsLayout()

    def mouseMoveEvent(self, event):
        self._position = event.position().toPoint()
        if self._dragging:
            self._move_drag()
            event.accept()
            return
        if (self._position - self._start).manhattanLength() > QApplication.startDragDistance():
            self._hold.stop()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._hold.stop()
        self._scroll.stop()
        dragged = self._dragging
        moved = (event.position().toPoint() - self._start).manhattanLength() > QApplication.startDragDistance()
        pressed, self._pressed = self._pressed, None
        self._dragging = False
        self.setCursor(Qt.PointingHandCursor)
        if event.button() == Qt.RightButton or dragged or moved or pressed is None:
            if dragged:
                self.changed.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        event.accept()


class SavedTextDelegate(QStyledItemDelegate):
    @staticmethod
    def delete_rect(rect):
        return QRectF(rect.right() - 17, rect.top(), 17, 17)

    def sizeHint(self, option, index):
        width = option.fontMetrics.horizontalAdvance(str(index.data() or '')) + 24
        return QSize(max(32, min(width, self.parent().viewport().width() - 12)), 32)

    def paint(self, painter, option, index):
        c = colors()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect.adjusted(1, 1, -1, -1))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c['input'] if option.state & QStyle.State_MouseOver else c['raised']))
        painter.drawRoundedRect(rect, 10, 10)
        if option.state & QStyle.State_HasFocus:
            painter.setPen(QPen(QColor(c['accent']), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 10, 10)
        painter.setFont(option.font)
        painter.setPen(QColor(c['text']))
        text = option.fontMetrics.elidedText(str(index.data() or ''), Qt.ElideRight, max(0, int(rect.width()) - 20))
        painter.drawText(rect.adjusted(10, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        if index.data(Qt.UserRole + 4):
            close = self.delete_rect(option.rect).adjusted(1, 1, -1, -1)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c['accent']))
            painter.drawEllipse(close)
            painter.setPen(QPen(QColor(c['text']), 1.4))
            painter.drawLine(close.topLeft() + QPoint(4, 4), close.bottomRight() - QPoint(4, 4))
            painter.drawLine(close.topRight() + QPoint(-4, 4), close.bottomLeft() + QPoint(4, -4))
        painter.restore()


class RecipientDelegate(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.animations = {}
        self.pointer_change = False

    def animate(self, item, checked):
        view = self.parent()
        key = item.data(Qt.UserRole)
        previous = self.animations.get(key)
        start = previous.currentValue() if previous is not None else float(not checked)
        self.forget(key)
        if not self.pointer_change or not motion.enabled():
            return
        index = QPersistentModelIndex(view.indexFromItem(item))
        animation = QVariantAnimation(self)
        animation.setDuration(180)
        animation.setEasingCurve(motion.THEME_WAVE_EASING)
        animation.setStartValue(start)
        animation.setEndValue(float(checked))
        animation.valueChanged.connect(lambda _value: view.update(QModelIndex(index)))
        animation.finished.connect(lambda: self.forget(key))
        self.animations[key] = animation
        animation.start()

    def forget(self, key):
        animation = self.animations.pop(key, None)
        if animation is not None:
            animation.stop()
            animation.deleteLater()

    def editorEvent(self, event, model, option, index):
        if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease)
                and event.button() == Qt.LeftButton
                and index.flags() & Qt.ItemIsEnabled and index.flags() & Qt.ItemIsUserCheckable
                and option.rect.contains(event.position().toPoint())):
            if event.type() == QEvent.MouseButtonRelease:
                return True
            checked = index.data(Qt.CheckStateRole) == Qt.Checked.value
            self.pointer_change = True
            try:
                return model.setData(index, (Qt.Unchecked if checked else Qt.Checked).value, Qt.CheckStateRole)
            finally:
                self.pointer_change = False
        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index):
        c = colors()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect.adjusted(6, 5, -18, -7))
        enabled = bool(index.flags() & Qt.ItemIsEnabled)
        if not enabled:
            painter.setOpacity(.5)
        compact = bool(self.parent().property('avatarOnly'))
        if compact:
            rect = QRectF(option.rect.adjusted(4, 4, -4, -6))
        checked = index.data(Qt.CheckStateRole)
        selected = (checked == Qt.Checked.value if checked is not None else
                    bool(option.state & QStyle.State_Selected))
        animation = self.animations.get(index.data(Qt.UserRole))
        progress = float(animation.currentValue()) if animation is not None else float(selected)
        painter.setClipRect(option.rect)
        painter.translate(0 if compact else 12 * progress, 0)
        painter.setPen(Qt.NoPen)
        # Paint inside each item's margins so scrolling cannot crop the shadow.
        for layer in range(4, 0, -1):
            spread = layer * .65
            alpha = (3 + (4 - layer) * 3) if theme.is_light() else (5 + (4 - layer) * 4)
            painter.setBrush(QColor(0, 0, 0, alpha))
            shadow = rect.adjusted(-spread, -spread, spread, spread).translated(0, 2)
            painter.drawRoundedRect(shadow, 6 + spread, 6 + spread)
        painter.setBrush(QColor(c['raised']))
        painter.drawRoundedRect(rect, 6, 6)
        if enabled and (progress or option.state & QStyle.State_MouseOver):
            color = theme.qcolor(console_hover_color() if option.state & QStyle.State_MouseOver else theme.ACCENT_SOFT)
            color.setAlphaF(color.alphaF() * max(progress, .5 if option.state & QStyle.State_MouseOver else 0))
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 6, 6)
        avatar = QRectF(rect.left() + 8, rect.center().y() - 16, 32, 32)
        if compact:
            avatar.moveCenter(rect.center())
        pixmap = index.data(Qt.DecorationRole)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            painter.save()
            clip = QPainterPath()
            clip.addEllipse(avatar)
            painter.setClipPath(clip)
            painter.drawPixmap(avatar, pixmap, QRectF(pixmap.rect()))
            painter.restore()
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c['raised']))
            painter.drawEllipse(avatar)
            painter.setPen(QColor(c['text']))
            painter.drawText(avatar, Qt.AlignCenter, str(index.data(Qt.DisplayRole) or '?')[:1])
        if compact:
            painter.restore()
            return
        painter.setPen(Qt.NoPen)
        text = str(index.data(Qt.DisplayRole) or '').split('\n', 1)
        font = QFont(option.font)
        font.setWeight(QFont.Normal)
        metrics = QFontMetrics(font)
        left, width = int(rect.left() + 48), max(0, int(rect.width() - 74))
        line_height = metrics.height()
        top = int(rect.top() + (rect.height() - 2 * line_height) / 2)
        painter.setFont(font)
        painter.setPen(QColor(c['text']))
        painter.drawText(left, top + metrics.ascent(), metrics.elidedText(text[0], Qt.ElideRight, width))
        font.setWeight(QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(c['accent'] if len(text) > 1 and text[1] == '✓' else c['secondary']))
        painter.drawText(left, top + line_height + metrics.ascent(),
                         metrics.elidedText(text[1] if len(text) > 1 else '', Qt.ElideRight, width))
        if checked is not None and selected:
            painter.setPen(QPen(QColor(c['accent']), 1.5))
            x, y = int(rect.right() - 21), int(rect.center().y() - 6)
            painter.drawLine(x, y + 6, x + 4, y + 10)
            painter.drawLine(x + 4, y + 10, x + 12, y + 1)
        painter.restore()

    def sizeHint(self, option, index):
        if self.parent().property('avatarOnly'):
            return QSize(48, 48)
        return QSize(164, max(56, option.fontMetrics.height() * 2 + 16))
