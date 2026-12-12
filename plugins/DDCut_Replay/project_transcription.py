"""Render the engineering audio mix and apply offline captions on its timeline."""
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QVBoxLayout
from ddm.ui import ActionButton, HintLabel

from .media import check_cancel, run_process
from .project import duration
from .project_asr_worker import REQUIRED, transcribe
from .project_audio import audio_command
from .project_translation import TARGETS, translate_cues, translation_files
from .subtitles import ASR_STYLE, anchor_cues


def live_translate_paths(root):
    root = Path(root)
    libraries = root / 'runtime'
    for name in ('qwen3-asr-1.7b-int8', 'qwen3-asr-0.6b-int8'):
        paths = str(root / name), str(libraries)
        try:
            validate_runtime(*paths)
        except ValueError:
            continue
        return paths
    raise ValueError('请选择同传的模型保存目录，需包含 runtime 和完整的 Qwen3-ASR 模型子目录。')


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


def validate_runtime(model, python, mode='original'):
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
        translation_files(model)


def _recognize(job, work, model, python, audio, result, worker):
    libraries = Path(python)/'Lib/site-packages' if Path(python).is_dir() else None
    if libraries and getattr(sys, 'frozen', False):
        return transcribe(audio, Path(model), libraries=libraries, checkpoint=lambda: check_cancel(job))
    worker = worker or Path(__file__).with_name('project_asr_worker.py')
    command = [sys.executable if libraries else str(python), '-B']
    if libraries:
        command.append('-I')
    command.extend([str(worker), str(model), str(audio), str(result)])
    if libraries:
        command.append(str(libraries))
    run_process(job, command, work)
    payload = json.loads(result.read_text(encoding='utf-8'))
    if payload.get('error'):
        raise RuntimeError(payload['error'])
    return payload['cues']


def transcribe_project(job, ffmpeg, data, work, model, python, *, worker=None, mode='original', target='zh'):
    validate_runtime(model, python, mode)
    if mode != 'original' and target not in TARGETS:
        raise ValueError('请选择目标字幕语言。')
    check_cancel(job)
    span = duration(data)
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='project-asr-', dir=work) as folder:
        audio, result = Path(folder)/'audio.wav', Path(folder)/'result.json'
        job.message = '导出工程音轨用于识别…'
        run_process(job, audio_command(ffmpeg, data, 0, transcription_target=audio), work)
        job.progress = .25
        job.message = 'Qwen3-ASR 正在本地识别…'
        rows = _recognize(job, work, model, python, audio, result, worker)
        check_cancel(job)
        cues = []
        for row in rows:
            start, end, text = row['start'], row['end'], row['text'].strip()
            if math.isfinite(start) and math.isfinite(end) and 0 <= start < min(span, end) and text:
                cues.append(dict(start=start, end=min(span, end), text=text))
    if mode != 'original' and cues:
        job.progress = .6
        cues = translate_cues(job, cues, model, mode, target)
    return {'cues': cues, 'message': f'识别到 {len(cues)} 条字幕'}


def apply_transcript(data, cues):
    manual = [cue for cue in data.get('subtitles', []) if cue.get('origin') != 'auto']
    rows = [dict(cue, origin='auto') for cue in anchor_cues(data, cues)
            if not any(cue['start'] < other['end'] and cue['end'] > other['start'] for other in manual)]
    if rows and not data.get('subtitle_style'):
        if manual:
            for row in rows:
                row['style'] = dict(ASR_STYLE)
        else:
            data['subtitle_style'] = dict(ASR_STYLE)
    data['subtitles'] = manual + rows
    return len(rows)


class RecognitionSetup(QDialog):
    def __init__(self, parent, model, python, *, mode='original'):
        super().__init__(parent)
        self.setWindowTitle('自动字幕设置')
        self.mode = mode
        self.resize(520, 300)
        box = QVBoxLayout(self)
        hint = HintLabel('选择实时翻译插件的模型保存目录，即可复用本机识别和翻译模型，无需重复下载。')
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.picker = None
        self.connect_button = ActionButton('选择同传目录')
        self.connect_button.clicked.connect(lambda: self.choose_path(None, True))
        box.addWidget(self.connect_button)
        self.model = self.path_row(box, 'Qwen3-ASR 模型目录', model, directory=True)
        default_python = sys.executable if not getattr(sys, 'frozen', False) else ''
        self.python = self.path_row(box, 'Python 运行环境', python or default_python)
        self.error = HintLabel('')
        self.error.setWordWrap(True)
        box.addWidget(self.error)
        self.model.textChanged.connect(self.show_status)
        self.python.textChanged.connect(self.show_status)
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
        self.model.setText(model)
        self.python.setText(python)
        self.show_status()

    def show_status(self):
        if not self.model.text().strip():
            self.error.setText('也可以单独选择识别模型与 Python 运行环境。')
            return
        try:
            validate_runtime(*self.paths())
        except ValueError as error:
            self.error.setText(str(error))
            return
        try:
            _, weights = translation_files(self.paths()[0])
        except ValueError:
            self.error.setText('已找到识别文件 · 未找到本地翻译模型')
        else:
            self.error.setText(f'已找到识别文件 · 本地翻译 {weights.name}')

    def paths(self):
        return self.model.text().strip(), self.python.text().strip()

    def save(self):
        try:
            validate_runtime(*self.paths(), mode=self.mode)
        except ValueError as error:
            self.error.setText(str(error))
        else:
            self.accept()
