"""北京时间区间筛选。弹层内的起点与已生效的范围分别保存。"""
from datetime import datetime

from PySide6.QtCore import QDate, QEvent, QLocale, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QCalendarWidget, QFrame, QGridLayout, QStackedWidget, QTableView, QWidget
from ddm import theme
from ddm.ui import SegmentedControl, settings_color

from .controls import box, button, icon_button, label, row
from .report import TZ

CUSTOM = "自定义时间段"


class Calendar(QCalendarWidget):
    def __init__(self):
        super().__init__()
        self.first = self.last = self.hover = None
        self.keyboard = False
        self.cells = {}
        self.today = QDate(datetime.now(TZ).date())
        self.setLocale(QLocale("zh_CN"))
        self.setFirstDayOfWeek(Qt.Monday)
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setHorizontalHeaderFormat(QCalendarWidget.NoHorizontalHeader)
        self.setNavigationBarVisible(False)
        self.setMinimumDate(QDate(2009, 1, 1))
        self.setDateEditEnabled(False)
        self.setAccessibleName("选择日期区间")
        view = self.findChild(QTableView)
        self.viewport = view.viewport()
        self.viewport.setMouseTracking(True)
        self.viewport.installEventFilter(self)
        view.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress:
            self.keyboard = True
            if event.key() in (Qt.Key_Enter, Qt.Key_Return):
                self.clicked.emit(self.selectedDate())
                return True
        if obj is getattr(self, "viewport", None) and event.type() in (QEvent.MouseMove, QEvent.Leave):
            day = None
            if event.type() == QEvent.MouseMove:
                self.keyboard = False
                day = next((d for d, rect in self.cells.items() if rect.contains(event.position().toPoint())), None)
            if day != self.hover:
                self.hover = day
                self.updateCells()
        return super().eventFilter(obj, event)

    def paintCell(self, p, rect, day):
        self.cells[day] = rect
        p.save()
        p.fillRect(rect, theme.qcolor(settings_color("background")))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        focus = self.keyboard and self.hasFocus()
        cursor = self.selectedDate() if focus else self.hover
        first, last = self.first, self.last or cursor or self.first
        text = theme.TEXT1 if day.month() == self.monthShown() else theme.TEXT3
        area = QRectF(rect).adjusted(0, 2, 0, -2)
        circle = QRectF(0, 0, area.height(), area.height())
        circle.moveCenter(area.center())
        if first and min(first, last) <= day <= max(first, last):
            band = QRectF(area)
            if day == min(first, last):
                band.setLeft(area.center().x())
            if day == max(first, last):
                band.setRight(area.center().x())
            p.fillRect(band, theme.qcolor(theme.ACCENT_SOFT))
            if day in (first, last):
                p.setBrush(theme.qcolor(theme.ACCENT))
                p.drawEllipse(circle)
                text = theme.BG if not theme.is_light() else "#ffffff"
        elif day == cursor:
            p.setBrush(theme.qcolor(theme.CONTENT_HOVER))
            p.drawEllipse(circle)
        if focus and day == cursor:
            p.setPen(QPen(theme.qcolor(theme.TEXT1), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(circle.adjusted(-1, -1, 1, 1))
        elif day == self.today and (not first or day not in (first, last)):
            p.setPen(QPen(theme.qcolor(theme.ACCENT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(circle.adjusted(1, 1, -1, -1))
        p.setPen(theme.qcolor(text))
        p.drawText(rect, Qt.AlignCenter, str(day.day()))
        p.restore()


class DatePopup(QFrame):
    def __init__(self, owner):
        super().__init__(owner, Qt.Popup | Qt.FramelessWindowHint)
        self.owner = owner
        self.setObjectName("datePopup")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoMouseReplay)
        self.calendar = cal = Calendar()
        self.month = button("", self.switch_level)
        self.month.setObjectName("jumpTitle")
        self.hint = label("", "muted")
        self.back = icon_button("上个月", "previous", lambda: self.turn(-1))
        self.forward = icon_button("下个月", "next", lambda: self.turn(1))
        self.today = icon_button("回到今日", "today", self.go_today)
        self.stack = QStackedWidget()
        days = QWidget()
        self.stack.addWidget(days)
        grid = QWidget()
        grid.setObjectName("jumpGrid")
        self.stack.addWidget(grid)
        choices = QGridLayout(grid)
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setSpacing(6)
        self.choices = []
        for i in range(12):
            item = button("", lambda i=i: self.pick(i))
            item.setCheckable(True)
            choices.addWidget(item, i//3, i%3)
            self.choices.append(item)
        self.level = "day"
        layout = box(self, 6, 12)
        layout.addLayout(row(self.back, None, self.month, None, self.forward))
        weekdays = row()
        weekdays.setSpacing(0)
        for name in "一二三四五六日":
            title = label(name, "muted")
            title.setAlignment(Qt.AlignCenter)
            weekdays.addWidget(title, 1)
        body = box(days, 6)
        body.addLayout(weekdays)
        body.addWidget(cal)
        layout.addWidget(self.stack)
        layout.addLayout(row(self.hint, None, self.today))
        cal.currentPageChanged.connect(self.month_changed)
        cal.clicked.connect(self.choose)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
        elif self.level == "day" and event.key() in (Qt.Key_Enter, Qt.Key_Return):
            self.choose(self.calendar.selectedDate())
        else:
            super().keyPressEvent(event)

    def switch_level(self):
        if self.level == "day":
            self.year = self.calendar.yearShown()
            self.show_grid("year")
        elif self.level == "year":
            self.show_days()
        else:
            self.show_grid("year")

    def show_grid(self, level):
        self.level = level
        years = level == "year"
        self.stack.setCurrentIndex(1)
        self.first_year = 2009 + (self.year-2009)//12*12
        self.month.setText(f"{self.first_year} – {min(9999, self.first_year+11)}" if years else f"{self.year} 年  ▾")
        self.month.setToolTip("返回日期" if years else "切换年份")
        self.month.setAccessibleName(self.month.text()+"，"+self.month.toolTip())
        self.hint.setText("选择年份" if years else "选择月份")
        if years:
            self.arrows("前 12 年", "后 12 年", self.first_year > 2009, self.first_year+12 <= 9999)
        else:
            self.arrows("上一年", "下一年", self.year > 2009, self.year < 9999)
        for index, item in enumerate(self.choices):
            value = self.first_year+index if years else index+1
            item.setText(str(value) if years else f"{value} 月")
            item.setEnabled(value <= 9999)
            item.setChecked(value == (self.year if years else self.calendar.monthShown()))

    def turn(self, step):
        if self.level == "day":
            cal = self.calendar
            (cal.showPreviousMonth if step < 0 else cal.showNextMonth)()
        else:
            self.year = min(9999, self.year + step*(12 if self.level == "year" else 1))
            self.show_grid(self.level)

    def arrows(self, back, forward, previous, following):
        self.back.set_action("previous", back)
        self.forward.set_action("next", forward)
        self.back.setEnabled(previous)
        self.forward.setEnabled(following)

    def pick(self, index):
        if self.level == "year":
            self.year = self.first_year + index
            self.show_grid("month")
        else:
            self.calendar.setCurrentPage(self.year, index+1)
            self.show_days()

    def go_today(self):
        cal = self.calendar
        cal.today = QDate(datetime.now(TZ).date())
        cal.setSelectedDate(cal.today)
        cal.showSelectedDate()
        self.show_days()

    def show_days(self):
        self.level = "day"
        self.stack.setCurrentIndex(0)
        cal = self.calendar
        cal.keyboard = False
        self.month_changed(cal.yearShown(), cal.monthShown())
        if cal.first and not cal.last:
            self.hint.setText(cal.first.toString("yyyy.MM.dd") + " 起  ·  选择结束日期")
        else:
            self.hint.setText("选择开始日期  ·  北京时间" if not cal.first else
                              f"已选 {cal.first.daysTo(cal.last)+1} 天  ·  点击重新选择")
        cal.updateCells()
        cal.setFocus()

    def month_changed(self, year, month):
        self.calendar.cells.clear()
        self.calendar.hover = None
        self.month.setText(f"{year} 年 {month} 月  ▾")
        self.month.setToolTip("选择年份和月份")
        self.month.setAccessibleName(f"{year} 年 {month} 月，选择年份和月份")
        self.arrows("上个月", "下个月", (year, month) > (2009, 1), (year, month) < (9999, 12))

    def open(self):
        cal = self.calendar
        cal.today = QDate(datetime.now(TZ).date())
        cal.first, cal.last = self.owner.interval or (None, None)
        cal.keyboard = False
        cal.hover = None
        cal.setSelectedDate(cal.last or cal.today)
        cal.showSelectedDate()
        self.show_days()
        self.setStyleSheet(f"""
            #datePopup {{background: {settings_color('background')}; border: 1px solid {theme.BORDER_STRONG};
                         border-radius: {theme.RADIUS_LG}px;}}
            #jumpTitle, #jumpGrid QPushButton {{background: transparent; border: none; padding: 4px 10px;}}
            #jumpTitle {{font-weight: 600;}}
            #jumpTitle:hover, #jumpGrid QPushButton:hover {{background: {theme.CONTENT_HOVER};}}
            #jumpGrid QPushButton:checked {{color: {theme.ACCENT}; background: {theme.ACCENT_SOFT}; border-radius: 12px;}}
            QCalendarWidget QTableView {{background: transparent; border: none; color: {theme.TEXT2}; outline: none;}}
        """)
        cell = max(34, self.fontMetrics().height()+14)
        cal.setFixedSize(max(294, 7*cell), 6*cell)
        self.adjustSize()
        anchor = self.owner.buttons[CUSTOM]
        pos = anchor.mapToGlobal(QPoint(0, 0))
        screen = anchor.screen().availableGeometry()
        x = pos.x() + (anchor.width()-self.width())//2
        y = pos.y()+anchor.height()+6
        if y+self.height() > screen.bottom():
            y = pos.y()-self.height()-6
        self.move(max(screen.left(), min(x, screen.right()-self.width())), max(screen.top(), y))
        self.show()
        cal.setFocus()

    def choose(self, day):
        if not self.isVisible():
            return
        cal = self.calendar
        if not cal.first or cal.last:
            cal.first, cal.last, cal.hover = day, None, None
            self.show_days()
        else:
            self.owner.interval = sorted((cal.first, day))
            self.owner.period = CUSTOM
            self.hide()
            self.owner.changed.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.owner.restore()


class DateFilter(SegmentedControl):
    changed = Signal()

    def __init__(self):
        super().__init__([("全部时间", "全部"), ("今天", "今天"), ("本周", "本周"),
                          ("本月", "本月"), (CUSTOM, "自定义")], item_padding=8)
        self.setAccessibleName("时间范围")
        self.period = self.value()
        self.interval = None
        self.popup = DatePopup(self)
        self.buttons[CUSTOM].clicked.connect(self.popup.open)
        theme.signals().changed.connect(self.restore)
        self.valueChanged.connect(self.select_period)
        self.restore()

    def sizeHint(self):
        return QSize(max(282, self.layout().sizeHint().width()), super().sizeHint().height())

    def select_period(self, key):
        if key != CUSTOM and self.period != key:
            self.period = key
            self.restore()
            self.changed.emit()

    def restore(self):
        self.setValue(self.period)
        entry = self.buttons[CUSTOM]
        text = "自定义"
        if self.period == CUSTOM:
            start, end = self.interval
            fmt = "MM.dd" if start.year() == end.year() else "yy.MM.dd"
            text = start.toString(fmt) if start == end else start.toString(fmt) + " – " + end.toString(fmt)
        entry.setText(text)
        entry.setFixedWidth(max(64, entry.sizeHint().width()+6))
        title = "自定义时间段" if self.period != CUSTOM else "至".join(d.toString(Qt.ISODate) for d in self.interval)
        entry.setToolTip(title)
        entry.setAccessibleName(title)
        self.updateGeometry()
        self.finish_indicator()

    def reset(self):
        self.popup.hide()
        self.interval = None
        self.setValue("全部时间")
