"""Caption style controls. The project owns values, the panel owns the editing scope."""
from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QColorDialog, QDoubleSpinBox, QHBoxLayout,
                               QLabel, QLineEdit, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ddm import theme
from ddm.ui import (ActionButton, FontSelectControl, SegmentedControl, SelectControl, SettingsSurface,
                    ToggleSwitch)
from .subtitles import ASR_STYLE


PRESETS = {'asr': ('ASR 默认', ASR_STYLE)}
for key, label, color, background in [('white', '白字描边', '#ffffff', False),
                                     ('dark', '白字暗底', '#ffffff', True),
                                     ('gold', '暖黄暗底', '#ffe281', True)]:
    PRESETS[key] = (label, dict(color=color, fill=True, fill_opacity=100, background=background,
                                background_color='#000000', background_opacity=67, stroke=True,
                                outline_color='#000000', outline=2, weight=700, bold=True, shadow=False))


def _row(box, label):
    row = QHBoxLayout()
    row.setSpacing(5)
    caption = QLabel(label)
    caption.setMinimumWidth(caption.fontMetrics().horizontalAdvance('字形')+2)
    row.addWidget(caption)
    box.addLayout(row)
    return row


def _group(box, title):
    card = SettingsSurface()
    card.setObjectName('SettingsSection')
    box.addWidget(card)
    body = QVBoxLayout(card)
    body.setContentsMargins(10, 7, 10, 10)
    body.setSpacing(6)
    heading = QToolButton()
    heading.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    heading.setAutoRaise(True)
    heading.setArrowType(Qt.DownArrow)
    heading.setText(title)
    heading.setCheckable(True)
    heading.setChecked(True)
    heading.setCursor(Qt.PointingHandCursor)
    heading.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    heading.setStyleSheet('QToolButton { background: transparent; border: none; font-weight: 600; padding: 0; }')
    heading.setIconSize(QSize(10, 10))
    body.addWidget(heading)
    content = QWidget()
    body.addWidget(content)
    heading.toggled.connect(content.setVisible)
    heading.toggled.connect(lambda expanded: heading.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow))
    fields = QVBoxLayout(content)
    fields.setContentsMargins(0, 0, 0, 0)
    fields.setSpacing(7)
    return fields


def _compact(control, title):
    control.setAccessibleName('字幕'+title)
    control.setMinimumWidth(0)
    control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return control


class ColorField(QLineEdit):
    def __init__(self, label):
        super().__init__()
        self.label = label
        self.sample = self.addAction(QIcon(), QLineEdit.LeadingPosition)
        self.sample.setToolTip('选择'+label+'颜色')
        self.sample.triggered.connect(self.choose)
        self.setMaxLength(7)
        self.setPlaceholderText('#RRGGBB')
        self.textChanged.connect(self.update_sample)

    def update_sample(self, value):
        color = QColor(value)
        swatch = QPixmap(13, 13)
        swatch.fill(color if color.isValid() else Qt.transparent)
        self.sample.setIcon(QIcon(swatch))

    def choose(self):
        color = QColorDialog.getColor(QColor(self.text()), self, '字幕'+self.label+'颜色',
                                      QColorDialog.DontUseNativeDialog)
        if color.isValid():
            self.setText(color.name())
            self.editingFinished.emit()


class SubtitleStyleControls(QWidget):
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.fields = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 6, 2, 2)
        box.setSpacing(9)
        self.scope = SegmentedControl([('current', '当前'), ('selected', '已选 0'), ('all', '全部')],
                                      'all', item_padding=4)
        self.scope.setAccessibleName('字幕样式应用范围')
        self.scope.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        _row(box, '应用到').addWidget(self.scope, 1)
        self.presets = _compact(SelectControl(), '样式预设')
        self.presets.addItem('自定义', 'custom')
        self.presets.model().item(0).setEnabled(False)
        for key, (title, _) in PRESETS.items():
            self.presets.addItem(title, key)
        self.presets.currentIndexChanged.connect(self.preset_changed)
        _row(box, '预设').addWidget(self.presets, 1)

        text = _group(box, '文字')
        self.font = _compact(FontSelectControl(), '字体')
        _row(text, '字体').addWidget(self.font, 1)
        self.font.currentFontChanged.connect(lambda font: self.changed.emit({'font': font.family()}))
        row = _row(text, '字号')
        self.number(row, 'size', '字号', 8, 200).setToolTip('按 1080p 画布计算')
        row.addWidget(QLabel('字距'))
        self.number(row, 'spacing', '字距', -5, 40)
        row = _row(text, '字形')
        self.weight = _compact(SelectControl(), '字重')
        for i, name in enumerate(('极细', '纤细', '细体', '常规', '中等', '半粗', '粗体', '特粗', '黑体'), 1):
            self.weight.addItem(name, i*100)
        row.addWidget(self.weight, 1)
        self.weight.currentIndexChanged.connect(self.weight_changed)
        for key, title, label, css in [('bold', '加粗', 'B', 'font-weight: bold'),
                                      ('italic', '斜体', 'I', 'font-style: italic'),
                                      ('underline', '下划线', 'U', 'text-decoration: underline')]:
            button = self.fields[key] = _compact(ActionButton(label), title)
            button.setToolTip(title)
            button.setObjectName('projectCaptionPreset')
            button.setStyleSheet(f'QPushButton {{ {css}; padding: 0; }}')
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            button.setFixedWidth(32)
            button.toggled.connect(lambda value, key=key: self.toggle(key, value))
            row.addWidget(button)

        look = _group(box, '外观')
        self.appearance = []
        for key, label, color, amount in [
                ('fill', '填充', 'color', 'fill_opacity'), ('stroke', '描边', 'outline_color', 'outline'),
                ('background', '背景', 'background_color', 'background_opacity'),
                ('shadow', '阴影', 'shadow_color', 'shadow_opacity')]:
            row = _row(look, label)
            field = self.fields[color] = _compact(ColorField(label), label+'颜色')
            row.addWidget(field, 1)
            field.editingFinished.connect(lambda key=color: self.changed.emit({key: self.fields[key].text()}))
            if amount == 'outline':
                number = self.number(row, amount, '描边宽度', 0, 12)
            else:
                number = self.number(row, amount, label+'不透明度', 0, 100, decimals=0)
                number.setSuffix('%')
            number.setFixedWidth(62)
            toggle = self.fields[key] = ToggleSwitch('字幕'+label)
            row.addWidget(toggle)
            self.appearance.append((toggle, field, number))
            toggle.toggled.connect(lambda value, key=key: self.toggle(key, value))

        motion = _group(box, '位置与动画')
        self.position = _compact(SelectControl(), '位置')
        for label, value in [('下方居中', 'bottom'), ('画面居中', 'middle'), ('上方居中', 'top')]:
            self.position.addItem(label, value)
        self.position.currentIndexChanged.connect(lambda: self.changed.emit({'position': self.position.currentData()}))
        row = _row(motion, '位置')
        row.addWidget(self.position, 1)
        row.addWidget(QLabel('边距'))
        self.number(row, 'margin', '边距', 0, 40).setSuffix('%')
        self.fields['margin'].setFixedWidth(72)
        self.animation = _compact(SelectControl(), '动画')
        for label, value in [('无', 'none'), ('淡入淡出', 'fade'), ('上浮', 'slide'), ('弹出', 'pop')]:
            self.animation.addItem(label, value)
        self.animation.currentIndexChanged.connect(lambda: self.changed.emit({'animation': self.animation.currentData()}))
        row = _row(motion, '动画')
        row.addWidget(self.animation, 1)
        row.addWidget(QLabel('时长'))
        self.number(row, 'animation_seconds', '动画时长', .05, 2, decimals=2).setSuffix(' s')
        self.fields['animation_seconds'].setFixedWidth(72)
        self.fields['animation_seconds'].setSingleStep(.05)
        box.addStretch()

    def number(self, row, key, label, low, high, decimals=1):
        number = self.fields[key] = _compact(QDoubleSpinBox(), label)
        number.setRange(low, high)
        number.setDecimals(decimals)
        number.setButtonSymbols(QDoubleSpinBox.NoButtons)
        number.setKeyboardTracking(False)
        number.setAlignment(Qt.AlignCenter)
        number.valueChanged.connect(lambda value: self.changed.emit({key: value}))
        row.addWidget(number, 1)
        return number

    def preset_changed(self):
        key = self.presets.currentData()
        if key in PRESETS:
            self.changed.emit(PRESETS[key][1])

    def weight_changed(self):
        weight = self.weight.currentData()
        self.changed.emit({'weight': weight, 'bold': weight >= 600})

    def toggle(self, key, value):
        changes = {key: value}
        if key == 'bold':
            changes['weight'] = 700 if value else 400
        self.changed.emit(changes)

    def load(self, style):
        controls = (self.presets, self.font, self.position, self.weight, self.animation, *self.fields.values())
        blockers = [QSignalBlocker(field) for field in controls]
        self.font.setCurrentFont(QFont(style['font'] or theme.danmaku_font_family()))
        for key, field in self.fields.items():
            if isinstance(field, ColorField):
                field.setText(style[key])
                field.update_sample(style[key])
            elif isinstance(field, QAbstractButton):
                field.setChecked(style[key])
            else:
                field.setValue(style[key])
        for combo, key in ((self.position, 'position'), (self.weight, 'weight'), (self.animation, 'animation')):
            combo.setCurrentIndex(combo.findData(style[key]))
        self.fields['animation_seconds'].setEnabled(style['animation'] != 'none')
        for toggle, field, number in self.appearance:
            field.setEnabled(toggle.isChecked())
            number.setEnabled(toggle.isChecked())
        selected = next((key for key, (_, preset) in PRESETS.items()
                         if all(style[name] == value for name, value in preset.items())), 'custom')
        self.presets.setCurrentIndex(self.presets.findData(selected))
        del blockers
