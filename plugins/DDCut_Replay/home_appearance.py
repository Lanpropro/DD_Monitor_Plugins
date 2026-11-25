"""Overview appearance preferences and the surface shared by its cards."""
from PySide6.QtCore import QObject, QPoint, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QFrame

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


def overview_controls_style(material):
    color = theme.qcolor(theme.CONTENT_HOVER)
    rgb = f'{color.red()}, {color.green()}, {color.blue()}'
    fill, hover = ((f'rgba({rgb}, 87)', f'rgba({rgb}, 179)') if material == 'glass'
                   else (color.name(), theme.qcolor(theme.ELEVATED).name()))
    return f'''
        #replayRecordingRow[compactOverview="true"], #replayWorkspaceShortcut,
        #replayMonitorOverflow, #replayOverviewUpload, #replayOverviewType {{
            background: {fill}; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;
            padding: 0;
        }}
        #replayOverviewType {{padding-left: 9px; padding-right: 6px;}}
        #replayOverviewType::drop-down {{subcontrol-origin: padding;}}
        #replayRecordingRow[compactOverview="true"][overviewAction="true"]:hover,
        #replayWorkspaceShortcut:hover, #replayWorkspaceShortcut:focus, #replayMonitorOverflow:hover,
        #replayMonitorOverflow:focus, #replayOverviewUpload:hover, #replayOverviewUpload:focus,
        #replayOverviewType:hover, #replayOverviewType:focus, #replayOverviewType:on {{
            background: {hover}; border-color: {theme.ACCENT};
        }}
        #replayWorkspaceShortcut:pressed, #replayMonitorOverflow:pressed, #replayOverviewUpload:pressed {{
            background: {theme.ACCENT_SOFT};
        }}
        #replayOverviewStatus, #replayCompactRecordingAction {{
            color: {theme.ACCENT}; background: {theme.ACCENT_SOFT}; border: 1px solid transparent;
            border-radius: 6px; padding: 2px 5px;
        }}
        #replayCompactRecordingAction:hover, #replayCompactRecordingAction:focus {{
            border-color: {theme.ACCENT};
        }}
    '''


class OverviewCardMaterial(QObject):
    def __init__(self, context, canvas):
        super().__init__(canvas)
        self.context = context
        self.canvas = canvas
        self.cards = []
        self.material = 'follow'
        self.opacity = 65
        self.image = QImage()
        changed = getattr(context, 'workspace_background_changed', None)
        if changed is not None:
            changed.connect(self.refresh_background)
        theme.signals().changed.connect(self.update_cards)

    def set_material(self, material, opacity):
        self.opacity = opacity
        if self.material != material:
            self.material = material
            self.refresh_background()
        else:
            self.update_cards()

    def refresh_background(self, *_):
        read_image = getattr(self.context, 'workspace_background_image', None)
        image = read_image() if self.material == 'glass' and read_image is not None else QImage()
        # Cache a small smooth version of the static artwork. The controls and video
        # surfaces are painted separately; changing opacity does not fetch the image.
        self.image = image.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not image.isNull() else image
        self.update_cards()

    def update_cards(self, *_):
        for card in self.cards:
            card.update()

    def paint(self, card, *, highlighted=False):
        painter = QPainter(card)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        rect = QRectF(card.rect()).adjusted(.5, .5, -.5, -.5)
        radius = theme.RADIUS_MD - .5
        path.addRoundedRect(rect, radius, radius)
        glass = self.material == 'glass'
        if glass and not self.image.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.setClipPath(path)
            # Each card samples its own part of the same blurred artwork.
            width, height = self.canvas.width(), self.canvas.height()
            scale = max(width / self.image.width(), height / self.image.height())
            iw, ih = self.image.width() * scale, self.image.height() * scale
            offset = card.mapTo(self.canvas, QPoint())
            painter.drawImage(QRectF((width - iw) / 2 - offset.x(), (height - ih) / 2 - offset.y(),
                                     iw, ih), self.image)
            painter.setClipping(False)
        tint = theme.qcolor(theme.CONTENT_HOVER if highlighted else theme.CONTENT)
        if glass:
            tint.setAlpha(round(255 * self.opacity / 100))
        elif self.material == 'solid':
            tint.setAlpha(255)
        painter.fillPath(path, tint)
        painter.end()


class OverviewCard(QFrame):
    def __init__(self, material):
        super().__init__(objectName='replayHomeSection')
        self.material = material
        material.cards.append(self)

    def paintEvent(self, event):
        self.material.paint(self)
        super().paintEvent(event)
