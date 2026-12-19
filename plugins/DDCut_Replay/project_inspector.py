"""Compact clip controls and coalesced edits for the project inspector."""
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QHBoxLayout, QLineEdit, QSizePolicy,
                               QWidget)
from ddm.ui import SettingsSlider
from .project_tools import ProjectToolButton
from .home_review import HomeReview


class NumericRow(QWidget):
    def __init__(self, field, ceiling):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.slider = slider = SettingsSlider(fixed_width=False)
        slider.setAccessibleName(field.accessibleName())
        slider.setMinimumWidth(48)
        slider.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        scale = 10 ** min(2, field.decimals())
        slider.setRange(round(field.minimum()*scale), round(ceiling*scale))
        row.addWidget(slider, 1)
        field.setButtonSymbols(QDoubleSpinBox.NoButtons)
        field.setAlignment(Qt.AlignCenter)
        field.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        field.setFixedWidth(76)
        row.addWidget(field)
        def sync(number):
            with QSignalBlocker(slider):
                slider.setValue(round(number*scale))
        field.valueChanged.connect(sync)
        slider.valueChanged.connect(lambda value: field.setValue(value/scale))
        sync(field.value())


def placement_tools(editor):
    tools = QWidget()
    bar = QHBoxLayout(tools)
    bar.setContentsMargins(0, 0, 0, 0)
    bar.setSpacing(2)
    for label, icon, action in (('适应画面', 'fit', 'fit'), ('铺满画面', 'fill', 'fill'),
                                ('左对齐', 'left', 'left'), ('居中', 'center', 'center'),
                                ('右对齐', 'right', 'right')):
        ProjectToolButton.add(bar, label, icon, lambda _, key=action: editor.place_selected(key))
    bar.addStretch()
    HomeReview.add_button(bar, '下移一层', 'move_down', lambda: editor.move_visual(-1))
    HomeReview.add_button(bar, '上移一层', 'move_up', lambda: editor.move_visual(1))
    HomeReview.add_button(bar, '重置画面', 'reset', editor.reset_picture)
    return tools


class ClipEdits:
    """Keep one draft per interaction. Store only touched values, never rounded copies of the other fields."""
    def __init__(self, editor):
        self.editor = editor
        self.pending = None
        self.timer = QTimer(editor, interval=280, singleShot=True)
        self.timer.timeout.connect(self.flush)
        for key, field in editor.fields.items():
            field.valueChanged.connect(lambda _, name=key: self.queue(name))
            field.editingFinished.connect(self.flush)
        for control in editor.field_rows.values():
            if isinstance(control, NumericRow):
                control.slider.sliderReleased.connect(self.flush)
        editor.text.textChanged.connect(lambda: self.queue('text'))
        editor.color.editingFinished.connect(lambda: self.queue('color'))
        editor.image_flip.toggled.connect(lambda: self.queue('flip'))
        style = editor.text_style
        style.font.currentFontChanged.connect(lambda: self.queue('text_style'))
        style.align.currentIndexChanged.connect(lambda: self.queue('text_style'))
        for field in style.fields.values():
            signal = (field.toggled if isinstance(field, QCheckBox) else
                      field.editingFinished if isinstance(field, QLineEdit) else field.valueChanged)
            signal.connect(lambda *_: self.queue('text_style'))

    def queue(self, key):
        editor = self.editor
        if editor._loading_fields or not editor.document:
            return
        selected = editor.selected()
        if not selected:
            return
        item, start, end = selected
        if not self.pending:
            self.pending = (editor.document, item['id'], {})
        edits = self.pending[2]
        if key == 'text':
            edits[key] = editor.text.toPlainText()
        elif key == 'text_style':
            edits[key] = editor.text_style.values()
        elif key == 'flip':
            edits[key] = editor.image_flip.isChecked()
        elif key == 'color':
            edits[key] = editor.color.text()
        elif key == 'scale':
            factor = editor.fields['scale'].value()/100/max(item['w'], item['h'])
            factor = max(factor, .02/min(item['w'], item['h']))
            for size, coord in [('w','x'), ('h','y')]:
                edits[size] = min(2, item[size]*factor)
                edits[coord] = max(-1, min(2, item[coord]+(item[size]-edits[size])/2))
        else:
            value = editor.fields[key].value()
            if key in ('x', 'y', 'w', 'h', 'opacity', 'volume', 'effect_strength'):
                value /= 100
            edits[key] = round(value) if key == 'track' else value
        self.timer.start()
        editor.saved.setText('编辑中')
        if item['kind'] != 'audio' and key in ('x', 'y', 'w', 'h', 'opacity', 'rotation', 'scale', 'flip',
                                               'font_size', 'text', 'transition_duration', 'effect_strength'):
            editor.inspector_draft = dict(item, **edits)
            if not start <= editor.position < end:
                editor.seek(start+min((end-start)/2, .02))
            editor.guard(editor.stage.update)

    def flush(self):
        self.timer.stop()
        editor = self.editor
        if not self.pending:
            return
        if any(isinstance(row, NumericRow) and row.slider.isSliderDown() for row in editor.field_rows.values()):
            self.timer.start()
            return
        pending, self.pending = self.pending, None
        document, item_id, changes = pending
        if editor.document is document:
            editor.commit_fields(item_id, changes)
