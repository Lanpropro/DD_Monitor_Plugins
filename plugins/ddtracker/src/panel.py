"""Qt 功能页。页面关闭仅收起视图，采集由宿主会话控制。"""
from datetime import datetime, timedelta
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QEvent, QTimer, QRectF, QPointF, QUrl, QDate, QDateTime, QSize
from PySide6.QtGui import (QPainter, QPainterPath, QPen, QPixmap, QDesktopServices,
                            QLinearGradient)
from PySide6.QtWidgets import (
    QWidget, QDialog, QLabel, QLineEdit, QDoubleSpinBox,
    QDateEdit, QTimeEdit, QSpinBox,
    QHeaderView, QTableWidget, QTableWidgetItem, QAbstractItemView, QStackedWidget,
    QPlainTextEdit, QScrollArea, QSizePolicy, QCalendarWidget,
    QBoxLayout, QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle,
)
from ddm import theme
from ddm.ui import circular_pixmap, SegmentedControl, settings_color, StepperControl, ToggleSwitch
from .controls import (MetricGraphic, Popup, RoomSelect, Settings, box, button, combo,
                       icon_button, label, row)
from .date_range import CUSTOM, DateFilter
from .faces import Faces
from .material import PageMaterial, Surface
from .report import TZ
from .rooms import SCOPES, eligible


def colors():
    return dict(ink=theme.TEXT1, dim=theme.TEXT2, accent=theme.ACCENT)


def style(material):
    light = theme.is_light()
    background = settings_color("background")
    control = settings_color("control")
    if material.glass:
        rgb = "236,241,249" if light else "24,29,38"
        background = f"rgba({rgb},{round(255*material.opacity/100)})"
        control = "rgba(244,247,255,210)" if light else "rgba(39,46,59,175)"
    base = "30,40,60" if light else "219,230,255"
    alternate = f"rgba({base},{5 if material.glass else 10})"
    heading = "rgba(30,40,60,18)" if light else "rgba(200,224,255,29)"
    if material.glass:
        heading = f"rgba({base},14)"
    return f"""
    #ddpage {{background: {background};}}
    #ddpage QLineEdit, #ddpage #IconButton {{background: {control};}}
    #ddpage #pageNumber QLineEdit {{background: transparent; border: none; padding: 0;}}
    QWidget#blank {{background: transparent;}}
    #ddpage QScrollArea, #ranking {{background: transparent; border: none;}}
    QLabel[role=metric] {{font-size: 23px; font-weight: 700;}}
    QLabel[role=muted] {{color: {theme.TEXT2}; font-size: 12px;}}
    QLabel[role=status] {{color: {theme.TEXT2};}}
    QLabel[role=warn] {{color: {theme.ERROR};}}
    QLabel[role=chartTitle] {{color: {theme.TEXT1}; font-weight: 700;}}
    QTableWidget, QPlainTextEdit {{
        border: 1px solid transparent; background: transparent;
        alternate-background-color: {alternate}; color: {theme.TEXT1};
        selection-background-color: {theme.ACCENT_SOFT}; selection-color: {theme.TEXT1};
        border-radius: {theme.RADIUS_LG}px;
    }}
    QTableWidget QScrollBar:vertical {{
        width: {theme.SCROLLBAR_SIZE + 6}px; margin: 35px 0 2px 6px;
    }}
    QHeaderView {{background: transparent;}}
    QHeaderView::section {{background: {heading}; color: {theme.TEXT1};
        padding: 5px 7px; border: none; font-weight: 600;}}
    QHeaderView::section:first {{border-top-left-radius: 6px;}}
    QHeaderView::section:last {{border-top-right-radius: 6px;}}
    QTableWidget::item {{padding: 0 6px; border: none;}}
    """


class FitLabel(QLabel):
    """窄窗口省略超长文字，完整内容保留在悬停提示中。"""
    def __init__(self, role):
        super().__init__()
        self.setProperty("role", role)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.full = ""

    def setText(self, text):
        self.full = text
        self.setToolTip("<qt>" + escape(text) + "</qt>" if text else "")
        self.fit()

    def clear(self):
        self.setText("")

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.fit()

    def fit(self):
        super().setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, max(0, self.width()-1)))


def date_picker():
    edit = QDateEdit()
    edit.setDisplayFormat("yyyy-MM-dd")
    edit.setCalendarPopup(True)
    edit.setFixedWidth(142)
    edit.setMinimumDate(QDate(2009, 1, 1))
    edit.setKeyboardTracking(False)
    calendar = edit.calendarWidget()
    calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    calendar.setMinimumSize(292, 240)
    return edit


class PageNumber(QSpinBox):
    def event(self, event):
        # 回车确认页码时，避免触发宿主窗口的弹幕输入快捷键。
        if event.type() == QEvent.ShortcutOverride and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            return True
        return super().event(event)


class RecordTable(QTableWidget):
    """根据实际视口（包括滚动条占用的空间）分配列宽。"""
    def __init__(self, sizes):
        super().__init__(0, len(sizes))
        self.preferred = sizes
        self.narrow_time = False
        self.stacked = False

    def sizeHint(self):
        hint = super().sizeHint()
        if self.maximumHeight() < 16777215:
            hint.setHeight(self.maximumHeight())
        return hint

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if not hasattr(self, "preferred"):
            return
        width = self.viewport().width()
        if len(self.preferred) == 6:
            narrow = width < 580
            stacked = width < 450
            sizes = (self.preferred if width >= 740 else
                     [153, 122, 72, 0, 78, 54] if not narrow else
                     [105, 99, 66, 0, 66, 53] if not stacked else [105, 93, 66, 0, 0, 0])
            if self.narrow_time != narrow or self.stacked != stacked:
                self.narrow_time = narrow
                self.stacked = stacked
                self.setColumnHidden(4, stacked)
                self.setColumnHidden(5, stacked)
                self.verticalHeader().setDefaultSectionSize(47 if narrow else 34)
                for i in range(self.rowCount()):
                    item = self.item(i, 0)
                    if item:
                        item.setText(self.timestamp(item.text().replace("\n", " ")))
                    self.format_content(i)
        else:
            self.setColumnHidden(3, width < 455)
            sizes = (self.preferred if width >= 735 else [0, 107, 81, 70, 113]
                     if width >= 455 else [0, 87, 72, 0, 82])
        for i, size in enumerate(sizes):
            if size and size != self.columnWidth(i):
                self.setColumnWidth(i, size)

    def timestamp(self, stamp):
        return stamp.replace(" ", "\n", 1) if self.narrow_time else stamp

    def format_content(self, row):
        item, money, source = (self.item(row, i) for i in (3, 4, 5))
        if not (item and money and source):
            return
        text = item.text().split("\n", 1)[0]
        if self.stacked:
            text += "\n" + (money.text()+" · " if money.text() != "—" else "") + source.text()
        item.setText(text)


def new_table(headers, sizes):
    w = RecordTable(sizes)
    w.setHorizontalHeaderLabels(headers)
    w.verticalHeader().hide()
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setShowGrid(False)
    w.setAlternatingRowColors(True)
    w.setWordWrap(False)
    w.setIconSize(QSize(24, 24))
    w.verticalHeader().setDefaultSectionSize(34)
    head = w.horizontalHeader()
    head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    head.setFixedHeight(33)
    for i, size in enumerate(sizes):
        if size:
            w.setColumnWidth(i, size)
        else:
            head.setSectionResizeMode(i, QHeaderView.Stretch)
    head.setMinimumSectionSize(48)
    return w


def put(table, i, j, value, color=None, tooltip=None):
    text = str(value)
    item = QTableWidgetItem(text if j == 0 and table.narrow_time else text.replace("\n", " "))
    tip = text if tooltip is None else tooltip
    item.setToolTip("<qt>" + escape(tip).replace("\n", "<br>") + "</qt>")
    if color:
        item.setData(Qt.UserRole, color)
        item.setForeground(theme.qcolor(colors()[color]))
    table.setItem(i, j, item)


def quantity_color(count, peak):
    if count * 3 <= peak:
        return "#526e89" if theme.is_light() else "#a7bdd3"
    if count * 3 <= peak * 2:
        return theme.ACCENT
    return "#925900" if theme.is_light() else "#efbf73"


class RoomRow(QStyledItemDelegate):
    """只绘制视口中的排行，滚动与拖动交给 Qt。"""
    def sizeHint(self, option, index):
        return QSize(1, 47)

    def paint(self, p, option, index):
        name, count, peak = index.data(Qt.UserRole)
        rank = index.row() + 1
        color = theme.qcolor(quantity_color(count, peak))
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(option.rect.topLeft())
        width = option.rect.width() - 6
        if option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor(theme.CONTENT_HOVER))
            p.drawRoundedRect(QRectF(0, 0, width, 46), 5, 5)
        p.translate(0, 8)
        font = option.font
        font.setPixelSize(12)
        p.setFont(font)
        fm = p.fontMetrics()
        start = max(31, fm.horizontalAdvance(str(index.model().rowCount())) + 12)
        icon = index.data(Qt.DecorationRole)
        if icon:
            icon.paint(p, start, -1, 32, 32)
        start += 42
        amount = f"{count:,} 次"
        available = width - start - fm.horizontalAdvance(amount) - 14
        p.setPen(theme.qcolor(theme.TEXT2))
        p.drawText(4, 16, f"{rank:02d}")
        p.setPen(color)
        p.drawText(width - fm.horizontalAdvance(amount) - 4, 16, amount)
        p.setPen(theme.qcolor(theme.TEXT1))
        p.drawText(start, 16, fm.elidedText(name, Qt.ElideRight, max(0, available)))
        p.setPen(Qt.NoPen)
        length = max(1, width - start - 4)
        p.setBrush(theme.qcolor(theme.BORDER_STRONG))
        p.drawRoundedRect(QRectF(start, 21, length, 3), 1.5, 1.5)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(start, 21, max(3, length*count/peak), 3), 1.5, 1.5)
        p.restore()


class RoomRanking(Surface):
    def __init__(self, page):
        super().__init__(page)
        self.setObjectName("block")
        layout = box(self, 4)
        layout.setContentsMargins(10, 7, 8, 6)
        self.count = label("0 间", "muted")
        self.page = page
        self.title = label("互动排行", "chartTitle")
        layout.addLayout(row(self.title, None, self.count))
        self.list = QListWidget()
        self.list.setObjectName("ranking")
        self.list.setToolTip("点击主播筛选记录")
        self.list.setItemDelegate(RoomRow(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.list.setMouseTracking(True)
        self.list.verticalScrollBar().setSingleStep(47)
        self.list.setCursor(Qt.PointingHandCursor)
        self.list.itemClicked.connect(self.filter_room)
        self.empty = label("暂无互动", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.empty, 1)
        self.rows = None
        self.set_rows([])

    def filter_room(self, item):
        rid = item.data(Qt.UserRole + 1)
        if rid == self.page.room.currentData():
            self.page.room.setCurrentIndex(0)
            return
        if self.visits:
            self.page.kind.setCurrentText("进房")
        index = self.page.room.findData(rid)
        if index >= 0:
            self.page.room.setCurrentIndex(index)
        else:
            self.page.pending_room = rid
            self.page.debounce.stop()
            self.page.link.query()

    def refresh_icons(self):
        for i, (rid, name, _) in enumerate(self.rows):
            self.list.item(i).setIcon(self.page.faces.icon(rid, name))

    def set_rows(self, rows, reset=False, visits=False, period="全部"):
        self.visits = visits
        self.title.setText(period + (" · 进房排行" if visits else " · 互动排行"))
        self.list.setAccessibleName(self.title.text())
        bar = self.list.verticalScrollBar()
        if rows == self.rows:
            if reset:
                bar.setValue(0)
            return
        position = 0 if reset else bar.value()
        self.rows = rows
        self.count.setText(f"{len(rows):,} 间")
        self.empty.setVisible(not rows)
        self.list.setVisible(bool(rows))
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        for rank, (rid, name, count) in enumerate(rows, 1):
            title = f"{rank:02d}   {name}  ·  {count:,} 条"
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, (name, count, rows[0][2]))
            item.setData(Qt.UserRole + 1, rid)
            item.setIcon(self.page.faces.icon(rid, name))
            item.setToolTip("<qt>" + escape(title) + " · 点击筛选</qt>")
            self.list.addItem(item)
        self.list.doItemsLayout()
        bar.setValue(position)
        self.list.setUpdatesEnabled(True)


class Trend(Surface):
    """按当前北京时间范围绘制记录趋势。"""
    def __init__(self, page):
        super().__init__(page)
        self.setObjectName("block")
        self.setMouseTracking(True)
        self.hover_day = None
        self.set_series("近 14 天", [])

    def set_series(self, period, data):
        self.title = period + "记录"
        self.setAccessibleName(self.title)
        self.data = data
        self.hover_day = None
        self.update()

    def plot_rect(self):
        return QRectF(24, 42, self.width() - 48, self.height() - 70)

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        rect = self.plot_rect()
        day = None
        if (self.data and rect.width() > 0 and rect.adjusted(-12, -10, 12, 22).contains(pos)
                and any(v for _, v in self.data)):
            last = len(self.data) - 1
            day = max(0, min(last, round((pos.x() - rect.left()) * last / rect.width())))
            if self.data[day][1] is None:
                day = None
        if self.hover_day != day:
            self.hover_day = day
            self.update()

    def leaveEvent(self, ev):
        self.hover_day = None
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        rect = self.plot_rect()
        bottom = int(rect.bottom())
        def text(x, y, s, col, size=12, bold=False):
            f = p.font()
            f.setPixelSize(size)
            f.setBold(bold)
            p.setFont(f)
            p.setPen(theme.qcolor(colors()[col]))
            p.drawText(x, y, str(s))
        text(13, 22, self.title, "ink", 13, True)
        p.setPen(theme.qcolor(theme.BORDER_STRONG))
        for y in (39, int(rect.center().y()), bottom):
            p.drawLine(16, y, w-16, y)
        if self.data and any(v for _, v in self.data):
            maximum = max(v or 0 for _, v in self.data)
            step = rect.width()/max(1, len(self.data)-1)
            pts = [QPointF(rect.left() + step*i, rect.bottom() - rect.height()*v/maximum)
                   for i, (_, v) in enumerate(self.data) if v is not None]
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            fill = QPainterPath(path)
            fill.lineTo(pts[-1].x(), bottom+1)
            fill.lineTo(pts[0].x(), bottom+1)
            grad = QLinearGradient(0, 39, 0, bottom+1)
            tint = theme.qcolor(theme.ACCENT)
            tint.setAlpha(93)
            grad.setColorAt(0, tint)
            tint.setAlpha(5)
            grad.setColorAt(1, tint)
            p.fillPath(fill, grad)
            p.setPen(QPen(theme.qcolor(theme.ACCENT), 2))
            p.drawPath(path)
            p.setBrush(theme.qcolor(theme.CONTENT))
            for pt in pts:
                p.drawEllipse(pt, 2.7, 2.7)
            for i in sorted({round(j*(len(self.data)-1)/3) for j in range(4)}):
                label = self.data[i][0].split("–")[0]
                text(round(rect.left()+step*i)-14, bottom+19, label, "dim", 11)
            if self.hover_day is None:
                text(w-104, 22, f"峰值   {maximum:,} 条", "accent")
            if self.hover_day is not None and self.hover_day < len(pts):
                pt = pts[self.hover_day]
                date, count = self.data[self.hover_day]
                p.setPen(QPen(theme.qcolor(theme.ACCENT), 1, Qt.DashLine))
                p.drawLine(QPointF(pt.x(), 34), QPointF(pt.x(), bottom+4))
                p.setPen(QPen(theme.qcolor(theme.TEXT1), 1.5))
                p.setBrush(theme.qcolor(theme.ACCENT))
                p.drawEllipse(pt, 4.5, 4.5)
                caption = f"{date}   ·   {count:,} 条"
                width = p.fontMetrics().horizontalAdvance(caption) + 20
                right = w - 9
                left = max(100, min(pt.x() - width/2, right - width))
                tag = QRectF(left, 5, width, 25)
                p.setPen(Qt.NoPen)
                p.setBrush(theme.qcolor(theme.ELEVATED))
                p.drawRoundedRect(tag, 6, 6)
                p.setPen(theme.qcolor(theme.TEXT1))
                p.drawText(tag, Qt.AlignCenter, caption)
        else:
            text(22, int(rect.center().y()), "当前范围暂无记录", "dim")
        p.end()


class Manual(Popup):
    def __init__(self, page):
        super().__init__("手动补录 · 当前 B 站账号", page)
        self.form = self.fields()
        self.room = RoomSelect()
        for rid, info in page.link.rooms.items():
            self.room.addItem(page.faces.icon(rid, info["uname"]), "%s  ·  %d" % (info["uname"], rid), rid)
        self.room.setCurrentIndex(max(0, self.room.findData(page.room.currentData())))
        self.kind = combo(["弹幕", "礼物", "醒目留言", "上舰", "进入直播间"])
        now = QDateTime.fromString(datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"), "yyyy-MM-dd HH:mm:ss")
        self.date = date_picker()
        self.date.setDate(now.date())
        self.time = QTimeEdit(now.time())
        self.time.setDisplayFormat("HH:mm:ss")
        self.body = QLineEdit()
        self.body.setMaxLength(1000)
        self.price = QDoubleSpinBox()
        self.price.setDecimals(3)
        self.price.setRange(0, 99999999)
        self.count = QSpinBox()
        self.count.setRange(1, 999999)
        self.note = QLineEdit()
        self.note.setMaxLength(500)
        self.estimated = ToggleSwitch("时间或金额为估算值")
        for key, val in (("直播间", self.room), ("类型", self.kind), ("北京时间", row(self.date, self.time)),
                         ("内容", self.body), ("总金额（元）", self.price), ("数量 / 月数", self.count),
                         ("备注", self.note)):
            if val in (self.price, self.count):
                val.setAccessibleName(key)
                if val is self.price:
                    val = self.price_control = StepperControl(val)
                else:
                    val = self.count_control = StepperControl(val)
                val.setFixedWidth(210)
            self.form.addRow(key, val)
        self.form.addRow("时间或金额为估算值", self.estimated)
        self.error = label("", "warn")
        self.container.addWidget(self.error)
        self.buttons("保存记录")
        self.kind.currentIndexChanged.connect(self.change)
        self.change()

    def change(self):
        self.error.clear()
        i = self.kind.currentIndex()
        self.price_control.setEnabled(i in (1, 2, 3))
        self.price.setValue(0)
        self.count_control.setEnabled(i in (1, 3))
        self.count.setValue(1)
        self.body.clear()
        self.body.setPlaceholderText(["弹幕正文", "礼物名称", "留言正文", "舰长、提督或总督", "进入直播间"][i])
        self.body.setEnabled(i != 4)

    def accept(self):
        i = self.kind.currentIndex()
        body = self.body.text().strip()
        if i in (0, 1, 2) and not body:
            self.error.setText("请填写内容或礼物名称")
        elif i in (2, 3) and self.price.value() <= 0:
            self.error.setText("请填写实际支付的总金额")
        elif i == 3 and body not in ("", "舰长", "提督", "总督"):
            self.error.setText("上舰类型应为舰长、提督或总督")
        else:
            super().accept()

    def values(self):
        return dict(time=self.date.date().toString("yyyy-MM-dd") + " " + self.time.time().toString("HH:mm:ss"),
                    room=self.room.currentData(),
                    type=self.kind.currentText(), content=self.body.text(), amount=self.price.value(),
                    quantity=self.count.value(), estimated=self.estimated.isChecked(), note=self.note.text())


class Dashboard(QWidget):
    def __init__(self, bridge):
        super().__init__()
        self.link = bridge
        self.setObjectName("ddpage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.material = PageMaterial()
        self.setStyleSheet(style(self.material))
        signal = getattr(bridge.ctx, "workspace_background_changed", None)
        if signal is not None:
            signal.connect(self.background_changed)
        theme.signals().changed.connect(self.restyle)
        self.dialog = None
        self.report_view = None
        self.day = None
        self.version = -1
        self.names = {}
        self.page = self.pages = 1
        self.items = []
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(bridge.query)
        outer = box(self, 0)
        scroll = QScrollArea()
        self.scroll = scroll
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        main = QWidget()
        main.setObjectName("blank")
        scroll.setWidget(main)
        main.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self.main = main
        outer_layout = box(main, 11, 17)
        self.banner = Surface(self, "header")
        outer_layout.addWidget(self.banner)
        layout = box(self.banner, 10)
        self.avatar = label()
        self.avatar.setFixedSize(40, 40)
        self.user = FitLabel("muted")
        self.pause = icon_button("暂停采集", "pause", bridge.pause)
        self.login = button("登录 B 站", self.sign_in, "primary")
        self.report = icon_button("查看报告", "report", self.export)
        self.expand = icon_button("展开", "expand", lambda: bridge.present("page"))
        self.expand.setToolTip("临时展开为整页，下次仍按设置打开")
        self.expand.hide()
        self.header = row(row(self.avatar, label("DD轨迹", "title"), (self.user, 1)),
                          row(self.login, self.pause, self.report, icon_button("设置", "settings", self.settings), self.expand))
        self.header.setStretch(0, 1)
        layout.addLayout(self.header)
        self.status = FitLabel("status")
        self.tabs = SegmentedControl([("0", "互动记录"), ("1", "直播间"), ("2", "采集日志")])
        self.tabs.valueChanged.connect(lambda key: self.switch(int(key)))
        self.add = icon_button("补录", "manual", self.manual)
        self.nav = row(self.tabs, row((self.status, 1), self.add, icon_button("刷新", "refresh", bridge.refresh)))
        self.nav.setStretch(1, 1)
        layout.addLayout(self.nav)
        self.stack = QStackedWidget()
        outer_layout.addWidget(self.stack, 1)
        self.records()
        self.room_list()
        self.log_panel()
        self.restyle()
        self.reset()
        self.adapt()

    def presentation(self, floating):
        self.expand.setVisible(floating)
        self.refresh_material(reload=True)
        self.adapt()

    @property
    def opacity(self):
        return self.material.opacity

    def background_changed(self):
        if self.isVisible():
            self.refresh_material(reload=True)

    def refresh_material(self, reload=False):
        floating = self.link.panel is not None and self.parentWidget() is self.link.panel
        if self.material.refresh(self.link.ctx, floating, reload):
            self.restyle()

    def refresh_faces(self):
        if not self.faces.refresh(self.link):
            return
        self.profile()
        for i, values in enumerate(self.items):
            item = self.table.item(i, 1)
            if item:
                item.setIcon(self.faces.icon(values[1], values[2]))
        for i in range(1, self.room.count()):
            self.room.setItemIcon(i, self.faces.icon(self.room.itemData(i), self.room.itemText(i)))
        self.ranking.refresh_icons()
        self.room_portraits()
        if self.stack.currentIndex() == 1:
            self.room_rows()

    def room_portraits(self):
        rows = self.ranking.rows[:4]
        if not rows:
            self.portraits.clear()
            return
        pixmap = QPixmap(2 * (28 + 21*(len(rows)-1)), 56)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        for i, (rid, name, _) in enumerate(rows):
            self.faces.icon(rid, name).paint(painter, i*42, 0, 56, 56)
        painter.end()
        pixmap.setDevicePixelRatio(2)
        self.portraits.setPixmap(pixmap)
        self.portraits.setToolTip("、".join(name for _, name, _ in rows))

    def profile(self):
        face = self.faces.profile
        avatar = (circular_pixmap(face, 96) if face else
                  QPixmap(str(Path(self.link.entry).with_name("icon.png"))))
        self.avatar.setPixmap(avatar)

    def restyle(self):
        self.setStyleSheet(style(self.material))
        for widget in (self.tabs, self.range, self.kind, self.room):
            widget.setProperty("settingsSolid", not self.material.glass)
            widget.update()
        for view in (self.table, self.rooms, self.logs):
            view.viewport().setAutoFillBackground(False)
        for table in (self.table, self.rooms):
            table.horizontalHeader().viewport().setAutoFillBackground(False)
            table.horizontalHeader().setAutoFillBackground(False)
        for surface in self.findChildren(Surface):
            surface.update()
        palette = colors()
        for table in (self.table, self.rooms):
            for i in range(table.rowCount()):
                for j in range(table.columnCount()):
                    item = table.item(i, j)
                    if item and item.data(Qt.UserRole) in palette:
                        item.setForeground(theme.qcolor(palette[item.data(Qt.UserRole)]))
        self.ranking.list.viewport().update()

    def records(self):
        page = QWidget()
        page.setObjectName("blank")
        self.stack.addWidget(page)
        layout = box(page, 10)
        self.records_layout = layout
        self.metrics = []
        self.cards = []
        self.graphics = []
        for name in ("记录总数", "弹幕", "消费金额", "涉及直播间"):
            card = Surface(self)
            card.setObjectName("block")
            card.setFixedHeight(94)
            text = QWidget()
            col = box(text, 0)
            number, note = label("—", "metric"), label("", "muted")
            for w in (number, note):
                w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            col.addWidget(label(name, "muted"))
            col.addWidget(number)
            col.addWidget(note)
            if name == "涉及直播间":
                self.portraits = graphic = label()
            else:
                graphic = MetricGraphic(name)
            self.graphics.append(graphic)
            card.setLayout(row((text, 1), graphic))
            self.cards.append(card)
            self.metrics.append((number, note))
        self.metrics_bar = row(*(row((a, 1), (b, 1)) for a, b in (self.cards[:2], self.cards[2:])))
        self.metrics_bar.setStretch(0, 1)
        self.metrics_bar.setStretch(1, 1)
        layout.addLayout(self.metrics_bar)
        self.trend = Trend(self)
        self.ranking = RoomRanking(self)
        self.charts = row((self.trend, 3), (self.ranking, 2))
        self.body = row()
        layout.addLayout(self.body, 1)
        self.detail_column = Surface(self, "table")
        self.insights = QWidget()
        self.body.addWidget(self.detail_column, 1)
        self.body.addWidget(self.insights)
        box(self.insights, 0).addLayout(self.charts)
        layout = box(self.detail_column, 10)
        self.wide = False
        self.range = DateFilter()
        self.kind = combo(["全部类型", "弹幕", "礼物", "醒目留言", "上舰", "进房", "点赞", "其他互动", "消费", "手动补录"])
        self.room = RoomSelect(toggle=True)
        self.room.setMinimumWidth(150)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索主播、房间号、内容或备注")
        self.search.setMaxLength(120)
        self.search.setClearButtonEnabled(True)
        self.range.setMinimumWidth(260)
        self.kind.setFixedWidth(126)
        self.choices = row(self.range, row(self.kind, (self.room, 1)))
        self.choices.setStretch(1, 1)
        self.filters_bar = row(self.choices, row((self.search, 1), icon_button("重置", "reset", self.clear_filters)))
        self.filters_bar.setStretch(1, 1)
        layout.addLayout(self.filters_bar)
        self.range.changed.connect(self.filter_changed)
        for w in (self.kind, self.room):
            w.currentIndexChanged.connect(self.filter_changed)
        self.search.textChanged.connect(self.filter_changed)
        self.table = new_table(["北京时间", "直播间", "类型", "互动内容", "金额", "来源"],
                               [161, 132, 88, 0, 94, 78])
        self.table.setMinimumHeight(134)
        layout.addWidget(self.table, 1)
        self.count = FitLabel("muted")
        self.prev = icon_button("上一页", "previous", lambda: self.go(self.page-1))
        self.next = icon_button("下一页", "next", lambda: self.go(self.page+1))
        self.jump = PageNumber()
        self.jump.setObjectName("pageNumber")
        self.jump.setAccessibleName("页码")
        self.jump.setMinimum(1)
        self.jump.setKeyboardTracking(False)
        self.jump.setButtonSymbols(QSpinBox.NoButtons)
        self.jump.setAlignment(Qt.AlignCenter)
        self.jump.setFixedWidth(68)
        self.jump.setToolTip("输入页码后按回车跳转")
        self.jump.valueChanged.connect(lambda value: self.go(value) if value != self.page else None)
        self.maxpage = label("/ 1", "muted")
        self.pager = QWidget()
        controls = row(self.prev, self.jump, self.maxpage, self.next)
        controls.setContentsMargins(0, 0, 0, 0)
        self.pager.setLayout(controls)
        self.pager.hide()
        self.footer = row((self.count, 1), self.pager)
        layout.addLayout(self.footer)

    def room_list(self):
        page = Surface(self, "table")
        self.stack.addWidget(page)
        layout = box(page, 10, 14)
        self.room_search = QLineEdit()
        self.room_search.setPlaceholderText("筛选主播或房间号")
        self.room_search.setClearButtonEnabled(True)
        self.room_search.textChanged.connect(self.room_rows)
        self.scope = FitLabel("muted")
        self.room_bar = row((self.scope, 2), (self.room_search, 1))
        layout.addLayout(self.room_bar)
        self.rooms = new_table(["主播", "房间号", "直播状态", "人气", "采集状态"], [0, 118, 110, 96, 209])
        self.rooms.cellDoubleClicked.connect(self.room_clicked)
        layout.addWidget(self.rooms)
        hint = label("双击按主播筛选互动记录。这里只列出左侧关注和当前画面墙的房间，移除后保留历史记录。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def log_panel(self):
        page = Surface(self, "table")
        self.stack.addWidget(page)
        layout = box(page, 10, 14)
        self.assets = label()
        self.assets.setWordWrap(True)
        self.path = label("", "muted")
        self.path.setWordWrap(True)
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.folder = button("打开数据目录", self.open_folder)
        layout.addWidget(self.assets)
        layout.addLayout(row((self.path, 1), self.folder))
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setPlaceholderText("等待本机互动…")
        layout.addWidget(self.logs)
        hint = label("日志仅在本次会话保留。隐藏到托盘、退出账号或关闭监控室时停止记录。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def open_folder(self):
        if self.link.directory:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.link.directory))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "room_bar"):
            self.adapt()

    def adapt(self):
        # Qt 的逻辑像素已包含系统缩放，按宿主实际分配的工作区重排。
        width, height = self.width(), self.height()
        compact = width < 780 or height < 670
        tight = height < 620
        margin, spacing = (7, 4) if compact else (16, 12)
        self.banner.layout().setContentsMargins(*((3, 2, 3, 3) if compact else (13, 10, 13, 10)))
        self.banner.layout().setSpacing(spacing)
        self.detail_column.layout().setContentsMargins(*((8, 7, 8, 10) if compact else (14, 13, 14, 16)))
        for index in (0, 1):
            self.metrics_bar.itemAt(index).layout().setSpacing(spacing)
        self.main.layout().setContentsMargins(margin, margin, margin, margin)
        self.main.layout().setSpacing(spacing)
        self.records_layout.setSpacing(spacing)
        self.detail_column.layout().setSpacing(spacing)
        self.wide = width >= 1120
        self.body.setDirection(QBoxLayout.LeftToRight if self.wide else QBoxLayout.BottomToTop)
        self.body.setSpacing(spacing)
        self.insights.setMinimumWidth(0)
        self.insights.setMaximumWidth(16777215)
        if self.wide:
            self.insights.setFixedWidth(max(332, min(470, width//4)))
        inner = width - self.insights.width() - spacing if self.wide else width
        for group, breakpoint in ((self.header, 650), (self.nav, 630), (self.metrics_bar, 520),
                                  (self.charts, 570), (self.filters_bar, 980), (self.choices, 680),
                                  (self.footer, 500), (self.room_bar, 510)):
            available = inner if group in (self.filters_bar, self.choices) else width
            vertical = available < breakpoint or (group is self.charts and self.wide)
            group.setDirection(QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight)
            group.setSpacing(spacing)
        side = 32 if compact else 40
        self.avatar.setFixedSize(side, side)
        self.avatar.setScaledContents(True)
        self.table.setMinimumHeight(96 if tight else 134)
        chart_height = max(172, min(238, height//4)) if self.wide else (132 if tight else 180)
        self.trend.setFixedHeight(chart_height)
        self.fit_ranking()
        for graphic in self.graphics[:3]:
            graphic.set_compact(width < 970 or tight)
        self.fit_graphics()
        if inner >= 980:
            self.room.setFixedWidth(min(260, max(190, inner//5)))
        else:
            self.room.setMinimumWidth(150)
            self.room.setMaximumWidth(16777215)
        self.charts.setAlignment(Qt.AlignTop)
        self.body.setAlignment(self.insights, Qt.AlignTop)
        self.table.verticalHeader().setDefaultSectionSize(47 if self.table.narrow_time else 41 if self.wide else 34)
        self.fit_table()
        notes = (width >= 840 or width < 520) and not tight
        for card, (value, note) in zip(self.cards, self.metrics):
            card.setFixedHeight((84 if compact else 94) if notes else 59)
            card.layout().setContentsMargins(*((9, 4, 9, 8) if compact else (14, 9, 14, 14)))
            value.setStyleSheet("font-size: 19px;" if compact else "")
            note.setVisible(notes)

    def fit_graphics(self):
        # 较长的金额与计数优先，装饰图形只用卡片的剩余空间。
        for graphic, (number, _) in zip(self.graphics, self.metrics):
            free = self.width()//4 - number.fontMetrics().horizontalAdvance(number.text()) - 46
            needed = graphic.sizeHint().width() if graphic is self.portraits else graphic.width()
            graphic.setVisible(self.width() >= 740 and free >= needed)

    def fit_ranking(self):
        rows = max(2, len(self.ranking.rows))
        height = min(39 + rows*47, max(180, self.height()-490), 420)
        self.ranking.setFixedHeight(height if self.wide else self.trend.height())

    def fit_table(self):
        self.table.setMaximumHeight(16777215)
        if self.wide:
            rows = max(3, len(self.items))
            self.table.setMaximumHeight(37 + rows * self.table.verticalHeader().defaultSectionSize())
            self.detail_column.layout().setAlignment(Qt.AlignTop)
            self.body.setAlignment(self.detail_column, Qt.AlignTop)
        else:
            self.detail_column.layout().setAlignment(Qt.AlignmentFlag(0))
            self.body.setAlignment(self.detail_column, Qt.AlignmentFlag(0))

    def closeEvent(self, ev):
        self.link.button.setChecked(False)
        super().closeEvent(ev)

    def switch(self, index):
        if self.tabs.value() != str(index):
            self.tabs.setValue(str(index))
            return
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.link.query()
        elif index == 1:
            self.room_rows()
        else:
            self.show_logs()

    def show_logs(self):
        self.logs.setPlainText("\n".join(reversed(self.link.logs)))

    def sign_in(self):
        self.link.ctx.request_login("bilibili", reauthenticate=self.link.blocked)

    def reset(self):
        self.return_from_report()
        if self.dialog:
            self.dialog.reject()
        self.faces = Faces()
        self.items = []
        self.names = {}
        self.version = -1
        self.day = None
        self.table.setRowCount(0)
        self.room_search.clear()
        self.rooms.setRowCount(0)
        self.logs.clear()
        self.clear_filters()
        self.debounce.stop()
        self.render_names({})
        self.count.setText("暂无记录")
        self.pager.hide()
        self.maxpage.setText("/ 1")
        self.page = self.pages = 1
        self.jump.setMaximum(1)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.graphics[0].set_days([])
        self.trend.set_series("近 14 天", [])
        self.ranking.set_rows([], reset=True)
        self.portraits.clear()
        self.fit_table()
        self.fit_ranking()
        self.rank_filter = None
        for number, note in self.metrics:
            number.setText("—")
            note.clear()
        self.user.clear()
        self.path.clear()
        self.avatar.clear()
        self.assets.clear()
        self.status.clear()

    def update_view(self):
        link, account = self.link, self.link.account
        uid = account.get("uid")
        self.refresh_faces()
        self.profile()
        user = "%s  ·  UID %s" % (account.get("uname", ""), uid) if uid else "监控室 B 站账号"
        self.user.setText(user)
        msg = link.message
        if not msg:
            if link.paused:
                msg = "已暂停采集"
            else:
                msg = "正在记录 · " + SCOPES[link.options["scope"]]
        self.status.setText(msg)
        self.login.setVisible(not uid and (not link.key or not link.key[1] or link.blocked))
        self.pause.set_action("resume" if link.paused else "pause", "继续采集" if link.paused else "暂停采集")
        self.pause.setVisible(bool(uid))
        self.report.setEnabled(bool(uid) and not link.exporting)
        self.report.set_action("report", "生成中…" if link.exporting else "查看报告")
        self.add.setEnabled(bool(uid and link.rooms))
        self.path.setText(link.directory or "验证账号后显示数据目录")
        self.folder.setEnabled(bool(link.directory))
        self.assets.setText("自动记录范围 · " + SCOPES[link.options["scope"]])
        if self.stack.currentIndex() == 1:
            self.room_rows()
        if self.stack.currentIndex() == 2:
            self.show_logs()

    def room_rows(self):
        if not hasattr(self, "rooms"):
            return
        text = self.room_search.text().casefold().strip()
        rows = [(rid, r) for rid, r in self.link.rooms.items()
                if not text or text in str(rid) or text in r["uname"].casefold()]
        rows.sort(key=lambda item: (item[1]["live"] is not True, item[1]["uname"]))
        self.scope.setText("当前 %d 间  ·  直播中 %d 间  ·  筛选结果 %d 间" % (
            len(self.link.rooms), sum(1 for r in self.link.rooms.values() if r["live"]), len(rows)))
        self.rooms.setRowCount(len(rows))
        for i, (rid, r) in enumerate(rows):
            live = r["live"]
            status = ("未登录" if not self.link.account else "已暂停" if self.link.paused else
                      "记录本机互动" if eligible(self.link.options["scope"], r) else "范围外")
            put(self.rooms, i, 0, r["uname"])
            self.rooms.item(i, 0).setIcon(self.faces.icon(rid, r["uname"]))
            put(self.rooms, i, 1, rid, "dim")
            put(self.rooms, i, 2, "直播中" if live else "待确认" if live is None else "未开播", "accent" if live else "dim")
            put(self.rooms, i, 3, r["viewers"] or "—", "dim")
            put(self.rooms, i, 4, status, "accent" if status == "记录本机互动" else "dim")

    def room_clicked(self, index, _col):
        self.select_room(int(self.rooms.item(index, 1).text()))

    def render_names(self, names):
        if self.names == names and self.room.count() == len(names)+1:
            return
        current = self.room.currentData()
        self.names = names
        self.room.blockSignals(True)
        self.room.clear()
        self.room.addItem("全部直播间", 0)
        for rid, name in sorted(names.items(), key=lambda x: x[1]):
            self.room.addItem(self.faces.icon(rid, name), f"{name} · {rid}" if name != str(rid) else str(rid), rid)
        self.room.setCurrentIndex(max(0, self.room.findData(current)))
        self.room.blockSignals(False)

    def select_room(self, rid):
        if rid:
            self.clear_filters()
            index = self.room.findData(rid)
            if index > 0:
                self.room.setCurrentIndex(index)
            else:
                # 从直播格首次打开时，账号的互动房间列表可能还未返回。
                self.pending_room = rid
            self.debounce.stop()
            self.switch(0)

    def filter_changed(self):
        self.pending_room = 0
        self.page = 1
        self.debounce.start(200 if self.sender() is self.search else 0)

    def clear_filters(self):
        self.pending_room = 0
        self.search.clear()
        self.range.reset()
        for w in (self.room, self.kind):
            w.setCurrentIndex(0)
        self.filter_changed()

    def filters(self):
        options = dict(kind=self.kind.currentText(), range=self.range.period,
                       search=self.search.text(), room=self.room.currentData() or 0, page=self.page)
        if options["range"] == CUSTOM:
            start, end = self.range.interval
            options.update(start_date=start.toString(Qt.ISODate), end_date=end.toString(Qt.ISODate))
        return options

    def go(self, page):
        if page != self.page and 1 <= page <= self.pages:
            self.page = page
            self.link.query()

    def results(self, data):
        self.version = data["version"]
        self.day = datetime.now(TZ).date()
        previous_room = self.room.currentData()
        self.render_names({int(k): v for k, v in data["names"].items()})
        if previous_room and not self.room.currentData():
            # 日期或类型变化使原选项失效时，明细也要按「全部直播间」重新查询。
            self.page = 1
            self.link.query()
            return
        if self.pending_room:
            index = self.room.findData(self.pending_room)
            self.pending_room = 0
            if index > 0:
                self.room.setCurrentIndex(index)
                return
            self.link.ctx.notify("该直播间暂无符合条件的记录。")
        self.page, self.pages = data["page"], data["pages"]
        self.pager.setVisible(self.pages > 1)
        self.jump.setMaximum(self.pages)
        self.jump.setValue(self.page)
        self.maxpage.setText("/ %d" % self.pages)
        self.prev.setEnabled(self.page > 1)
        self.next.setEnabled(self.page < self.pages)
        self.items = data["items"]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(self.items))
        for i, values in enumerate(self.items):
            stamp, rid, room, typ, body, amount, src, note = values
            put(self.table, i, 0, self.table.timestamp(stamp), "dim", stamp)
            put(self.table, i, 1, room, "ink", "%s · %d" % (room, rid))
            self.table.item(i, 1).setIcon(self.faces.icon(rid, room))
            put(self.table, i, 2, typ, "dim")
            put(self.table, i, 3, body, "ink", body + ("\n" + note if note else ""))
            put(self.table, i, 4, "¥%.2f" % amount if amount else "—", "ink" if amount else "dim",
                "¥%.3f" % amount if amount else "—")
            put(self.table, i, 5, src, "accent" if src == "补录" else "dim")
            if self.table.stacked:
                self.table.format_content(i)
        self.table.setUpdatesEnabled(True)
        self.fit_table()
        t, s = data["totals"], data["spend"]
        summary = [("{:,}".format(data["count"]), "今日 %d 条  ·  补录 %d 条" % (data["today"], t.get("manual",0))),
                   ("{:,}".format(t.get("弹幕", 0)), "进房 %d 次  ·  点赞 %d 次" % (t.get("进房",0), t.get("点赞",0))),
                   ("¥{:,.2f}".format(s["total"]), "礼物 %d  ·  SC %d  ·  上舰 %d" % (
                       t.get("礼物",0), t.get("醒目留言",0), t.get("上舰",0))),
                   (str(data["room_count"]), "本机记录 %d 条" % t.get("local",0))]
        for (number, note), (value, hint) in zip(self.metrics, summary):
            number.setText(value)
            note.setText(hint)
            number.setToolTip(value+" · "+hint)
        self.metrics[2][1].setToolTip("礼物 ¥%.2f  ·  SC ¥%.2f  ·  上舰 ¥%.2f" % (s["gift"], s["sc"], s["guard"]))
        size_hint = "    ·    每页 100 条" if self.pages > 1 else ""
        self.count.setText("共 %d 条%s" % (data["count"], size_hint) if self.items
                           else "没有匹配记录。可重置筛选，或在「直播间」查看采集状态。")
        self.graphics[0].set_days(data["recent"])
        period = {"全部时间": "全部", "自定义时间段": "自定义"}.get(data["period"], data["period"])
        self.trend.set_series("近 14 天" if period == "全部" else period, data["trend"])
        filters = self.filters()
        filters.pop("page")
        visits = not data["top"] or self.kind.currentText() == "进房"
        rows = data["visits"] if visits else [[rid, *values] for rid, values in zip(data["top_ids"], data["top"])]
        self.ranking.set_rows(rows, reset=filters != self.rank_filter, period=period,
                              visits=visits and (bool(rows) or self.kind.currentText() == "进房"))
        self.room_portraits()
        self.fit_graphics()
        self.fit_ranking()
        self.rank_filter = filters

    def export(self):
        if not self.link.account or self.link.exporting or self.report_view:
            return
        try:
            from .preview import ReportDialog, ReportView
        except ImportError:
            self.link.ctx.notify("报告预览需要监控室的 Qt WebEngine 组件")
            return
        period = {"今天": "day", "本周": "week", "本月": "month"}.get(self.range.period, "career")
        embedded = self.link.panel is not None and self.parentWidget() is self.link.panel
        view = self.report_view = ReportView(self, period, embedded)
        if embedded:
            self.scroll.hide()
            self.layout().addWidget(view)
            view.show()
            view.back.setFocus()
        else:
            self.dialog = ReportDialog(self, view)
            self.dialog.finished.connect(self.report_closed)
            self.dialog.open()
        view.request()

    def return_from_report(self):
        if not self.report_view or self.dialog:
            return False
        view, self.report_view = self.report_view, None
        view.shutdown()
        self.layout().removeWidget(view)
        view.hide()
        view.deleteLater()
        self.scroll.show()
        self.report.setFocus()
        return True

    def report_closed(self):
        form = self.sender()
        if self.dialog is form:
            self.report_view.shutdown()
            self.report_view = None
            self.dialog = None
        form.deleteLater()

    def report_ready(self, msg):
        if self.report_view:
            self.report_view.display_report(msg)

    def prompt(self, dialog):
        self.dialog = dialog
        try:
            return dialog.exec()
        finally:
            self.dialog = None
            dialog.deleteLater()

    def manual(self):
        form = Manual(self)
        if self.prompt(form) == QDialog.Accepted:
            self.link.send("manual", data=form.values())

    def duplicate(self, data, count):
        dialog = Popup("疑似重复记录", self)
        dialog.container.addWidget(label("附近已有 %d 条相似记录。确认这是另一笔互动吗？" % count))
        dialog.buttons("仍然保存")
        dialog.cancel.setDefault(True)
        if self.prompt(dialog) == QDialog.Accepted:
            self.link.send("manual", data=data, confirmed=True)

    def settings(self):
        form = Settings(self)
        if self.prompt(form) == QDialog.Accepted:
            self.link.apply_settings(form.values())
