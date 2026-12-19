"""Clip-specific video presets in the project inspector."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QFormLayout, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ddm import theme
from ddm.ui import ElidedLabel
from .project_effects import EFFECTS, TRANSITIONS, effect_frame
from .timeline import timecode


def sample_image():
    image = QImage(160, 90, QImage.Format_RGB32)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        sky = QLinearGradient(0, 0, 0, 90)
        sky.setColorAt(0, QColor('#4688b8'))
        sky.setColorAt(.7, QColor('#ffc183'))
        painter.fillRect(image.rect(), sky)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#fff2c0'))
        painter.drawEllipse(QPointF(109, 34), 15, 15)
        for color, points in (('#675879', [(0, 56), (45, 22), (100, 64), (160, 35)]),
                              ('#183953', [(0, 38), (76, 74), (160, 47)])):
            painter.setBrush(QColor(color))
            painter.drawPolygon(QPolygonF([QPointF(*p) for p in [*points, (160, 90), (0, 90)]]))
    return image


class PresetTile(QAbstractButton):
    def __init__(self, label, picture):
        super().__init__()
        self.setAccessibleName(label)
        self.setText(label)
        self.setToolTip(label)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(85)
        self.picture = picture

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            tile = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            active = self.isChecked() or self.hasFocus()
            painter.setPen(QPen(theme.qcolor(theme.ACCENT if active else theme.BORDER), 1.5 if active else 1))
            painter.setBrush(theme.qcolor(theme.CONTENT_HOVER if self.underMouse() else theme.CONTENT))
            painter.drawRoundedRect(tile, 6, 6)
            painter.drawImage(tile.adjusted(4, 4, -4, -27), self.picture)
            painter.setPen(theme.qcolor(theme.ACCENT if self.isChecked() else theme.TEXT1))
            painter.drawText(tile.adjusted(0, 56, 0, 0), Qt.AlignCenter, self.text())


class VideoPresets(QWidget):
    def __init__(self, editor, key):
        super().__init__()
        self.key = key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 5, 2, 2)
        layout.setSpacing(10)
        self.clip = ElidedLabel()
        self.clip.setObjectName('SettingsSectionTitle')
        layout.addWidget(self.clip)
        self.contents = QWidget()
        layout.addWidget(self.contents)
        layout.addStretch()
        body = QVBoxLayout(self.contents)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        grid = QGridLayout()
        grid.setSpacing(6)
        body.addLayout(grid)
        self.tiles = {}
        sample = sample_image()
        for index, (value, label) in enumerate((TRANSITIONS if key == 'transition' else EFFECTS).items()):
            if key == 'effect':
                picture = effect_frame(sample, {'effect': value, 'id': 'tile', 'duration': 1}, 0, {})
            else:
                picture = sample.copy()
                if value != 'none':
                    shade = QLinearGradient(0, 0, 160, 0)
                    shade.setColorAt(0, QColor(0, 0, 0, 0))
                    shade.setColorAt(.5, QColor('black' if value == 'black' else 'white'))
                    shade.setColorAt(1, QColor(0, 0, 0, 0))
                    with QPainter(picture) as painter:
                        painter.fillRect(picture.rect(), shade)
            tile = PresetTile(label, picture)
            tile.clicked.connect(lambda _, preset=value: editor.apply_video_preset(key, preset))
            grid.addWidget(tile, index//3, index%3)
            self.tiles[value] = tile
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        body.addLayout(self.form)
        self.hint = QLabel(objectName='SettingsHint', wordWrap=True)
        body.addWidget(self.hint)

    def show_clip(self, selected, title):
        self.contents.setVisible(bool(selected))
        self.clip.setText(title if selected else '请在时间轴选择一个视频片段')
        self.clip.setToolTip(title if selected else '')
        if not selected:
            return
        item, start, end = selected
        for name, tile in self.tiles.items():
            tile.setChecked(name == item.get(self.key, 'none'))
        stamp = timecode(end if self.key == 'transition' else start, milliseconds=True)
        self.hint.setText(f'片尾 {stamp} · 与同轨紧邻的下一段衔接，后方留空时仅淡出。'
                          if self.key == 'transition' else f'片段起点 {stamp} · 特效作用于整段画面。')
