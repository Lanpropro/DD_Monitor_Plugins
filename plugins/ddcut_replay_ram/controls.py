"""Controls for the selected wall tile and the replay duration."""
from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .budget import DURATIONS, MAX_MINUTES, RESERVE_BYTES, estimate
from .timeline import ReplayTimeline


def clock(seconds):
    minutes, remainder = divmod(max(0, int(seconds)), 60)
    return f'{minutes:02d}:{remainder:02d}'


class ReplayControls(QWidget):
    def __init__(self, session):
        super().__init__()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(12, 4, 10, 4)
        bar.setSpacing(6)
        self.timeline = ReplayTimeline(self)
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
        self.save = QPushButton('保存', self)
        self.save.setObjectName('TileCtrl')
        self.save.setMinimumWidth(56)
        self.save.setToolTip('把已缓存的回放保存到录像目录')
        self.save.setDisabled(True)
        bar.addWidget(self.timeline, 1)
        bar.addWidget(self.time)
        bar.addWidget(self.live)
        bar.addWidget(self.save)
        self.timeline.sliderMoved.connect(session.drag)
        self.timeline.sliderReleased.connect(lambda: session.seek(self.timeline.sliderPosition()))
        self.timeline.valueChanged.connect(self._keyboard_seek)
        self._seek = session.seek
        self.live.clicked.connect(session.go_live)
        self.save.clicked.connect(session.save_replay)

    def _keyboard_seek(self, value):
        if not self.timeline.isSliderDown():
            self._seek(value)

    def set_save_state(self, saving):
        text = '保存中…' if saving else '保存'
        if self.save.text() != text:
            self.save.setText(text)
        self.save.setEnabled(not saving and self.timeline.isEnabled())

    def update_window(self, start, end, position, history, *, saving=False):
        slider = self.timeline
        self.live.setEnabled(history)
        slider.setEnabled(end > start)
        self.set_save_state(saving)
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
    duration_edited = Signal()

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
        self.options.addItem('自定义', -1)
        self.custom = QSpinBox(self)
        self.custom.setAccessibleName('自定义回放时长')
        self.custom.setRange(1, MAX_MINUTES)
        self.custom.setSuffix(' 分钟')
        self.custom.setKeyboardTracking(False)
        self.custom.setValue(20)
        self.memory = QLabel(self)
        self.memory.setWordWrap(True)
        self.memory.setAccessibleName('预估额外内存')
        row.addWidget(title)
        row.addWidget(self.options)
        row.addWidget(self.custom)
        row.addWidget(self.memory, 1)
        layout.addLayout(row)
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self._selection_count = None
        self.options.currentIndexChanged.connect(self._edited)
        self.custom.valueChanged.connect(self._edited)
        self.sync_duration(plugin.duration)

    def duration(self):
        selected = self.options.currentData()
        return self.custom.value() * 60 if selected == -1 else selected

    def _edited(self):
        self.refresh()
        self.duration_edited.emit()

    def sync_duration(self, duration):
        if self.duration() == duration:
            self.refresh()
            return
        with QSignalBlocker(self.options), QSignalBlocker(self.custom):
            index = self.options.findData(duration)
            if index < 0:
                self.custom.setValue(duration // 60)
                index = self.options.findData(-1)
            self.options.setCurrentIndex(index)
        self.refresh()

    def set_selection_count(self, count):
        self._selection_count = count
        self.refresh()

    def refresh(self):
        self.custom.setVisible(self.options.currentData() == -1)
        duration = self.duration()
        bitrate = self.plugin.rate
        count = self._selection_count
        if count is None:
            count = getattr(self.plugin, 'stream_count', 1)
        seconds, media = estimate(duration, bitrate, count)
        total = (media + RESERVE_BYTES) // 1_000_000
        total_text = (f'{total / 1000:.2f}'.rstrip('0').rstrip('.') + ' GB'
                      if total >= 1000 else f'{total} MB')
        self.memory.setText(f'预计约 {total_text}')
        rate_text = f'当前码率约 {bitrate / 1_000_000:.1f} Mbit/s' if bitrate else '暂按 6 Mbit/s 估算'
        limit = '内存不足时会缩短实际回放。' if duration else ''
        share = f'{count} 路时每路约 {clock(seconds)}' if count > 1 else f'单路约 {clock(seconds)}'
        self.detail.setText(f'{rate_text}，{share}。多路共享缓存预算，路数越多，每路可回看的时间越短。{limit}')


class DurationDialog(QDialog):
    def __init__(self, plugin, parent):
        super().__init__(parent)
        self.setWindowTitle('更好的即时回放')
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
