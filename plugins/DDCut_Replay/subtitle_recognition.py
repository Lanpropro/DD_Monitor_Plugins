"""Left-hand local speech and translation controls for the project editor."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFormLayout, QHBoxLayout, QLabel, QProgressBar,
                               QSizePolicy, QTabBar, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, SelectControl, SettingsSurface

from .home_review import HomeReview
from .project_transcription import LANGUAGES, TARGETS, validate_runtime
from .project_translation import translation_files


class RecognitionPage(QWidget):
    def __init__(self, panel):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(12)
        card = SettingsSurface()
        card.setObjectName('SettingsSection')
        box.addWidget(card)
        form = QVBoxLayout(card)
        form.setContentsMargins(12, 10, 12, 12)
        form.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(QLabel('语音识别', objectName='SettingsSectionTitle'), 1)
        self.state = QLabel(objectName='SettingsHint')
        head.addWidget(self.state)
        self.setup = HomeReview.add_button(head, '同传模型设置', 'settings', panel.setup_transcription)
        form.addLayout(head)

        self.source, self.language, self.target = SelectControl(), SelectControl(), SelectControl()
        for code, title in LANGUAGES.items():
            self.language.addItem(title, code)
        for code, title in TARGETS.items():
            self.target.addItem(title, code)
        self.output = QTabBar(objectName='projectSpeechOutput')
        self.output.setDrawBase(False)
        self.output.setUsesScrollButtons(False)
        self.output.setCursor(Qt.PointingHandCursor)
        for title, mode in [('原文', 'original'), ('译文', 'translated'), ('双语', 'bilingual')]:
            self.output.setTabData(self.output.addTab(title), mode)
        self.output.setTabToolTip(2, '上行原文，下行译文')
        self.fields = QFormLayout()
        self.fields.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.fields.setVerticalSpacing(9)
        for title, field in [('音频来源', self.source), ('原声语言', self.language),
                             ('输出字幕', self.output), ('目标语言', self.target)]:
            field.setAccessibleName(title)
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.fields.addRow(title, field)
        form.addLayout(self.fields)
        self.fields.setRowVisible(self.target, False)
        self.source.currentIndexChanged.connect(panel.update_recognition_actions)
        self.output.currentChanged.connect(panel.update_model_label)

        self.models = QLabel(objectName='SettingsHint', wordWrap=True)
        self.models.setTextFormat(Qt.PlainText)
        form.addWidget(self.models)
        self.start = ActionButton('识别字幕')
        self.start.setObjectName('PrimaryButton')
        self.start.setProperty('projectPrimary', True)
        self.start.clicked.connect(panel.start_transcription)
        form.addWidget(self.start)
        self.status = QLabel(objectName='SettingsHint', wordWrap=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.hide()
        form.addWidget(self.status)
        self.progress = QProgressBar(objectName='projectSpeechProgress')
        self.progress.setAccessibleName('生成字幕进度')
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        form.addWidget(self.progress)
        self.cancel = ActionButton('取消识别')
        self.cancel.clicked.connect(lambda: panel.cancel_transcription())
        self.cancel.hide()
        form.addWidget(self.cancel)
        quick = QHBoxLayout()
        quick.addWidget(QLabel('手动添加', objectName='SettingsSectionTitle'), 1)
        self.manual = HomeReview.add_button(quick, '在播放头添加字幕', 'plus', panel.add)
        self.from_file = HomeReview.add_button(quick, '导入 SRT 字幕', 'open_folder', panel.import_srt)
        box.addLayout(quick)
        box.addStretch()
        self.configure = ''

    @property
    def mode(self):
        return self.output.tabData(self.output.currentIndex())

    def show_models(self, model, python, *, translation=None, following=False):
        translate = self.mode != 'original'
        self.fields.setRowVisible(self.target, translate)
        self.configure = ''
        try:
            validate_runtime(model, python)
        except ValueError as error:
            self.state.setText('模型未就绪')
            self.configure = '检查识别模型' if model else '连接同传模型'
            self.models.setText(str(error) if model else '请在实时翻译中准备本地模型，或手动连接已有模型。')
        else:
            name = Path(model).name
            if name.startswith('qwen3-asr-'):
                name = 'Qwen3-ASR ' + name.removeprefix('qwen3-asr-').removesuffix('-int8').upper()
            lines = [f'识别 · {name}']
            if translate:
                try:
                    _, weights = translation_files(model, translation)
                except ValueError:
                    self.configure = '连接翻译模型'
                    lines.append('翻译 · 缺少本地模型或运行程序，可切回原文')
                else:
                    lines.append('翻译 · ' + weights.stem.removesuffix('-Q8_0').replace('Qwen3-', 'Qwen3 '))
            ready = '跟随同传' if following else '本地模型就绪'
            self.state.setText('翻译未就绪' if self.configure else ready)
            self.models.setText('\n'.join(lines))
        self.models.setToolTip(model)

    def set_actions(self, running, audible, repeat):
        for field in (self.setup, self.source, self.language, self.output, self.target):
            field.setEnabled(not running)
        self.start.setVisible(not running)
        self.start.setEnabled(not running and (audible or bool(self.configure)))
        self.cancel.setVisible(running)
        self.progress.setVisible(running)
        self.source.setToolTip('混音会合并未静音的音轨，保留音量和淡入淡出。也可以单选人声轨道。')
        action = ('重新识别' if repeat else '识别字幕') if audible else '请先添加可听的音频'
        self.start.setText(self.configure or action)
        self.start.setToolTip(self.configure or ('保留手动字幕，替换自动识别的字幕' if repeat else action))

    def show_job(self, job):
        cancelling = job.cancel.is_set()
        self.cancel.setEnabled(not cancelling)
        self.status.setText('正在取消…' if cancelling else job.message or '正在准备工程音轨…')
        self.status.show()
        # The recognizer only reports phases. Translation reports completed rows.
        if job.progress > .6:
            self.progress.setRange(0, 100)
            self.progress.setValue(round((job.progress - .6) / .39 * 100))
        else:
            self.progress.setRange(0, 0)
