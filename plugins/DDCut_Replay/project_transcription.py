"""Render the engineering audio mix and apply offline captions on its timeline."""
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QVBoxLayout
from ddm.ui import ActionButton, HintLabel

from .media import run_process
from .project import duration
from .project_asr_worker import REQUIRED
from .project_audio import audio_command
from .subtitles import anchor_cues


def validate_runtime(model, python):
    if not model or not all((Path(model)/file).is_file() for file in REQUIRED):
        raise ValueError('请选择包含 Qwen3-ASR 权重、tokenizer 和 silero_vad.onnx 的模型目录。')
    if not python or not Path(python).is_file():
        raise ValueError('请选择已准备的 Python 运行环境。')


def transcribe_project(job, ffmpeg, data, work, model, python, *, worker=None):
    validate_runtime(model, python)
    span = duration(data)
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='project-asr-', dir=work) as folder:
        audio, result = Path(folder)/'audio.wav', Path(folder)/'result.json'
        job.message = '导出工程音轨用于识别…'
        run_process(job, audio_command(ffmpeg, data, 0, transcription_target=audio), work)
        job.progress = .25
        job.message = 'Qwen3-ASR 正在本地识别…'
        worker = worker or Path(__file__).with_name('project_asr_worker.py')
        run_process(job, [python, '-B', str(worker), model, str(audio), str(result)], work)
        payload = json.loads(result.read_text(encoding='utf-8'))
        if payload.get('error'):
            raise RuntimeError(payload['error'])
        cues = []
        for row in payload['cues']:
            start, end, text = row['start'], row['end'], row['text'].strip()
            if math.isfinite(start) and math.isfinite(end) and 0 <= start < min(span, end) and text:
                cues.append(dict(start=start, end=min(span, end), text=text))
        return {'cues': cues, 'message': f'识别到 {len(cues)} 条字幕'}


def apply_transcript(data, cues):
    manual = [cue for cue in data.get('subtitles', []) if cue.get('origin') != 'auto']
    rows = [dict(cue, origin='auto') for cue in anchor_cues(data, cues)
            if not any(cue['start'] < other['end'] and cue['end'] > other['start'] for other in manual)]
    data['subtitles'] = manual + rows
    return len(rows)


class RecognitionSetup(QDialog):
    def __init__(self, parent, model, python):
        super().__init__(parent)
        self.setWindowTitle('自动字幕设置')
        self.resize(520, 230)
        box = QVBoxLayout(self)
        hint = HintLabel('可使用实时翻译准备的 Qwen3-ASR 模型和 Python。识别使用工程混音，在本机运行。')
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.picker = None
        self.model = self.path_row(box, 'Qwen3-ASR 模型目录', model, directory=True)
        default_python = sys.executable if not getattr(sys, 'frozen', False) else ''
        self.python = self.path_row(box, 'Python 运行环境', python or default_python)
        self.error = HintLabel('')
        self.error.setWordWrap(True)
        box.addWidget(self.error)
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
        current = field.text().strip()
        if directory:
            picker.setWindowTitle('选择 Qwen3-ASR 模型目录')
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
        picker.fileSelected.connect(field.setText)
        picker.finished.connect(self.picker_finished)
        self.picker = picker
        picker.open()

    def picker_finished(self):
        self.picker = None

    def paths(self):
        return self.model.text().strip(), self.python.text().strip()

    def save(self):
        try:
            validate_runtime(*self.paths())
        except ValueError as error:
            self.error.setText(str(error))
        else:
            self.accept()
