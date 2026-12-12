"""Modeless task progress above native video, without changing pane geometry."""
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout)
from ddm import theme
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton, ElidedLabel, SegmentedControl

from .media import ACTIVE
from .workspace_shortcuts import ShortcutIcon


KINDS = {'export': '视频导出', 'cover_export': '封面导出', 'cover_frame': '封面取帧',
         'project_import': '读取素材', 'import': '素材预览', 'project_waveform': '音频波形',
         'project_transcription': '识别字幕', 'project_source': '新建工程', 'scan': '素材扫描',
         'snapshot': '回看副本', 'library_delete': '管理素材', 'rtmp_cover': '输入封面'}


class TaskRow(QFrame):
    def __init__(self, panel, job):
        super().__init__(objectName='ddJob')
        self.panel, self.job = panel, job
        self.signature = None
        box = QHBoxLayout(self)
        box.setContentsMargins(7, 5, 7, 5)
        box.setSpacing(7)
        box.addWidget(ShortcutIcon('cut' if job.kind == 'export' else 'play', surface=False))
        info = QVBoxLayout()
        info.setSpacing(2)
        self.title = ElidedLabel(job.title)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setObjectName('ddJobTitle')
        self.title.setMinimumWidth(0)
        info.addWidget(self.title)
        label = KINDS.get(job.kind, '后台任务')
        info.addWidget(QLabel(label, objectName='SettingsHint'))
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        info.addWidget(self.progress)
        box.addLayout(info, 1)
        self.state = QLabel(objectName='ddJobStatus')
        box.addWidget(self.state)
        self.action = NavigationButton('任务操作', 'close')
        self.action.setFixedSize(28, 28)
        self.action.clicked.connect(self.activate)
        box.addWidget(self.action)

    def sync(self, status, details):
        job = self.job
        signature = job.state, status, job.output, details, theme.mode()
        if signature == self.signature:
            return
        self.signature = signature
        self.setToolTip(job.title + ('\n' + details if details else ''))
        self.progress.setVisible(job.state in ACTIVE and job.kind == 'export')
        self.progress.setValue(round(job.progress * 100))
        self.state.setText(status)
        self.update_color()
        action = None
        if job.state in ('queued', 'running'):
            action = 'close', '取消任务'
        elif job.state == 'done' and job.output:
            action = 'open_folder', '打开成品所在位置'
        elif job.state in ('failed', 'cancelled') and job.retry and not job.result:
            action = 'reset', '重试导出'
        self.action.setVisible(bool(action))
        if action:
            self.action.kind, name = action
            self.action.setAccessibleName(name)
            self.action.setToolTip(name)
            self.action.update()

    def update_color(self):
        state = self.job.state
        color = theme.SUCCESS if state == 'done' else theme.ERROR if state == 'failed' else (
            theme.ACCENT if state in ACTIVE else theme.TEXT3)
        self.state.setStyleSheet('color: ' + color)

    def activate(self):
        job, view = self.job, self.panel.view
        if job.state in ('queued', 'running'):
            view.hub.cancel(job)
        elif job.state == 'done' and job.output:
            if Path(job.output).is_file():
                self.panel.hide()
                view.open_folder(job.output)
            else:
                view.report('成品已移动或删除')
        elif job.retry and job.state in ('failed', 'cancelled'):
            if view.guard(lambda: view.hub.retry_export(job)):
                self.panel.filter.setValue('all')
        view.refresh_tasks()


class TaskPanel(QFrame):
    closed = Signal()

    def __init__(self, view):
        super().__init__(view, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.view = view
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAccessibleName('后台任务')
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName='ddTasks')
        layout.addWidget(frame)
        box = QVBoxLayout(frame)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(QLabel('后台任务', objectName='replayPanelHeading'), 1)
        close = NavigationButton('关闭后台任务', 'close')
        close.setFixedSize(28, 28)
        close.clicked.connect(self.hide)
        header.addWidget(close)
        box.addLayout(header)
        self.filter = SegmentedControl([('all', '全部'), ('active', '进行中'), ('done', '已完成'),
                                        ('stopped', '未完成')], 'all')
        self.filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.filter.setToolTip('未完成包含失败、已取消和已中断的任务')
        self.filter.valueChanged.connect(self.apply_filter)
        box.addWidget(self.filter)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setMinimumHeight(66)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for column in range(1, 4):
            self.tree.hideColumn(column)
        box.addWidget(self.tree, 1)
        self.empty = QLabel('暂无任务', objectName='SettingsHint', alignment=Qt.AlignCenter)
        box.addWidget(self.empty, 1)
        row = QHBoxLayout()
        self.count = QLabel(objectName='SettingsHint')
        row.addWidget(self.count, 1)
        self.cancel = ActionButton('取消任务')
        self.cancel.clicked.connect(view.cancel_task)
        row.addWidget(self.cancel)
        self.open_result = ActionButton('打开成品所在位置')
        self.open_result.clicked.connect(view.open_result)
        row.addWidget(self.open_result)
        self.clear = ActionButton('清除已完成')
        self.clear.clicked.connect(self.clear_completed)
        row.addWidget(self.clear)
        box.addLayout(row)
        self.tree.itemSelectionChanged.connect(view.sync_task_actions)
        self.apply_theme()
        theme.signals().changed.connect(self.apply_theme)

    def apply_theme(self):
        bg = theme.CONTENT if theme.is_light() else '#292d34'
        card = theme.BG if theme.is_light() else '#22262c'
        for _, row in self.rows.values():
            row.update_color()
        self.setStyleSheet(f"""
            QFrame#ddTasks {{background:{bg};border:1px solid {theme.BORDER_STRONG};border-radius:12px;}}
            #ddTasks QTreeWidget, #ddTasks QTreeWidget::item {{background:transparent;border:0;padding:0;outline:none;}}
            #ddTasks #ddJob {{background:{card};border:1px solid {theme.BORDER};border-radius:8px;margin-bottom:5px;}}
            #ddTasks #ddJobTitle {{font-size:14px;font-weight:600;color:{theme.TEXT1};}}
            #ddTasks #ddJobStatus {{font-size:12px;}}
            #ddTasks QProgressBar {{background:{theme.CONTENT_HOVER};border:none;border-radius:2px;}}
            #ddTasks QProgressBar::chunk {{background:{theme.ACCENT};border-radius:2px;}}
            #ddTasks QPushButton#IconButton {{font-size:12px;border-radius:6px;padding:4px 7px;}}
        """)

    def sync(self, jobs, states):
        visible = [job for job in jobs if not job.dismissed]
        ids = {job.id for job in visible}
        for key in self.rows.keys() - ids:
            item, _ = self.rows.pop(key)
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
        for job in visible:
            if job.id not in self.rows:
                item = QTreeWidgetItem()
                item.setSizeHint(0, QSize(0, 74))
                item.setData(0, Qt.UserRole, job.id)
                self.tree.insertTopLevelItem(0, item)
                row = TaskRow(self, job)
                self.tree.setItemWidget(item, 0, row)
                self.rows[job.id] = item, row
            item, row = self.rows[job.id]
            status = (f'{int(job.progress*100)}%' if job.kind == 'export' and job.state == 'running'
                      else states.get(job.state, job.state))
            outputs = job.result.get('outputs', [job.result]) if isinstance(job.result, dict) else []
            encoders = sorted({entry['encoder'] for entry in outputs if entry.get('encoder')})
            details = job.message + ('\n编码器：' + ', '.join(encoders) if encoders else '')
            item.setData(0, Qt.AccessibleTextRole, job.title + ' · ' + status)
            item.setToolTip(3, details)
            row.sync(status, details)
        self.apply_filter()

    def apply_filter(self, *_):
        category = self.filter.value()
        count = 0
        for item, row in self.rows.values():
            state = row.job.state
            group = 'active' if state in ACTIVE else 'done' if state == 'done' else 'stopped'
            show = category in ('all', group)
            if not show and item.isSelected():
                item.setSelected(False)
            item.setHidden(not show)
            count += show
        self.tree.setVisible(bool(count))
        self.empty.setVisible(not count)
        self.count.setText(f'共 {count} 项')
        self.clear.setEnabled(any(r.job.state == 'done' for _, r in self.rows.values()))
        self.resize(404, min(540, 154 + 74*max(1, count), max(200, self.view.height()-92)))
        self.view.sync_task_actions()

    def clear_completed(self):
        for _, row in self.rows.values():
            if row.job.state == 'done':
                row.job.dismissed = True
        self.view.guard(self.view.hub.save)
        self.view.refresh_tasks()

    def present(self, anchor):
        self.apply_filter()
        rect = self.view.rect()
        origin = self.view.mapToGlobal(QPoint())
        y = anchor.mapToGlobal(QPoint(0, anchor.height()+6)).y() if anchor else origin.y()+48
        bounds = self.view.screen().availableGeometry()
        x = min(origin.x()+rect.width()-self.width()-12, bounds.right()-self.width())
        self.move(max(bounds.left(), x), max(bounds.top(), min(y, bounds.bottom()-self.height())))
        self.show()
        self.setFocus()

    def mousePressEvent(self, event):
        if not self.rect().contains(event.position().toPoint()):
            for button in self.view.task_buttons:
                if button.isVisible() and button.rect().contains(button.mapFromGlobal(event.globalPosition().toPoint())):
                    self.setAttribute(Qt.WA_NoMouseReplay)
                    break
        super().mousePressEvent(event)

    def hideEvent(self, event):
        self.closed.emit()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)
