"""Embedded project editor: external file bin, preview, inspector and timeline."""
from copy import deepcopy
import logging
from math import ceil
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QScrollArea,
    QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget)
from ddm import theme
from ddm.settings_layout import SettingsSection
from ddm.ui import (ActionButton, AnimatedMenu, ElidedLabel, SelectControl, SettingsSlider, SettingsValueLabel,
                    StepperControl, TitleLabel, ToggleSwitch)
from .settings_groups import settings_row
from .project import (DEFAULT_FPS, add_layer, add_project_track, append_clip, can_link, duplicate_item, duration, identity,
                      linked_partner, next_project_track, place_media, placed_layers, project_has_content,
                      remove_items, set_linked, split_layer, update_layer, use_free_tracks, write_project)
from .project_assets import (AssetTabs, GraphicChoices, ProjectMaterialList, RecordingPicker,
                             choose_folder, emoji_image, media_paths, text_preset_values)
from .project_library import ExternalMaterialLibrary
from .project_linked import set_project_linking
from .project_media import inspect_file, render_project, waveform
from .project_timeline import HEADER_WIDTH, ROW_HEIGHT, RULER_HEIGHT, ProjectTimeline
from .project_stage import ProjectStage
from .project_preview import ProjectPreview
from .subtitle_panel import SubtitlePanel
from .subtitles import placed_cues, set_cue
from .encoding_widgets import EncodingOptions
from .emoji_stickers import MOTIONS
from .graphic_style_widgets import TextStyleOptions
from .timeline import timecode
from .workspace import Preview, button
from .home_review import HomeReview, ReviewToolButton
from .project_tools import InspectorHints, PreviewSelect, ProjectToolButton
from .project_effect_widgets import VideoPresets
from .project_inspector import ClipEdits, NumericRow, placement_tools
from .project_track_state import toggle_track
from .review_layout import (WIDE_REVIEW, PlaybackRateSlider,
                            ReviewPlaybackBar, ReviewScreen, dock_control, inspector_page)


def clip_form(body, title):
    card = SettingsSection(title)
    card.layout().setContentsMargins(12, 10, 12, 12)
    card.layout().setSpacing(8)
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    form.setVerticalSpacing(6)
    card.grid.addLayout(form, 0, 0, 1, 2)
    body.addWidget(card)
    return card, form


class ProjectEditor(QWidget):
    backRequested = Signal()

    def __init__(self, workspace):
        super().__init__()
        self.workspace, self.hub = workspace, workspace.hub
        self.document = None
        self.runtime = None
        self.position, self.playing = 0, False
        self.imports, self.waves = [], []
        self._preview_pending, self._force_preview = False, False
        self._loading_canvas = self._loading_fields = False
        self.inspector_draft = None
        self.wave_sources = {}
        self.wave_queue_pending = False
        self.stage_zoom = 1
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.vertical = QSplitter(Qt.Vertical, objectName='replayReviewLayout')
        top = self.panes = QSplitter(Qt.Horizontal, objectName='replayReviewPanes')
        for splitter in (self.vertical, top):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(7)
        box.addWidget(self.vertical, 1)
        self.vertical.addWidget(top)
        left = self.materials = QFrame(objectName='replayLibrarySidebar')
        left.setProperty('projectSidebar', True)
        left.setMinimumWidth(270)
        column = QVBoxLayout(left)
        column.setContentsMargins(9, 6, 9, 9)
        column.setSpacing(7)
        self.asset_header = row = QHBoxLayout()
        row.setSpacing(3)
        self.home_button = workspace.add_page_back(row, self.return_home)
        self.asset_title = TitleLabel('工程素材')
        row.addWidget(self.asset_title, 1)
        self.import_button = HomeReview.add_button(row, '导入文件', 'import', self.choose_files)
        self.materials_minimize = HomeReview.add_button(row, '收起工程素材', 'collapse',
                                                       lambda: self.show_pane(self.materials, False))
        column.addLayout(row)
        self.asset_tabs = AssetTabs()
        self.asset_tabs.setAccessibleName('工程素材分类')
        column.addWidget(self.asset_tabs)
        self.bin = ProjectMaterialList()
        self.bin.setObjectName('replayMaterialList')
        self.bin.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.bin.setSpacing(3)
        self.bin.currentItemChanged.connect(self.update_material_selection)
        self.bin.setAccessibleDescription('双击添加到轨道，或拖到指定轨道上的时间点')
        self.bin.setAccessibleName('工程引用的外部文件')
        self.bin.filesDropped.connect(self.import_files)
        self.asset_pages = QStackedWidget()
        self.asset_pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        column.addWidget(self.asset_pages, 1)
        local = QWidget()
        local_box = QVBoxLayout(local)
        local_box.setContentsMargins(0, 0, 0, 0)
        local_box.addWidget(self.bin, 1)
        self.media_actions = ReviewToolButton('素材操作', 'more')
        self.media_actions.setFixedSize(30, 30)
        menu = self.bin.actions_menu
        self.append_action = menu.addAction('添加到轨道', self.append_selected)
        self.bin.appendRequested.connect(self.append_action.trigger)
        self.overlay_actions = {
            'video': menu.addAction('添加到视频轨 2', lambda: self.add_media_layer('video')),
            'audio': menu.addAction('添加为音频', lambda: self.add_media_layer('audio')),
            'image': menu.addAction('添加为贴纸', lambda: self.add_media_layer('image')),
        }
        menu.addSeparator()
        self.waveform_action = menu.addAction('分析波形', self.analyze_waveform)
        self.relocate_action = menu.addAction('重新定位文件', self.relocate)
        self.media_actions.setMenu(menu)
        sources = ReviewToolButton('添加素材', 'open_folder')
        sources.setFixedSize(30, 30)
        self.source_menu = AnimatedMenu(sources)
        self.source_menu.addAction('导入文件…', self.choose_files)
        self.source_menu.addAction('从录像库选择…', self.choose_recordings)
        self.source_menu.addAction('导入文件夹…', self.choose_material_folder)
        self.source_menu.addAction('连接 Billfish 或本地素材库…', self.connect_library)
        sources.setMenu(self.source_menu)
        sources.setToolTip('从录像库、文件夹或 Billfish 添加素材')
        self.bin.setToolTip('可从资源管理器或 Billfish 拖入原文件')
        self.asset_header.insertWidget(self.asset_header.indexOf(self.materials_minimize), sources)
        self.asset_header.insertWidget(self.asset_header.indexOf(self.materials_minimize), self.media_actions)
        self.external_library = ExternalMaterialLibrary(self)
        self.subtitle_panel = SubtitlePanel(self)
        self.asset_sections = {
            '素材': local,
            '文字': inspector_page(GraphicChoices(self, stickers=False)),
            '贴纸': inspector_page(GraphicChoices(self, stickers=True)),
            '字幕': inspector_page(self.subtitle_panel.recognition_page),
            '素材库': self.external_library,
        }
        for label, page in self.asset_sections.items():
            self.asset_tabs.addTab(label)
            if self.asset_pages.indexOf(page) < 0:
                self.asset_pages.addWidget(page)
        self.asset_tabs.currentChanged.connect(self.show_asset_page)
        self.asset_tabs.tabBarClicked.connect(self.reopen_caption_tools)
        top.addWidget(left)
        center = QFrame(objectName='replayReviewPlayer')
        center.setMinimumWidth(150)
        stage = QVBoxLayout(center)
        stage.setContentsMargins(8, 5, 8, 8)
        stage.setSpacing(6)
        self.stage_header = row = QHBoxLayout()
        row.setSpacing(3)
        self.materials_restore = HomeReview.add_button(row, '展开工程素材', 'expand',
                                                      lambda: self.show_pane(self.materials, True))
        self.materials_restore.hide()
        self.preview_hint = ElidedLabel()
        self.preview_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.preview_hint.setObjectName('SettingsHint')
        row.addWidget(self.preview_hint, 1)
        self.preview_quality = PreviewSelect()
        self.preview_quality.setAccessibleName('预览画质')
        self.preview_quality.setToolTip('预览画质 · 长边上限 640 / 960 / 1920 像素，仅影响预览，导出按工程设置')
        for label, limit in (('流畅', 640), ('标准', 960), ('高清', 1920)):
            self.preview_quality.addItem('画质 · ' + label, limit)
        saved = self.hub.preferences.get('project_layout', {}).get('preview_limit')
        index = self.preview_quality.findData(saved)
        self.preview_quality.setCurrentIndex(index if index >= 0 else 1)
        self.preview_quality.currentIndexChanged.connect(self.set_preview_quality)
        row.addWidget(self.preview_quality)
        self.stage_scale = PreviewSelect()
        self.stage_scale.setAccessibleName('画面预览缩放')
        for label, factor in (('适应窗口', 1), ('缩小 75%', .75), ('放大 125%', 1.25),
                              ('放大 150%', 1.5), ('放大 200%', 2)):
            self.stage_scale.addItem(label, factor)
        self.stage_scale.currentIndexChanged.connect(self.set_stage_scale)
        row.addWidget(self.stage_scale)
        self.focus_button = ProjectToolButton.add(row, '专注预览', 'focus', self.focus_preview)
        self.focus_button.setCheckable(True)
        self.focus_state = None
        self.inspector_restore = HomeReview.add_button(row, '展开工程检查器', 'collapse',
                                                      lambda: self.show_pane(self.inspector, True))
        self.inspector_restore.hide()
        stage.addLayout(row)
        self.status = ElidedLabel()
        self.status.setObjectName('SettingsHint')
        self.status.setMaximumWidth(160)
        self.status.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row.insertWidget(row.indexOf(self.preview_hint), self.status)
        self.status.hide()
        self.status_timer = QTimer(self, singleShot=True, interval=3800)
        self.status_timer.timeout.connect(self.status.hide)
        self.preview = Preview(workspace.owner.preview_server.source_url, interactive=True)
        self.stage = ProjectStage(self)
        self.preview.setMinimumSize(0, 64)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.screen = ReviewScreen(self.preview)
        stage.addWidget(self.screen, 1)
        top.addWidget(center)
        self.inspector = QFrame(objectName='replayInspector')
        self.inspector.setProperty('projectSidebar', True)
        self.inspector.setMinimumWidth(312)
        inspector = QVBoxLayout(self.inspector)
        inspector.setContentsMargins(10, 8, 10, 8)
        inspector.setSpacing(6)
        self.inspector_header = row = QHBoxLayout()
        row.setSpacing(3)
        self.inspector_title = TitleLabel('工程')
        row.addWidget(self.inspector_title, 1)
        self.caption_more = HomeReview.add_button(row, '字幕更多操作', 'more', self.show_caption_menu)
        self.caption_menu = AnimatedMenu(self.caption_more)
        self.subtitle_panel.add_menu_actions(self.caption_menu)
        self.page_actions = QWidget()
        actions = QHBoxLayout(self.page_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(2)
        self.transition_button = ProjectToolButton.add(actions, '转场', 'transition', lambda: self.toggle_presets(3))
        self.effect_button = ProjectToolButton.add(actions, '画面特效', 'effect', lambda: self.toggle_presets(4))
        self.transition_button.setCheckable(True)
        self.effect_button.setCheckable(True)
        self.cover_button = ProjectToolButton.add(actions, '封面制作', 'cover', workspace.open_cover)
        self.project_button = ProjectToolButton.add(actions, '工程设置', 'project', self.toggle_project)
        self.project_button.setCheckable(True)
        self.task_button = workspace.add_page_actions(actions, section='editor')
        row.addWidget(self.page_actions)
        self.inspector_minimize = HomeReview.add_button(row, '收起工程检查器', 'expand',
                                                       lambda: self.show_pane(self.inspector, False))
        self.inspector_hints = InspectorHints(self, [self.caption_more, self.inspector_minimize,
            self.transition_button, self.effect_button, self.cover_button, self.project_button,
            self.task_button, self.task_button.settings_button])
        inspector.addLayout(row)
        self.right_tabs = QStackedWidget()
        self.right_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        inspector.addWidget(self.right_tabs, 1)
        properties = QWidget()
        props = QVBoxLayout(properties)
        props.setContentsMargins(0, 4, 2, 2)
        props.setSpacing(8)
        self.selected_label = ElidedLabel('选择时间轴上的片段')
        self.selected_label.setObjectName('SettingsSectionTitle')
        self.selected_label.setMinimumWidth(0)
        props.addWidget(self.selected_label)
        self.text_card, text_form = clip_form(props, '文字')
        self.clip_card, picture_form = clip_form(props, '变换')
        self.sound_card, sound_form = clip_form(props, '音量与淡化')
        self.more_button = ActionButton('更多属性')
        self.more_button.setCheckable(True)
        props.addWidget(self.more_button)
        self.more_card, precise_form = clip_form(props, '精确调整')
        self.more_card.hide()
        self.more_button.toggled.connect(self.more_card.setVisible)
        self.transitions = VideoPresets(self, 'transition')
        self.effects = VideoPresets(self, 'effect')
        field_forms = {'transition_duration': self.transitions.form, 'effect_strength': self.effects.form}
        for keys, form in (
            (('scale', 'opacity', 'rotation'), picture_form),
            (('volume', 'fade_in', 'fade_out'), sound_form),
            (('font_size',), text_form),
        ):
            field_forms.update(dict.fromkeys(keys, form))
        self.field_forms = {}
        self.field_rows = {}
        sliders = {'scale': 200, 'opacity': 100, 'rotation': 180, 'volume': 200,
                   'fade_in': 10, 'fade_out': 10, 'font_size': 200, 'speed': 4}
        sliders.update(transition_duration=3, effect_strength=100)
        self.fields = {}
        for key, label, lower, upper, decimals in [
            ('at', '工程起点', 0, 864000, 3), ('in', '来源入点', 0, 864000, 3),
            ('out', '来源出点', 0, 864000, 3), ('duration', '时长', .04, 864000, 3),
            ('speed', '速度 ×', .25, 4, 2), ('volume', '音量 %', 0, 200, 0),
            ('scale', '等比缩放 %', 2, 200, 1),
            ('x', '水平位置 %', -100, 200, 1), ('y', '垂直位置 %', -100, 200, 1),
            ('w', '宽度 %', 2, 200, 1), ('h', '高度 %', 2, 200, 1),
            ('opacity', '不透明度 %', 0, 100, 0), ('font_size', '字号(1080p)', 8, 200, 0),
            ('rotation', '旋转 °', -180, 180, 1),
            ('fade_in', '淡入 秒', 0, 3600, 2), ('fade_out', '淡出 秒', 0, 3600, 2),
            ('transition_duration', '时长 秒', .1, 3, 1), ('effect_strength', '强度 %', 0, 100, 0),
            ('track', '轨道编号', 1, 999, 0)]:
            field = QDoubleSpinBox()
            field.setDecimals(decimals)
            field.setRange(lower, upper)
            field.setKeyboardTracking(False)
            field.setMinimumWidth(0)
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            field.setAccessibleName(label)
            self.fields[key] = field
            self.field_forms[key] = form = field_forms.get(key, precise_form)
            control = NumericRow(field, sliders[key]) if key in sliders else StepperControl(field)
            self.field_rows[key] = control
            form.addRow(label, control)
        self.text = QPlainTextEdit()
        self.text.setMinimumHeight(55)
        self.text.setMaximumHeight(90)
        self.text.setAccessibleName('叠加文字内容')
        text_form.addRow(self.text)
        self.color = QLineEdit('#ffffff')
        text_form.addRow('颜色', self.color)
        self.text_style = TextStyleOptions()
        self.text_style.presetRequested.connect(self.apply_text_preset)
        self.text_style_form = precise_form
        precise_form.addRow(self.text_style)
        self.image_flip = QCheckBox('水平翻转贴纸')
        picture_form.addRow(self.image_flip)
        self.visual_tools = placement_tools(self)
        picture_form.addRow(self.visual_tools)
        sound_actions = QHBoxLayout()
        sound_actions.addStretch()
        HomeReview.add_button(sound_actions, '重置声音', 'reset', self.reset_audio)
        sound_form.addRow(sound_actions)
        self.clip_edits = ClipEdits(self)
        props.addStretch()

        project_settings = QWidget()
        props = QVBoxLayout(project_settings)
        props.setContentsMargins(0, 4, 2, 2)
        props.setSpacing(10)
        canvas_card = SettingsSection('画布与来源')
        props.addWidget(canvas_card)
        canvas_controls = QVBoxLayout()
        canvas_card.grid.addLayout(canvas_controls, 0, 0, 1, 2)
        self.title = QLineEdit()
        self.title.setAccessibleName('剪辑工程标题')
        self.title.setPlaceholderText('工程名称')
        self.title.editingFinished.connect(self.rename)
        settings_row(canvas_controls, '工程名称', '', self.title, stacked=True)
        self.note = QLineEdit()
        self.note.setPlaceholderText('工程备注')
        self.note.editingFinished.connect(self.rename)
        settings_row(canvas_controls, '工程备注', '', self.note, stacked=True)
        self.canvas = SelectControl()
        self.canvas.setAccessibleName('工程画布')
        self.canvas.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for title, size in [('横屏 1920×1080', (1920, 1080)), ('横屏 1280×720', (1280, 720)),
                            ('竖屏 720×1280', (720, 1280)), ('方形 1080×1080', (1080, 1080))]:
            self.canvas.addItem(title, size)
        self.canvas.currentIndexChanged.connect(self.canvas_changed)
        settings_row(canvas_controls, '画布尺寸', '', self.canvas, stacked=True)
        self.frame_rate = QSpinBox()
        self.frame_rate.setRange(1, 60)
        self.frame_rate.setValue(DEFAULT_FPS)
        self.frame_rate.setKeyboardTracking(False)
        self.frame_rate.setAccessibleName('工程帧率')
        self.frame_rate.valueChanged.connect(self.canvas_changed)
        settings_row(canvas_controls, '工程帧率', '', StepperControl(self.frame_rate), stacked=True)
        self.chat = ToggleSwitch('压制来源弹幕')
        self.chat.toggled.connect(self.canvas_changed)
        settings_row(canvas_controls, '压制来源弹幕', '', self.chat)
        self.encoding = EncodingOptions()
        self.encoding.changed.connect(lambda: self.change(lambda data: data.update(encoding=self.encoding.value())))
        encoding_card = SettingsSection('导出设置')
        encoding_card.grid.addWidget(self.encoding, 0, 0, 1, 2)
        props.addWidget(encoding_card)
        props.addStretch()
        self.inspector_scroll = inspector_page(properties)
        self.right_tabs.addWidget(self.inspector_scroll)
        self.right_tabs.addWidget(self.subtitle_panel)
        self.right_tabs.addWidget(inspector_page(project_settings))
        self.right_tabs.addWidget(inspector_page(self.transitions))
        self.right_tabs.addWidget(inspector_page(self.effects))
        self.file_actions = QWidget()
        actions = QHBoxLayout(self.file_actions)
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(5)
        self.save_button = HomeReview.add_button(actions, '保存工程', 'save_range', self.save)
        self.file_more = ReviewToolButton('工程菜单', 'more')
        menu = AnimatedMenu(self.file_more)
        self.save_as_action = menu.addAction('另存为…', self.save_as)
        menu.addAction('更新工程预览', lambda: self.request_preview(force=True))
        self.file_more.setMenu(menu)
        actions.addWidget(self.file_more)
        self.saved = ElidedLabel()
        self.saved.setObjectName('SettingsHint')
        self.saved.setMinimumWidth(0)
        self.saved.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        actions.addWidget(self.saved, 1)
        self.export_button = button('导出视频', self.export, actions)
        self.export_button.setObjectName('PrimaryButton')
        self.export_button.setProperty('projectPrimary', True)
        inspector.addWidget(self.file_actions)
        self.right_tabs.currentChanged.connect(self.update_inspector_page)
        self.right_tabs.setCurrentIndex(2)
        top.addWidget(self.inspector)
        self.expanded_panes = {self.materials, self.inspector}
        self.compact_pane = None
        self._pane_visibility = None
        self._panes_user_sized = False
        self.layout_timer = QTimer(self, interval=350, singleShot=True)
        self.layout_timer.timeout.connect(lambda: self.guard(self.hub.save))
        self.vertical.splitterMoved.connect(self.remember_layout)
        self._bottom_height = self.hub.preferences.get('project_layout', {}).get('bottom')
        self._restore_sizes = True
        top.splitterMoved.connect(self.remember_pane_widths)
        top.setStretchFactor(1, 1)
        bottom = QFrame(objectName='replayTimelinePanel')
        timeline_box = QVBoxLayout(bottom)
        timeline_box.setContentsMargins(8, 6, 8, 6)
        timeline_box.setSpacing(3)
        self.playback = controls = ReviewPlaybackBar(self.screen)
        timeline_box.addWidget(controls)
        self.clock = QLabel()
        self.clock.setTextFormat(Qt.RichText)
        self.clock.setMinimumWidth(0)
        self.clock.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        controls.time.addWidget(self.clock, 1)
        transport = controls.transport
        back = HomeReview.add_button(transport, '后退 5 秒（长按连跳）', 'skip_back',
                                     lambda: self.seek(self.position - 5))
        self.play_button = HomeReview.add_button(transport, '播放', 'play', self.toggle_play)
        forward = HomeReview.add_button(transport, '前进 5 秒（长按连跳）', 'skip_forward',
                                        lambda: self.seek(self.position + 5))
        for step in (back, forward):
            step.setAutoRepeat(True)
            step.setAutoRepeatDelay(340)
            step.setAutoRepeatInterval(125)
        self.muted = ReviewToolButton('开启声音', 'speaker_muted')
        self.muted.setCheckable(True)
        self.muted.setChecked(True)
        self.muted.toggled.connect(self.set_mute)
        self.playback_rate = PlaybackRateSlider()
        self.playback_rate.setAccessibleName('工程预览播放速度')
        self.playback_rate.valueChanged.connect(self.set_playback_rate)
        self.volume = SettingsSlider(fixed_width=False)
        self.volume.setAccessibleName('工程预览音量')
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(78)
        self.volume.setValue(50)
        self.volume_label = SettingsValueLabel()
        self.volume_label.setFixedWidth(38)
        self.volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.volume_label.setText('50%')
        self.volume.valueChanged.connect(self.set_preview_volume)
        for control in (self.muted, self.volume, self.volume_label):
            controls.audio_tools.addWidget(control)
        controls.rate_tools.addWidget(self.playback_rate)
        self.tool_rail = QWidget()
        self.tool_rail.setAccessibleName('剪辑工具')
        row = QVBoxLayout(self.tool_rail)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.select_button = ProjectToolButton.add(row, '选择工具', 'pointer', self.activate_selection)
        self.select_button.setCheckable(True)
        self.select_button.setChecked(True)
        self.split_button = ProjectToolButton.add(row, '剃刀工具，点击轨道片段分割', 'split')
        self.split_button.setCheckable(True)
        self.track_menu = AnimatedMenu(self)
        self.track_menu.addAction('添加视频轨', lambda: self.add_track('visual'))
        self.track_menu.addAction('添加音频轨', lambda: self.add_track('audio'))
        self.undo_button = ProjectToolButton.add(row, '撤销', 'undo', lambda: self.history(False))
        self.redo_button = ProjectToolButton.add(row, '重做', 'redo', lambda: self.history(True))
        self.duplicate_button = ProjectToolButton.add(row, '复制片段', 'duplicate', self.duplicate)
        self.remove_button = HomeReview.add_button(row, '删除片段', 'clear', self.remove)
        self.link_button = ProjectToolButton.add(controls.annotation_tools, '音画联动', 'link', self.toggle_link)
        self.link_button.setCheckable(True)
        self.ripple_button = ProjectToolButton.add(controls.annotation_tools, '删除并闭合空隙', 'close_gap',
                                                   lambda: self.remove(close_gap=True))
        self.snap = ProjectToolButton.add(row, '吸附', 'snap')
        self.snap.setCheckable(True)
        self.snap.setChecked(True)
        for i in range(row.count()):
            row.itemAt(i).widget().setFixedSize(34, 32)
        self.tool_rail.setFixedHeight(RULER_HEIGHT + ROW_HEIGHT * 5)
        row = controls.zoom_tools
        self.zoom_out = HomeReview.add_button(row, '缩小时间轴', 'zoom_out', lambda: self.zoom(.8))
        self.zoom_label = QLabel('1×', alignment=Qt.AlignCenter)
        self.zoom_label.setFixedWidth(44)
        row.addWidget(self.zoom_label)
        self.zoom_in = HomeReview.add_button(row, '放大时间轴', 'zoom_in', lambda: self.zoom(1.25))
        self.zoom_fit = HomeReview.add_button(row, '显示完整工程（1×）', 'zoom_fit',
                                             lambda: self.zoom(1, fit=True))
        tracks = QHBoxLayout()
        tracks.setSpacing(5)
        rail = inspector_page(self.tool_rail)
        rail.setFixedWidth(42)
        tracks.addWidget(rail)
        timeline_box.addLayout(tracks, 1)
        self.timeline = ProjectTimeline(self.hub.preferences)
        self.timeline.setObjectName('projectTimeline')
        self.timeline.panRequested.connect(self.pan)
        self.timeline.trackAction.connect(self.track_action)
        self.timeline.sourceRequested.connect(self.open_source)
        self.snap.toggled.connect(lambda value: setattr(self.timeline, 'snap', value))
        self.timeline.selected.connect(self.select_item)
        self.timeline.captionRequested.connect(self.subtitle_panel.edit_caption)
        self.timeline.selectionChanged.connect(self.select_items)
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.zoomRequested.connect(self.zoom)
        self.timeline.editRequested.connect(self.timeline_edit)
        self.timeline.stickerPreviewChanged.connect(self.preview_sticker_edit)
        self.timeline.videoTrimPreviewChanged.connect(self.preview_video_trim)
        self.timeline.mediaDropped.connect(self.drop_on_track)
        self.timeline.trackRequested.connect(self.add_track)
        self.timeline.addTrackRequested.connect(self.show_header_tracks)
        self.timeline.trackHeightsChanged.connect(self.layout_timer.start)
        self.timeline.setContextMenuPolicy(Qt.CustomContextMenu)
        self.timeline.customContextMenuRequested.connect(self.clip_menu)
        self.clip_actions = AnimatedMenu(self.timeline)
        self.split_button.toggled.connect(self.timeline.set_cut_mode)
        self.timeline.cutModeChanged.connect(self.split_button.setChecked)
        self.timeline.cutModeChanged.connect(lambda active: self.select_button.setChecked(not active))
        self.timeline.cutRequested.connect(self.split_at)
        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setFrameShape(QFrame.NoFrame)
        self.timeline_scroll.setMinimumHeight(100)
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setWidget(self.timeline)
        self.timeline_scroll.viewport().installEventFilter(self.timeline)
        for bar in (self.timeline_scroll.horizontalScrollBar(), self.timeline_scroll.verticalScrollBar()):
            bar.valueChanged.connect(lambda _: self.timeline.update())
        tracks.addWidget(self.timeline_scroll, 1)
        self.vertical.addWidget(bottom)
        self.vertical.setSizes([535, 306])
        self.vertical.setStretchFactor(0, 1)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(600)
        self.debounce.timeout.connect(self.launch_preview)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        shortcuts = (
            ('project_play', self.play_button.click, self.play_button),
            ('project_back', back.click, back), ('project_forward', forward.click, forward),
            ('project_split', self.split, None),
            ('project_knife', self.split_button.click, self.split_button),
            ('project_select', self.select_button.click, self.select_button),
            ('project_remove', self.remove_button.click, self.remove_button),
            ('project_duplicate', self.duplicate_button.click, self.duplicate_button),
            ('project_undo', self.undo_button.click, self.undo_button),
            ('project_redo', self.redo_button.click, self.redo_button),
            ('project_track', self.show_header_tracks, None),
            ('project_snap', self.snap.click, self.snap),
            ('project_zoom_in', self.zoom_in.click, self.zoom_in),
            ('project_zoom_out', self.zoom_out.click, self.zoom_out),
            ('project_zoom_fit', self.zoom_fit.click, self.zoom_fit),
            ('project_save', self.save_button.click, self.save_button),
        )
        self.shortcut_actions = {key: callback for key, callback, _ in shortcuts}
        for key, callback, hint in shortcuts:
            if key == 'project_remove':
                for target in (self.timeline, self.preview):
                    target.installEventFilter(self)
                workspace.keyboard.bind(key, self.timeline, callback, context=Qt.WidgetShortcut, repeat=False, hint=hint)
            else:
                workspace.keyboard.bind(key, self, callback, repeat=False, hint=hint)

    def eventFilter(self, watched, event):
        if (event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and QKeySequence(event.keyCombination()) == self.workspace.keyboard.sequence('project_remove')):
            # Claim the focused editing surface before a window-level Delete shortcut can also match.
            event.accept()
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                self.remove_button.click()
            return True
        return super().eventFilter(watched, event)

    def show_asset_page(self, index):
        label = self.asset_tabs.tabText(index)
        self.asset_pages.setCurrentWidget(self.asset_sections[label])
        self.import_button.setVisible(label == '素材')
        self.media_actions.setVisible(label == '素材')
        if label == '字幕':
            self.open_captions()

    def reopen_caption_tools(self, index):
        if index == self.asset_tabs.currentIndex() and self.asset_tabs.tabText(index) == '字幕':
            self.open_captions()

    def open_captions(self):
        if self.asset_tabs.tabText(self.asset_tabs.currentIndex()) != '字幕':
            self.asset_tabs.setCurrentIndex(tuple(self.asset_sections).index('字幕'))
            return
        self.clip_edits.flush()
        self.right_tabs.setCurrentIndex(1)
        self.subtitle_panel.update_model_label()
        self.subtitle_panel.tabs.setCurrentIndex(0)
        if self.width() >= WIDE_REVIEW:
            self.show_pane(self.inspector, True)
        self.show_pane(self.materials, True)

    def toggle_project(self):
        if self.right_tabs.currentIndex() == 2 and self.timeline.selection:
            self.select_items(self.timeline.selection.copy())
        else:
            self.clip_edits.flush()
            self.right_tabs.setCurrentIndex(2)

    def toggle_presets(self, index):
        self.flush_edits()
        if self.right_tabs.currentIndex() == index:
            self.right_tabs.setCurrentIndex(0 if self.selected() else 2)
            return
        if not self.timeline.selection and self.document:
            videos = [item for item, start, end in placed_layers(self.document.data)
                      if item['kind'] == 'video' and start <= self.position < end]
            if len(videos) == 1:
                self.select_item(videos[0]['id'])
        self.right_tabs.setCurrentIndex(index)
        self.show_pane(self.inspector, True)

    def apply_video_preset(self, key, preset):
        self.clip_edits.flush()
        selected = self.selected()
        if not selected or selected[0]['kind'] != 'video':
            return
        item, start, end = selected
        self.commit_fields(item['id'], {key: preset})
        if self.selected()[0].get(key, 'none') != preset or preset == 'none':
            return
        if key == 'transition':
            self.seek(end - min((end-start)/4, item.get('transition_duration', .6)/6))
        elif not start <= self.position < end:
            self.seek(start)

    def show_caption_menu(self):
        button = self.caption_more
        self.caption_menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def activate_selection(self):
        self.timeline.set_cut_mode(False)
        self.select_button.setChecked(True)

    def update_inspector_page(self, index):
        self.caption_more.setVisible(index == 1)
        self.project_button.setChecked(index == 2)
        self.transition_button.setChecked(index == 3)
        self.effect_button.setChecked(index == 4)
        self.inspector_title.setText((self.clip_title(), '字幕', '工程', '转场', '画面特效')[index])

    def clip_title(self):
        selected = self.selected() if hasattr(self, 'timeline') else None
        return {'video': '画面', 'image': '贴纸', 'text': '文字', 'audio': '声音'}.get(
            selected[0]['kind'] if selected else '', '片段')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_panes()
        height = self.vertical.height() - self.vertical.handleWidth()
        bottom = self._bottom_height or max(64 + RULER_HEIGHT + 5 * ROW_HEIGHT, round(height*.28))
        bottom = min(bottom, max(200, height//2))
        self.vertical.setSizes([max(1, height-bottom), bottom])

    def focus_preview(self, active):
        if active:
            self.focus_state = (self.expanded_panes.copy(), self.compact_pane)
            self.expanded_panes.clear()
            self.compact_pane = False
        elif self.focus_state is not None:
            self.expanded_panes, self.compact_pane = self.focus_state
            self.focus_state = None
        self.focus_button.setToolTip('恢复两侧面板' if active else '专注预览')
        self.fit_panes()

    def show_pane(self, pane, visible):
        if visible and self.focus_state is not None:
            self.focus_button.click()
        if self.width() >= WIDE_REVIEW:
            if visible:
                self.expanded_panes.add(pane)
            else:
                self.expanded_panes.discard(pane)
        else:
            self.compact_pane = pane if visible else False
        self.fit_panes()

    def fit_panes(self):
        compact = self.width() < WIDE_REVIEW
        if compact:
            pane = self.compact_pane
            if pane is None and self.width() >= 690 and self.inspector in self.expanded_panes:
                pane = self.inspector
            panes = (pane is self.materials, pane is self.inspector)
        else:
            panes = (self.materials in self.expanded_panes, self.inspector in self.expanded_panes)
        if self._pane_visibility != panes:
            self._restore_sizes = True
            self._pane_visibility = panes
            self.materials.setVisible(panes[0])
            self.inspector.setVisible(panes[1])
            self.materials_restore.setVisible(not panes[0])
            self.inspector_restore.setVisible(not panes[1])
            dock_control(self.asset_header if panes[0] else self.stage_header, self.home_button, 0)
            target = self.inspector_header if panes[1] else self.stage_header
            end = self.inspector_minimize if panes[1] else self.inspector_restore
            dock_control(target, self.page_actions, target.indexOf(end))
            footer = self.inspector.layout() if panes[1] else self.screen.parentWidget().layout()
            dock_control(footer, self.file_actions, footer.count())
            self.playback.alignment_timer.start()
        if all(panes) and (not self._panes_user_sized or self._restore_sizes):
            width = self.width() - 2 * self.panes.handleWidth()
            prefs = self.hub.preferences.get('project_layout', {})
            left = max(self.materials.minimumWidth(), min(round(width*.31), prefs.get('left', round(width*.20))))
            right = max(self.inspector.minimumWidth(), min(round(width*.32), prefs.get('right', round(width*.22))))
            self.panes.setSizes([left, max(1, width-left-right), right])
            self._restore_sizes = False

    def remember_pane_widths(self, *_):
        if self._pane_visibility == (True, True):
            self._panes_user_sized = True
            left, _, right = self.panes.sizes()
            self.hub.preferences.setdefault('project_layout', {}).update(left=left, right=right)
            self.layout_timer.start()

    def remember_layout(self, *_):
        self._bottom_height = self.vertical.sizes()[1]
        self.hub.preferences.setdefault('project_layout', {})['bottom'] = self._bottom_height
        self.layout_timer.start()

    def update_material_selection(self, current, previous):
        for item, active in ((previous, False), (current, True)):
            card = self.bin.itemWidget(item) if item is not None else None
            if card is not None:
                card.set_active(active)
        self.update_material_actions()

    def update_material_actions(self):
        if self.document is None:
            return
        data = self.document.data
        info = data['media'].get(self.selected_file(), {})
        available = bool(info) and not self.bin.currentItem().data(Qt.UserRole + 1)
        video = available and info.get('type') == 'video'
        audio = available and (info.get('type') == 'audio' or bool(info.get('has_audio')))
        self.append_action.setEnabled(available)
        self.overlay_actions['video'].setEnabled(video)
        self.overlay_actions['audio'].setEnabled(audio)
        self.overlay_actions['image'].setEnabled(available and info.get('type') == 'image')
        self.waveform_action.setEnabled(audio)
        self.relocate_action.setEnabled(bool(info))

    def show_status(self, message):
        self.status.setText(message)
        self.status.setToolTip(message)
        self.status.setVisible(bool(message))
        if message:
            self.status_timer.start()

    def guard(self, function):
        try:
            return function()
        except Exception as error:
            self.show_status(str(error))
            return None

    def open_document(self, document):
        self.flush_edits()
        self.shutdown_preview()
        self.document = document
        self.subtitle_panel.recognition_page.status.hide()
        self.timeline.set_cut_mode(False)
        use_free_tracks(document.data)
        self.asset_tabs.setCurrentIndex(0)
        self.timeline.set_media_tools(self.hub.pool, self.workspace.service.options().get('ffmpeg'), self.hub.root / 'work')
        self.position = 0
        self.timeline.selection.clear()
        self.timeline.position = 0
        self.zoom(1, fit=True)
        self.right_tabs.setCurrentIndex(2)
        self.more_button.setChecked(False)
        self.show_status('')
        self.timeline_scroll.horizontalScrollBar().setValue(0)
        self.timeline_scroll.verticalScrollBar().setValue(0)
        self.refresh()
        self.request_preview()

    def refresh(self):
        if not self.document:
            return
        data = self.document.data
        self.saved.setText('已保存' if self.document.path.is_file() else '')
        self.title.setText(data['title'])
        self.title.setToolTip(data['title'])
        if not self.title.hasFocus():
            self.title.setCursorPosition(0)
        self.note.setText(data.get('note', ''))
        self.bin.set_project(data)
        self.timeline.waveforms = {path: value for path, (fingerprint, value) in self.wave_sources.items()
                                   if path in data['media'] and self.wave_fingerprint(data['media'][path]) == fingerprint}
        self.timeline.set_project(self.subtitle_panel.display_data(), self.timeline.selection)
        self.wave_queue_pending = True
        self.undo_button.setEnabled(bool(self.document.undo_stack))
        self.redo_button.setEnabled(bool(self.document.redo_stack))
        self._loading_canvas = True
        size = (data['render']['width'], data['render']['height'])
        # Qt's findData does not reliably compare Python tuples by value.
        index = next((i for i in range(self.canvas.count()) if self.canvas.itemData(i) == size), -1)
        if index < 0:
            index = self.canvas.count()
            self.canvas.addItem(f'自定义 {size[0]}×{size[1]}', size)
        self.canvas.setCurrentIndex(index)
        self.frame_rate.setValue(data['render']['fps'])
        self.chat.setChecked(data.get('danmaku', False))
        self._loading_canvas = False
        self.encoding.set_value(data.get('encoding'))
        self.subtitle_panel.refresh()
        self.select_items(self.timeline.selection, reveal=False)
        self.update_material_actions()
        self.update_clock()
        content = project_has_content(data)
        self.play_button.setEnabled(content)
        self.export_button.setEnabled(content)
        self.export_button.setToolTip('' if content else '请先添加时间轴内容')
        for action, lane in zip(self.track_menu.actions(), ('visual', 'audio')):
            action.setEnabled(next_project_track(data, lane) <= 999)

    def update_clock(self):
        current = timecode(self.position, milliseconds=True)
        total = timecode(duration(self.document.data), milliseconds=True)
        self.clock.setText(f'<span style="color:{theme.ACCENT}">{current}</span> '
                           f'<span style="color:{theme.TEXT2}">/ {total}</span>')

    def flush_edits(self):
        self.clip_edits.flush()
        self.subtitle_panel.flush_text()
        if self.layout_timer.isActive():
            self.layout_timer.stop()
            self.guard(self.hub.save)

    def change(self, operation, *, preview_first=False):
        if not self.document:
            return
        self.clip_edits.flush()
        def apply():
            revision = self.document.revision
            result = self.document.commit(operation)
            if self.document.revision == revision:
                return result
            sync_preview = preview_first and self.runtime is not None and self.isVisible()
            if sync_preview:
                # refresh() clears the drag draft and redraws the stage immediately.
                self.inspector_draft = None
                self.debounce.stop()
                self.launch_preview()
            self.refresh()
            if not sync_preview:
                self.request_preview()
            return result
        return self.guard(apply)

    @property
    def selected_id(self):
        ids = self.timeline.selection
        return next(iter(ids)) if len(ids) == 1 else ''

    def selected(self):
        if not self.document:
            return None
        return next((row for row in placed_layers(self.document.data) if row[0]['id'] == self.selected_id), None)

    def select_item(self, item_id, *, reveal=True):
        self.select_items({item_id} if item_id else set(), reveal=reveal)

    def select_items(self, ids, *, reveal=True):
        if reveal:
            self.clip_edits.flush()
            self.subtitle_panel.flush_text()
        self.inspector_draft = None
        self._loading_fields = True
        self.timeline.selection = ids
        item_id = self.selected_id
        self.timeline.update()
        block = next((row for row in self.timeline.blocks if row[0]['id'] == item_id), None)
        visible_tracks = self.timeline.visible_window().adjusted(HEADER_WIDTH, RULER_HEIGHT, 0, 0)
        if reveal and block and not visible_tracks.intersects(block[3]):
            self.timeline_scroll.ensureVisible(round(block[3].center().x()), round(block[3].center().y()), 40, 20)
        selected = self.selected()
        kind = selected[0]['kind'] if selected else ''
        labels = {'text': '文字', 'image': '贴纸', 'video': '视频', 'audio': '音频'}
        label = f'已选择 {len(ids)} 个片段' if len(ids) > 1 else '选择时间轴上的片段'
        if selected:
            item = selected[0]
            info = self.document.data['media'].get(item.get('source'), {})
            name = info.get('title') or item.get('text', '').split('\n', 1)[0]
            label = f'{labels[kind]} · {name}' if name else labels[kind]
        self.selected_label.setText(label)
        self.selected_label.setToolTip(label)
        for panel in (self.transitions, self.effects):
            panel.show_clip(selected if kind == 'video' else None, label)
        self.clip_card.setVisible(bool(kind and kind != 'audio'))
        self.sound_card.setVisible(kind == 'audio')
        self.text_card.setVisible(kind == 'text')
        self.more_button.setVisible(bool(selected))
        self.more_card.setVisible(bool(selected) and self.more_button.isChecked())
        for key, field in self.fields.items():
            visible = False
            if selected:
                item, start, end = selected
                visible = (key in ('at', 'duration', 'track')
                           or key in ('in', 'out', 'speed') and kind in ('audio', 'video')
                           or key in ('scale', 'x', 'y', 'w', 'h', 'opacity', 'rotation') and kind != 'audio'
                           or key == 'font_size' and kind == 'text'
                           or key == 'transition_duration' and item.get('transition', 'none') != 'none'
                           or key == 'effect_strength' and item.get('effect', 'none') != 'none'
                           or key in ('volume', 'fade_in', 'fade_out') and kind == 'audio')
                values = {'at': start, 'duration': end-start, 'out': item['in'] + item['duration']*item['speed']}
                values['scale'] = max(item['w'], item['h'])*100
                values['transition_duration'] = item.get('transition_duration', .6)
                values['effect_strength'] = item.get('effect_strength', 1)*100
                unit = 100 if key in ('volume', 'x', 'y', 'w', 'h', 'opacity') else 1
                field.setValue(values.get(key, item.get(key, 0)*unit))
            self.field_forms[key].setRowVisible(self.field_rows[key], visible)
        text_visible = kind == 'text'
        if text_visible:
            if self.text.toPlainText() != selected[0]['text']:
                self.text.setPlainText(selected[0]['text'])
            self.color.setText(selected[0]['color'])
            self.text_style.set_values(selected[0].get('text_style', {}))
        self.text_style_form.setRowVisible(self.text_style, text_visible)
        image_visible = kind == 'image'
        self.image_flip.setVisible(image_visible)
        if image_visible:
            self.image_flip.setChecked(selected[0].get('flip', False))
        captions = self.timeline.project.get('subtitles', [])
        caption = bool(ids) and ids <= {cue['id'] for cue in captions}
        pending = any(cue.get('draft') and cue['id'] in ids for cue in captions)
        self.subtitle_panel.select(item_id)
        if reveal:
            previous = self.right_tabs.currentIndex()
            if caption:
                self.right_tabs.setCurrentIndex(1)
                if previous != 1:
                    self.subtitle_panel.tabs.setCurrentIndex(0)
                self.show_pane(self.inspector, True)
            elif not (kind == 'video' and previous in (3, 4)):
                self.right_tabs.setCurrentIndex(0 if selected or len(ids)>1 else 2)
        elif self.right_tabs.currentIndex() == 0 and not ids:
            self.right_tabs.setCurrentIndex(2)
        if self.right_tabs.currentIndex() == 0:
            self.inspector_title.setText(self.clip_title())
        self.update_link_control(selected)
        self.ripple_button.setEnabled(bool(ids) and not caption)
        self.remove_button.setEnabled(bool(ids) and not pending)
        self.split_button.setEnabled(bool(self.timeline.blocks) and not pending)
        if not self.timeline.blocks:
            self.timeline.set_cut_mode(False)
        self.duplicate_button.setEnabled(bool(selected or (caption and len(ids) == 1)) and not pending)
        self.visual_tools.setVisible(bool(kind and kind != 'audio'))
        self._loading_fields = False
        self.stage.update()

    def apply_fields(self):
        self.clip_edits.flush()

    def commit_fields(self, item_id, changes):
        def operation(data):
            item = next(row for row in data['layers'] if row['id'] == item_id)
            draft = dict(item)
            draft.update(changes)
            end = draft.pop('out', item['in'] + item['duration']*item['speed'])
            if 'duration' not in changes and changes.keys() & {'in', 'out', 'speed'}:
                draft['duration'] = (end-draft['in'])/draft['speed']
            if draft['duration'] < item['duration']:
                for key in ('fade_in', 'fade_out'):
                    draft[key] = min(draft['duration'], draft[key])
            self.place_on_track(data, draft, draft['at'], draft['duration'], draft['track'])
            update_layer(data, item_id, draft)
            return True
        self.inspector_draft = None
        if not self.change(operation):
            self.select_items(self.timeline.selection, reveal=False)
        self.saved.setText('已保存' if self.document.path.is_file() else '')

    def reset_picture(self):
        self.clip_edits.flush()
        selected = self.selected()
        if selected:
            item = selected[0]
            values = dict(rotation=0, opacity=1)
            if item['kind'] == 'video':
                values.update(x=0, y=0, w=1, h=1, contain=True)
            else:
                values.update(x=(1-item['w'])/2, y=(1-item['h'])/2)
            self.place_item(item['id'], values)

    def reset_audio(self):
        self.clip_edits.flush()
        if self.selected():
            self.commit_fields(self.selected_id, dict(volume=1, fade_in=0, fade_out=0))

    @staticmethod
    def place_on_track(data, item, start, length, track):
        audio = item['kind'] == 'audio'
        if any(other['id'] != item['id'] and (other['kind'] == 'audio') == audio and other['track'] == track
               and start < end - 1e-6 and start + length > begin + 1e-6
               for other, begin, end in placed_layers(data)):
            raise ValueError('目标轨道的这段时间已有片段。')
        item.update(at=start, duration=length, track=track)

    def apply_text_preset(self):
        selected = self.selected()
        if not selected or selected[0]['kind'] != 'text':
            return
        color, stroke, background, shadow = self.text_style.presets.currentData()
        self.color.setText(color)
        self.text_style.set_values({**self.text_style.values(), 'stroke': stroke,
            'background': background, 'shadow': shadow, 'outline': 6 if stroke else 0, 'bold': True})
        self.clip_edits.queue('color')
        self.clip_edits.queue('text_style')
        self.apply_fields()

    def place_item(self, identity, values):
        if self.document:
            item = next((row for row in self.document.data['layers'] if row['id'] == identity), None)
            if item:
                self.change(lambda data: item.update(values), preview_first=item['kind'] == 'image')

    def place_selected(self, action):
        self.clip_edits.flush()
        selected = self.selected()
        if not selected or selected[0]['kind'] == 'audio':
            return
        item = selected[0]
        if action == 'reset':
            self.place_item(item['id'], {'rotation': 0})
            return
        w, h = item['w'], item['h']
        if action in ('left', 'right'):
            self.place_item(item['id'], {'x': 0 if action == 'left' else 1-w})
            return
        if action in ('fit', 'fill'):
            render = self.document.data['render']
            info = self.document.data['media'].get(item.get('source'), {})
            source_w = info.get('video_width') or render['width']
            source_h = info.get('video_height') or render['height']
            ratio = source_w*render['height']/(source_h*render['width'])
            fit = min if action == 'fit' else max
            w, h = fit(1, ratio), fit(1, 1/ratio)
            factor = min(1, 2/max(w, h))
            w, h = w*factor, h*factor
        values = dict(x=(1-w)/2, y=(1-h)/2, w=w, h=h)
        if action in ('fit', 'fill'):
            values['contain'] = False
        self.place_item(item['id'], values)

    def move_visual(self, direction):
        selected = self.selected()
        if not selected or selected[0]['kind'] == 'audio':
            return
        track = selected[0]['track']
        def operation(data):
            tracks = sorted({row['track'] for row in data['layers'] if row['kind'] != 'audio'})
            index = tracks.index(track)+direction
            if 0 <= index < len(tracks):
                other = tracks[index]
                for row in data['layers']:
                    if row['kind'] != 'audio':
                        row['track'] = other if row['track'] == track else track if row['track'] == other else row['track']
        self.change(operation)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, '引用外部文件', '', '媒体 (*.mp4 *.mkv *.mov *.ts *.flv *.webm *.m3u8 *.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus *.png *.jpg *.jpeg *.webp *.gif)')
        self.import_files(paths)

    def choose_recordings(self):
        dialog = RecordingPicker(self)
        if dialog.exec():
            entries = {str(Path(row['path']).resolve()): row for row in dialog.entries()}
            self.import_files(entries, entries=entries)

    def connect_library(self):
        self.asset_tabs.setCurrentIndex(tuple(self.asset_sections).index('素材库'))
        self.external_library.choose()

    def choose_material_folder(self):
        folder = choose_folder(self)
        if folder:
            self.import_files([folder])

    def drop_on_track(self, paths, stamp, lane, track):
        self.import_files(paths, append={'at': stamp, 'lane': lane, 'track': track})

    def import_files(self, paths, append=False, *, entries=None):
        if not self.document or not paths:
            return
        paths = self.guard(lambda: list(dict.fromkeys(media_paths(paths))))
        if not paths:
            if paths is not None:
                self.show_status('没有找到支持的媒体文件。')
            return
        if not append and self.asset_tabs.tabText(self.asset_tabs.currentIndex()) != '素材库':
            self.asset_tabs.setCurrentIndex(0)
        ffmpeg = self.workspace.service.options()['ffmpeg']
        work = self.hub.root / 'work'
        thumbnails = self.hub.root / 'project_thumbnails'
        def inspect(job, path, metadata):
            result = inspect_file(job, ffmpeg, path, work, thumbnails=thumbnails)
            return {**metadata, **result, 'title': metadata.get('title') or result['title']}
        for path in paths:
            metadata = (entries or {}).get(path, {})
            job = self.hub.submit('读取工程文件：' + Path(path).name, 'project_import', inspect, path, metadata)
            self.imports.append((job, self.document, append, None))
        self.show_status('正在读取外部文件信息…')

    def selected_file(self):
        item = self.bin.currentItem()
        return item.data(Qt.UserRole) if item else None

    def append_selected(self):
        path = self.selected_file()
        if path:
            def operation(data):
                if data['media'][path]['type'] != 'video':
                    return place_media(data, path, self.position, 1 if data['media'][path]['type'] == 'audio' else 2)
                return append_clip(data, path)
            identity = self.change(operation)
            if identity:
                self.select_item(identity)

    def show_header_tracks(self):
        origin = self.timeline.visible_window().topLeft().toPoint()
        self.track_menu.popup(self.timeline.mapToGlobal(origin + QPoint(HEADER_WIDTH, RULER_HEIGHT)))

    def add_track(self, lane):
        track = self.change(lambda data: add_project_track(data, lane))
        if track is not None:
            self.show_status(('已添加视频轨 ' if lane == 'visual' else '已添加音频轨 ') + str(track))
            self.reveal_track(lane, track)
            # Scrollbars update after Qt recomputes the viewport for the new minimum height.
            QTimer.singleShot(0, self, lambda: self.reveal_track(lane, track))

    def reveal_track(self, lane, track):
        if (lane, track) not in self.timeline.rows:
            return
        index = self.timeline.rows.index((lane, track))
        top = self.timeline.row_top(index)
        row_height = self.timeline.row_height(index)
        scroll = self.timeline_scroll.verticalScrollBar()
        height = self.timeline_scroll.viewport().height()
        if top < scroll.value() + RULER_HEIGHT or row_height > height - RULER_HEIGHT:
            scroll.setValue(top - RULER_HEIGHT)
        elif top + row_height > scroll.value() + height:
            scroll.setValue(top + row_height - height)

    def add_media_layer(self, kind):
        path = self.selected_file()
        if not path:
            return
        info = self.document.data['media'][path]
        valid = info['type'] == {'video': 'video', 'image': 'image', 'audio': 'audio'}[kind] or kind == 'audio' and info.get('has_audio')
        if not valid:
            self.show_status('请选择相应的视频、图片或包含声音的文件。')
            return
        def operation(data):
            if kind == info['type']:
                return place_media(data, path, self.position, 1 if kind == 'audio' else 2)
            item_id = add_layer(data, 'audio', self.position, path)
            data['layers'][-1]['duration'] = info['duration']
            return item_id
        identity = self.change(operation)
        if identity:
            self.select_item(identity)

    def add_text(self):
        identity = self.change(lambda data: add_layer(data, 'text', self.position))
        if identity:
            self.select_item(identity)

    def add_styled_text(self, preset):
        def operation(data):
            item_id = add_layer(data, 'text', self.position, text='输入文字')
            data['layers'][-1].update(text_preset_values(preset))
            return item_id
        if item_id := self.change(operation):
            self.select_item(item_id)

    def add_emoji(self, text, *, dynamic=False, center=(.5, .5)):
        stamp = self.position

        def operation(data):
            folder = self.hub.root / 'project_stickers'
            folder.mkdir(parents=True, exist_ok=True)
            file = folder / ('-'.join(f'{ord(char):x}' for char in text) + '.png')
            if not file.is_file() and not emoji_image(text).save(str(file)):
                raise OSError('无法创建贴纸素材')
            path = str(file.resolve())
            data['media'][path] = dict(path=path, title=text, type='image', duration=0, has_audio=False,
                                       video_width=192, video_height=192, cover_path=path)
            track = 1+max((row['track'] for row, start, end in placed_layers(data)
                           if row['kind'] != 'audio' and start < stamp + 3 and end > stamp), default=1)
            item_id = place_media(data, path, stamp, track)
            item = data['layers'][-1]
            w, h = item['w']*.4, item['h']*.4
            item.update(x=min(1-w, max(0, center[0]-w/2)),
                        y=min(1-h, max(0, center[1]-h/2)), w=w, h=h)
            if dynamic:
                item['sticker_motion'] = MOTIONS[text]
            return item_id
        item_id = self.change(operation)
        if item_id:
            self.select_item(item_id)
        return item_id

    @staticmethod
    def wave_fingerprint(info):
        try:
            stat = Path(info['path']).stat()
        except OSError:
            return None
        return stat.st_size, stat.st_mtime_ns, info['duration']

    def analyze_waveform(self, path=None, *, manual=True):
        path = path or self.selected_file()
        if path:
            info = self.document.data['media'][path]
            fingerprint = self.wave_fingerprint(info)
            if fingerprint is None:
                return
            for index, (job, document, source, key, save) in enumerate(self.waves):
                if source == path and key == fingerprint and document is self.document:
                    if manual and not save:
                        self.waves[index] = job, document, source, key, True
                    return
            job = self.hub.submit('分析音频波形：' + Path(path).name, 'project_waveform', waveform,
                                  self.workspace.service.options()['ffmpeg'], deepcopy(info), self.hub.root / 'work')
            self.waves.append((job, self.document, path, fingerprint, manual))

    def queue_visible_audio(self):
        if self.waves:
            return
        data = self.document.data
        for item in data['layers']:
            if item['kind'] != 'audio':
                continue
            path = item['source']
            info = data['media'][path]
            cached = self.wave_sources.get(path)
            if info.get('has_audio') and not info.get('peaks') and (
                    cached is None or cached[0] != self.wave_fingerprint(info)):
                self.analyze_waveform(path, manual=False)
                if self.waves:
                    break

    def relocate(self):
        original = self.selected_file()
        if not original:
            return
        path, _ = QFileDialog.getOpenFileName(self, '重新定位来源文件')
        if path:
            job = self.hub.submit('重新定位文件', 'project_import', inspect_file,
                                  self.workspace.service.options()['ffmpeg'], path, self.hub.root / 'work', thumbnails=self.hub.root/'project_thumbnails')
            self.imports.append((job, self.document, False, original))

    def split(self):
        self.split_at(self.selected_id, self.position)

    def split_at(self, item_id, stamp):
        if not self.document:
            return
        cue = next((row for row in placed_cues(self.document.data) if row[0]['id'] == item_id), None)
        if cue and cue[1]+.04 < stamp < cue[2]-.04:
            def operation(data):
                original = next(row for row in data['subtitles'] if row['id'] == cue[0]['id'])
                data['subtitles'].append(dict(original, id=identity(), start=stamp))
                original['end'] = stamp
            self.change(operation)
            return
        if new_id := self.change(lambda data: split_layer(data, item_id, stamp)):
            self.select_item(new_id)

    def track_action(self, lane, number, setting):
        self.change(lambda data: toggle_track(data, lane, number, setting))

    def update_link_control(self, selected):
        data = self.document.data
        button = self.link_button
        if not self.timeline.selection:
            linked = data.get('link_new_media', True)
            title = '解除全工程音画联动，新增片段也独立' if linked else '关联工程内匹配的音画及新增片段'
            button.setEnabled(True)
        else:
            linked = bool(selected and linked_partner(data, self.selected_id))
            title = '解除当前片段的音画联动' if linked else '关联同源音画'
            button.setEnabled(bool(selected and can_link(data, self.selected_id)))
        button.setChecked(linked)
        button.setToolTip(title)
        button.setAccessibleName(title)

    def toggle_link(self, enabled):
        if not self.timeline.selection:
            self.change(lambda data: set_project_linking(data, enabled))
        else:
            item_id = self.selected_id
            self.change(lambda data: set_linked(data, item_id, enabled))
        self.update_link_control(self.selected())

    def clip_menu(self, point):
        if not self.document:
            return
        area = self.timeline.visible_window().adjusted(HEADER_WIDTH, RULER_HEIGHT, 0, 0)
        if not area.contains(point):
            return
        hit = next((row for row in reversed(self.timeline.blocks) if row[3].contains(point)), None)
        if not hit:
            self.track_menu.popup(self.timeline.mapToGlobal(point))
            return
        self.select_item(hit[0]['id'])
        menu = self.clip_actions
        menu.clear()
        if self.link_button.isEnabled():
            menu.addAction(self.link_button.toolTip(), self.link_button.click)
            menu.addSeparator()
        if self.duplicate_button.isEnabled():
            menu.addAction('复制片段', self.duplicate)
        menu.addAction('删除片段', self.remove_button.click)
        menu.popup(self.timeline.mapToGlobal(point))

    def open_source(self, item_id, stamp):
        self.flush_edits()
        item = next((row for row in self.document.data['layers'] if row['id'] == item_id), None)
        if not item or item['kind'] != 'video':
            return
        path = item['source']
        if not Path(path).is_file():
            self.show_status('原素材已移动，请先重新定位。')
            return
        at = item['in'] + max(0, min(stamp-item['at'], item['duration']))*item['speed']
        entry = next((row for row in self.hub.entries if row['path'] == path), None)
        source = entry if entry is not None else deepcopy(self.document.data['media'][path])
        self.shutdown_preview()
        self.workspace.review(source, start=at, paused=True)
        self.workspace.review_origin = self

    def remove(self, *, close_gap=False):
        if self.timeline.selection and self.timeline.drag is None and self.timeline.box_origin is None and not self.stage.drag:
            ids = self.timeline.selection.copy()
            self.change(lambda data: remove_items(data, ids, close_gap=close_gap))

    def duplicate(self):
        identity = self.change(lambda data: duplicate_item(data, self.selected_id))
        if identity:
            self.select_item(identity)

    def edited_layer(self, item, edit):
        draft = dict(item)
        start, end = edit['start'], edit['end']
        track = item['track']
        stamp = edit['preview']
        if edit['edge'] == 'move':
            if edit['target_kind'] != ('audio' if item['kind'] == 'audio' else 'visual'):
                raise ValueError('请将内容拖到同类轨道。')
            end += stamp-start
            start, track = stamp, edit['track']
        elif edit['edge'] == 'left':
            if item['kind'] in ('video', 'audio') or item.get('sticker_motion'):
                draft['in'] += (stamp-start)*item['speed']
            start = stamp
        else:
            end = stamp
        if end-start < (.001 if self.document.data.get('free_tracks') else .04):
            raise ValueError('轨道内容时长必须大于0')
        self.place_on_track(self.document.data, draft, start, end-start, track)
        for key in ('fade_in', 'fade_out'):
            draft[key] = min(draft[key], draft['duration'])
        return draft

    def preview_sticker_edit(self, edit):
        draft = None
        if edit:
            selected = self.selected()
            if selected is None or selected[0]['id'] != edit['id']:
                return
            try:
                draft = self.edited_layer(selected[0], edit)
            except ValueError:
                pass  # Moving through an incompatible or occupied track restores the saved frame.
        if draft != self.inspector_draft:
            self.inspector_draft = draft
            self.guard(self.stage.update)

    def preview_video_trim(self, edit):
        if self.runtime is None:
            return
        target = None
        selected = self.selected() if edit else None
        if selected and selected[0]['id'] == edit['id']:
            item = selected[0]
            try:
                draft = self.edited_layer(item, edit)
            except ValueError:
                draft = None
            if draft is not None:
                info = self.document.data['media'][item['source']]
                source_end = draft['in'] + draft['duration'] * draft['speed']
                if 0 <= draft['in'] < info['duration'] and source_end <= info['duration'] + .001:
                    edge = edit['edge']
                    sample = draft['at']
                    if edge == 'right':
                        end = draft['at'] + draft['duration']
                        fps = self.document.data['render']['fps']
                        sample = max(sample, (ceil(end * fps - 1e-8) - 1) / fps)
                    source_stamp = draft['in'] + (sample - draft['at']) * draft['speed']
                    target = (item['source'], source_stamp, edge, edit['preview'])
        had_trim = self.runtime.trim is not None
        self.runtime.set_trim(target)
        if target:
            label = '裁剪入点' if target[2] == 'left' else '裁剪出点'
            self.preview_hint.setText(label + ' · ' + timecode(target[3], milliseconds=True))
            self.screen.set_paused(False)
            self.stage.clear()
        elif had_trim:
            self.preview_hint.clear()

    def timeline_edit(self, edit):
        cue = next((row for row in self.document.data.get('subtitles', []) if row['id'] == edit['id']), None)
        if cue:
            start, end = edit['start'], edit['end']
            if edit['edge'] == 'move':
                end += edit['preview']-start
                start = edit['preview']
            elif edit['edge'] == 'left':
                start = edit['preview']
            else:
                end = edit['preview']
            self.change(lambda data: set_cue(data, cue['id'], start, end, cue['text']))
            return
        item = next((row for row in self.document.data['layers'] if row['id'] == edit['id']), None)
        if item is not None:
            draft = self.guard(lambda: self.edited_layer(item, edit))
            if draft is not None:
                self.change(lambda data: update_layer(data, item['id'], draft), preview_first=item['kind'] == 'image')

    def history(self, redo):
        if self.document:
            self.flush_edits()
            self.guard(self.document.redo if redo else self.document.undo)
            self.refresh()
            self.request_preview()

    def zoom(self, factor, anchor=None, *, fit=False):
        timeline = self.timeline
        bar = self.timeline_scroll.horizontalScrollBar()
        visible = timeline.visible_window()
        if anchor is None:
            playhead = timeline.x(timeline.position)
            if visible.left() + HEADER_WIDTH <= playhead <= visible.right():
                anchor = timeline.position
            else:
                anchor = timeline.seconds(visible.center().x())
        offset = timeline.x(anchor) - bar.value()
        timeline.zoom = 1 if fit else max(.5, min(64, timeline.zoom * factor))
        timeline.reflow()
        bar.setValue(0 if fit else round(timeline.x(anchor) - offset))
        self.zoom_label.setText(f'{timeline.zoom:.3g}×')
        self.zoom_out.setEnabled(timeline.zoom > .5)
        self.zoom_in.setEnabled(timeline.zoom < 64)

    def pan(self, steps):
        bar = self.timeline_scroll.horizontalScrollBar()
        bar.setValue(bar.value() - round(bar.pageStep() * .12 * steps))

    def rename(self):
        if self.document:
            title, note = self.title.text().strip() or '未命名工程', self.note.text()
            self.change(lambda data: data.update(title=title, note=note))

    def canvas_changed(self, *_):
        if self.document and not self._loading_canvas:
            size, fps, chat = self.canvas.currentData(), self.frame_rate.value(), self.chat.isChecked()
            self.change(lambda data: data.update(render={'width': size[0], 'height': size[1], 'fps': fps}, danmaku=chat))

    def save(self):
        if self.document:
            self.flush_edits()
            def save():
                self.document.save()
                self.show_status('工程已保存')
            self.guard(save)

    def save_as(self):
        if not self.document:
            return
        self.flush_edits()
        path, _ = QFileDialog.getSaveFileName(self, '另存剪辑工程', self.document.data['title']+'.ddcut.json', '剪辑工程 (*.ddcut.json)')
        if path:
            if not path.lower().endswith('.ddcut.json'):
                path += '.ddcut.json'
            def save():
                write_project(path, self.document.data)
                self.document.path = Path(path)
                paths = self.hub.preferences.setdefault('project_paths', [])
                resolved = str(Path(path).resolve())
                if resolved not in paths:
                    paths.append(resolved)
                    self.hub.save()
            self.guard(save)

    def export(self):
        if not self.document:
            return
        self.flush_edits()
        data = self.document.data
        dialog = QFileDialog(self, '导出剪辑工程')
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter('视频 (*.mp4)')
        dialog.setDefaultSuffix('mp4')
        dialog.selectFile(data['title']+'.mp4')
        burn = QCheckBox('将字幕压入视频', dialog)
        burn.setChecked(data.get('burn_subtitles', True))
        burn.setVisible(bool(placed_cues(data)))
        grid = dialog.layout()
        grid.addWidget(burn, grid.rowCount(), 1)
        if dialog.exec() and dialog.selectedFiles():
            self.guard(lambda: self.export_to(dialog.selectedFiles()[0], burn_subtitles=burn.isChecked()))

    def export_to(self, path, *, burn_subtitles=None):
        self.flush_edits()
        if not self.document or not project_has_content(self.document.data):
            raise ValueError('请先添加时间轴内容')
        if Path(path).suffix.lower() != '.mp4':
            path = str(path) + '.mp4'
        data = deepcopy(self.document.data)
        if burn_subtitles is not None:
            data['burn_subtitles'] = burn_subtitles
        job = self.hub.submit('导出工程：'+data['title'], 'export', render_project,
            self.workspace.service.options()['ffmpeg'], data, path, self.hub.root/'work',
            project_path=str(self.document.path))
        self.workspace.toggle_tasks(True)
        return job

    @property
    def position(self):
        return self.runtime.position if self.runtime else self._position

    @position.setter
    def position(self, value):
        self._position = value

    @property
    def playing(self):
        return self.runtime.want_play if self.runtime else self._playing

    @playing.setter
    def playing(self, value):
        if self.runtime:
            self.runtime.play(value)
        else:
            self._playing = bool(value)

    @property
    def preview_dirty(self):
        return self._preview_pending or self.runtime is None or not self.runtime.ready

    def request_preview(self, force=False):
        if not self.document or not self.isVisible():
            return
        self._preview_pending = True
        self._force_preview |= force
        self.debounce.start(0)

    def launch_preview(self):
        if not self.document or not self.isVisible():
            return
        if not project_has_content(self.document.data):
            self.shutdown_preview()
            self.preview_hint.setText('请添加时间轴内容')
            return
        try:
            if self.runtime is None:
                self.runtime = ProjectPreview(self)
                self.runtime.stamp = self._position
                self.runtime.want_play = self._playing
            self.runtime.set_project(self.subtitle_panel.display_data(), force=self._force_preview)
        except Exception as error:
            if self.runtime:
                self.runtime.fail(error, 'prepare')
            else:
                logging.getLogger(__name__).exception('DDCut preview failed stage=create position=%.3f', self._position)
                self.preview_hint.setText('预览失败：'+str(error))
        finally:
            self._preview_pending, self._force_preview = False, False

    def seek(self, position):
        if not self.document:
            return
        position = max(0, min(duration(self.document.data),position))
        if self.runtime:
            self.runtime.seek(position)
        else:
            self._position = position
            self.request_preview()
        self.timeline.position = position
        self.timeline.update()
        self.guard(self.stage.update)

    def toggle_play(self):
        if self.runtime:
            self.runtime.play(not self.runtime.want_play)
        elif self.document and project_has_content(self.document.data):
            self._playing = not self._playing
            self.request_preview()

    def set_mute(self, value):
        self.muted.kind = 'speaker_muted' if value else 'speaker'
        label = '开启声音' if value else '静音'
        self.muted.setAccessibleName(label)
        self.muted.setToolTip(label)
        self.muted.update()
        if self.runtime:
            self.runtime.set_mute(value)

    def set_preview_quality(self):
        limit = self.preview_quality.currentData()
        self.hub.preferences.setdefault('project_layout', {})['preview_limit'] = limit
        self.layout_timer.start()
        if self.runtime:
            self.runtime.scenes.clear()
            self.runtime.refresh_frame(self.inspector_draft)

    def set_stage_scale(self):
        self.stage_zoom = self.stage_scale.currentData() or 1
        self.stage.cancel()
        self.stage.update()

    def set_preview_volume(self, value):
        self.volume_label.setText(f'{value}%')
        if self.runtime:
            self.runtime.set_volume(value)
        if value and self.muted.isChecked():
            self.muted.setChecked(False)

    def set_playback_rate(self):
        if self.runtime:
            self.runtime.set_rate(self.playback_rate.rate())

    def tick(self):
        self.subtitle_panel.tick_transcription()
        while self.imports and self.imports[0][0].future.done():
            job, document, append, original = self.imports.pop(0)
            if job.state != 'done':
                self.show_status(job.message)
                continue
            info = job.result
            def operation(data):
                if original:
                    data['media'].pop(original)
                    for row in data['clips'] + data['layers']:
                        if row.get('source') == original:
                            row['source'] = info['path']
                data['media'][info['path']] = {**data['media'].get(info['path'], {}), **info}
                if isinstance(append, dict):
                    kind, at = info['type'], append['at']
                    if append['lane'] == 'audio' and kind == 'video' and info.get('has_audio'):
                        item_id = add_layer(data, 'audio', at, info['path'])
                        data['layers'][-1].update(track=append['track'], duration=info['duration'])
                    elif (kind == 'audio') == (append['lane'] == 'audio'):
                        item_id = place_media(data, info['path'], at, append['track'])
                    else:
                        raise ValueError('请选择与素材类型匹配的轨道。')
                    item = next(row for row in data['layers'] if row['id'] == item_id)
                    return at + item['duration']
            next_time = self.guard(lambda: document.commit(operation))
            if isinstance(append, dict) and next_time is not None:
                append['at'] = next_time
            if self.document is document:
                self.refresh()
                self.request_preview()
                if not self.imports and self.status.text() == '正在读取外部文件信息…':
                    self.show_status('')
        for item in list(self.waves):
            job, document, path, key, manual = item
            if not job.future.done():
                continue
            self.waves.remove(item)
            self.wave_queue_pending = True
            info = document.data['media'].get(path)
            if not info or self.wave_fingerprint(info) != key:
                continue
            self.wave_sources[path] = key, job.result if job.state == 'done' else []
            if job.state == 'done':
                if manual:
                    info['peaks'] = job.result
                    self.guard(document.save)
                if document is self.document:
                    self.timeline.waveforms[path] = job.result
                    self.timeline.update()
            elif manual:
                self.show_status(job.message)
        if not self.isVisible() or not self.document:
            return
        if self.wave_queue_pending and not self.waves:
            self.wave_queue_pending = False
            self.queue_visible_audio()
        if self.runtime:
            if self.runtime.recovering:
                self.preview_hint.setText('正在恢复工程预览…')
            elif self.runtime.error:
                self.preview_hint.setText('预览失败：'+self.runtime.error)
            elif self.runtime.trim is None:
                self.preview_hint.setText('正在准备当前位置的声音与画面…' if not self.runtime.ready else '')
        self.timeline.position = self.position
        self.timeline.update()
        self.update_clock()
        kind = 'pause' if self.playing else 'play'
        if self.play_button.kind != kind:
            self.play_button.kind = kind
            label = '暂停' if self.playing else '播放'
            self.play_button.setAccessibleName(label)
            self.play_button.setToolTip(self.workspace.keyboard.tooltip('project_play', label))
            self.play_button.update()
        self.screen.set_paused(bool(self.runtime and self.runtime.ready and self.runtime.trim is None
                                    and not self.playing and not self.stage.drag))
        self.guard(self.stage.update)

    def shutdown_preview(self):
        self.flush_edits()
        self.debounce.stop()
        self._preview_pending, self._force_preview = False, False
        self.stage.clear()
        self.screen.set_paused(False)
        if self.runtime:
            self._position = self.runtime.position
            self.runtime.close()
        self.preview.stop()
        if self.runtime:
            self.runtime.deleteLater()
            self.runtime = None
        self._playing = False
        self.preview_hint.setText('')

    def leave(self):
        self.flush_edits()
        self.shutdown_preview()
        self.backRequested.emit()

    def return_home(self):
        self.flush_edits()
        self.workspace.show_home()

    def discard_document(self, path):
        if self.document and self.document.path == Path(path):
            self.shutdown_preview()
            document = self.document
            self.subtitle_panel.cancel_transcription(document)
            for row in self.imports + self.waves:
                if row[1] is document:
                    self.hub.cancel(row[0])
            self.imports = [row for row in self.imports if row[1] is not document]
            self.waves = [row for row in self.waves if row[1] is not document]
            self.document = None
