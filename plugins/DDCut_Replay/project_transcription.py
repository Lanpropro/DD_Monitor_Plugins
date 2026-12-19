"""Render the engineering audio mix and apply offline captions on its timeline."""
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget
from ddm.ui import ActionButton, HintLabel, SelectControl

from .media import check_cancel, run_process
from .project import duration
from . import subtitle_api
from .project_asr_worker import REQUIRED, transcribe
from .project_audio import audio_command
from .project_translation import TARGETS, translate_cues, translation_files
from .transcript_draft import apply_transcript


LANGUAGES = {'': '自动检测', 'Chinese': '中文', 'Japanese': '日语', 'English': '英语', 'Korean': '韩语'}


def available_models(root):
    root = Path(root)
    libraries = root / 'runtime'
    for name in ('qwen3-asr-1.7b-int8', 'qwen3-asr-0.6b-int8'):
        paths = str(root / name), str(libraries)
        try:
            validate_runtime(*paths)
        except ValueError:
            continue
        yield paths


def live_translate_paths(root):
    paths = next(available_models(root), None)
    if not paths:
        raise ValueError('请选择同传的模型保存目录，需包含 runtime 和完整的 Qwen3-ASR 模型子目录。')
    return paths


def recognition_paths(settings):
    if settings.get('model') or settings.get('python'):
        return settings.get('model', ''), settings.get('python', '')
    base = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
    if base:
        try:
            return live_translate_paths(Path(base) / 'live_translate')
        except ValueError:
            pass
    return '', ''


def interpreter_models(context):
    """Read the interpreter's saved choices on the GUI thread, without copying settings to the project."""
    read = getattr(context, 'live_translation_model_paths', None)
    shared = read() if callable(read) else {}
    if not shared:
        return None
    model, python = shared.get('model_dir', ''), shared.get('python', '')
    root = shared.get('setup_directory')
    if model and not python:
        python = str(Path(model).parent / 'runtime')
    try:
        if not (Path(model).is_absolute() and Path(python).is_absolute()):
            raise ValueError
        if Path(python).is_file() and Path(python).name.lower() not in ('python.exe', 'pythonw.exe', 'python', 'python3'):
            raise ValueError
        validate_runtime(model, python)
    except (OSError, ValueError):
        if not root or not Path(root).is_absolute():
            return None
        try:
            model, python = live_translate_paths(root)
        except (OSError, ValueError):
            return None
    translation = shared.get('local_server', ''), shared.get('local_model', '')
    return model, python, translation if any(translation) else None


def validate_runtime(model, python, mode='original', translation=None):
    if mode not in ('original', 'translated', 'bilingual'):
        raise ValueError('请选择字幕输出方式。')
    if not model or not all((Path(model)/file).is_file() for file in REQUIRED):
        raise ValueError('请选择包含 Qwen3-ASR 权重、tokenizer 和 silero_vad.onnx 的模型目录。')
    if python and Path(python).is_dir():
        if not all((Path(python)/'Lib/site-packages'/name).is_dir() for name in ('numpy', 'sherpa_onnx')):
            raise ValueError('同传运行库缺少 NumPy 或 sherpa-onnx，请检查模型保存目录。')
    elif not python or not Path(python).is_file():
        raise ValueError('请选择已准备的 Python 运行环境。')
    if mode != 'original':
        translation_files(model, translation)


def _recognize(job, work, model, python, audio, result, worker, language, publish):
    libraries = Path(python)/'Lib/site-packages' if Path(python).is_dir() else None
    if libraries and getattr(sys, 'frozen', False):
        return transcribe(audio, Path(model), language=language, libraries=libraries,
                          checkpoint=lambda: check_cancel(job), publish=publish)
    worker = worker or Path(__file__).with_name('project_asr_worker.py')
    command = [sys.executable if libraries else str(python), '-B']
    if libraries:
        command.append('-I')
    command.extend([str(worker), str(model), str(audio), str(result)])
    command.extend([str(libraries) if libraries else '', language])
    partial = result.with_suffix('.jsonl')
    offset = 0

    def read_updates():
        nonlocal offset
        if not partial.is_file():
            return
        with partial.open('rb') as stream:
            stream.seek(offset)
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                publish(json.loads(line))
                offset = stream.tell()

    run_process(job, command, work, on_poll=read_updates if publish else None)
    if publish:
        read_updates()
    payload = json.loads(result.read_text(encoding='utf-8'))
    if payload.get('error'):
        raise RuntimeError(payload['error'])
    return payload['cues']


def transcribe_project(job, ffmpeg, data, work, model, python, *, worker=None, mode='original', target='zh',
                       language='', translation=None, publish=None, speech_api=None, translation_api=None):
    if mode not in ('original', 'translated', 'bilingual'):
        raise ValueError('请选择字幕输出方式。')
    if speech_api:
        subtitle_api.endpoint(speech_api)
    else:
        validate_runtime(model, python)
    if mode != 'original':
        if translation_api:
            subtitle_api.endpoint(translation_api)
        else:
            translation_files(model, translation)
    if language not in LANGUAGES:
        raise ValueError('请选择支持的原声语言。')
    if mode != 'original' and target not in TARGETS:
        raise ValueError('请选择目标字幕语言。')
    check_cancel(job)
    span = duration(data)
    work = Path(work).resolve()

    def normalized(row):
        start, end, text = row['start'], row['end'], row['text'].strip()
        if math.isfinite(start) and math.isfinite(end) and 0 <= start < min(span, end) and text:
            return dict(start=start, end=min(span, end), text=text)

    def report(row):
        if cue := normalized(row):
            publish(cue)

    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='project-asr-', dir=work) as folder:
        audio, result = Path(folder)/'audio.pcm', Path(folder)/'result.json'
        job.message = '导出工程音轨用于识别…'
        run_process(job, audio_command(ffmpeg, data, 0, transcription_target=audio), work)
        job.progress = .25
        if speech_api:
            job.message = '正在通过 API 识别字幕…'
            rows = subtitle_api.recognize(job, audio, speech_api, language, report if publish else None)
        else:
            job.message = 'Qwen3-ASR 正在本地识别…'
            rows = _recognize(job, work, model, python, audio, result, worker, language, report if publish else None)
        check_cancel(job)
        cues = [cue for row in rows if (cue := normalized(row))]
    if mode != 'original' and cues:
        job.progress = .6
        cues = translate_cues(job, cues, model, mode, target, translation, publish=publish, api=translation_api)
    return {'cues': cues, 'message': f'识别到 {len(cues)} 条字幕'}


class RecognitionSetup(QDialog):
    def __init__(self, parent, model, python, *, mode='original', shared=None):
        super().__init__(parent)
        self.setWindowTitle('同传模型设置')
        self.mode = mode
        self.shared = shared
        self.resize(520, 300)
        box = QVBoxLayout(self)
        hint = HintLabel('默认跟随实时翻译的本地模型。手动选择其他目录后，仅对剪辑工程生效。'
                         if shared else '在实时翻译插件中准备并保存本地模型，或手动选择包含 runtime 和识别模型的目录。')
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.picker = None
        if shared:
            follow = ActionButton('使用同传当前配置')
            follow.clicked.connect(lambda: self.select_paths(*shared[:2]))
            box.addWidget(follow)
        self.connect_button = ActionButton('选择同传目录')
        self.connect_button.clicked.connect(lambda: self.choose_path(None, True))
        box.addWidget(self.connect_button)
        self.choice = SelectControl()
        self.choice.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.choice.setAccessibleName('识别模型')
        box.addWidget(self.choice)
        self.choice.activated.connect(lambda: self.model.setText(self.choice.currentData()))
        self.details = QWidget()
        paths = QVBoxLayout(self.details)
        paths.setContentsMargins(0, 0, 0, 0)
        self.model = self.path_row(paths, 'Qwen3-ASR 模型目录', model, directory=True)
        default_python = sys.executable if not getattr(sys, 'frozen', False) else ''
        self.python = self.path_row(paths, 'Python 运行环境', python or default_python)
        advanced = ActionButton('模型路径与运行环境')
        advanced.setCheckable(True)
        advanced.toggled.connect(self.details.setVisible)
        box.addWidget(advanced)
        box.addWidget(self.details)
        self.details.hide()
        advanced.setChecked(bool(model and not Path(python).is_dir()))
        if model:
            self.populate_choices(model, python)
        else:
            self.choice.hide()
        self.error = HintLabel('')
        self.error.setWordWrap(True)
        box.addWidget(self.error)
        self.model.textChanged.connect(self.show_status)
        self.python.textChanged.connect(self.show_status)
        self.model.textEdited.connect(self.choice.hide)
        self.python.textEdited.connect(self.choice.hide)
        self.show_status()
        row = QHBoxLayout()
        row.addStretch()
        cancel = ActionButton('取消')
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        save = ActionButton('保存')
        save.setObjectName('PrimaryButton')
        save.clicked.connect(self.save)
        row.addWidget(save)
        box.addLayout(row)

    def path_row(self, box, label, value, *, directory=False):
        field = QLineEdit(value)
        field.setAccessibleName(label)
        field.setPlaceholderText(label)
        browse = ActionButton('浏览…')
        browse.setAccessibleName('浏览 ' + label)
        browse.clicked.connect(lambda: self.choose_path(field, directory))
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(browse)
        box.addWidget(HintLabel(label))
        box.addLayout(row)
        return field

    def choose_path(self, field, directory):
        if self.picker is not None:
            self.picker.raise_()
            return
        picker = QFileDialog(self)
        picker.setOption(QFileDialog.DontUseNativeDialog)
        current = field.text().strip() if field is not None else ''
        if field is None and self.model.text().strip():
            current = str(Path(self.model.text().strip()).parent)
        if directory:
            picker.setWindowTitle('选择同传的模型保存目录' if field is None else '选择 Qwen3-ASR 模型目录')
            picker.setOption(QFileDialog.ShowDirsOnly)
            picker.setFileMode(QFileDialog.Directory)
            if current:
                picker.setDirectory(current)
        else:
            picker.setWindowTitle('选择实时翻译准备的 Python')
            picker.setFileMode(QFileDialog.ExistingFile)
            picker.setNameFilter('Python (python.exe pythonw.exe)')
            if current:
                picker.selectFile(current)
        picker.setAttribute(Qt.WA_DeleteOnClose)
        picker.fileSelected.connect(self.select_root if field is None else field.setText)
        if field is not None:
            picker.fileSelected.connect(self.choice.hide)
        picker.finished.connect(self.picker_finished)
        self.picker = picker
        picker.open()

    def picker_finished(self):
        self.picker = None

    def select_root(self, directory):
        try:
            model, python = live_translate_paths(directory)
        except ValueError as error:
            self.error.setText(str(error))
            return
        self.select_paths(model, python)

    def select_paths(self, model, python):
        self.model.setText(model)
        self.python.setText(python)
        self.populate_choices(model, python)
        self.show_status()

    def populate_choices(self, model, python):
        self.choice.clear()
        for candidate, runtime in available_models(Path(model).parent):
            if Path(runtime) == Path(python):
                self.choice.addItem(Path(candidate).name, candidate)
        index = self.choice.findData(model)
        self.choice.setCurrentIndex(index)
        self.choice.setVisible(index >= 0)

    def show_status(self):
        if not self.model.text().strip():
            self.error.setText('尚未连接识别模型。')
            return
        try:
            validate_runtime(*self.paths())
        except ValueError as error:
            self.error.setText(str(error))
            return
        try:
            _, weights = translation_files(self.paths()[0], self.shared_translation())
        except ValueError:
            self.error.setText('识别 · 已就绪\n翻译 · 未找到本地翻译模型或运行程序，可使用原文模式')
        else:
            self.error.setText(f'识别 · 已就绪\n翻译 · {weights.name}')

    def shared_translation(self):
        if self.shared and self.paths() == self.shared[:2]:
            return self.shared[2]

    def paths(self):
        return self.model.text().strip(), self.python.text().strip()

    def save(self):
        try:
            validate_runtime(*self.paths(), mode=self.mode, translation=self.shared_translation())
        except ValueError as error:
            self.error.setText(str(error))
        else:
            self.accept()
