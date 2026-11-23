"""Overview appearance preferences and the background behind its cards."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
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
            self.update()

    def refresh_background(self, *_):
        read_image = getattr(self.context, 'workspace_background_image', None)
        image = read_image() if self.material == 'glass' and read_image is not None else QImage()
        # Cache a small smooth version of the static artwork. The controls and video
        # surfaces are painted separately; changing opacity does not fetch the image.
        self.image = image.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not image.isNull() else image
        self.update()

    def paintEvent(self, event):
        if self.material == 'follow':
            return super().paintEvent(event)
        painter = QPainter(self)
        if not self.image.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            scale = max(self.width() / self.image.width(), self.height() / self.image.height())
            width, height = self.image.width() * scale, self.image.height() * scale
            painter.drawImage(QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height), self.image)
        tint = theme.qcolor(theme.BG)
        if self.material == 'glass':
            tint.setAlpha(round(255 * self.opacity / 100))
        painter.fillRect(self.rect(), tint)
