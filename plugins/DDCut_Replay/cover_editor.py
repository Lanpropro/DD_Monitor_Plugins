"""Embedded dual-ratio cover editor. Drafts own state; tasks receive snapshots."""
from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog, QFrame,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QSizePolicy, QSplitter, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, ElidedLabel, FontSelectControl, SelectControl, SettingsSlider
from .home_review import HomeReview
from .project_tools import ProjectToolButton
from .review_layout import inspector_page
from .cover_canvas import CoverCanvas
from .cover_media import capture_frame
from .cover_model import CoverDocument, SIZES, change_element, identity, new_cover, new_element, write_cover
from .cover_render import export_covers, render_cover
from .project import duration


class CoverEditor(QWidget):
    backRequested = Signal()

    def __init__(self, workspace):
        super().__init__()
        self.workspace, self.hub = workspace, workspace.hub
        self.document, self.project_document, self.source = None, None, None
        self.source_key, self.selection, self.ratio = '', '', 'wide'
        self.frame_job = self.export_job = None
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Horizontal, objectName='replayReviewPanes')
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        box.addWidget(splitter, 1)
        self.build_materials(splitter)
        self.build_stage(splitter)
        self.build_inspector(splitter)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([210, 680, 258])
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        for key, callback in (('cover_undo', lambda: self.history(False)), ('cover_redo', lambda: self.history(True))):
            workspace.keyboard.bind(key, self.canvas, callback, context=Qt.WindowShortcut)
        for key in ('cover_remove', 'cover_remove_alt'):
            workspace.keyboard.bind(key, self.canvas, self.remove, context=Qt.WidgetShortcut)

    def build_materials(self, splitter):
        left = QFrame(objectName='replayPanel')
        left.setMinimumWidth(184)
        tools = QVBoxLayout(left)
        tools.setContentsMargins(10, 8, 10, 10)
        tools.setSpacing(7)
        row = QHBoxLayout()
        self.back_button = self.workspace.add_page_back(row, self.leave)
        row.addWidget(QLabel('封面素材', objectName='replayPanelHeading'), 1)
        tools.addLayout(row)
        self.return_project = self.button('返回剪辑工程', self.leave, tools)
        row = QHBoxLayout()
        self.button('添加文字', self.add_text, row)
        self.button('导入贴纸', self.choose_sticker, row)
        tools.addLayout(row)
        self.button('导入背景', self.choose_background, tools)
        styles = QHBoxLayout()
        self.presets = SelectControl()
        self.presets.setAccessibleName('封面文字样式')
        self.presets.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        from .graphic_style import TEXT_PRESETS
        for title, values in TEXT_PRESETS:
            self.presets.addItem(title, values)
        styles.addWidget(self.presets, 1)
        ProjectToolButton.add(styles, '应用所选文字样式', 'text', self.apply_preset)
        tools.addLayout(styles)
        row = QHBoxLayout()
        row.addWidget(QLabel('图层', objectName='replayPanelHeading'), 1)
        self.copy_layer = ProjectToolButton.add(row, '复制图层', 'duplicate', self.duplicate)
        self.remove_layer = HomeReview.add_button(row, '删除图层', 'clear', self.remove)
        tools.addLayout(row)
        self.layers = QListWidget(objectName='FollowList')
        self.layers.setAccessibleName('封面图层')
        self.layers.setAccessibleDescription('上方图层显示在前')
        self.layers.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.layers.currentItemChanged.connect(lambda item, _: self.select(item.data(Qt.UserRole) if item else ''))
        tools.addWidget(self.layers, 1)
        row = QHBoxLayout()
        row.setSpacing(2)
        self.raise_layer = HomeReview.add_button(row, '上移图层', 'move_up', lambda: self.reorder(1))
        self.lower_layer = HomeReview.add_button(row, '下移图层', 'move_down', lambda: self.reorder(-1))
        row.addStretch()
        self.undo_button = ProjectToolButton.add(row, '撤销', 'undo', lambda: self.history(False))
        self.redo_button = ProjectToolButton.add(row, '重做', 'redo', lambda: self.history(True))
        tools.addLayout(row)
        self.other_label = QLabel(objectName='SettingsHint')
        tools.addWidget(self.other_label)
        self.other = QLabel(alignment=Qt.AlignCenter)
        self.other.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self.other)
        splitter.addWidget(left)

    def build_stage(self, splitter):
        middle = QFrame(objectName='replayReviewPlayer')
        stage = QVBoxLayout(middle)
        stage.setContentsMargins(8, 7, 8, 8)
        stage.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(3)
        self.ratios = SelectControl()
        self.ratios.setAccessibleName('封面画幅')
        self.ratios.addItem('16:9 · 1920×1080', 'wide')
        self.ratios.addItem('4:3 · 1440×1080', 'home')
        # Reserve the selector's text insets at the host's final font and display scale.
        self.ratios.ensurePolished()
        widest = max(self.ratios.fontMetrics().horizontalAdvance(self.ratios.itemText(i))
                     for i in range(self.ratios.count()))
        self.ratios.setMinimumWidth(widest + 60)
        self.ratios.currentIndexChanged.connect(self.switch_ratio)
        row.addWidget(self.ratios)
        self.sync = QCheckBox('同步')
        self.sync.setAccessibleName('同步图层')
        self.sync.setToolTip('同步两种画幅的文字和贴纸')
        self.sync.toggled.connect(lambda value: self.change(lambda data: data.update(sync=value)))
        row.addWidget(self.sync)
        row.addStretch()
        for title, icon, callback in (
                ('新建封面', 'plus', lambda: self.open_source(self.source, self.project_document, force_new=True)),
                ('打开草稿', 'open_folder', self.open_draft), ('另存草稿', 'save_range', self.save_as)):
            HomeReview.add_button(row, title, icon, callback).setFixedSize(27, 30)
        stage.addLayout(row)
        self.canvas = CoverCanvas()
        self.canvas.selected.connect(self.select)
        self.canvas.editRequested.connect(self.apply_gesture)
        stage.addWidget(self.canvas, 1)
        self.capture_row = QWidget()
        row = QHBoxLayout(self.capture_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.scrubber = SettingsSlider(fixed_width=False)
        self.scrubber.setAccessibleName('取帧位置')
        self.scrubber.setRange(0, 10000)
        row.addWidget(self.scrubber, 1)
        self.time = QDoubleSpinBox()
        self.time.setAccessibleName('取帧时间')
        self.time.setSuffix(' 秒')
        self.time.setDecimals(3)
        self.time.setKeyboardTracking(False)
        row.addWidget(self.time)
        self.capture_button = self.button('从视频取帧', self.capture, row)
        self.scrubber.valueChanged.connect(lambda value: self.time.setValue(self.time.maximum()*value/10000))
        self.scrubber.sliderReleased.connect(self.capture)
        self.time.valueChanged.connect(self.sync_time)
        stage.addWidget(self.capture_row)
        row = QHBoxLayout()
        row.addWidget(QLabel('背景缩放', objectName='SettingsHint'))
        self.zoom_slider = SettingsSlider(fixed_width=False)
        self.zoom_slider.setAccessibleName('背景缩放')
        self.zoom_slider.setRange(100, 400)
        row.addWidget(self.zoom_slider, 1)
        self.zoom = QDoubleSpinBox()
        self.zoom.setRange(100, 400)
        self.zoom.setSuffix('%')
        self.zoom.setDecimals(1)
        self.zoom.setKeyboardTracking(False)
        self.zoom_slider.valueChanged.connect(self.zoom.setValue)
        self.zoom.valueChanged.connect(self.sync_zoom)
        self.zoom.editingFinished.connect(self.apply_zoom)
        self.zoom_slider.sliderReleased.connect(self.apply_zoom)
        row.addWidget(self.zoom)
        HomeReview.add_button(row, '重置裁切', 'reset',
                              lambda: self.change(lambda data: data['views'][self.ratio].update(frame=dict(x=.5, y=.5, zoom=1))))
        stage.addLayout(row)
        self.status = ElidedLabel('拖动背景调整裁切，草稿自动保存。')
        self.status.setObjectName('SettingsHint')
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        stage.addWidget(self.status)
        splitter.addWidget(middle)

    def build_inspector(self, splitter):
        right = QFrame(objectName='replayInspector')
        right.setMinimumWidth(222)
        inspector = QVBoxLayout(right)
        inspector.setContentsMargins(10, 8, 10, 10)
        inspector.setSpacing(7)
        row = QHBoxLayout()
        row.setSpacing(3)
        self.inspector_title = QLabel('图层属性', objectName='replayPanelHeading')
        row.addWidget(self.inspector_title, 1)
        self.task_button = self.workspace.add_page_actions(row, section='cover')
        inspector.addLayout(row)
        self.empty = QLabel('选中图层后可调整位置、大小和样式。', objectName='SettingsHint', wordWrap=True)
        self.empty.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        inspector.addWidget(self.empty, 1)
        properties = QWidget()
        form = QFormLayout(properties)
        form.setContentsMargins(0, 3, 3, 4)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.property_form = form
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.text = QPlainTextEdit()
        self.text.setMaximumHeight(90)
        form.addRow('多行文字', self.text)
        self.font = FontSelectControl()
        form.addRow('字体', self.font)
        self.fields = {}
        for key, title, low, high in [('x', 'X %', -100, 200), ('y', 'Y %', -100, 200),
            ('w', '宽度 %', 2, 200), ('h', '高度 %', 2, 200), ('rotation', '旋转 °', -180, 180),
            ('opacity', '不透明度 %', 0, 100), ('font_size', '字号', 8, 240), ('outline', '描边', 0, 30)]:
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setDecimals(1)
            field.setKeyboardTracking(False)
            field.setMinimumWidth(0)
            self.fields[key] = field
            form.addRow(title, field)
        for key, title in [('color', '文字颜色'), ('stroke', '描边颜色'), ('background', '文字底色')]:
            field = QLineEdit()
            self.fields[key] = field
            form.addRow(title, field)
        for key, title in [('bold', '加粗'), ('italic', '斜体'), ('shadow', '投影'), ('flip', '水平翻转贴纸')]:
            field = QCheckBox(title)
            self.fields[key] = field
            form.addRow(field)
        self.align = SelectControl()
        self.align.setAccessibleName('封面文字对齐')
        for title, value in [('居中', 'center'), ('左对齐', 'left'), ('右对齐', 'right')]:
            self.align.addItem(title, value)
        form.addRow('文字对齐', self.align)
        for field in [self.text, self.font, self.align, *self.fields.values()]:
            field.setMinimumWidth(0)
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred if field is self.text else QSizePolicy.Fixed)
        self.properties = inspector_page(properties)
        inspector.addWidget(self.properties, 1)
        row = QHBoxLayout()
        self.center_button = self.button('元素居中', self.center_element, row)
        self.apply_button = self.button('应用属性', self.apply_fields, row)
        inspector.addLayout(row)
        row = QHBoxLayout()
        self.format = SelectControl()
        self.format.setAccessibleName('封面导出格式')
        self.format.addItems(['PNG', 'JPEG'])
        self.format.setMinimumContentsLength(4)
        row.addWidget(self.format)
        self.export_button = self.button('导出双封面', self.export, row)
        self.export_button.setObjectName('PrimaryButton')
        row.setStretch(1, 1)
        inspector.addLayout(row)
        splitter.addWidget(right)

    def button(self, title, callback, layout):
        button = ActionButton(title)
        button.setProperty('workflowAction', True)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def guard(self, function):
        try:
            return function()
        except Exception as error:
            self.status.setText(str(error))

    def open_source(self, source=None, project_document=None, *, force_new=False):
        self.shutdown()
        self.source, self.project_document = deepcopy(source), project_document
        self.return_project.setVisible(bool(project_document))
        origin = '剪辑工程' if project_document else '素材预览' if source else '总览'
        self.back_button.setToolTip('返回' + origin)
        self.back_button.setAccessibleName('返回' + origin)
        self.source_key = str(project_document.path) if project_document else (source or {}).get('path', 'blank')
        paths = self.hub.preferences.setdefault('cover_drafts', {})
        path = project_document.data.get('cover_draft') if project_document else paths.get(self.source_key)
        if path and not force_new:
            self.document = CoverDocument(path)
        else:
            self.document = CoverDocument(self.hub.root/'covers'/(identity()+'.ddcover.json'), new_cover())
            write_cover(self.document.path, self.document.data)
            self.remember()
        self.selection = ''
        total = duration(self.source['project']) if self.source and 'project' in self.source else (self.source or {}).get('duration', 0)
        self.time.setRange(0, max(0, total-.001))
        self.capture_row.setVisible(bool(total))
        self.time.setValue(0)
        self.capture_button.setEnabled(bool(total))
        self.scrubber.setEnabled(bool(total))
        self.refresh()
        self.timer.start()

    def remember(self):
        if self.project_document:
            self.project_document.commit(lambda data: data.update(cover_draft=str(self.document.path)))
        else:
            self.hub.preferences.setdefault('cover_drafts', {})[self.source_key] = str(self.document.path)
            self.hub.save()

    def change(self, operation):
        if self.document:
            def apply():
                result = self.document.commit(operation)
                self.refresh()
                return result
            return self.guard(apply)

    def refresh(self):
        data = self.document.data
        self.canvas.data, self.canvas.ratio, self.canvas.selection = data, self.ratio, self.selection
        self.canvas.drag = None
        self.canvas.update()
        self.sync.blockSignals(True)
        self.sync.setChecked(data['sync'])
        self.sync.blockSignals(False)
        self.zoom.setValue(data['views'][self.ratio]['frame']['zoom']*100)
        self.undo_button.setEnabled(bool(self.document.undo_stack))
        self.redo_button.setEnabled(bool(self.document.redo_stack))
        with QSignalBlocker(self.layers):
            self.layers.clear()
            for row in reversed(data['views'][self.ratio]['elements']):
                item = QListWidgetItem(row['text'].splitlines()[0] if row['kind'] == 'text' and row['text'] else '贴纸' if row['kind'] == 'image' else '空文字')
                item.setData(Qt.UserRole, row['id'])
                self.layers.addItem(item)
        other = 'home' if self.ratio == 'wide' else 'wide'
        self.other_label.setText(self.ratios.itemText(self.ratios.findData(other)))
        try:
            self.other.setPixmap(QPixmap.fromImage(render_cover(data, other, cache=self.canvas.cache)).scaled(160, 100, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except (OSError, ValueError) as error:
            self.other.setText(str(error))
        self.select(self.selection)

    def current(self):
        return next((row for row in self.document.data['views'][self.ratio]['elements'] if row['id'] == self.selection), None) if self.document else None

    def select(self, identity):
        row = next((i for i in range(self.layers.count()) if self.layers.item(i).data(Qt.UserRole) == identity), -1)
        with QSignalBlocker(self.layers):
            self.layers.setCurrentRow(row)
        self.selection = identity if row >= 0 else ''
        self.canvas.selection = self.selection
        self.canvas.update()
        item = self.current()
        self.raise_layer.setEnabled(row > 0)
        self.lower_layer.setEnabled(0 <= row < self.layers.count() - 1)
        for button in (self.copy_layer, self.remove_layer, self.apply_button, self.center_button):
            button.setEnabled(item is not None)
        text_selected = item is not None and item['kind'] == 'text'
        self.inspector_title.setText('文字属性' if text_selected else '贴纸属性' if item else '图层属性')
        self.properties.setVisible(bool(item))
        self.empty.setVisible(not item)
        self.apply_button.setVisible(bool(item))
        self.center_button.setVisible(bool(item))
        for field in (self.text, self.font, self.align):
            field.setEnabled(text_selected)
            self.property_form.setRowVisible(field, text_selected)
        for key, field in self.fields.items():
            if key in ('font_size', 'outline', 'color', 'stroke', 'background', 'bold', 'italic', 'shadow', 'flip'):
                self.property_form.setRowVisible(field, item is not None and (item['kind'] == 'image' if key == 'flip' else text_selected))
            field.setEnabled(item is not None and (key not in ('font_size', 'outline', 'color', 'stroke', 'background', 'bold', 'italic', 'shadow', 'flip')
                                                   or (key == 'flip' and item['kind'] == 'image') or (key != 'flip' and text_selected)))
            if item:
                value = item[key]
                if isinstance(field, QLineEdit):
                    field.setText(value)
                elif isinstance(field, QCheckBox):
                    field.setChecked(value)
                else:
                    field.setValue(value*(100 if key in ('x', 'y', 'w', 'h', 'opacity') else 1))
        self.text.setPlainText(item['text'] if item else '')
        if item:
            from ddm import theme
            self.font.setCurrentFont(QFont(item['font'] or theme.danmaku_font_family()))
            self.align.setCurrentIndex(self.align.findData(item['align']))

    def switch_ratio(self):
        self.ratio = self.ratios.currentData()
        if self.document:
            self.refresh()

    def center_element(self):
        item = self.current()
        if item:
            self.edit_element(dict(x=(1-item['w'])/2, y=(1-item['h'])/2))

    def sync_zoom(self, value):
        with QSignalBlocker(self.zoom_slider):
            self.zoom_slider.setValue(round(value))

    def apply_zoom(self):
        self.change(lambda data: data['views'][self.ratio]['frame'].update(zoom=self.zoom.value()/100))

    def edit_element(self, values):
        if self.current():
            self.change(lambda data: change_element(data, self.ratio, self.selection, values))

    def apply_gesture(self, kind, values):
        if kind == 'frame':
            self.change(lambda data: data['views'][self.ratio].update(frame=values))
        else:
            item = self.current()
            if item:
                self.edit_element({key: value for key, value in values.items() if item.get(key) != value})

    def apply_fields(self):
        if not self.current():
            return
        values = dict(text=self.text.toPlainText(), font=self.font.currentFont().family(), align=self.align.currentData())
        for key, field in self.fields.items():
            values[key] = field.text() if isinstance(field, QLineEdit) else field.isChecked() if isinstance(field, QCheckBox) else field.value()/(100 if key in ('x', 'y', 'w', 'h', 'opacity') else 1)
        self.edit_element(values)

    def add(self, item):
        def operation(data):
            for ratio in (SIZES if data['sync'] else (self.ratio,)):
                data['views'][ratio]['elements'].append(deepcopy(item))
        self.selection = item['id']
        self.change(operation)

    def add_text(self):
        self.add(new_element('text'))

    def apply_preset(self):
        if self.current() is None or self.current()['kind'] != 'text':
            self.add_text()
        color, stroke, background, shadow = self.presets.currentData()
        self.edit_element(dict(color=color, stroke=stroke, background=background, shadow=shadow))

    def choose_background(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择背景图片', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path:
            self.set_background(path)

    def set_background(self, path):
        from PySide6.QtGui import QImage
        image = QImage(str(path))
        if image.isNull():
            self.status.setText('无法读取背景图片')
            return
        if self.frame_job:
            self.hub.cancel(self.frame_job[0])
            self.frame_job = None
        self.canvas.cache.clear()
        self.canvas.cache[str(Path(path).resolve())] = image
        self.change(lambda data: data.update(background=str(Path(path).resolve()), views={key: {**view, 'frame': dict(x=.5, y=.5, zoom=1)} for key, view in data['views'].items()}))
        self.status.setText('背景已更新，草稿已保存。')

    def choose_sticker(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入外部贴纸', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path:
            self.add_sticker(path)

    def add_sticker(self, path):
        from PySide6.QtGui import QImage
        picture = QImage(str(path))
        if picture.isNull():
            self.status.setText('无法读取贴纸图片')
            return
        item = new_element('image', str(Path(path).resolve()))
        width, height = picture.width(), picture.height()
        scale = min(480/width, 270/height)
        item.update(w=max(.02, width*scale/1920), h=max(.02, height*scale/1080))
        self.add(item)

    def remove(self):
        if self.current():
            self.change(lambda data: change_element(data, self.ratio, self.selection, remove=True))

    def duplicate(self):
        if self.current():
            item = dict(self.current(), id=identity())
            item['x'], item['y'] = min(2, item['x']+.02), min(2, item['y']+.02)
            self.add(item)

    def reorder(self, direction):
        def operation(data):
            for ratio in (SIZES if data['sync'] else (self.ratio,)):
                rows = data['views'][ratio]['elements']
                index = next((i for i, row in enumerate(rows) if row['id'] == self.selection), -1)
                if index >= 0 and 0 <= index+direction < len(rows):
                    rows.insert(index+direction, rows.pop(index))
        self.change(operation)

    def history(self, redo):
        if self.document:
            self.guard(lambda: self.document.history(redo))
            self.refresh()

    def sync_time(self, value):
        self.scrubber.blockSignals(True)
        self.scrubber.setValue(round(value/max(.001, self.time.maximum())*10000))
        self.scrubber.blockSignals(False)

    def capture(self):
        if not self.source:
            return
        if self.frame_job:
            self.hub.cancel(self.frame_job[0])
        target = self.hub.root/'cover_frames'/(identity()+'.png')
        job = self.hub.submit('封面取帧', 'cover_frame', capture_frame, self.workspace.service.options()['ffmpeg'],
            deepcopy(self.source), self.time.value(), target, self.hub.root/'work')
        self.frame_job = job, self.document
        self.status.setText('正在读取所选视频帧…')

    def tick(self):
        if self.frame_job and self.frame_job[0].future.done():
            job, document = self.frame_job
            self.frame_job = None
            if job.state == 'done' and document is self.document:
                self.set_background(job.result['path'])
                self.status.setText(f'已读取{job.result["time"]:.3f}秒的视频帧；草稿已保存。')
            elif job.state == 'failed':
                self.status.setText(job.message)
        if self.export_job and self.export_job.future.done():
            job, self.export_job = self.export_job, None
            self.status.setText('双比例封面已导出：'+'；'.join(job.result['images'].values()) if job.state == 'done' else job.message)

    def export(self):
        extension = 'png' if self.format.currentIndex() == 0 else 'jpg'
        path, _ = QFileDialog.getSaveFileName(self, '导出双比例封面（自动添加比例后缀）', '封面.'+extension, '图片 (*.'+extension+')')
        if path:
            chosen = Path(path)
            base = chosen.with_suffix('') if chosen.suffix.lower() in ('.png', '.jpg', '.jpeg') else chosen
            targets = {key: base.parent/(base.name+('-16x9' if key == 'wide' else '-4x3')+'.'+extension) for key in SIZES}
            self.export_job = self.hub.submit('导出双比例封面', 'cover_export', export_covers, deepcopy(self.document.data), targets, extension)
            self.status.setText('正在导出双比例封面…')

    def open_draft(self):
        path, _ = QFileDialog.getOpenFileName(self, '打开封面草稿', '', '封面草稿 (*.ddcover.json *.json)')
        if path:
            def load():
                document = CoverDocument(path)
                self.shutdown()
                self.document = document
                self.selection = ''
                self.remember()
                self.canvas.cache.clear()
                self.refresh()
                self.timer.start()
            self.guard(load)

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, '另存封面草稿', '封面.ddcover.json', '封面草稿 (*.ddcover.json)')
        if path:
            def save():
                path_value = path if path.endswith('.ddcover.json') else path+'.ddcover.json'
                write_cover(path_value, self.document.data)
                self.document.path = Path(path_value)
                self.remember()
                self.status.setText('草稿已保存：'+path_value)
            self.guard(save)

    def shutdown(self):
        self.timer.stop()
        self.canvas.drag = None
        if self.frame_job:
            self.hub.cancel(self.frame_job[0])
            self.frame_job = None

    def leave(self):
        self.shutdown()
        self.backRequested.emit()
