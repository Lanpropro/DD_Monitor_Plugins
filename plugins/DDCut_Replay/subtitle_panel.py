"""Manual caption inspector; project document owns all editable caption state."""
from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (QDoubleSpinBox, QFileDialog,
    QHBoxLayout, QLabel, QPlainTextEdit,
    QHeaderView, QSizePolicy, QStackedWidget, QTabBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from .subtitle_recognition import RecognitionPage
from .home_review import HomeReview
from .project_track_state import enabled_layers
from .review_layout import inspector_page
from .timeline import timecode
from .project_audio import audio_signature
from .project_transcription import (RecognitionSetup, apply_transcript, interpreter_models, recognition_paths,
                                    transcribe_project)
from .transcript_draft import TranscriptDraft
from .subtitles import anchor_cues, caption_style, placed_cues, set_cue, set_style
from .subtitle_style_panel import SubtitleStyleControls
from .subtitle_srt import parse_srt, srt_text


class SubtitlePanel(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.draft_dirty = False
        self.recognition = None
        self.draft = None
        self.pending_text = None
        self.text_timer = QTimer(self, interval=260, singleShot=True)
        self.text_timer.timeout.connect(self.flush_text)

        self.recognition_page = RecognitionPage(self)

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
        self.rows.setUniformRowHeights(False)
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
        self.time_buttons = []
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
            self.time_buttons.append(HomeReview.add_button(
                time_row, '以播放头设置'+title, icon, lambda _checked, field=field: field.setValue(self.editor.position)))
            group.addLayout(time_row)
            row.addLayout(group, 1)
        detail.addLayout(row)
        body.addWidget(self.detail)
        body.addStretch()
        pages.addWidget(inspector_page(content))

        self.style_page = SubtitleStyleControls()
        self.fields, self.presets = self.style_page.fields, self.style_page.presets
        self.font, self.position = self.style_page.font, self.style_page.position
        self.scope = self.style_page.scope
        self.scope.valueChanged.connect(lambda: self.load_style(self.editor.document.data))
        self.style_page.changed.connect(self.apply_style)
        pages.addWidget(inspector_page(self.style_page))
        self.cue_controls = (self.start, self.end, self.text, remove)

    def add_menu_actions(self, menu):
        self.import_button = menu.addAction('导入 SRT…', self.import_srt)
        self.export_button = menu.addAction('导出 SRT…', self.export_srt)
        self.recognition_settings = menu.addAction('识别设置…', self.setup_transcription)
        return self.import_button, self.export_button, self.recognition_settings

    def audio_on_track(self, item):
        track = self.recognition_page.source.currentData()
        return item['kind'] == 'audio' and (track is None or item['track'] == track)

    def update_recognition_actions(self):
        document = self.editor.document
        has_voice = bool(document and any(
            self.audio_on_track(item) and item['volume'] > 0
            and document.data['media'][item['source']].get('has_audio')
            for item, _, _ in enabled_layers(document.data)))
        repeat = document and any(row.get('origin') == 'auto' for row in document.data.get('subtitles', []))
        self.recognition_settings.setEnabled(self.recognition is None)
        self.recognition_page.set_actions(self.recognition is not None, has_voice, repeat)

    def update_model_label(self):
        paths, shared = self.recognition_paths()
        following = bool(shared and paths == shared[:2])
        translation = shared[2] if following else None
        self.recognition_page.show_models(*paths, translation=translation, following=following)
        self.update_recognition_actions()
        return paths, translation

    def recognition_paths(self):
        settings = self.editor.hub.preferences.get('project_transcription', {})
        shared = interpreter_models(self.editor.workspace.owner.context)
        if shared and not (settings.get('model') or settings.get('python')):
            return shared[:2], shared
        return recognition_paths(settings), shared

    def setup_transcription(self):
        paths, shared = self.recognition_paths()
        page = self.recognition_page
        mode = 'original' if 'translation' in page.services else page.mode
        dialog = RecognitionSetup(self, *paths, mode=mode, shared=shared)
        if not dialog.exec():
            return False
        model, python = dialog.paths()
        if shared and (model, python) == shared[:2]:
            self.editor.hub.preferences.pop('project_transcription', None)
        else:
            self.editor.hub.preferences['project_transcription'] = dict(model=model, python=python)
        self.editor.guard(self.editor.hub.save)
        self.update_model_label()
        return True

    def start_transcription(self):
        page = self.recognition_page
        if not page.start.isEnabled() or self.recognition:
            return
        paths, translation = self.update_model_label()
        if page.configure:
            self.setup_transcription()
            return
        if not page.start.isEnabled():
            return
        editor, document = self.editor, self.editor.document
        audio = deepcopy(document.data)
        signature = audio_signature(audio)
        if page.source.currentData() is not None:
            for item in audio['layers']:
                if item['kind'] in ('audio', 'video') and not self.audio_on_track(item):
                    item['volume'] = 0
        draft = TranscriptDraft()
        api = {}
        if 'speech' in page.services:
            api['speech_api'] = page.services['speech']
        if page.mode != 'original' and 'translation' in page.services:
            api['translation_api'] = page.services['translation']
        job = editor.hub.submit('自动识别工程字幕', 'project_transcription', transcribe_project,
                                editor.workspace.service.options()['ffmpeg'], audio, editor.hub.root/'work',
                                *paths, mode=page.mode, target=page.target.currentData(),
                                language=page.language.currentData(), translation=translation, publish=draft.incoming.put, **api)
        self.draft = draft
        self.recognition = job, document, signature
        page.show_job(job)
        self.update_recognition_actions()

    def cancel_transcription(self, document=None):
        if self.recognition and (document is None or self.recognition[1] is document):
            self.editor.hub.cancel(self.recognition[0])
            self.recognition_page.show_job(self.recognition[0])

    def display_data(self):
        data = self.editor.document.data
        if (self.draft and self.draft.rows and self.recognition[1] is self.editor.document
                and audio_signature(data) == self.recognition[2]):
            return self.draft.preview(data)
        return data

    def show_drafts(self):
        editor = self.editor
        data = self.display_data()
        selection = editor.timeline.selection.copy()
        editor.timeline.update_captions(data)
        self.refresh_rows(data)
        if selection != editor.timeline.selection:
            editor.select_items(editor.timeline.selection, reveal=False)
        else:
            self.select(editor.selected_id)
        if editor.runtime:
            editor.runtime.update_captions(data)

    def edit_caption(self, identity):
        self.tabs.setCurrentIndex(0)
        self.editor.select_item(identity)
        self.editor.seek(self.start.value())
        self.text.setFocus(Qt.OtherFocusReason)
        self.text.selectAll()

    def tick_transcription(self):
        if not self.recognition:
            return
        job, document, signature = self.recognition
        page = self.recognition_page
        editor = self.editor
        if editor.timeline.drag or editor.timeline.resize_drag or editor.timeline.box_origin is not None:
            return
        if not job.future.done():
            page.show_job(job)
            if document is editor.document and not job.cancel.is_set() and self.draft.drain():
                self.show_drafts()
            return
        draft, self.draft = self.draft, None
        self.draft_dirty = False
        self.recognition = None
        self.update_recognition_actions()
        if document is not editor.document:
            page.status.hide()
            return
        if job.state == 'cancelled' or job.cancel.is_set():
            page.status.setText('已取消，原有字幕保持不变。')
        elif job.state != 'done':
            page.status.setText(job.message)
        elif audio_signature(document.data) != signature:
            page.status.setText('识别期间工程音轨有变动，请重新识别。')
        elif not job.result['cues']:
            page.status.setText('未识别到可生成字幕的语音。')
        else:
            reviewing = self.recognition_page.isVisible() and not self.text.hasFocus()
            selected_draft = any(row['id'] == editor.selected_id for row in draft.rows.values())
            self.flush_text()
            count = editor.change(lambda data: apply_transcript(data, job.result['cues'], draft))
            page.status.setText(f'已生成 {count} 条字幕' if count else '没有可添加的字幕，请检查手动字幕范围。')
            if count and reviewing and not selected_draft:
                first = next((row for row in placed_cues(document.data) if row[0].get('origin') == 'auto'), None)
                if first:
                    editor.select_item(first[0]['id'])
                    editor.seek(first[1])
        if draft.rows and editor.timeline.project is not document.data:
            self.show_drafts()

    def refresh(self):
        data = self.editor.document.data
        source = self.recognition_page.source
        track = source.currentData()
        with QSignalBlocker(source):
            source.clear()
            source.addItem('全部音轨', None)
            for number in sorted({item['track'] for item in data['layers'] if item['kind'] == 'audio'}):
                source.addItem(f'音频 {number}', number)
            source.setCurrentIndex(max(0, source.findData(track)))
        self.update_recognition_actions()
        self.refresh_rows(self.editor.timeline.project)
        self.add_button.setEnabled(bool(data['clips'] or data['layers']))
        self.import_button.setEnabled(self.add_button.isEnabled())
        self.export_button.setEnabled(bool(placed_cues(data)))
        self.recognition_page.manual.setEnabled(self.add_button.isEnabled())
        self.recognition_page.from_file.setEnabled(self.import_button.isEnabled())

    def refresh_rows(self, data):
        self.rows.setColumnWidth(0, self.rows.fontMetrics().horizontalAdvance('00:00:00') + 18)
        cues = placed_cues(data)
        while self.rows.topLevelItemCount() > len(cues):
            self.rows.takeTopLevelItem(self.rows.topLevelItemCount()-1)
        for index, (cue, start, _) in enumerate(cues):
            item = self.rows.topLevelItem(index)
            if item is None:
                item = QTreeWidgetItem(self.rows)
            stamp = timecode(start)
            item.setText(0, stamp[3:] if start < 3600 else stamp)
            item.setText(1, cue['text'])
            item.setToolTip(0, timecode(start, milliseconds=True))
            item.setData(0, Qt.UserRole, cue['id'])
            item.setToolTip(1, cue['text'])
        hidden = len(data.get('subtitles', []))-len(cues)
        title = '识别草稿' if any(row[0].get('draft') for row in cues) else '字幕列表'
        self.hint.setText(f'{title} · {len(cues)}')
        self.hint.setToolTip('双击轨道字幕可校对，识别成功后统一保存。取消会丢弃本次草稿。'
                             if title == '识别草稿' else f'{hidden} 条字幕在裁剪范围外。' if hidden else '')
        self.rows.setVisible(bool(cues))
        self.empty.setVisible(not cues)

    def style_selection(self, data):
        return [cue for cue in data.get('subtitles', []) if cue['id'] in self.editor.timeline.selection]

    def load_style(self, data):
        selection = self.style_selection(data)
        self.scope.buttons['current'].setEnabled(len(selection) == 1)
        self.scope.buttons['selected'].setEnabled(bool(selection))
        self.scope.buttons['selected'].setText(f'已选 {len(selection)}')
        if not self.scope.buttons[self.scope.value()].isEnabled():
            with QSignalBlocker(self.scope):
                self.scope.setValue('selected' if selection else 'all')
        cue = None if self.scope.value() == 'all' else selection[0]
        self.style_page.load(caption_style(data, cue))

    def select(self, identity):
        document = self.editor.document
        cues = placed_cues(self.editor.timeline.project)
        index = next((i for i, row in enumerate(cues) if row[0]['id'] == identity), None)
        row = cues[index] if index is not None else None
        self.rows.setCurrentItem(self.rows.topLevelItem(index) if row else None)
        self.load_style(document.data)
        self.detail.setVisible(row is not None)
        editing_draft = bool(row and row[0].get('draft'))
        for control in (*self.cue_controls, *self.time_buttons):
            control.setEnabled(row is not None and (not editing_draft or control is self.text))
        with QSignalBlocker(self.start), QSignalBlocker(self.end), QSignalBlocker(self.text):
            self.start.setValue(row[1] if row else self.editor.position)
            self.end.setValue(row[2] if row else self.editor.position+2)
            text = row[0]['text'] if row else ''
            if self.pending_text and self.pending_text[:2] == (document, identity):
                text = self.pending_text[2]
            if self.text.toPlainText() != text:
                cursor = self.text.textCursor()
                position = cursor.position() if self.text.hasFocus() and row and self.text.toPlainText() else None
                self.text.setPlainText(text)
                if position is not None:
                    cursor = self.text.textCursor()
                    cursor.setPosition(min(position, self.text.document().characterCount()-1))
                    self.text.setTextCursor(cursor)

    def pick(self, item, *_):
        identity = item.data(0, Qt.UserRole)
        self.editor.select_item(identity)
        self.editor.seek(self.start.value())

    def queue_text(self):
        editor = self.editor
        if self.draft:
            for cue in self.draft.rows.values():
                if cue['id'] == editor.selected_id:
                    self.draft.edits[cue['id']] = (cue['text'], self.text.toPlainText())
                    self.draft_dirty = True
                    self.text_timer.start()
                    return
        self.pending_text = editor.document, editor.selected_id, self.text.toPlainText()
        self.text_timer.start()

    def flush_text(self):
        draft_changed, self.draft_dirty = self.draft_dirty, False
        self.text_timer.stop()
        pending, self.pending_text = self.pending_text, None
        if draft_changed and not pending and self.draft and self.editor.document is self.recognition[1]:
            self.show_drafts()
            return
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

    def apply_style(self, changes=None):
        if not self.editor.document or not changes:
            return
        data = self.editor.document.data
        selected = None if self.scope.value() == 'all' else {cue['id'] for cue in self.style_selection(data)}
        self.editor.change(lambda project: set_style(project, changes, selected))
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
