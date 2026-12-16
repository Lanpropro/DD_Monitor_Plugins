"""Driver instruments for historical OpenF1 car data."""
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout,
)


class TelemetryPane(QFrame):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        title = QLabel('车手遥测')
        title.setObjectName('SettingsTitle')
        header.addWidget(title, 1)
        self.driver = QComboBox()
        self.driver.setAccessibleName('遥测车手')
        self.driver.setPlaceholderText('选择车手')
        self.driver.setEnabled(False)
        header.addWidget(self.driver)
        layout.addLayout(header)

        instruments = QGridLayout()
        pedals = QGridLayout()
        layout.addLayout(instruments)
        layout.addLayout(pedals)
        self.values = {}
        self.meters = {}
        metrics = (('speed', '车速 km/h'), ('n_gear', '挡位'), ('rpm', '转速 rpm'),
                   ('throttle', '油门'), ('brake', '刹车'))
        for index, (field, caption) in enumerate(metrics):
            pedal = field in ('throttle', 'brake')
            grid = pedals if pedal else instruments
            col = index % 3
            heading = QLabel(caption)
            heading.setStyleSheet('color: palette(placeholder-text);')
            grid.addWidget(heading, 0, col)
            value = QLabel('—')
            value.setStyleSheet('font-size: 14px; font-weight: bold;' if pedal else
                                'font-size: 23px; font-weight: bold;')
            value.setTextFormat(Qt.PlainText)
            grid.addWidget(value, 1, col)
            grid.setColumnStretch(col, 1)
            self.values[field] = value
            if pedal:
                meter = QProgressBar()
                meter.setTextVisible(False)
                meter.setFixedHeight(4)
                meter.setAccessibleName(caption)
                color = '#3bb993' if field == 'throttle' else '#ef6572'
                meter.setStyleSheet('QProgressBar {background: palette(mid); border: 0; border-radius: 2px;}'
                                    f'QProgressBar::chunk {{background: {color}; border-radius: 2px;}}')
                grid.addWidget(meter, 2, col)
                self.meters[field] = meter

    def set_history(self, history):
        self.driver.clear()
        self.driver.setPlaceholderText('选择车手' if history.telemetry else '无遥测数据')
        for number in sorted(history.telemetry):
            self.driver.addItem(f'{history.drivers[number]} · {number}', number)
        if self.driver.count():
            self.driver.setCurrentIndex(0)
        self.driver.setEnabled(bool(self.driver.count()))

    def render(self, sample):
        for field, label in self.values.items():
            value = sample.get(field) if sample else None
            text = '—'
            if isinstance(value, (int, float)) and isfinite(value):
                if field == 'brake':
                    text = {0: '松开', 100: '踩下'}.get(value, '—')
                elif field == 'throttle':
                    text = f'{value}%' if 0 <= value <= 100 else '—'
                elif field == 'n_gear' and value == 0:
                    text = 'N'
                else:
                    text = str(value)
            if label.text() != text:
                label.setText(text)
            if field in self.meters:
                meter = self.meters[field]
                if text == '—':
                    meter.reset()
                else:
                    meter.setValue(int(value))
