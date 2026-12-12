"""Paused home preview labels rendered by mpv, outside the source video."""
import ctypes
from datetime import datetime

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

from .library_widgets import media_type


class HomeOverlay:
    """Two small OSD strips, re-uploaded only on pause, source or size changes."""

    def __init__(self, preview):
        self.preview = preview
        self.signature = None

    def update(self, entry, paused):
        preview = self.preview
        core = preview.core
        if core is None or preview.starting_playback():
            self.signature = None
            return
        if not paused or not entry:
            if self.signature and self.signature[0] == id(core):
                core.overlay_remove(58)
                core.overlay_remove(59)
            self.signature = None
            return
        scale = preview.devicePixelRatioF()
        key = id(core), entry['path'], preview.width(), preview.height(), scale
        if self.signature == key or preview.height() < 120:
            return
        width = preview.width()
        height = 84 if width >= 640 else 67
        image = self.image(width, height, scale)
        painter = QPainter(image)
        gradient = QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QColor(7, 9, 15, 0))
        gradient.setColorAt(1, QColor(7, 9, 15, 235))
        painter.fillRect(0, 0, width, height, gradient)
        room = entry.get('room') or {}
        font = QFont(preview.font())
        font.setPixelSize(21 if width >= 640 else 17)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        painter.setPen(Qt.white)
        title = str(room.get('title') or entry.get('title') or '')
        painter.drawText(18, height - 34, painter.fontMetrics().elidedText(title, Qt.ElideRight, width - 36))
        font.setPixelSize(13)
        font.setWeight(QFont.Medium)
        painter.setFont(font)
        painter.setPen(QColor('#e0e6ed'))
        stamp = datetime.fromtimestamp(entry['created_at']).strftime('%m-%d %H:%M') if entry.get('created_at') else ''
        subtitle = '   ·   '.join(filter(None, [room.get('uname'), stamp, media_type(entry)]))
        painter.drawText(18, height - 10, painter.fontMetrics().elidedText(subtitle, Qt.ElideRight, width - 36))
        painter.end()
        self.upload(core, 58, image, 0, round(preview.height() * scale) - image.height())
        badge = self.image(86, 29, scale)
        painter = QPainter(badge)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(8, 11, 18, 191))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(0, 0, 86, 29), 6, 6)
        painter.setPen(Qt.white)
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, 86, 29), Qt.AlignCenter, '↶  快捷回看')
        painter.end()
        self.upload(core, 59, badge, round(14 * scale), round(14 * scale))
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
