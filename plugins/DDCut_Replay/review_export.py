"""Cut export options shown on demand, using the host's standard dialog controls."""
from PySide6.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from ddm.ui import SelectControl, ActionButton, HintLabel, TitleLabel

from .encoding_widgets import EncodingOptions


class ReviewExport(QDialog):
    def __init__(self, parent):
        super().__init__(parent, objectName='replayCutExport')
        self.setWindowTitle('生成切片')
        self.setMinimumWidth(480)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addWidget(TitleLabel('生成切片'))
        self.title = HintLabel()
        box.addWidget(self.title)
        form = QFormLayout()
        self.scope = SelectControl()
        self.scope.setAccessibleName('导出范围')
        for label, key in (('当前选区', 'current'), ('启用选区：每段单独导出', 'separate'),
                           ('启用选区：按顺序拼接', 'merge'), ('整段范围', 'full')):
            self.scope.addItem(label, key)
        form.addRow('导出范围', self.scope)
        self.summary = HintLabel()
        self.summary.setWordWrap(True)
        form.addRow('', self.summary)
        self.mode = SelectControl()
        self.mode.setAccessibleName('封装与编码')
        self.mode.addItem('快速复制 · 保留原编码', 'copy')
        self.mode.addItem('精确切片 · 重编码 MP4', 'precise')
        form.addRow('封装与编码', self.mode)
        self.filename = QLineEdit()
        self.filename.setPlaceholderText('成品文件名')
        form.addRow('成品文件名', self.filename)
        self.burn = QCheckBox('将弹幕压入视频')
        self.burn.setToolTip('压制普通弹幕与醒目留言，同时保留独立弹幕文件。')
        form.addRow('', self.burn)
        box.addLayout(form)
        self.help = HintLabel()
        self.help.setWordWrap(True)
        box.addWidget(self.help)
        advanced = ActionButton('高级编码设置')
        advanced.setCheckable(True)
        box.addWidget(advanced)
        self.encoding = EncodingOptions()
        box.addWidget(self.encoding)
        self.encoding.hide()
        advanced.toggled.connect(self.encoding.setVisible)
        row = QHBoxLayout()
        row.addStretch()
        cancel = ActionButton('取消')
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.generate = ActionButton('生成切片')
        self.generate.setObjectName('PrimaryButton')
        self.generate.clicked.connect(self.accept)
        self.generate.setDefault(True)
        row.addWidget(self.generate)
        box.addLayout(row)
