"""Overview appearance preferences and the surface shared by its cards."""
from PySide6.QtCore import QObject, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFrame

from ddm import theme, ui


MATERIALS = (('跟随本体', 'follow'), ('毛玻璃', 'glass'), ('纯色', 'solid'))
POSITIONS = (('录制动态在左', 'library'), ('快捷回看在左', 'watch'))


def overview_appearance(preferences):
    material = preferences.get('home_material')
    placement = preferences.get('home_placement')
    opacity = preferences.get('home_glass_opacity', 65)
    return (material if material in ('glass', 'solid') else 'follow',
            max(0, min(100, opacity)) if type(opacity) is int else 65,
            'library' if placement == 'library' else 'watch')


def overview_controls_style(material):
    glass = material == 'glass'
    color = theme.qcolor(theme.CONTENT_HOVER)
    if glass and hasattr(ui, 'settings_color'):
        color = theme.qcolor(ui.settings_color('control'))
    rgb = f'{color.red()}, {color.green()}, {color.blue()}'
    fill, hover = ((f'rgba({rgb}, 106)', f'rgba({rgb}, 198)') if glass
                   else (color.name(), theme.qcolor(theme.ELEVATED).name()))
    surface = f'''
        #replayHomeSection, QPushButton#replayOverviewMetric {{
            border-color: {theme.BORDER_STRONG}; border-radius: {theme.RADIUS_LG}px;
        }}
        #replayHomeSection #SettingsHint, #replayOverviewMetric #SettingsHint {{
            color: {theme.TEXT2};
        }}
    ''' if glass else ''
    return surface + f'''
        #replayRecordingRow, #replayWorkspaceShortcut, #replayOverviewUpload {{
            background: {fill}; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;
            padding: 0;
        }}
        #replayRecordingRow[overviewAction="true"]:hover,
        #replayWorkspaceShortcut:hover, #replayWorkspaceShortcut:focus,
        #replayOverviewUpload:hover, #replayOverviewUpload:focus {{
            background: {hover}; border-color: {theme.ACCENT};
        }}
        #replayWorkspaceShortcut:pressed, #replayOverviewUpload:pressed {{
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
    changed = Signal()

    def __init__(self, context, canvas):
        super().__init__(canvas)
        self.context = context
        self.canvas = canvas
        self.material = 'follow'
        self.opacity = 65
        self.image = QPixmap()
        changed = getattr(context, 'workspace_background_changed', None)
        if changed is not None:
            changed.connect(self.refresh_background)

    def set_material(self, material, opacity):
        was_frosted = self.material == 'glass' and self.opacity < 100
        self.material, self.opacity = material, opacity
        if was_frosted != (material == 'glass' and opacity < 100):
            self.refresh_background()
        else:
            self.changed.emit()

    def refresh_background(self, *_):
        read_image = getattr(self.context, 'workspace_background_image', None)
        self.image = QPixmap()
        if self.material == 'glass' and self.opacity < 100 and read_image is not None:
            image = read_image()
            if not image.isNull():
                if hasattr(ui, 'frosted_pixmap'):
                    self.image = ui.frosted_pixmap(QPixmap.fromImage(image), blur=24)
                else:  # Hosts predating the shared static blur.
                    self.image = QPixmap.fromImage(image.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.changed.emit()

    def paint(self, card, *, highlighted=False, canvas=None):
        painter = QPainter(card)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        rect = QRectF(card.rect()).adjusted(.5, .5, -.5, -.5)
        glass = self.material == 'glass'
        if glass:
            path = ui.continuous_path(rect, theme.RADIUS_LG)
        else:
            path.addRoundedRect(rect, theme.RADIUS_MD - .5, theme.RADIUS_MD - .5)
        if glass and not self.image.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.setClipPath(path)
            # Each card samples its own part of the same blurred artwork.
            canvas = canvas or self.canvas.window()
            width, height = canvas.width(), canvas.height()
            scale = max(width / self.image.width(), height / self.image.height())
            iw, ih = self.image.width() * scale, self.image.height() * scale
            offset = card.mapTo(canvas, QPoint())
            painter.drawPixmap(QRectF((width - iw) / 2 - offset.x(), (height - ih) / 2 - offset.y(),
                                      iw, ih), self.image, QRectF(self.image.rect()))
            painter.setClipping(False)
        tint = theme.qcolor(theme.CONTENT_HOVER if highlighted else theme.CONTENT if theme.is_light() else '#25292f')
        if glass:
            if hasattr(ui, 'settings_color'):
                tint = theme.qcolor(ui.settings_color('card' if highlighted else 'background'))
            tint.setAlpha(255 if self.image.isNull() else round(255 * self.opacity / 100))
        elif self.material == 'solid':
            tint.setAlpha(255)
        painter.fillPath(path, tint)
        painter.end()


class OverviewCard(QFrame):
    def __init__(self, material, *, canvas=None):
        super().__init__(objectName='replayHomeSection')
        self.material = material
        self.canvas = canvas
        material.changed.connect(self.update)

    def paintEvent(self, event):
        self.material.paint(self, canvas=self.canvas)
        super().paintEvent(event)
