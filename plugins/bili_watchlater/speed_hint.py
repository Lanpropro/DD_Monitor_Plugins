"""Mouse-transparent speed feedback above the native video surface."""
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .vod_surface import _push_layered_alpha, video_geometry


class VodSpeedHint(QWidget):
    def __init__(self, tile, speed=None):
        super().__init__(tile)
        self.setObjectName("watchlaterSpeedHint")
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self._holding = speed is None
        self.setAccessibleName("倍速播放中" if self._holding else f"播放倍速 {speed:g}×")
        self._image = QImage()
        self._layered = False
        tile.video.installEventFilter(self)
        self._controls = getattr(tile, 'controls', None)
        if self._controls is not None:
            self._controls.installEventFilter(self)
        self._place()
        self.show()
        self.raise_()

    def _place(self):
        area = video_geometry(self.parentWidget())
        scale = max(0, min(1, (area.width() - 8) / 130, (area.height() - 4) / 52))
        width, height = round(130 * scale), round(34 * scale)
        self.setGeometry(area.x() + (area.width() - width) // 2,
                         area.y() + round(18 * scale), width, height)

    def eventFilter(self, watched, event):
        if watched is self._controls:
            if (event.type() == QEvent.DynamicPropertyChange
                    and bytes(event.propertyName()) == b'playbackGlassOpacity'):
                # A Windows layered child may receive no Qt paint event after update().
                if self.isVisible() and not self.size().isEmpty():
                    self._update_image()
                    if not self._layered:
                        self.update()
        elif event.type() in (QEvent.Move, QEvent.Resize):
            self._place()
        return False

    def _render(self):
        ratio = self.devicePixelRatioF()
        image = QImage(self.size() * ratio, QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            painter.scale(self.width() / 130, self.height() / 34)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            opacity = self._controls.property('playbackGlassOpacity') if self._controls is not None else None
            opacity = 65 if opacity is None else opacity
            painter.setBrush(QColor(20, 21, 25, round(255 * opacity / 100)))
            painter.drawRoundedRect(QRectF(0, 0, 130, 34), 4, 4)
            if self._holding:
                triangle = QPainterPath()
                triangle.moveTo(0, 1.4)
                triangle.quadTo(0, -0.5, 1.7, 0.4)
                triangle.lineTo(7.4, 3.8)
                triangle.quadTo(9.2, 5, 7.4, 6.2)
                triangle.lineTo(1.7, 9.6)
                triangle.quadTo(0, 10.5, 0, 8.6)
                triangle.closeSubpath()
                for i, alpha in enumerate((58, 112, 166)):
                    path = triangle.translated(16 + i * 10.5, 12)
                    if opacity < 55:
                        painter.strokePath(path, QPen(QColor(0, 0, 0, 170), 1.2))
                    painter.fillPath(path, QColor(255, 255, 255, alpha))
            font = QFont("Microsoft YaHei UI")
            font.setPixelSize(12)
            font.setBold(True)
            painter.setFont(font)
            rect = QRectF(52, 0, 64, 34) if self._holding else QRectF(0, 0, 130, 34)
            if opacity < 55:
                painter.setPen(QColor(0, 0, 0, 170))
                for x, y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    painter.drawText(rect.translated(x, y), Qt.AlignCenter, self.accessibleName())
            painter.setPen(Qt.white)
            painter.drawText(rect, Qt.AlignCenter, self.accessibleName())
        finally:
            painter.end()
        return image

    def _update_image(self):
        self._image = self._render()
        self._layered = _push_layered_alpha(self, self._image)

    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        if self._image.size() != self.size() * ratio or self._image.devicePixelRatio() != ratio:
            self._update_image()
        if not self._layered:
            painter = QPainter(self)
            painter.drawImage(0, 0, self._image)
            painter.end()
