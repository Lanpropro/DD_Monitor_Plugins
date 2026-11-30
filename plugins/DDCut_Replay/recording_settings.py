"""DDCut recording preferences for the plugin settings window."""
from pathlib import Path
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QFileDialog, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget
from ddm.ui import SelectControl
from shiboken6 import isValid

from .settings_groups import SettingsStepper, settings_row, settings_toggle


MODES = [('仅本体：完整录像与即时回放', 'original'),
         ('仅切片：边录边看与制作切片', 'clip'),
         ('同时录制：本体录像与切片归档', 'both')]


def mode_combo():
    combo = SelectControl()
    for label, value in MODES:
        combo.addItem(label, value)
        combo.setItemData(combo.count()-1, label, Qt.ToolTipRole)
    combo.setAccessibleName('格子录制按钮的录制方式')
    return combo


def scan_recording_directories(job, directories):
    from .media import scan_directory, check_cancel
    rows = {}
    for directory in directories:
        check_cancel(job)
        for row in scan_directory(job, directory):
            rows[row['path']] = row
    return list(rows.values())


class RecordingOptions(QWidget):
    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.native_cards = []
        self.setObjectName('replayRecordingOptions')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mode = mode_combo()
        self.mode.setObjectName('replayRecordingMode')
        self.directory = QLineEdit()
        self.directory.setPlaceholderText('留空沿用本体保存目录')
        self.browse_button = QPushButton('浏览…', objectName='IconButton')
        self.browse_button.clicked.connect(self.browse)
        self.segment = QSpinBox()
        self.segment.setRange(1, 10)
        self.segment.setSuffix(' 秒')
        self.segment_stepper = SettingsStepper(self.segment)
        create = getattr(owner.context, 'create_recording_preferences_editor', None)
        self.editor = create(self) if create is not None else None
        self.takeover = settings_toggle('接管本体录制设置', owner.takes_over_recording_settings())
        self.takeover.setEnabled(self.editor is not None)
        self.danmaku = settings_toggle('采集弹幕', True)
        self.live_markers = settings_toggle('直播控制栏标记', owner.live_markers_enabled())
        from .recording_settings_view import build_recording_view
        self.page, self.sections = build_recording_view(
            self, self.editor.recording_controls() if self.editor is not None else None)
        self.select_section(0)
        if self.editor is not None:
            self.editor.use_recording_view(self.page)
        layout.addWidget(self.editor if self.editor is not None else self.page, 1)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setObjectName('SettingsHint')
        layout.addWidget(self.description)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName('SettingsHint')
        layout.addWidget(self.status)
        self.status.hide()
        self.sync()
        self.mode.currentIndexChanged.connect(self.apply_mode)
        self.directory.editingFinished.connect(self.apply_options)
        self.segment_stepper.edited.connect(self.apply_options)
        self.danmaku.toggled.connect(self.apply_options)
        self.live_markers.toggled.connect(self.apply_live_markers)
        self.takeover.toggled.connect(self.apply_takeover)
        if self.editor is not None:
            self.editor.save_error.connect(self.show_error)

    def select_section(self, index):
        self.page.title.setText(('本体录制', '切片录制')[index])
        for position, section in enumerate(self.sections):
            section.setVisible(index == position)
        self.page.verticalScrollBar().setValue(0)

    def add_takeover_row(self, layout):
        hint = ('开启后由插件选择录制方式。关闭后，新录制使用本体设置。' if self.editor is not None
                else '更新本体后可在插件里调整原版录制和即时回放参数。')
        settings_row(layout, '接管本体录制设置', hint, self.takeover)

    def apply_takeover(self, enabled):
        if self.editor is None:
            return
        if enabled or self.flush():
            try:
                self.owner.set_recording_settings_takeover(enabled)
            except (OSError, RuntimeError) as error:
                self.show_error(str(error))
            else:
                self.editor.refresh()
                self.show_error('')
        self.sync()

    def flush(self):
        return self.editor is None or self.editor.flush()

    def show_error(self, message):
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def sync(self):
        if not isValid(self) or self.owner is None:
            return
        options = self.owner.clip_options()
        self.segment_stepper.load_value(options.get('segment_seconds', 2))
        for widget, value, setter in [(self.mode, self.mode.findData(self.owner.capture_mode), 'setCurrentIndex'),
                (self.directory, options.get('directory', ''), 'setText'),
                (self.danmaku, options.get('danmaku', True), 'setChecked'),
                (self.live_markers, self.owner.live_markers_enabled(), 'setChecked')]:
            previous = widget.blockSignals(True)
            getattr(widget, setter)(value)
            widget.blockSignals(previous)
        can_select = self.owner.allows_capture_mode_selection()
        self.mode.setEnabled(can_select)
        self.live_markers.setEnabled(self.owner.live_marker_controls is not None)
        descriptions = {'original': '当前仅本体录制：选择仅切片或同时录制后，切片设置生效。',
                        'clip': '当前仅切片录制：格子按钮只保存切片归档，本体录像与即时回放不运行。',
                        'both': '当前同时录制：格子按钮保存本体录像与切片归档，本体即时回放可用。'}
        self.description.setText(descriptions[self.owner.capture_mode] if can_select else
                                 '新录制使用「本体设置 → 录制」中的格式、保存目录和编码。')
        managed = self.owner.takes_over_recording_settings()
        with QSignalBlocker(self.takeover):
            self.takeover.setChecked(managed)
        for card in self.native_cards:
            card.setEnabled(managed)

    def apply_mode(self):
        self.apply_change(lambda: self.owner.set_capture_mode(self.mode.currentData()))

    def apply_options(self):
        text = self.directory.text().strip()
        options = dict(directory=str(Path(text).expanduser().resolve()) if text else '',
            segment_seconds=self.segment.value(), danmaku=self.danmaku.isChecked())
        self.apply_change(lambda: self.owner.set_clip_options(options))

    def apply_live_markers(self, enabled):
        try:
            self.owner.set_live_markers_enabled(enabled)
        except OSError as error:
            self.sync()
            self.show_error(str(error))
        else:
            self.show_error('')

    def apply_change(self, callback):
        try:
            callback()
        except (RuntimeError, ValueError, OSError) as error:
            self.status.setText(str(error))
            self.sync()
        else:
            self.status.setText('已保存，下一次开始录制时使用这些设置。')
        self.status.show()

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, '选择切片保存目录', self.directory.text())
        if folder:
            self.directory.setText(folder)
            self.apply_options()

    def detach(self):
        if isValid(self):
            self.setEnabled(False)
            self.status.setText('插件已卸载，重新装载后可调整。')
            self.status.show()
        self.owner = None
