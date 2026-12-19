"""Library controls and background accounting; TaskHub owns persistent entries/jobs."""
from copy import deepcopy
from pathlib import Path
import time

from PySide6.QtCore import QDate, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDateEdit, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QScrollArea, QWidget)
from ddm.ui import SelectControl, ActionButton, AnimatedMenu, ElidedLabel

from .library_calendar import ArchiveDay
from .library_data import collect_stats, deletion_plan, delete_files, human_size, identity, on_date
from .media import ACTIVE, Job
from .timeline import timecode


class LibraryTools(QObject):
    def __init__(self, workspace, layout):
        super().__init__(workspace)
        self.view, self.hub = workspace, workspace.hub
        self.future, self.stats_job, self.stats, self.next_check = None, None, None, 0
        self.select_all_box = QCheckBox('全选')
        self.select_all_box.setToolTip('全选当前筛选结果 (Ctrl+A)')
        self.select_all_box.clicked.connect(self.toggle_all)
        self.visible_count = 0
        self.batch = QCheckBox('批量选择')
        self.batch.toggled.connect(self.batch_changed)
        self.sort = SelectControl()
        self.sort.setAccessibleName('录像排序')
        for title, key in [('最新录制', 'created_at'), ('标题', 'title'), ('时长', 'duration'), ('文件大小', 'size')]:
            self.sort.addItem(title, key)
        self.sort.currentIndexChanged.connect(workspace.refresh_library)
        self.date_filter = QCheckBox('按日期')
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat('yyyy-MM-dd')
        self.date.setMinimumWidth(140)
        self.date.setAccessibleName('录像日期')
        self.date.dateChanged.connect(self.date_changed)
        self.date_filter.toggled.connect(self.date_filter_changed)
        self.calendar_toggle = QCheckBox('录播日历')
        self.calendar_toggle.toggled.connect(self.toggle_calendar)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        workspace.filters.install_tools(workspace.library, self.sort)
        for widget in (self.select_all_box, self.batch, self.date_filter, self.date, self.calendar_toggle):
            row.addWidget(widget)
        row.addStretch()
        layout.insertWidget(0, self.bar)
        self.summary = ElidedLabel('空间统计尚未刷新')
        self.summary.setObjectName('SettingsHint')
        layout.insertWidget(1, self.summary)
        self.calendar = ArchiveDay()
        self.calendar.selected.connect(self.calendar_selected)
        self.calendar.rangeChanged.connect(workspace.filter_library)
        self.calendar_bar = QWidget()
        navigation = QHBoxLayout(self.calendar_bar)
        navigation.setContentsMargins(0, 0, 0, 0)
        for label, direction in [('上一时段', -1), ('下一时段', 1)]:
            button = QPushButton(label)
            button.setObjectName('IconButton')
            button.clicked.connect(lambda checked=False, step=direction: self.calendar.move(step))
            navigation.addWidget(button)
        self.span = SelectControl()
        for hours in (12, 24):
            self.span.addItem(f'{hours}小时', hours)
        self.span.setCurrentIndex(1)
        self.span.setAccessibleName('录播日历时间跨度')
        self.span.currentIndexChanged.connect(lambda: self.calendar.set_hours(self.span.currentData()))
        navigation.addWidget(self.span)
        self.calendar_range = QLabel()
        self.calendar_range.setObjectName('SettingsHint')
        navigation.addWidget(self.calendar_range, 1)
        self.calendar_bar.hide()
        layout.insertWidget(2, self.calendar_bar)
        self.calendar_scroll = QScrollArea()
        self.calendar_scroll.setWidgetResizable(True)
        self.calendar_scroll.setWidget(self.calendar)
        workspace.library_stack.addWidget(self.calendar_scroll)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.count = QLabel()
        self.count.setObjectName('SettingsHint')
        row.addWidget(self.count)
        self.forget_button = ActionButton('移除记录…')
        self.forget_button.setToolTip('仅从素材库移除，保留磁盘文件')
        self.forget_button.clicked.connect(lambda: self.remove(False))
        self.delete_button = ActionButton('删除文件…')
        self.delete_button.setToolTip('删除所选录像和关联文件 (Delete)')
        self.delete_button.clicked.connect(lambda: self.remove(True))
        row.addWidget(self.forget_button)
        row.addWidget(self.delete_button)
        workspace.library.installEventFilter(self)
        workspace.listing.installEventFilter(self)
        self.actions.hide()
        self.manage_button = ActionButton('管理录像')
        menu = AnimatedMenu(self.manage_button)
        self.add_manage_actions(menu)
        self.manage_button.setMenu(menu)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        workspace.library.itemSelectionChanged.connect(self.update_count)

    def selected(self):
        paths = {item.data(Qt.UserRole) for item in self.view.library.selectedItems() if not item.isHidden()}
        return [entry for entry in self.hub.entries if entry['path'] in paths]

    def add_manage_actions(self, menu):
        menu.addAction('从历史记录移除', lambda: self.remove(False))
        menu.addAction('删除文件…', lambda: self.remove(True))

    def batch_changed(self, checked):
        from PySide6.QtWidgets import QAbstractItemView
        self.view.library.setSelectionMode(QAbstractItemView.MultiSelection if checked else QAbstractItemView.SingleSelection)
        self.view.library.clearSelection()
        for index in range(self.view.library.count()):
            card = self.view.library.itemWidget(self.view.library.item(index))
            card.actions.setEnabled(not checked)
        self.actions.setVisible(checked)
        self.update_count()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress:
            if event.matches(QKeySequence.SelectAll):
                self.select_all()
                return True
            if watched is self.view.library and event.matches(QKeySequence.Delete):
                if not event.isAutoRepeat():
                    self.remove(True)
                return True
        return super().eventFilter(watched, event)

    def toggle_all(self, checked):
        if checked:
            self.select_all()
        else:
            self.clear()

    def select_all(self):
        if self.visible_count:
            self.batch.setChecked(True)
            self.view.library.selectAll()
            if self.view.library.isVisible():
                self.view.library.setFocus()

    def clear(self):
        self.view.library.clearSelection()

    def update_count(self):
        entries = self.selected()
        duration = sum(entry.get('duration') or 0 for entry in entries)
        self.count.setText(f'已选 {len(entries)} 项 · {timecode(duration)}')
        self.manage_button.setEnabled(bool(entries))
        self.select_all_box.setEnabled(self.visible_count > 0)
        self.select_all_box.setChecked(bool(entries) and len(entries) == self.visible_count)
        self.forget_button.setEnabled(bool(entries))
        self.delete_button.setEnabled(bool(entries))
        self.calendar.selected_paths = {entry['path'] for entry in entries}
        self.calendar.update()
        self.view.update_library_actions()

    def sorted_entries(self):
        key = self.sort.currentData()
        def value(entry):
            if key == 'title':
                return str((entry.get('room') or {}).get('title') or entry.get('title') or '').casefold()
            if key == 'size' and self.stats:
                return self.stats['entries'].get(identity(entry['path']), {}).get('bytes', 0)
            return entry.get(key) or 0
        return sorted(self.hub.entries, key=value, reverse=key != 'title')

    def matches(self, entry):
        if self.calendar_toggle.isChecked():
            return self.calendar.matches(entry)
        return not self.date_filter.isChecked() or on_date(entry, self.date.date().toPython())

    def date_changed(self):
        self.calendar.reset_date(self.date.date().toPython())
        self.view.filter_library()

    def date_filter_changed(self, checked):
        if not checked and self.calendar_toggle.isChecked():
            self.calendar_toggle.setChecked(False)
        self.view.filter_library()

    def toggle_calendar(self, checked):
        if checked:
            if not self.date_filter.isChecked():
                stamps = [entry.get('created_at') or 0 for entry in self.hub.entries]
                if any(stamps):
                    from datetime import datetime
                    self.date.setDate(QDate(datetime.fromtimestamp(max(stamps)).date()))
            self.date_filter.setChecked(True)
        self.view.filter_library()

    def refresh(self):
        kind = self.view.category.value()
        calendar = self.calendar_toggle.isChecked()
        self.date.setVisible(self.date_filter.isChecked())
        self.calendar_bar.setVisible(calendar)
        self.manage_button.setText('管理切片' if kind == 'clip' else '管理录像')
        begin, end = self.calendar.bounds()
        from datetime import datetime
        if calendar:
            self.date.blockSignals(True)
            self.date.setDate(QDate(datetime.fromtimestamp((begin + end) / 2).date()))
            self.date.blockSignals(False)
        self.calendar_range.setText(datetime.fromtimestamp(begin).strftime('%m-%d %H:%M') + ' — ' + datetime.fromtimestamp(end).strftime('%m-%d %H:%M'))
        self.actions.setVisible(self.batch.isChecked())
        paths = {self.view.library.item(i).data(Qt.UserRole) for i in range(self.view.library.count())
                 if not self.view.library.item(i).isHidden()}
        self.visible_count = len(paths)
        self.calendar.set_entries([entry for entry in self.hub.entries if entry['path'] in paths], self.date.date().toPython())
        self.update_count()

    def calendar_selected(self, path, activate):
        if activate and self.batch.isChecked():
            return
        grid = self.view.library
        for index in range(grid.count()):
            item = grid.item(index)
            if item.data(Qt.UserRole) == path:
                if self.batch.isChecked():
                    item.setSelected(not item.isSelected())
                    from PySide6.QtCore import QItemSelectionModel
                    grid.setCurrentItem(item, QItemSelectionModel.NoUpdate)
                else:
                    grid.setCurrentItem(item)
                grid.scrollToItem(item)
                if activate and not self.batch.isChecked():
                    self.view.open_selected()
                break

    def request_stats(self):
        if self.future is None:
            self.stats_job = Job('录像空间统计', 'library_stats')
            folder = self.view.service.options().get('directory', '')
            entries = deepcopy(self.hub.entries)
            sources = self.view.service.sources()
            self.source_counts = {state: sum(item['state'] == state for item in sources)
                                  for state in ('recording', 'buffering', 'reconnecting', 'stopping')}
            for source in sources:
                if source['state'] == 'buffering' and hasattr(self.view.service, 'live_recording'):
                    try:
                        entry = self.view.service.live_recording(source['source_id'], source['session_id'])
                        entries.append({**entry, '_buffer': True})
                    except RuntimeError:
                        pass
            self.future = self.hub.pool.submit(collect_stats, self.stats_job, entries, folder)
            self.next_check = time.monotonic() + 30

    def tick(self):
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                self.stats = future.result()
                self.view.home.set_stats(self.stats)
                parts = []
                for kind, label in [('recording', '录像/回放'), ('cache', '切片归档'), ('clip', '成品'), ('buffer', '即时缓存')]:
                    group = self.stats['categories'].get(kind, {})
                    parts.append(f"{label} {group.get('count', 0)}项 · {human_size(group.get('bytes', 0))} · {timecode(group.get('duration', 0))}"
                                 + (f"（{group['unknown']}项时长待探测）" if group.get('unknown') else ''))
                if self.stats['disk']:
                    parts.append('录制磁盘可用 ' + human_size(self.stats['disk']['free']))
                parts.append(f"录制 {self.source_counts['recording']} · 缓存 {self.source_counts['buffering']} · 重连/收尾 {self.source_counts['reconnecting'] + self.source_counts['stopping']}")
                missing = sum(row['missing'] for row in self.stats['entries'].values())
                if missing:
                    parts.append(f'{missing}项缺失或读取不完整')
                self.summary.setText('  |  '.join(parts))
                details = '已索引录像及插件即时缓存的实际文件和侧车大小，重复路径只计一次；时长不含未探测项。原版即时缓存未开放文件统计，不计入占用。'
                self.summary.setToolTip('\n'.join((*parts, '', details, *self.stats['errors'][:8])))
                for index in range(self.view.library.count()):
                    item = self.view.library.item(index)
                    info = self.stats['entries'].get(identity(item.data(Qt.UserRole)))
                    if info:
                        self.view.library.itemWidget(item).set_file_info(info)
                if self.sort.currentData() == 'size':
                    self.view.refresh_library()
            except Exception as error:
                self.summary.setText('空间统计失败：' + str(error))
        if self.view.isVisible() and time.monotonic() >= self.next_check and not self.hub.closed:
            self.request_stats()

    def remove(self, delete, *, entries=None):
        if entries is None:
            entries = self.selected()
        if not entries:
            return
        try:
            if any(job.state in ACTIVE for job in self.hub.jobs):
                raise ValueError('请等待后台任务完成后再管理录像')
            protected = set(getattr(self.view, 'active_paths', set()))
            protected.update(self.view.service.options().get('pending_outputs', []))
            for source in self.view.service.sources():
                if source['state'] != 'idle' and hasattr(self.view.service, 'live_recording'):
                    try:
                        protected.add(self.view.service.live_recording(source['source_id'], source['session_id'])['path'])
                    except RuntimeError:
                        pass  # A new archive with no readable segments cannot be selected yet.
            if self.view.current:
                if self.view.library_review.currentWidget() is self.view.listing:
                    self.view.preview.stop()
                    self.view.current, self.view.live_source = None, None
                else:
                    protected.add(self.view.current['path'])
            plans = None
            if delete:
                from .project import read_project
                paths = set((self.hub.root / 'projects').glob('*.ddcut.json'))
                paths.update(Path(path) for path in self.hub.preferences.get('project_paths', []) if Path(path).is_file())
                editor = self.view.project_editor
                references = []
                if editor is not None and editor.document:
                    references.extend(editor.document.data['media'])
                for path in paths:
                    references.extend(read_project(path)['media'])
                plans = deletion_plan(entries, self.hub.entries, protected, references)
            elif any(identity(entry['path']) in {identity(path) for path in protected} for entry in entries):
                raise ValueError('请先停止录制或返回录像库，再移除记录')
            title = '删除录像文件' if delete else '从录像库移除'
            message = (f'永久删除 {len(entries)} 项录像及其弹幕/归档文件，无法撤销。' if delete else
                       f'移除 {len(entries)} 项索引，保留磁盘文件；刷新不再自动加入，可重新导入恢复。')
            message += '\n\n' + '\n'.join(entry['path'] for entry in entries[:8])
            if QMessageBox.question(self.view, title, message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if delete:
                self.hub.submit(title, 'library_delete', delete_files, plans)
                self.view.report('正在删除所选录像；结果见后台任务。')
            else:
                self.hub.forget_entries([entry['path'] for entry in entries])
                self.view.refresh_library()
            self.next_check = 0
        except Exception as error:
            self.view.report(error)

    def stop(self):
        self.timer.stop()
        if self.stats_job:
            self.stats_job.cancel.set()
