"""Recording timeline popup for the overview, independent of the library filters."""
from datetime import datetime

from PySide6.QtCore import QDate, QPoint, QRect, QSignalBlocker, Qt
from PySide6.QtWidgets import QDateEdit, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout

from ddm import theme
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton, HintLabel, SegmentedControl
from .library_calendar import ArchiveDay
from .library_widgets import MediaTool


class CalendarPanel(QFrame):
    def __init__(self, home):
        super().__init__(home, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.home = home
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAccessibleName('录播日历')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName='ddHomeCalendar')
        layout.addWidget(frame)
        box = QVBoxLayout(frame)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(QLabel('录播日历', objectName='replayPanelHeading'))
        self.count = HintLabel()
        header.addWidget(self.count, 1)
        self.close_button = NavigationButton('关闭录播日历', 'close')
        self.close_button.setFixedSize(28, 28)
        self.close_button.clicked.connect(self.hide)
        header.addWidget(self.close_button)
        box.addLayout(header)

        self.calendar = ArchiveDay()
        self.calendar.setMouseTracking(False)
        self.calendar.selected.connect(self.select)
        self.calendar.rangeChanged.connect(self.refresh)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.previous = MediaTool('上一时段', 'previous')
        self.previous.clicked.connect(lambda: self.calendar.move(-1))
        self.next = MediaTool('下一时段', 'next')
        self.next.clicked.connect(lambda: self.calendar.move(1))
        for button in (self.previous, self.next):
            button.setFixedWidth(26)
        self.date = QDateEdit(QDate.currentDate())
        self.date.setAccessibleName('录像日期')
        self.date.setDisplayFormat('yyyy-MM-dd')
        self.date.setCalendarPopup(True)
        self.date.setFixedSize(124, theme.CONTROL_HEIGHT)
        self.date.dateChanged.connect(self.change_date)
        controls.addWidget(self.previous)
        controls.addWidget(self.date)
        controls.addWidget(self.next)
        controls.addStretch()
        self.span = SegmentedControl([('12', '12 小时'), ('24', '24 小时')], '24', item_padding=6)
        self.span.setFixedWidth(self.span.sizeHint().width() + 12)
        self.span.setAccessibleName('录播日历时间跨度')
        self.span.valueChanged.connect(lambda value: self.calendar.set_hours(int(value)))
        controls.addWidget(self.span)
        box.addLayout(controls)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.calendar)
        box.addWidget(scroll, 1)
        footer = QHBoxLayout()
        self.time_range = HintLabel()
        footer.addWidget(self.time_range, 1)
        self.open_button = ActionButton('进入预览')
        self.open_button.clicked.connect(self.open_selected)
        footer.addWidget(self.open_button)
        box.addLayout(footer)
        self.apply_theme()
        theme.signals().changed.connect(self.apply_theme)

    def apply_theme(self):
        bg = theme.CONTENT if theme.is_light() else '#292d34'
        self.setStyleSheet(f'QFrame#ddHomeCalendar {{background:{bg};border:1px solid {theme.BORDER_STRONG};'
                           'border-radius:12px;}')

    def change_date(self, date):
        self.calendar.reset_date(date.toPython())
        self.refresh()

    def refresh(self):
        begin, end = self.calendar.bounds()
        day = datetime.fromtimestamp((begin + end) / 2).date()
        with QSignalBlocker(self.date):
            self.date.setDate(QDate(day))
        self.calendar.set_entries(self.home.assets_by_path.values(), day)
        self.calendar.selected_paths.intersection_update(entry['path'] for entry in self.calendar.entries)
        self.open_button.setEnabled(bool(self.calendar.selected_paths))
        self.count.setText(f'{len(self.calendar.entries)} 条录像')
        self.time_range.setText(' — '.join(datetime.fromtimestamp(t).strftime('%m-%d %H:%M') for t in (begin, end)))

    def select(self, path, activate):
        self.calendar.selected_paths = {path}
        self.calendar.update()
        self.open_button.setEnabled(True)
        if activate:
            self.open_selected()

    def open_selected(self):
        entry = self.home.assets_by_path.get(next(iter(self.calendar.selected_paths), None))
        if entry:
            self.hide()
            self.home.view.load_entry(entry)

    def present(self):
        if self.isVisible():
            self.hide()
            return
        self.home.hover_preview.stop()
        if self.calendar.anchor is None:
            latest = next(iter(self.home.assets_by_path.values()), {})
            self.calendar.reset_date(datetime.fromtimestamp(latest['created_at']).date()
                                     if latest.get('created_at') else datetime.now().date())
        self.refresh()
        anchor = self.home.calendar
        bounds = QRect(self.home.mapToGlobal(QPoint()), self.home.size()).intersected(
            anchor.screen().availableGeometry()).adjusted(6, 6, -6, -6)
        self.resize(min(760, bounds.width()), min(460, bounds.height()))
        point = anchor.mapToGlobal(QPoint())
        x = min(bounds.right() + 1, point.x() + anchor.width()) - self.width()
        y = point.y() - self.height() - 6
        if y < bounds.top():
            y = min(point.y() + anchor.height() + 6, bounds.bottom() + 1 - self.height())
        self.move(max(bounds.left(), x), max(bounds.top(), y))
        self.show()
        self.setFocus()

    def mousePressEvent(self, event):
        anchor = self.home.calendar
        if anchor.rect().contains(anchor.mapFromGlobal(event.globalPosition().toPoint())):
            self.setAttribute(Qt.WA_NoMouseReplay)
        super().mousePressEvent(event)

    def hideEvent(self, event):
        self.home.calendar.setChecked(False)
        super().hideEvent(event)
