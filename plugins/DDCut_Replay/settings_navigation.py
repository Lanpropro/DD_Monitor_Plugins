"""The floating category rail and the settings page rail."""
from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QInputDevice, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QWidget

from ddm import theme
from ddm.motion import CONTROL_FEEDBACK_MS, THEME_WAVE_EASING, enabled as motion_enabled


def category_icon(path, normal, selected):
    icon = QIcon()
    for color, mode in ((normal, QIcon.Normal), (selected, QIcon.Selected)):
        color = theme.qcolor(color)
        pixmap = QPixmap(36, 36)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.transparent)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-opacity="{color.alphaF():.3f}" '
               'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
               f'{path}</svg>')
        painter = QPainter(pixmap)
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(1, 1, 16, 16))
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


class RailDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        self.initStyleOption(option, index)
        if not index.flags() & Qt.ItemIsSelectable:
            painter.save()
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawText(option.rect.adjusted(11, 4, 0, 0), Qt.AlignVCenter, option.text)
            painter.restore()
            return
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        rect = QRectF(option.rect).adjusted(1, 0, -1, 0)
        rail = self.parent()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected or hovered:
            painter.setPen(Qt.NoPen)
            fill = theme.ACCENT_SOFT if rail.property('grouped') else theme.TEXT1
            painter.setBrush(theme.qcolor(fill if selected else theme.CONTENT_HOVER))
            radius = rect.height() / 2 if rail.primary else 8
            painter.drawRoundedRect(rect, radius, radius)
        icon_x = rect.left() + 12
        if rail.primary:
            centered = rect.center().x() - 9
            icon_x = centered + (icon_x - centered) * rail.expansion
        icon_rect = QRectF(icon_x, rect.center().y() - 9, 18, 18).toRect()
        option.icon.paint(painter, icon_rect, mode=QIcon.Selected if selected else QIcon.Normal)
        painter.setFont(option.font)
        ink = theme.ACCENT if rail.property('grouped') else theme.BG
        painter.setPen(theme.qcolor(ink if selected else theme.TEXT1))
        if rail.primary:
            painter.setClipRect(rect)
            painter.setOpacity(rail.expansion)
        painter.drawText(rect.adjusted(37, 0, -5, 0), Qt.AlignVCenter, option.text)
        painter.restore()


class SettingsIndex(QListWidget):
    """Wide layout. Navigation and page construction stay in HomeSettings."""
    primary = False

    def __init__(self, catalog):
        super().__init__()
        self.setAccessibleName('插件设置目录')
        self.setProperty('customItemSurface', True)
        self.setProperty('grouped', True)
        self.setItemDelegate(RailDelegate(self))
        self.setMouseTracking(True)
        self.setFixedWidth(156)
        self.setSpacing(3)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.pages = {}
        for category, (title, _, entries) in enumerate(catalog):
            heading = QListWidgetItem(title, self)
            heading.setSizeHint(QSize(0, 32))
            heading.setFlags(Qt.NoItemFlags)
            for section, (label, glyph, _) in enumerate(entries):
                item = QListWidgetItem(label, self)
                item.setData(Qt.UserRole, (category, section))
                item.setData(Qt.UserRole + 1, glyph)
                item.setSizeHint(QSize(0, 42))
                self.pages[category, section] = item

    def apply_theme(self):
        card = theme.CONTENT if theme.is_light() else '#25292f'
        border = theme.BORDER
        if self.window().property('settings_glass_enabled'):
            card = border = 'transparent'
        self.setStyleSheet(f'QListWidget {{background:{card}; border:1px solid {border};'
                           'border-radius:10px; padding:6px; font-size:14px; outline:none;}')
        self.viewport().setAutoFillBackground(False)
        for item in self.pages.values():
            item.setIcon(category_icon(item.data(Qt.UserRole + 1), theme.TEXT2, theme.ACCENT))


class SettingsRail(QListWidget):
    expansionChanged = Signal()
    COMPACT_WIDTH = 44
    EXPANDED_WIDTH = 138

    def __init__(self, label, *, primary=False, parent=None):
        super().__init__(parent)
        self.primary = primary
        self.expansion = 0.0
        self._mouse_inside = False
        self._keyboard_focus = False
        self._expand = QVariantAnimation(self)
        self._expand.setDuration(CONTROL_FEEDBACK_MS)
        self._expand.setEasingCurve(THEME_WAVE_EASING)
        self._expand.valueChanged.connect(self._set_expansion)
        self.setAccessibleName(label)
        self.setProperty('customItemSurface', True)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet('QListWidget {background: transparent; border: none;}')
        self.viewport().setAutoFillBackground(False)
        self.setItemDelegate(RailDelegate(self))
        self.setMouseTracking(True)
        self.setSpacing(3)
        self.setFixedWidth(self.COMPACT_WIDTH if primary else 122)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def fill(self, entries):
        self.clear()
        for title, glyph, *_ in entries:
            item = QListWidgetItem(title, self)
            item.setData(Qt.UserRole, glyph)
            item.setToolTip(title)
            item.setSizeHint(QSize(0, 38))
        self.setFixedHeight(self.count() * 44 + 2)
        self.refresh_icons()

    def refresh_icons(self):
        for index in range(self.count()):
            item = self.item(index)
            item.setIcon(category_icon(item.data(Qt.UserRole), theme.TEXT1, theme.BG))

    def set_expanded(self, expanded, *, animate):
        self._expand.stop()
        target = float(expanded)
        if animate and self.expansion != target and motion_enabled():
            self._expand.setStartValue(self.expansion)
            self._expand.setEndValue(target)
            self._expand.start()
        else:
            self._set_expansion(target)

    def _set_expansion(self, progress):
        self.expansion = progress
        self.setFixedWidth(round(self.COMPACT_WIDTH + (self.EXPANDED_WIDTH - self.COMPACT_WIDTH) * progress))
        self.expansionChanged.emit()
        self.viewport().update()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.primary and event.device().type() == QInputDevice.DeviceType.Mouse:
            self._mouse_inside = True
            self.set_expanded(True, animate=not self._keyboard_focus)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.primary:
            self._mouse_inside = False
            self.set_expanded(self._keyboard_focus, animate=not self._keyboard_focus)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.primary and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason):
            self._keyboard_focus = True
            self.set_expanded(True, animate=False)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.primary and self._keyboard_focus:
            self._keyboard_focus = False
            self.set_expanded(self._mouse_inside, animate=False)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.primary:
            self._mouse_inside = self._keyboard_focus = False
            self.set_expanded(False, animate=False)


class SettingsIsland(QWidget):
    """An owned tool window with its own transparent surface and no backdrop."""

    def __init__(self, parent):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.rail = SettingsRail('插件设置大类', primary=True, parent=self)
        self.rail.move(7, 7)
        self.rail.expansionChanged.connect(self.sync_size)
        self.close_shortcut = QShortcut(Qt.Key_Escape, self)
        self.close_shortcut.activated.connect(parent.reject)

    def sync_size(self):
        self.resize(self.rail.width() + 17, self.rail.height() + 18)
        self.update()

    def focus_rail(self, reason):
        self.activateWindow()
        self.rail.setFocus(reason)

    def focusNextPrevChild(self, next):
        owner = self.parentWidget()
        target = owner.subnavigation if next else owner.window_header.close_button
        owner.activateWindow()
        target.setFocus(Qt.TabFocusReason if next else Qt.BacktabFocusReason)
        return True

    def closeEvent(self, event):
        owner = self.parentWidget()
        if owner.isVisible():
            owner.reject()
        event.setAccepted(not owner.isVisible())

    def outline(self):
        radius = 27 - 6 * self.rail.expansion
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0, 0, -3, -5), radius, radius)
        return path

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outline = self.outline()
        painter.fillPath(outline.translated(2, 4), QColor(10, 12, 16, 42))
        painter.setPen(QPen(theme.qcolor(theme.BORDER_STRONG), 1))
        painter.setBrush(theme.qcolor(theme.ELEVATED))
        painter.drawPath(outline)
