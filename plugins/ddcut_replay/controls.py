"""Controls for the selected wall tile and the replay duration."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from .budget import DURATIONS, RESERVE_BYTES, estimate


def clock(seconds):
    minutes, remainder = divmod(max(0, int(seconds)), 60)
    return f'{minutes:02d}:{remainder:02d}'


class ReplayControls(QWidget):
    def __init__(self, plugin):
        super().__init__()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(12, 4, 10, 4)
        bar.setSpacing(6)
        self.timeline = QSlider(Qt.Horizontal, self)
        self.timeline.setAccessibleName('内存回放进度')
        self.timeline.setToolTip('拖动回看，松手后继续播放')
        self.timeline.setTracking(False)
        self.timeline.setDisabled(True)
        self.time = QLabel('缓存中', self)
        self.time.setObjectName('TileTitle')
        self.live = QPushButton('回直播', self)
        self.live.setObjectName('TileCtrl')
        self.live.setMinimumWidth(58)
        self.live.setAccessibleName('回到直播最新位置')
        self.live.setDisabled(True)
        bar.addWidget(self.timeline, 1)
        bar.addWidget(self.time)
        bar.addWidget(self.live)
        self.timeline.sliderMoved.connect(plugin.drag)
        self.timeline.sliderReleased.connect(lambda: plugin.seek(self.timeline.sliderPosition()))
        self.timeline.valueChanged.connect(self._keyboard_seek)
        self._seek = plugin.seek
        self.live.clicked.connect(plugin.go_live)

    def _keyboard_seek(self, value):
        if not self.timeline.isSliderDown():
            self._seek(value)

    def update_window(self, start, end, position, history):
        slider = self.timeline
        self.live.setEnabled(history)
        slider.setEnabled(end > start)
        if slider.isSliderDown():
            delay = max(0, end - slider.sliderPosition())
        else:
            with QSignalBlocker(slider):
                slider.setRange(start, end)
                slider.setValue(position if history else end)
            delay = max(0, end - slider.value())
        self.time.setText(f'−{clock(delay / 1000)}' if delay >= 1000 else
                          clock((end - start) / 1000) if end > start else '缓存中')


class DurationOptions(QWidget):
    def __init__(self, plugin, parent):
        super().__init__(parent)
        self.plugin = plugin
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        title = QLabel('回放时长', self)
        self.options = QComboBox(self)
        title.setBuddy(self.options)
        self.options.setAccessibleName('回放时长')
        self.options.addItem('自动（1 GB 预算）', 0)
        for duration in DURATIONS:
            self.options.addItem(f'{duration // 60} 分钟', duration)
        self.options.setCurrentIndex(self.options.findData(plugin.duration))
        self.memory = QLabel(self)
        self.memory.setWordWrap(True)
        self.memory.setAccessibleName('预估额外内存')
        row.addWidget(title)
        row.addWidget(self.options)
        row.addWidget(self.memory, 1)
        layout.addLayout(row)
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.options.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def duration(self):
        return self.options.currentData()

    def refresh(self):
        duration = self.duration()
        bitrate = self.plugin.rate
        seconds, media = estimate(duration, bitrate)
        total = (media + RESERVE_BYTES) // 1_000_000
        total_text = '1 GB' if total == 1000 else f'{total} MB'
        self.memory.setText(f'预计约 {total_text}')
        rate_text = f'当前码率约 {bitrate / 1_000_000:.1f} Mbit/s' if bitrate else '暂按 6 Mbit/s 估算'
        self.detail.setText(f'{rate_text}，约可回看 {clock(seconds)}。'
                            f'媒体缓存约 {media // 1_000_000} MB，其余为播放和临时缓冲预留。')


class DurationDialog(QDialog):
    def __init__(self, plugin, parent):
        super().__init__(parent)
        self.setWindowTitle('内存即时回放')
        self.setMinimumWidth(390)
        self.plugin = plugin
        layout = QVBoxLayout(self)
        self.duration_options = DurationOptions(plugin, self)
        layout.addWidget(self.duration_options)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel, parent=self)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def refresh(self):
        self.duration_options.refresh()

    def _save(self):
        self.plugin.set_duration(self.duration_options.duration())
        self.accept()
