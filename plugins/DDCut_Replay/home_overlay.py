"""Paused home preview labels rendered by mpv, outside the source video."""
import ctypes
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

from ddm import theme
from ddm.ui import circular_pixmap

from .library_widgets import media_type, picture


class HomeOverlay:
    """One top strip, re-uploaded only on pause, metadata or size changes."""

    def __init__(self, preview):
        self.preview = preview
        self.signature = None
        self.avatar_key = None
        self.avatar = None

    def update(self, entry, paused):
        preview = self.preview
        core = preview.core
        if core is None or preview.starting_playback():
            self.signature = None
            return
        if not paused or not entry or preview.height() < 120:
            if self.signature and self.signature[0] == id(core):
                core.overlay_remove(58)
            self.signature = None
            return
        scale = preview.devicePixelRatioF()
        room = entry.get('room') or {}
        name = str(room.get('uname') or '')
        title = str(room.get('title') or entry.get('title') or '')
        avatar_key = entry.get('avatar_path'), room.get('room_id'), room.get('face'), name, scale
        key = id(core), entry['path'], preview.width(), preview.height(), avatar_key, title, entry.get('created_at')
        if self.signature == key:
            return
        if avatar_key != self.avatar_key:
            face = picture(entry, 'avatar_path', room) if name else None
            self.avatar = circular_pixmap(face, round(22 * scale)) if face else None
            if self.avatar:
                self.avatar.setDevicePixelRatio(scale)
            self.avatar_key = avatar_key
        width = preview.width()
        height = 88 if width >= 640 else 76
        image = self.image(width, height, scale)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        gradient = QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QColor(7, 9, 15, 215))
        gradient.setColorAt(.64, QColor(7, 9, 15, 150))
        gradient.setColorAt(1, QColor(7, 9, 15, 0))
        painter.fillRect(0, 0, width, height, gradient)
        font = QFont(preview.font())
        font.setPixelSize(21 if width >= 640 else 17)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        painter.setPen(Qt.white)
        painter.drawText(18, 32 if width >= 640 else 25, painter.fontMetrics().elidedText(title, Qt.ElideRight, width - 36))
        font.setPixelSize(13)
        font.setWeight(QFont.Medium)
        painter.setFont(font)
        left, top = 18, 42 if width >= 640 else 33
        if name:
            if self.avatar:
                painter.drawPixmap(QPointF(left, top), self.avatar)
            else:
                rect = QRectF(left, top, 22, 22)
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.qcolor(theme.ACCENT))
                painter.drawEllipse(rect)
                painter.setPen(Qt.white)
                painter.drawText(rect, Qt.AlignCenter, name[:1])
            left += 29
        painter.setPen(QColor('#e0e6ed'))
        stamp = datetime.fromtimestamp(entry['created_at']).strftime('%m-%d %H:%M') if entry.get('created_at') else ''
        subtitle = '   ·   '.join(filter(None, [name, stamp, media_type(entry)]))
        painter.drawText(left, top + 16, painter.fontMetrics().elidedText(subtitle, Qt.ElideRight, width - left - 18))
        painter.end()
        self.upload(core, 58, image, 0, 0)
        self.signature = key

    @staticmethod
    def image(width, height, scale):
        image = QImage(round(width * scale), round(height * scale), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(0)
        return image

    @staticmethod
    def upload(core, index, image, x, y):
        data = ctypes.c_ubyte.from_buffer(image.bits())
        core.overlay_add(index, x, y, '&' + str(ctypes.addressof(data)), 0, 'bgra',
                         image.width(), image.height(), image.bytesPerLine())
