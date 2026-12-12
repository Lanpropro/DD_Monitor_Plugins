"""Manual caption inspector; project document owns all editable caption state."""
from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QHeaderView, QSizePolicy, QStackedWidget, QTabBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, FontSelectControl, SelectControl, SettingsSurface
from .home_review import HomeReview
from .project_track_state import enabled_layers
from .review_layout import inspector_page
from .timeline import timecode
from .project_audio import audio_signature
from .project_transcription import (TARGETS, RecognitionSetup, apply_transcript, recognition_paths,
                                    transcribe_project, validate_runtime)
from .subtitles import anchor_cues, default_style, placed_cues, set_cue
from .subtitle_srt import parse_srt, srt_text


class SubtitlePanel(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.recognition = None
        self.pending_text = None
        self.text_timer = QTimer(self, interval=260, singleShot=True)
        self.text_timer.timeout.connect(self.flush_text)

        self.recognition_page = QWidget()
        recognition = QVBoxLayout(self.recognition_page)
        recognition.setContentsMargins(0, 2, 0, 0)
        card = SettingsSurface()
        card.setObjectName('SettingsSection')
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        recognition.addWidget(card)
        form = QVBoxLayout(card)
        form.setContentsMargins(10, 9, 10, 10)
        form.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(QLabel('语音识别', objectName='SettingsSectionTitle'), 1)
        self.setup_button = HomeReview.add_button(head, '同传模型设置', 'settings', self.setup_transcription)
        form.addLayout(head)
        self.model_label = QLabel(objectName='SettingsHint', wordWrap=True)
        form.addWidget(self.model_label)
        fields = QFormLayout()
        fields.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        fields.setRowWrapPolicy(QFormLayout.WrapLongRows)
        fields.setVerticalSpacing(8)
        form.addLayout(fields)
        self.source, self.output, self.target = SelectControl(), SelectControl(), SelectControl()
        for label, field in [('音频来源', self.source), ('输出字幕', self.output), ('目标语言', self.target)]:
            field.setAccessibleName(label)
            field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            fields.addRow(label, field)
        for title, mode in [('原文', 'original'), ('译文', 'translated'), ('双语 · 原文在上', 'bilingual')]:
            self.output.addItem(title, mode)
        for code, title in TARGETS.items():
            self.target.addItem(title, code)
        self.output.currentIndexChanged.connect(lambda: fields.setRowVisible(
            self.target, self.output.currentData() != 'original'))
        fields.setRowVisible(self.target, False)
        self.source.currentIndexChanged.connect(self.update_recognition_actions)
        self.output.currentIndexChanged.connect(self.update_recognition_actions)
        self.output.currentIndexChanged.connect(self.update_model_label)
        self.auto_button = ActionButton('识别字幕')
        self.auto_button.setObjectName('PrimaryButton')
        self.auto_button.setProperty('projectPrimary', True)
        self.auto_button.setAccessibleName('自动识别字幕')
        self.auto_button.clicked.connect(self.start_transcription)
        form.addWidget(self.auto_button)
        self.cancel_button = ActionButton('取消识别')
        self.cancel_button.clicked.connect(lambda: self.cancel_transcription())
        self.cancel_button.hide()
        form.addWidget(self.cancel_button)
        self.recognition_status = QLabel(objectName='SettingsHint', wordWrap=True)
        self.recognition_status.hide()
        form.addWidget(self.recognition_status)
        quick = QHBoxLayout()
        quick.addWidget(QLabel('手动添加', objectName='SettingsSectionTitle'), 1)
        self.manual = HomeReview.add_button(quick, '在播放头添加字幕', 'plus', self.add)
        self.from_file = HomeReview.add_button(quick, '导入 SRT 字幕', 'open_folder', self.import_srt)
        recognition.addLayout(quick)
        recognition.addStretch()

        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(5)
        self.tabs = QTabBar(objectName='projectCaptionTabs')
        self.tabs.setAccessibleName('字幕检查器分类')
        self.tabs.addTab('内容')
        self.tabs.addTab('样式')
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(False)
        box.addWidget(self.tabs)
        pages = QStackedWidget()
        pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        box.addWidget(pages, 1)
        self.tabs.currentChanged.connect(pages.setCurrentIndex)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 2, 2)
        body.setSpacing(5)
        row = QHBoxLayout()
        self.hint = QLabel('字幕列表', objectName='SettingsHint')
        row.addWidget(self.hint, 1)
        self.add_button = HomeReview.add_button(row, '在播放头添加字幕', 'plus', self.add)
        body.addLayout(row)
        self.show_recognition = HomeReview.add_button(row, '打开语音识别', 'reset', editor.open_captions)
        self.empty = QLabel('识别或导入后，可在这里逐句校对字幕。', objectName='SettingsHint', wordWrap=True)
        body.addWidget(self.empty)
        self.rows = QTreeWidget(objectName='projectCaptionList')
        self.rows.setHeaderLabels(['入点', '字幕'])
        self.rows.setHeaderHidden(True)
        self.rows.setRootIsDecorated(False)
        self.rows.setIndentation(0)
        self.rows.setUniformRowHeights(True)
        self.rows.setMinimumHeight(78)
        self.rows.setMaximumHeight(320)
        self.rows.header().setSectionResizeMode(0, QHeaderView.Fixed)
        self.rows.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.rows.setAccessibleName('工程字幕列表')
        self.rows.itemActivated.connect(self.pick)
        self.rows.itemClicked.connect(self.pick)
        body.addWidget(self.rows, 1)

        self.detail = QWidget()
        detail = QVBoxLayout(self.detail)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(4)
        row = QHBoxLayout()
        row.addWidget(QLabel('字幕文字', objectName='SettingsHint'), 1)
        remove = HomeReview.add_button(row, '删除当前字幕', 'clear', self.remove)
        detail.addLayout(row)
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(62)
        self.text.document().blockCountChanged.connect(
            lambda lines: self.text.setFixedHeight(112 if lines > 1 else 62))
        self.text.setAccessibleName('字幕文本')
        self.text.textChanged.connect(self.queue_text)
        detail.addWidget(self.text)
        row = QHBoxLayout()
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for field, title, icon in [(self.start, '入点', 'in_point'), (self.end, '出点', 'out_point')]:
            group = QVBoxLayout()
            group.setSpacing(2)
            group.addWidget(QLabel(title, objectName='SettingsHint'))
            time_row = QHBoxLayout()
            time_row.setSpacing(1)
            field.setRange(0, 864000)
            field.setDecimals(3)
            field.setSuffix(' s')
            field.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            field.setKeyboardTracking(False)
            field.setAccessibleName('字幕'+title)
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            field.valueChanged.connect(self.apply)
            time_row.addWidget(field, 1)
            HomeReview.add_button(time_row, '以播放头设置'+title, icon,
                                  lambda _checked, field=field: field.setValue(self.editor.position))
            group.addLayout(time_row)
            row.addLayout(group, 1)
        detail.addLayout(row)
        body.addWidget(self.detail)
        body.addStretch()
        pages.addWidget(inspector_page(content))

        style_page = QWidget()
        form = QFormLayout(style_page)
        form.setContentsMargins(0, 5, 2, 2)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow(QLabel('字幕样式', objectName='SectionLabel'))
        presets = QGridLayout()
        presets.setSpacing(6)
        self.presets = {}
        for index, (label, preset) in enumerate((
                ('白字暗底', ('#ffffff', True)), ('白字描边', ('#ffffff', False)),
                ('暖黄暗底', ('#ffe281', True)))):
            control = ActionButton(label)
            control.setObjectName('projectCaptionPreset')
            control.setProperty('captionPresetGold', index == 2)
            control.setCheckable(True)
            control.setMinimumHeight(37)
            control.clicked.connect(lambda _, preset=preset: self.apply_preset(preset))
            presets.addWidget(control, index // 2, index % 2)
            self.presets[preset] = control
        form.addRow(presets)
        self.fields = {}
        self.font = FontSelectControl()
        self.font.setAccessibleName('字幕字体')
        for key, label, low, high in [('size', '字号(1080p)', 8, 200), ('outline', '描边(1080p)', 0, 12), ('margin', '边距 %', 0, 40)]:
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setDecimals(1)
            field.setKeyboardTracking(False)
            self.fields[key] = field
            form.addRow(label, field)
            if key == 'size':
                form.addRow('字体', self.font)
        for key, label in [('color', '文字颜色'), ('outline_color', '描边颜色')]:
            self.fields[key] = field = QLineEdit()
            form.addRow(label, field)
        self.position = SelectControl()
        self.position.setAccessibleName('字幕位置')
        for title, value in [('下方居中', 'bottom'), ('画面居中', 'middle'), ('上方居中', 'top')]:
            self.position.addItem(title, value)
        form.addRow('字幕位置', self.position)
        for key, label in [('bold', '加粗'), ('italic', '斜体'), ('background', '半透明背景')]:
            self.fields[key] = field = QCheckBox(label)
            form.addRow(field)
        pages.addWidget(inspector_page(style_page))
        self.font.currentFontChanged.connect(self.apply_style)
        self.position.currentIndexChanged.connect(self.apply_style)
        for field in self.fields.values():
            signal = field.toggled if isinstance(field, QCheckBox) else field.editingFinished
            signal.connect(self.apply_style)
        self.cue_controls = (self.start, self.end, self.text, remove)

    def add_menu_actions(self, menu):
        self.import_button = menu.addAction('导入 SRT…', self.import_srt)
        self.export_button = menu.addAction('导出 SRT…', self.export_srt)
        self.recognition_settings = menu.addAction('识别设置…', self.setup_transcription)
        return self.import_button, self.export_button, self.recognition_settings

    def audio_on_track(self, item):
        track = self.source.currentData()
        return item['kind'] == 'audio' and (track is None or item['track'] == track)

    def update_recognition_actions(self):
        document = self.editor.document
        has_voice = bool(document and any(
            self.audio_on_track(item) and item['volume'] > 0
            and document.data['media'][item['source']].get('has_audio')
            for item, _, _ in enabled_layers(document.data)))
        self.auto_button.setEnabled(has_voice and self.recognition is None)
        self.auto_button.setToolTip('生成可编辑的字幕' if has_voice else '请选择包含声音的音轨。')
        self.cancel_button.setVisible(self.recognition is not None)
        self.recognition_settings.setEnabled(self.recognition is None)
        self.source.setEnabled(self.recognition is None)
        for control in (self.setup_button, self.output, self.target):
            control.setEnabled(self.recognition is None)
        self.auto_button.setVisible(self.recognition is None)
        ready_text = '重新识别' if document and any(
            row.get('origin') == 'auto' for row in document.data.get('subtitles', [])) else '识别字幕'
        self.auto_button.setText(ready_text if has_voice else '请先添加可听的音频')

    def update_model_label(self):
        paths = self.recognition_paths()
        try:
            validate_runtime(*paths, mode=self.output.currentData())
        except ValueError:
            hint = '选择同传模型目录以启用本地识别'
            if paths[0] and self.output.currentData() != 'original':
                hint = '请在同传模型设置中检查识别和翻译模型'
        else:
            engine = '同传模型' if Path(paths[1]).is_dir() else '本地模型'
            hint = engine + (' · 自动检测语言' if self.output.currentData() == 'original' else ' · 本地识别与翻译')
        self.model_label.setText(hint)
        self.model_label.setToolTip(paths[0])

    def recognition_paths(self):
        settings = self.editor.hub.preferences.get('project_transcription', {})
        return recognition_paths(settings)

    def setup_transcription(self):
        dialog = RecognitionSetup(self, *self.recognition_paths(), mode=self.output.currentData())
        if not dialog.exec():
            return False
        model, python = dialog.paths()
        self.editor.hub.preferences['project_transcription'] = dict(model=model, python=python)
        self.editor.guard(self.editor.hub.save)
        self.update_model_label()
        return True

    def start_transcription(self):
        if not self.auto_button.isEnabled():
            return
        try:
            validate_runtime(*self.recognition_paths(), mode=self.output.currentData())
        except ValueError:
            if not self.setup_transcription():
                return
        editor, document = self.editor, self.editor.document
        audio = deepcopy(document.data)
        signature = audio_signature(audio)
        if self.source.currentData() is not None:
            for item in audio['layers']:
                if item['kind'] in ('audio', 'video') and not self.audio_on_track(item):
                    item['volume'] = 0
        job = editor.hub.submit('自动识别工程字幕', 'project_transcription', transcribe_project,
                                editor.workspace.service.options()['ffmpeg'], audio, editor.hub.root/'work',
                                *self.recognition_paths(), mode=self.output.currentData(), target=self.target.currentData())
        self.recognition = job, document, signature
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
            reviewing = self.recognition_page.isVisible()
            self.flush_text()
            count = editor.change(lambda data: apply_transcript(data, job.result['cues']))
            self.recognition_status.setText(f'已生成 {count} 条字幕' if count else '没有可添加的字幕，请检查手动字幕范围。')
            if count and reviewing:
                cue, start, _ = next(row for row in placed_cues(document.data) if row[0].get('origin') == 'auto')
                editor.select_item(cue['id'])
                editor.seek(start)

    def refresh(self):
        data = self.editor.document.data
        track = self.source.currentData()
        with QSignalBlocker(self.source):
            self.source.clear()
            self.source.addItem('工程混音', None)
            for number in sorted({item['track'] for item in data['layers'] if item['kind'] == 'audio'}):
                self.source.addItem(f'音频 {number}', number)
            self.source.setCurrentIndex(max(0, self.source.findData(track)))
        self.update_recognition_actions()
        self.rows.clear()
        self.rows.setColumnWidth(0, self.rows.fontMetrics().horizontalAdvance('00:00:00') + 18)
        cues = placed_cues(data)
        self.add_button.setEnabled(bool(data['clips'] or data['layers']))
        self.import_button.setEnabled(self.add_button.isEnabled())
        self.export_button.setEnabled(bool(cues))
        for cue, start, _ in cues:
            stamp = timecode(start)
            item = QTreeWidgetItem([stamp[3:] if start < 3600 else stamp, cue['text']])
            item.setToolTip(0, timecode(start, milliseconds=True))
            item.setData(0, Qt.UserRole, cue['id'])
            item.setToolTip(1, cue['text'])
            self.rows.addTopLevelItem(item)
        hidden = len(data.get('subtitles', []))-len(cues)
        self.hint.setText(f'字幕列表 · {len(cues)}')
        self.hint.setToolTip(f'{hidden} 条字幕在裁剪范围外。' if hidden else '')
        self.rows.setVisible(bool(cues))
        self.empty.setVisible(not cues)
        self.manual.setEnabled(self.add_button.isEnabled())
        self.from_file.setEnabled(self.import_button.isEnabled())
        self.load_style(data)

    def load_style(self, data):
        style = {**default_style(), **data.get('subtitle_style', {})}
        from PySide6.QtGui import QFont
        from ddm import theme
        controls = (self.font, self.position, *self.fields.values())
        blockers = [QSignalBlocker(field) for field in controls]
        self.font.setCurrentFont(QFont(style['font'] or theme.danmaku_font_family()))
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                field.setText(style[key])
            elif isinstance(field, QCheckBox):
                field.setChecked(style[key])
            else:
                field.setValue(style[key])
        self.position.setCurrentIndex(self.position.findData(style['position']))
        selected = (style['color'].lower(), style['background']) if style['bold'] else None
        for preset, button in self.presets.items():
            button.setChecked(selected == preset)
        del blockers

    def select(self, identity):
        document = self.editor.document
        cues = placed_cues(document.data)
        index = next((i for i, row in enumerate(cues) if row[0]['id'] == identity), None)
        row = cues[index] if index is not None else None
        self.rows.setCurrentItem(self.rows.topLevelItem(index) if row else None)
        self.detail.setVisible(row is not None)
        for control in self.cue_controls:
            control.setEnabled(row is not None)
        with QSignalBlocker(self.start), QSignalBlocker(self.end), QSignalBlocker(self.text):
            self.start.setValue(row[1] if row else self.editor.position)
            self.end.setValue(row[2] if row else self.editor.position+2)
            text = row[0]['text'] if row else ''
            if self.pending_text and self.pending_text[:2] == (document, identity):
                text = self.pending_text[2]
            if self.text.toPlainText() != text:
                self.text.setPlainText(text)

    def pick(self, item, *_):
        identity = item.data(0, Qt.UserRole)
        self.editor.select_item(identity)
        self.editor.seek(self.start.value())

    def queue_text(self):
        editor = self.editor
        self.pending_text = editor.document, editor.selected_id, self.text.toPlainText()
        self.text_timer.start()

    def flush_text(self):
        self.text_timer.stop()
        pending, self.pending_text = self.pending_text, None
        if not pending or pending[0] is not self.editor.document:
            return
        _, identity, text = pending
        row = next((entry for entry in placed_cues(self.editor.document.data) if entry[0]['id'] == identity), None)
        if row and row[0]['text'] != text:
            self.editor.change(lambda data: set_cue(data, identity, row[1], row[2], text))

    def add(self):
        self.flush_text()
        from .project import duration, placed_clips
        data = self.editor.document.data
        end = duration(data) if data.get('free_tracks') else next(
            (stop for _, start, stop in placed_clips(data) if start <= self.editor.position < stop), self.editor.position)
        identity = self.editor.change(lambda data: set_cue(data, '', self.editor.position, min(end, self.editor.position+2), '字幕'))
        if identity:
            self.tabs.setCurrentIndex(0)
            self.editor.select_item(identity)
            self.text.setFocus(Qt.OtherFocusReason)
            self.text.selectAll()

    def apply(self, *_):
        identity = self.editor.selected_id
        if not any(cue['id'] == identity for cue in self.editor.document.data.get('subtitles', [])):
            return
        start, end = self.start.value(), self.end.value()
        if end <= start:
            self.editor.show_status('字幕出点必须晚于入点')
            # Leave the edit in place so the next out-point can finish the range.
            return
        self.text_timer.stop()
        self.pending_text = None
        self.editor.change(lambda data: set_cue(data, identity, start, end, self.text.toPlainText()))
        self.select(identity)

    def remove(self):
        self.flush_text()
        identity = self.editor.selected_id
        self.editor.change(lambda data: data.update(subtitles=[row for row in data.get('subtitles', []) if row['id'] != identity]))

    def apply_preset(self, preset):
        self.editor.change(lambda data: data.update(subtitle_style={
            **default_style(), **data.get('subtitle_style', {}), 'color': preset[0], 'background': preset[1],
            'outline_color': '#000000', 'outline': 2, 'bold': True}))
        self.load_style(self.editor.document.data)

    def apply_style(self, *_):
        if not self.editor.document:
            return
        style = dict(font=self.font.currentFont().family(), position=self.position.currentData())
        for key, field in self.fields.items():
            style[key] = field.text() if isinstance(field, QLineEdit) else field.isChecked() if isinstance(field, QCheckBox) else field.value()
        self.editor.change(lambda data: data.update(subtitle_style=style))
        self.load_style(self.editor.document.data)

    def import_srt(self):
        self.flush_text()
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
                return rows[0]['id']
            if identity := self.editor.change(change):
                self.editor.select_item(identity)
                self.editor.seek(self.start.value())
        self.editor.guard(load)

    def export_srt(self):
        self.flush_text()
        path, _ = QFileDialog.getSaveFileName(self, '导出字幕', self.editor.document.data['title']+'.srt', '字幕 (*.srt)')
        if path:
            def save():
                target = Path(path if path.lower().endswith('.srt') else path+'.srt')
                with target.open('x', encoding='utf-8-sig') as handle:
                    handle.write(srt_text(self.editor.document.data))
                self.editor.show_status('字幕已导出：'+str(target))
            self.editor.guard(save)
