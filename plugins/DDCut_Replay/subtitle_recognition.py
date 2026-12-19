"""Left-hand local speech and translation controls for the project editor."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
                               QSizePolicy, QTabBar, QVBoxLayout, QWidget)
from ddm.ui import ActionButton, SelectControl, SettingsSurface

from .home_review import HomeReview
from .subtitle_api import endpoint
from .project_transcription import LANGUAGES, TARGETS, validate_runtime
from .project_translation import translation_files


class SubtitleApiDialog(QDialog):
    def __init__(self, parent, services):
        super().__init__(parent)
        self.setWindowTitle('字幕 API')
        self.setMinimumWidth(440)
        box = QVBoxLayout(self)
        note = QLabel('支持 OpenAI 兼容接口。启用识别会向指定服务发送所选音轨，启用翻译会发送字幕文本。'
                      '未勾选的功能使用本地模型。密钥只在本次工作区内保留。', wordWrap=True)
        box.addWidget(note)
        self.fields = {}
        for kind, title, default in [('speech', '语音识别', 'whisper-1'), ('translation', '字幕翻译', 'gpt-4o-mini')]:
            service = services.get(kind, {})
            enabled = QCheckBox(title + '使用 API')
            box.addWidget(enabled)
            form = QFormLayout()
            url, model, key = QLineEdit(), QLineEdit(), QLineEdit()
            url.setPlaceholderText('https://api.example.com/v1')
            model.setText(service.get('model', default))
            key.setEchoMode(QLineEdit.Password)
            key.setPlaceholderText('仅本机服务可留空')
            for label, field in [('接口根地址', url), ('模型', model), ('API 密钥', key)]:
                field.setAccessibleName(title + label)
                field.setEnabled(bool(service))
                enabled.toggled.connect(field.setEnabled)
                form.addRow(label, field)
            url.setText(service.get('url', ''))
            key.setText(service.get('key', ''))
            enabled.setChecked(bool(service))
            self.fields[kind] = enabled, url, model, key
            box.addLayout(form)
        self.error = QLabel(wordWrap=True)
        self.error.setTextFormat(Qt.PlainText)
        box.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for title, action in [('取消', self.reject), ('应用', self.apply)]:
            button = ActionButton(title)
            button.clicked.connect(action)
            buttons.addWidget(button)
        box.addLayout(buttons)

    def apply(self):
        self.services = {}
        for kind, (enabled, url, model, key) in self.fields.items():
            if enabled.isChecked():
                service = dict(url=url.text().strip(), model=model.text().strip(), key=key.text().strip())
                try:
                    endpoint(service)
                except ValueError as error:
                    self.error.setText(enabled.text() + ' · ' + str(error))
                    return
                self.services[kind] = service
        self.accept()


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
        head.setSpacing(3)
        head.addWidget(QLabel('语音识别', objectName='SettingsSectionTitle'), 1)
        self.state = QLabel(objectName='SettingsHint', wordWrap=True)
        head.addWidget(self.state)
        self.services = {}
        self.panel = panel
        self.api_button = ActionButton('API')
        self.api_button.setAccessibleName('字幕 API 设置')
        self.api_button.setToolTip('语音识别和字幕翻译 API')
        self.api_button.setFixedWidth(44)
        self.api_button.setStyleSheet('padding: 0 4px;')
        self.api_button.clicked.connect(self.configure_api)
        head.addWidget(self.api_button)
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

    def configure_api(self):
        dialog = SubtitleApiDialog(self, self.services)
        if dialog.exec():
            self.services = dialog.services
            self.panel.update_model_label()
        dialog.deleteLater()

    @property
    def mode(self):
        return self.output.tabData(self.output.currentIndex())

    def show_models(self, model, python, *, translation=None, following=False):
        translate = self.mode != 'original'
        self.fields.setRowVisible(self.target, translate)
        self.configure = ''
        speech = self.services.get('speech')
        translator = self.services.get('translation') if translate else None
        try:
            if not speech:
                validate_runtime(model, python)
        except ValueError as error:
            self.state.setText('模型未就绪')
            self.configure = '检查识别模型' if model else '连接同传模型'
            self.models.setText(str(error) if model else '请在实时翻译中准备本地模型，或手动连接已有模型。')
        else:
            name = Path(model).name
            if name.startswith('qwen3-asr-'):
                name = 'Qwen3-ASR ' + name.removeprefix('qwen3-asr-').removesuffix('-int8').upper()
            lines = ['识别 API · ' + speech['model'] if speech else f'识别 · {name}']
            if translator:
                lines.append('翻译 API · ' + translator['model'])
            elif translate:
                try:
                    _, weights = translation_files(model, translation)
                except ValueError:
                    self.configure = '连接翻译模型'
                    lines.append('翻译 · 缺少本地模型或运行程序，可切回原文')
                else:
                    lines.append('翻译 · ' + weights.stem.removesuffix('-Q8_0').replace('Qwen3-', 'Qwen3 '))
            ready = '跟随同传' if following else '本地模型就绪'
            if speech or translator:
                ready = '使用 API'
            self.state.setText('翻译未就绪' if self.configure else ready)
            self.models.setText('\n'.join(lines))
        self.models.setToolTip(self.models.text() if speech or translator else model)

    def set_actions(self, running, audible, repeat):
        for field in (self.api_button, self.setup, self.source, self.language, self.output, self.target):
            field.setEnabled(not running)
        self.start.setVisible(not running)
        self.start.setEnabled(not running and (audible or bool(self.configure)))
        self.cancel.setVisible(running)
        self.progress.setVisible(running)
        self.source.setToolTip('混音会合并未静音的音轨，保留音量和淡入淡出。也可以单选人声轨道。')
        action = ('重新识别' if repeat else '识别字幕') if audible else '请先添加可听的音频'
        if audible and ('speech' in self.services or self.mode != 'original' and 'translation' in self.services):
            action += ' · API'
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
