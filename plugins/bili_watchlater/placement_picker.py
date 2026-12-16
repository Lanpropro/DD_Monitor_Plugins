"""Keyboard-accessible destination map, using a read-only wall snapshot."""
from PySide6.QtCore import QEvent, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QLayout, QVBoxLayout, QWidget
from ddm import theme
from ddm.ui import HintLabel, continuous_path
from .button_feedback import FocusVisible
from .gallery_controls import ElidedLabel
from .page_shell import InlinePanel, background_color, card_color


class CellChoice(FocusVisible, QAbstractButton):
    def __init__(self, cell, parent):
        super().__init__(parent)
        self.cell = cell
        self.setEnabled(cell.target is not None)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
        action = '置入视频' if cell.kind == 'empty' else '替换视频' if self.isEnabled() else '不可置入'
        self.setAccessibleName(f'第 {cell.index + 1} 格 · {cell.title} · {action}')
        self.setToolTip(self.accessibleName())
        theme.signals().changed.connect(self.update)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        inset = 1 if self.height() < 32 else 2
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        if rect.isEmpty():
            return
        path = continuous_path(rect, theme.RADIUS_MD)
        painter.setClipPath(path)
        fill = theme.mix(card_color(), theme.TEXT1, .05) if self.underMouse() and self.isEnabled() else card_color()
        painter.fillPath(path, theme.qcolor(fill))
        image = self.cell.image
        if image is not None and not image.isNull():
            source = QRectF(image.rect())
            ratio = rect.width() / max(1, rect.height())
            if source.width() / max(1, source.height()) > ratio:
                width = source.height() * ratio
                source.adjust((source.width() - width) / 2, 0, -(source.width() - width) / 2, 0)
            else:
                height = source.width() / ratio
                source.adjust(0, (source.height() - height) / 2, 0, -(source.height() - height) / 2)
            painter.drawPixmap(rect, image, source)
            painter.fillRect(rect, QColor(0, 0, 0, 75))
        painter.setClipping(False)
        highlight = self.isEnabled() and (self.underMouse() or self.focus_outline() or self.isDown())
        painter.setPen(QPen(theme.qcolor(theme.ACCENT if highlight else theme.BORDER_STRONG),
                            1.8 if self.focus_outline() else 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(theme.qcolor('#ffffff' if image is not None and not image.isNull() else theme.TEXT2))
        if rect.height() < self.fontMetrics().height() * 2 + 10 or rect.width() < 60:
            text = '弹幕' if self.cell.kind == 'chat' else str(self.cell.index + 1)
            if rect.height() < self.fontMetrics().height() or rect.width() < self.fontMetrics().horizontalAdvance(text):
                font = painter.font()
                font.setPixelSize(max(7, int(min(rect.height() * .76, rect.width() / len(text)))))
                painter.setFont(font)
            painter.drawText(rect, Qt.AlignCenter, text)
            return
        painter.drawText(rect.adjusted(9, 4, -9, -4), Qt.AlignTop | Qt.AlignLeft, str(self.cell.index + 1))
        if self.cell.kind == 'empty' and rect.height() > 55:
            center = rect.center()
            painter.drawLine(int(center.x() - 8), int(center.y()), int(center.x() + 8), int(center.y()))
            painter.drawLine(int(center.x()), int(center.y() - 8), int(center.x()), int(center.y() + 8))
        label = self.fontMetrics().elidedText(self.cell.title, Qt.ElideRight, max(1, int(rect.width()) - 18))
        painter.drawText(rect.adjusted(9, 4, -9, -6), Qt.AlignBottom | Qt.AlignHCenter, label)


class LayoutMap(QWidget):
    chosen = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.buttons = []
        self.snapshot = None

    def set_snapshot(self, snapshot, preferred=None):
        for button in self.buttons:
            button.hide()
            button.deleteLater()
        self.snapshot = snapshot
        self.buttons = []
        for cell in snapshot.cells:
            button = CellChoice(cell, self)
            button.clicked.connect(lambda checked=False, index=cell.index: self.chosen.emit(index))
            self.buttons.append(button)
            button.show()
        self._arrange()
        focus = next((button for button in self.buttons if button.cell.target is preferred and button.isEnabled()), None)
        if focus is None:
            focus = next((button for button in self.buttons if button.cell.kind == 'empty'), None)
        if focus is not None:
            focus.setFocus()

    def _arrange(self):
        if self.snapshot is None:
            return
        aspect = self.snapshot.aspect
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        width = min(area.width(), area.height() * aspect)
        height = width / aspect
        canvas = QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)
        for button in self.buttons:
            rect = button.cell.rect
            button.setGeometry(round(canvas.x() + rect.x() * width), round(canvas.y() + rect.y() * height),
                               max(1, round(rect.width() * width)), max(1, round(rect.height() * height)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()


class PlacementPicker(InlinePanel):
    cell_chosen = Signal(int)

    def __init__(self, item, snapshot, preferred=None, parent=None, *, on_cover=False):
        super().__init__(parent)
        self.item = item
        self.on_cover = on_cover
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setCursor(Qt.ArrowCursor)
        outer = QVBoxLayout(self)
        outer.setSizeConstraint(QLayout.SetNoConstraint)
        margin = 3 if on_cover else 12
        outer.setContentsMargins(margin, margin, margin, margin)
        outer.setSpacing(2)
        if not on_cover:
            # A sidebar request may refer to a video outside the current filter.
            title = ElidedLabel(self)
            title.set_full_text(f'选择置入位置 · {item.title}')
            title.setToolTip(item.title)
            outer.addWidget(title)
        self.map = LayoutMap(self)
        self.map.chosen.connect(self.cell_chosen)
        outer.addWidget(self.map, 1)
        self.hint = HintLabel(snapshot.title, self)
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setAlignment(Qt.AlignCenter)
        outer.addWidget(self.hint)
        self._fit_parent()
        self.refresh_layout(snapshot, preferred)

    def _fit_parent(self):
        area = self.parentWidget().rect()
        if not self.on_cover:
            bounds = QRect(0, 0, min(420, area.width()), min(260, area.height()))
            bounds.moveCenter(area.center())
            area = bounds
        self.setGeometry(area)

    def showEvent(self, event):
        self._fit_parent()
        QApplication.instance().installEventFilter(self)
        super().showEvent(event)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)
        # Filtering can remove the entire card before its cover receives Hide.
        if not self._finished:
            self.reject()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.MouseButtonPress and isinstance(watched, QWidget):
            if watched is not self and not self.isAncestorOf(watched):
                self.reject()
        elif kind == QEvent.WindowDeactivate and watched is self.window():
            self.reject()
        elif kind == QEvent.Resize and watched is self.parentWidget():
            self._fit_parent()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = theme.qcolor(background_color())
        if self.on_cover:
            color.setAlpha(232)
        painter.fillPath(continuous_path(QRectF(self.rect()), theme.RADIUS_MD), color)

    def refresh_layout(self, snapshot, preferred=None, *, changed=False):
        self.map.setVisible(bool(snapshot.cells))
        self.map.set_snapshot(snapshot, preferred)
        if not any(cell.target is not None for cell in snapshot.cells):
            text = '没有可置入视频的格子'
        elif changed:
            text = '布局已变化，请重新选择'
        else:
            text = '' if self.on_cover else f'{snapshot.title} · 点击空格置入，点击已有内容替换'
        self.hint.setText(text)
        self.hint.setVisible(bool(text))
