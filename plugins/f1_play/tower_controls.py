"""Qt controls for selecting a commentary source and operating its telemetry crop."""
from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QFont, QPainter, QPalette, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QListView, QPushButton,
                               QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionComboBox,
                               QStylePainter, QVBoxLayout)

from ddm import theme
from ddm.corner_geometry import continuous_path
from ddm.follow_folders import PLATFORM_NAMES
from ddm.images import load_room_avatar
from ddm.panel_resize import resize_edges, set_resize_cursor
from ddm.room_artwork import platform_icon, room_platform
from ddm.settings_window import SettingsTitleBar
from ddm.widgets import circular_pixmap


PLATFORM_ROLE = Qt.UserRole + 1
GLYPHS = {
    'trophy': 'M7 4h10v5a5 5 0 0 1-10 0V4ZM7 6H3v2c0 2 2 3 4 3m10-5h4v2c0 2-2 3-4 3m-5 3v5m-4 1h8',
    'crop': 'M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3',
    'zoom': 'M15 3h6v6m0-6-7 7M3 15v6h6m-6 0 7-7',
    'enhance': 'm10 3 2.1 5.9L18 11l-5.9 2.1L10 19l-2.1-5.9L2 11l5.9-2.1ZM19 3v6m-3-3h6m-3 8v6m-3-3h6',
    'reset': 'M3 5v5h5m-5 0a9 9 0 1 1 2 9',
}


class TelemetryCropDialog(QDialog):
    def __init__(self, parent, canvas):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle('框选副路遥测面板')
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setProperty('customControlSurface', True)
        self.setMouseTracking(True)
        theme.signals().changed.connect(self.update)
        self.resize(QSize(900, 600).boundedTo(self.screen().availableGeometry().size()))

        titlebar = SettingsTitleBar(self)
        titlebar.row.setContentsMargins(0, 0, 0, 0)
        titlebar.breadcrumb.setObjectName('SettingsTitle')
        titlebar.breadcrumb.setText(self.windowTitle())
        titlebar.close_button.setToolTip('关闭遥测选区')
        titlebar.close_button.setAccessibleName('关闭遥测选区')
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        confirm = buttons.button(QDialogButtonBox.Ok)
        confirm.setObjectName('PrimaryButton')
        confirm.setText('确定')
        confirm.setStyleSheet(f'QPushButton#PrimaryButton:disabled {{ background: {theme.ELEVATED}; '
                              f'color: {theme.TEXT3}; border: 1px solid {theme.BORDER}; '
                              f'border-radius: {theme.CONTROL_HEIGHT // 2}px; }}')
        cancel = buttons.button(QDialogButtonBox.Cancel)
        cancel.setObjectName('IconButton')
        cancel.setText('取消')
        confirm.setEnabled(canvas.selection_ready)
        canvas.selection_finished.connect(lambda: confirm.setEnabled(canvas.selection_ready))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 20)
        layout.setSpacing(10)
        layout.addWidget(titlebar)
        layout.addWidget(canvas, 1)
        layout.addWidget(buttons)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = continuous_path(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 22)
        painter.fillPath(path, theme.qcolor(theme.BG))
        painter.setPen(QPen(theme.qcolor(theme.BORDER_STRONG), 1))
        painter.drawPath(path)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            edges = resize_edges(self, event.position().toPoint())
            if edges and self.windowHandle().startSystemResize(edges):
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        set_resize_cursor(self, resize_edges(self, event.position().toPoint()))
        super().mouseMoveEvent(event)


class TelemetryButton(QPushButton):
    def __init__(self, kind, label):
        super().__init__()
        self.path = GLYPHS[kind]
        self.setFixedSize(28, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setStyleSheet('QPushButton { border: 0; border-radius: 6px; background: transparent; }'
                           'QPushButton:focus { border: 1px solid palette(highlight); }')

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.isEnabled() and (self.isChecked() or self.underMouse()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.ACCENT_SOFT if self.isChecked() else theme.CONTENT_HOVER))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        if not self.isEnabled():
            painter.setOpacity(.48)
        color = self.palette().color(QPalette.Highlight if self.isChecked() else QPalette.WindowText).name()
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'<path d="{self.path}" fill="none" stroke="{color}" stroke-width="1.7" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        glyph = QRectF(0, 0, 16, 16)
        glyph.moveCenter(QRectF(self.rect()).center())
        QSvgRenderer(QByteArray(svg.encode())).render(painter, glyph)


def paint_identity(painter, rect, index, font, palette, popup):
    name = index.data(Qt.DisplayRole) or ''
    room = index.data(Qt.UserRole)
    metrics = painter.fontMetrics()
    text_color = palette.color(QPalette.Text)
    painter.setPen(text_color)
    if room is None:
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter,
                         metrics.elidedText(name, Qt.ElideRight, rect.width()))
        return

    size = 28 if popup else 20
    avatar = QRect(rect.left(), rect.center().y() - size // 2, size, size)
    image = load_room_avatar(room)
    if image is not None and not image.isNull():
        painter.drawPixmap(avatar, circular_pixmap(image, size))
    else:
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.qcolor(theme.CONTENT_HOVER))
        painter.drawEllipse(avatar)
        painter.setPen(text_color)
        painter.drawText(avatar, Qt.AlignCenter, name[:1])

    kind = index.data(PLATFORM_ROLE)
    platform = PLATFORM_NAMES.get(kind, 'IPTV' if kind == 'm3u' else kind or '直播')
    text = rect.adjusted(size + 7, 0, 0, 0)
    label_font = QFont(font)
    label_font.setPointSizeF(max(8., font.pointSizeF() - 1))
    painter.setFont(label_font)
    label_width = painter.fontMetrics().horizontalAdvance(platform)
    painter.setFont(font)
    if popup:
        name_rect = text.adjusted(0, 0, 0, -text.height() // 2 + 2)
        platform_rect = text.adjusted(0, text.height() // 2, 0, 0)
    else:
        label_width = min(label_width, text.width() // 3)
        name_rect = text.adjusted(0, 0, -label_width - 20, 0)
        platform_rect = QRect(text.right() - label_width - 15, text.y(), label_width + 15, text.height())
    painter.setPen(text_color)
    painter.drawText(name_rect, Qt.AlignLeft | Qt.AlignVCenter,
                     metrics.elidedText(name, Qt.ElideRight, name_rect.width()))
    if kind:
        logo = QRect(platform_rect.left(), platform_rect.center().y() - 6, 12, 12)
        platform_icon(kind).paint(painter, logo)
    painter.setFont(label_font)
    painter.setPen(palette.color(QPalette.WindowText))
    platform_rect.adjust(15, 0, 0, 0)
    painter.drawText(platform_rect, Qt.AlignLeft | Qt.AlignVCenter,
                     painter.fontMetrics().elidedText(platform, Qt.ElideRight, platform_rect.width()))


class SourceDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(174, max(42 if index.data(Qt.UserRole) else 34, option.fontMetrics.height() * 2 + 6))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(option.font)
        selected = index.row() == self.parent().currentIndex()
        active = option.state & (QStyle.State_Selected | QStyle.State_MouseOver)
        background = QRectF(option.rect).adjusted(2, 1, -2, -1)
        if active or selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.CONTENT_HOVER))
            painter.drawRoundedRect(background, 5, 5)
        paint_identity(painter, option.rect.adjusted(9, 0, -25, 0), index, option.font, option.palette, True)
        if selected:
            center = option.rect.center()
            painter.setPen(theme.qcolor(theme.ACCENT))
            x, y = option.rect.right() - 16, center.y()
            painter.drawLine(x, y, x + 3, y + 3)
            painter.drawLine(x + 3, y + 3, x + 9, y - 3)
        painter.restore()


class TelemetrySource(QComboBox):
    def __init__(self):
        super().__init__()
        self.entries = None
        self.setAccessibleName('遥测画面来源')
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMaxVisibleItems(8)
        view = QListView(self)
        self.setView(view)
        view.setMouseTracking(True)
        view.setItemDelegate(SourceDelegate(self))
        self.set_sources({})

    def set_sources(self, rooms):
        entries = [(key, row.label(), getattr(row.platform, 'kind', None) or room_platform({'room_id': key}))
                   for key, row in rooms.items()]
        if entries == self.entries:
            return
        self.entries = entries
        chosen = self.currentData()
        self.clear()
        self.addItem('自动选择', None)
        for key, name, kind in entries:
            self.addItem(name, key)
            self.setItemData(self.count() - 1, kind, PLATFORM_ROLE)
            self.setItemData(self.count() - 1, f'{name}，{PLATFORM_NAMES.get(kind, kind)}', Qt.AccessibleTextRole)
        self.setCurrentIndex(max(0, self.findData(chosen)))

    def paintEvent(self, event):
        painter = QStylePainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self.font())
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = ''
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        rect = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        index = self.model().index(self.currentIndex(), self.modelColumn(), self.rootModelIndex())
        paint_identity(painter, rect.adjusted(2, 0, -2, 0), index, self.font(), self.palette(), False)
