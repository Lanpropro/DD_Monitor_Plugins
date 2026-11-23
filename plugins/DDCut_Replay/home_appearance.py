"""Overview appearance preferences and the background behind its cards."""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from ddm import theme


MATERIALS = (('跟随本体', 'follow'), ('毛玻璃', 'glass'), ('纯色', 'solid'))
POSITIONS = (('素材库在左', 'library'), ('快捷回看在左', 'watch'))


def overview_appearance(preferences):
    material = preferences.get('home_material')
    placement = preferences.get('home_placement')
    opacity = preferences.get('home_glass_opacity', 65)
    return (material if material in ('glass', 'solid') else 'follow',
            max(0, min(100, opacity)) if type(opacity) is int else 65,
            'watch' if placement == 'watch' else 'library')


def translucent(color, opacity):
    color = theme.qcolor(color)
    return f'rgba({color.red()}, {color.green()}, {color.blue()}, {opacity / 100:.2f})'


class OverviewSurface(QWidget):
    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.material = 'follow'
        self.opacity = 65
        self.image = QImage()
        self.glass_layer = QImage()
        changed = getattr(context, 'workspace_background_changed', None)
        if changed is not None:
            changed.connect(self.refresh_background)
        theme.signals().changed.connect(self.refresh_background)

    def set_material(self, material, opacity):
        self.opacity = opacity
        if self.material != material:
            self.material = material
            self.refresh_background()
        else:
            self.glass_layer = QImage()
            self.update()

    def refresh_background(self, *_):
        read_image = getattr(self.context, 'workspace_background_image', None)
        image = read_image() if self.material == 'glass' and read_image is not None else QImage()
        # Cache a small smooth version of the static artwork. The controls and video
        # surfaces are painted separately; changing opacity does not fetch the image.
        self.image = image.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not image.isNull() else image
        self.glass_layer = QImage()
        self.update()

    def render_glass(self, size):
        glass = QImage(size, QImage.Format_ARGB32_Premultiplied)
        glass.fill(Qt.transparent)
        width, height = glass.width(), glass.height()
        painter = QPainter(glass)
        if not self.image.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            scale = max(width / self.image.width(), height / self.image.height())
            iw, ih = self.image.width() * scale, self.image.height() * scale
            painter.drawImage(QRectF((width - iw) / 2, (height - ih) / 2, iw, ih), self.image)
        tint = theme.qcolor(theme.BG)
        tint.setAlpha(round(255 * self.opacity / 100))
        painter.fillRect(glass.rect(), tint)
        # Fade the artwork and the tint together into the host background.
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        edge = min(12, width / 2, height / 2)
        for rect, start, end in (
            (QRectF(0, 0, edge, height), (0, 0), (edge, 0)),
            (QRectF(width - edge, 0, edge, height), (width, 0), (width - edge, 0)),
            (QRectF(0, 0, width, edge), (0, 0), (0, edge)),
            (QRectF(0, height - edge, width, edge), (0, height), (0, height - edge)),
        ):
            fade = QLinearGradient(*start, *end)
            fade.setColorAt(0, Qt.transparent)
            fade.setColorAt(1, Qt.black)
            painter.fillRect(rect, fade)
        painter.end()
        return glass

    def paintEvent(self, event):
        if self.material == 'follow':
            return super().paintEvent(event)
        painter = QPainter(self)
        if self.material == 'solid':
            painter.fillRect(self.rect(), theme.qcolor(theme.BG))
            return
        size = QSize(max(2, self.width() // 3), max(2, self.height() // 3))
        if self.glass_layer.size() != size:
            self.glass_layer = self.render_glass(size)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self.glass_layer)
