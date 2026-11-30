"""Manual caption inspector; project document owns all editable caption state."""
from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QScrollArea,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, FontSelectControl, SelectControl
from .project_audio import audio_signature
from .project_transcription import RecognitionSetup, apply_transcript, transcribe_project, validate_runtime
from .subtitles import anchor_cues, default_style, placed_cues, set_cue
from .subtitle_srt import parse_srt, srt_text


class SubtitlePanel(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.recognition = None
        box = QVBoxLayout(self)
        box.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        self.auto_button = self.action('自动识别字幕', self.start_transcription, row)
        self.auto_button.setObjectName('PrimaryButton')
        self.auto_button.setAccessibleName('自动识别字幕')
        self.recognition_settings = self.action('设置', self.setup_transcription, row)
        self.recognition_settings.setAccessibleName('自动字幕设置')
        self.cancel_button = self.action('取消', lambda: self.cancel_transcription(), row)
        self.cancel_button.hide()
        box.addLayout(row)
        self.recognition_status = QLabel(objectName='SettingsHint', wordWrap=True)
        self.recognition_status.hide()
        box.addWidget(self.recognition_status)
        row = QHBoxLayout()
        self.add_button = self.action('添加字幕', self.add, row)
        self.import_button = self.action('导入SRT', self.import_srt, row)
        self.export_button = self.action('导出SRT', self.export_srt, row)
        box.addLayout(row)
        self.rows = QTreeWidget()
        self.rows.setHeaderLabels(['时间', '字幕'])
        self.rows.setRootIsDecorated(False)
        self.rows.setMinimumHeight(100)
        self.rows.setMaximumHeight(220)
        self.rows.setAccessibleName('工程字幕列表')
        self.rows.itemClicked.connect(lambda item: self.pick(item, False))
        self.rows.itemDoubleClicked.connect(lambda item: self.pick(item, True))
        box.addWidget(self.rows)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName('SettingsHint')
        box.addWidget(self.hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        box.addWidget(scroll, 1)
        content = QWidget()
        form = QFormLayout(content)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for field, title in [(self.start, '字幕入点'), (self.end, '字幕出点')]:
            field.setRange(0, 864000)
            field.setDecimals(3)
            field.setKeyboardTracking(False)
            field.setAccessibleName(title)
            form.addRow(title+' 秒', field)
        row = QHBoxLayout()
        mark_start = self.action('当前时间作入点', lambda: self.mark_time(self.start), row)
        mark_end = self.action('当前时间作出点', lambda: self.mark_time(self.end), row)
        form.addRow(row)
        self.text = QPlainTextEdit()
        self.text.setMaximumHeight(90)
        self.text.setAccessibleName('字幕文本')
        form.addRow(self.text)
        row = QHBoxLayout()
        apply = self.action('应用字幕', self.apply, row)
        remove = self.action('删除字幕', self.remove, row)
        self.cue_controls = (self.start, self.end, mark_start, mark_end, self.text, apply, remove)
        form.addRow(row)
        self.burn = QCheckBox('将字幕压入视频')
        self.burn.toggled.connect(self.apply_style)
        form.addRow(self.burn)
        self.fields = {}
        self.font = FontSelectControl()
        self.font.setAccessibleName('字幕字体')
        form.addRow('字体', self.font)
        for key, label, low, high in [('size', '字号(1080p)', 8, 200), ('outline', '描边(1080p)', 0, 12), ('margin', '边距 %', 0, 40)]:
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setDecimals(1)
            self.fields[key] = field
            form.addRow(label, field)
        for key, label in [('color', '文字颜色'), ('outline_color', '描边颜色')]:
            field = QLineEdit()
            self.fields[key] = field
            form.addRow(label, field)
        self.position = SelectControl()
        self.position.setAccessibleName('字幕位置')
        for title, value in [('下方居中', 'bottom'), ('画面居中', 'middle'), ('上方居中', 'top')]:
            self.position.addItem(title, value)
        form.addRow('字幕位置', self.position)
        for key, label in [('bold', '加粗'), ('italic', '斜体'), ('background', '半透明背景')]:
            field = QCheckBox(label)
            self.fields[key] = field
            form.addRow(field)
        self.action('应用样式', self.apply_style, form)
        scroll.setWidget(content)

    def update_recognition_actions(self):
        document = self.editor.document
        has_voice = bool(document and any(
            item['kind'] == 'audio' and item['volume'] > 0
            and document.data['media'][item['source']].get('has_audio')
            for item in document.data['layers']))
        self.auto_button.setEnabled(has_voice and self.recognition is None)
        self.auto_button.setToolTip('识别工程混音并生成可编辑的字幕' if has_voice else '请先在工程中添加带声音的音频片段。')
        self.cancel_button.setVisible(self.recognition is not None)
        self.recognition_settings.setEnabled(self.recognition is None)

    def recognition_paths(self):
        settings = self.editor.hub.preferences.get('project_transcription', {})
        return settings.get('model', ''), settings.get('python', '')

    def setup_transcription(self):
        dialog = RecognitionSetup(self, *self.recognition_paths())
        if not dialog.exec():
            return False
        model, python = dialog.paths()
        self.editor.hub.preferences['project_transcription'] = dict(model=model, python=python)
        self.editor.guard(self.editor.hub.save)
        return True

    def start_transcription(self):
        if not self.auto_button.isEnabled():
            return
        try:
            validate_runtime(*self.recognition_paths())
        except ValueError:
            if not self.setup_transcription():
                return
        editor, document = self.editor, self.editor.document
        audio = deepcopy(document.data)
        job = editor.hub.submit('自动识别工程字幕', 'project_transcription', transcribe_project,
                                editor.workspace.service.options()['ffmpeg'], audio, editor.hub.root/'work',
                                *self.recognition_paths())
        self.recognition = job, document, audio_signature(audio)
        self.recognition_status.setText('正在准备工程音轨…')
        self.recognition_status.show()
        self.update_recognition_actions()

    def cancel_transcription(self, document=None):
        if self.recognition and (document is None or self.recognition[1] is document):
            self.editor.hub.cancel(self.recognition[0])

    def tick_transcription(self):
        if not self.recognition:
            return
        job, document, signature = self.recognition
        if not job.future.done():
            self.recognition_status.setText(job.message or '正在准备工程音轨…')
            return
        self.recognition = None
        editor = self.editor
        self.update_recognition_actions()
        if document is not editor.document:
            self.recognition_status.hide()
            return
        if job.state != 'done':
            self.recognition_status.setText(job.message)
        elif audio_signature(document.data) != signature:
            self.recognition_status.setText('识别期间工程音轨有变动，请重新识别。')
        elif not job.result['cues']:
            self.recognition_status.setText('未识别到可生成字幕的语音。')
        else:
            count = editor.change(lambda data: apply_transcript(data, job.result['cues']))
            self.recognition_status.setText(f'已生成 {count} 条字幕，可在下方校对。' if count is not None else '无法写入字幕。')

    def action(self, title, callback, layout):
        button = ActionButton(title)
        button.clicked.connect(callback)
        if isinstance(layout, QFormLayout):
            layout.addRow(button)
        else:
            layout.addWidget(button)
        return button

    def refresh(self):
        data = self.editor.document.data
        self.update_recognition_actions()
        self.rows.clear()
        cues = placed_cues(data)
        self.add_button.setEnabled(bool(data['clips'] or data['layers']))
        self.import_button.setEnabled(bool(data['clips'] or data['layers']))
        self.export_button.setEnabled(bool(cues))
        for cue, start, end in cues:
            item = QTreeWidgetItem([f'{start:.3f} → {end:.3f}', cue['text']])
            item.setData(0, Qt.UserRole, cue['id'])
            item.setToolTip(1, cue['text'])
            self.rows.addTopLevelItem(item)
        hidden = len(data.get('subtitles', []))-len(cues)
        self.hint.setText(f'{len(cues)}条字幕，{hidden}条在裁剪范围外。双击字幕定位；时间轴可拖动打轴。')
        style = {**default_style(), **data.get('subtitle_style', {})}
        from PySide6.QtGui import QFont
        from ddm import theme
        self.font.setCurrentFont(QFont(style['font'] or theme.danmaku_font_family()))
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                field.setText(style[key])
            elif isinstance(field, QCheckBox):
                field.setChecked(style[key])
            else:
                field.setValue(style[key])
        self.position.setCurrentIndex(self.position.findData(style['position']))
        self.burn.blockSignals(True)
        self.burn.setChecked(data.get('burn_subtitles', True))
        self.burn.blockSignals(False)

    def select(self, identity):
        cues = placed_cues(self.editor.document.data)
        index = next((i for i, row in enumerate(cues) if row[0]['id'] == identity), None)
        row = cues[index] if index is not None else None
        self.rows.setCurrentItem(self.rows.topLevelItem(index) if row else None)
        for control in self.cue_controls:
            control.setEnabled(row is not None)
        self.start.setValue(row[1] if row else self.editor.position)
        self.end.setValue(row[2] if row else self.editor.position+2)
        self.text.setPlainText(row[0]['text'] if row else '')

    def pick(self, item, seek):
        identity = item.data(0, Qt.UserRole)
        self.editor.select_item(identity)
        if seek:
            self.editor.seek(self.start.value())

    def add(self):
        from .project import duration, placed_clips
        data = self.editor.document.data
        end = duration(data) if data.get('free_tracks') else next(
            (stop for _, start, stop in placed_clips(data) if start <= self.editor.position < stop), self.editor.position)
        identity = self.editor.change(lambda data: set_cue(data, '', self.editor.position, min(end, self.editor.position+2), '字幕'))
        if identity:
            self.editor.select_item(identity)
            self.text.setFocus(Qt.OtherFocusReason)
            self.text.selectAll()

    def mark_time(self, field):
        field.setValue(self.editor.position)
        self.apply()

    def apply(self):
        identity = self.editor.selected_id
        if not any(cue['id'] == identity for cue in self.editor.document.data.get('subtitles', [])):
            self.editor.show_status('请先选择一条字幕')
            return
        self.editor.change(lambda data: set_cue(data, identity, self.start.value(), self.end.value(), self.text.toPlainText()))

    def remove(self):
        identity = self.editor.selected_id
        self.editor.change(lambda data: data.update(subtitles=[row for row in data.get('subtitles', []) if row['id'] != identity]))

    def apply_style(self, *_):
        style = dict(font=self.font.currentFont().family(), position=self.position.currentData())
        for key, field in self.fields.items():
            style[key] = field.text() if isinstance(field, QLineEdit) else field.isChecked() if isinstance(field, QCheckBox) else field.value()
        self.editor.change(lambda data: data.update(subtitle_style=style, burn_subtitles=self.burn.isChecked()))

    def import_srt(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入工程时间轴字幕', '', '字幕 (*.srt)')
        if not path:
            return
        def load():
            content = Path(path).read_bytes()
            try:
                text = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = content.decode('gb18030')
            cues = parse_srt(text)
            def change(data):
                rows = anchor_cues(data, cues)
                if not rows:
                    raise ValueError('SRT 中没有位于工程时间轴范围内的字幕')
                data.setdefault('subtitles', []).extend(rows)
            self.editor.change(change)
        self.editor.guard(load)

    def export_srt(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出字幕', self.editor.document.data['title']+'.srt', '字幕 (*.srt)')
        if path:
            def save():
                target = Path(path if path.lower().endswith('.srt') else path+'.srt')
                with target.open('x', encoding='utf-8-sig') as handle:
                    handle.write(srt_text(self.editor.document.data))
                self.editor.show_status('字幕已导出：'+str(target))
            self.editor.guard(save)
