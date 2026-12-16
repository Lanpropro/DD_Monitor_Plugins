"""Qt 功能页。页面关闭仅收起视图，采集由宿主会话控制。"""
import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QUrl, QDate, QDateTime, QSize
from html import escape
from PySide6.QtGui import (QColor, QPainter, QPainterPath, QPen, QPixmap, QDesktopServices,
                            QLinearGradient, QTextCharFormat)
from PySide6.QtWidgets import (
    QWidget, QDialog, QLabel, QFrame, QLineEdit, QPushButton, QComboBox, QDoubleSpinBox,
    QFormLayout, QVBoxLayout, QHBoxLayout, QDateEdit, QDateTimeEdit, QDialogButtonBox, QSpinBox,
    QHeaderView, QTableWidget, QTableWidgetItem, QAbstractItemView, QStackedWidget,
    QPlainTextEdit, QCheckBox, QMessageBox, QScrollArea, QSizePolicy, QCalendarWidget,
    QBoxLayout, QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle,
)
TZ = timezone(timedelta(hours=8))
INK = "#edf3ff"
DIM = "#98abc3"
CYAN = "#53ddce"
PINK = "#ff8daa"
GOLD = "#ffc272"
BLUE = "#8fb5ff"
STYLE = """
QWidget#ddpage, QDialog#ddpopup { background: #0d1523; }
QWidget#ddpage QWidget, QDialog#ddpopup QWidget {
  color: #e4edf9; font-family: "Microsoft YaHei UI"; font-size: 13px;
}
QLabel, QWidget#blank, QStackedWidget { background: transparent; border: none; }
QWidget#ddpage QLabel[role=title] { font-size: 21px; font-weight: 700; }
QWidget#ddpage QLabel[role=metric] { font-family: "Segoe UI"; font-size: 24px; font-weight: 700; }
QWidget#ddpage QLabel[role=muted], QDialog#ddpopup QLabel[role=muted] { color: #9eafc6; font-size: 12px; }
QWidget#ddpage QLabel[role=status] { color: #5ae2ce; font-size: 13px; font-weight: 600; }
QWidget#ddpage QLabel[role=warn] { color: #ffc272; font-size: 13px; }
QFrame#block { background: #151f30; border: 1px solid #25334a; border-radius: 11px; }
QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QDateTimeEdit {
 background: #192638; border: 1px solid #30415a; border-radius: 7px; min-height: 30px; padding: 0 9px;
}
QPushButton:hover, QComboBox:hover, QLineEdit:focus, QSpinBox:focus { background: #20334b; border-color: #51708f; }
QPushButton:pressed { background: #314861; }
QWidget#ddpage QPushButton#primary, QDialog#ddpopup QPushButton#primary { color: #082826; background: #53ddce; font-weight: 700; border: none; padding: 1px 14px; }
QWidget#ddpage QPushButton#primary:hover { background: #83ecdf; }
QWidget#ddpage QPushButton#tab { border: none; font-weight: 600; background: transparent; color: #9caec8; padding: 0 12px; }
QWidget#ddpage QPushButton#tab:checked { background:#21344a; color: #78e5dc; }
QWidget#ddpage QPushButton#tab:hover { color: #e3efff; }
QWidget#ddpage QPushButton:disabled, QWidget#ddpage QPushButton#primary:disabled { color: #6f8299; background: #1a2638; }
QComboBox, QDateTimeEdit { padding-right: 20px; }
QComboBox QAbstractItemView, QCalendarWidget, QMessageBox, QFileDialog { background: #192638; color: #edf3ff; selection-background-color: #275459; }
QTableWidget, QPlainTextEdit { border: 1px solid #25354b; background: #121d2d; alternate-background-color: #152132; selection-background-color:#274459; selection-color:#f8fbff; border-radius: 8px; gridline-color:#1b2c43; }
QHeaderView::section { background:#1b2a3e; border:none; color:#a9bcd4; padding: 6px 9px; font: 12px "Microsoft YaHei UI"; }
QTableWidget::item { padding: 0px 8px; border:none; }
QScrollBar:vertical { background:#131f30; width:10px; margin:0; }
QScrollBar::handle:vertical { background:#39516b; min-height:24px; border-radius:4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QListWidget#ranking { background: transparent; border: 0; outline: 0; }
QListWidget#ranking QScrollBar:vertical { background: #203046; width: 11px; border-radius: 5px; }
QListWidget#ranking QScrollBar::handle:vertical { background: #58849b; min-height: 22px; border-radius: 5px; }
QListWidget#ranking QScrollBar::handle:vertical:hover, QListWidget#ranking QScrollBar::handle:vertical:pressed { background: #53ddce; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QWidget#ddpage QLabel[role=chartTitle] { font-weight: 700; color: #edf3ff; }
QScrollArea { border:none; background:transparent; }
"""
CALENDAR_STYLE = """
QCalendarWidget { background: #192638; color: #edf3ff; }
QCalendarWidget QWidget#qt_calendar_navigationbar { background: #20334b; }
QCalendarWidget QAbstractItemView {
  background: #151f30; alternate-background-color: #20334b; color: #e4edf9;
  selection-background-color: #53ddce; selection-color: #082826; outline: none;
}
QCalendarWidget QAbstractItemView:disabled { color: #778ba6; }
QCalendarWidget QToolButton { color: #edf3ff; padding: 4px; border: none; }
QCalendarWidget QToolButton:hover { background: #315066; }
QCalendarWidget QMenu { background: #192638; color: #edf3ff; }
QCalendarWidget QMenu::item:selected { background: #275459; }
QCalendarWidget QAbstractItemView::item:hover { background: #274b60; }
QCalendarWidget QAbstractItemView::item:selected { background: #53ddce; color: #082826; }
QCalendarWidget QToolButton#qt_calendar_prevmonth, QCalendarWidget QToolButton#qt_calendar_nextmonth {
  background: #a4c8dd; border-radius: 5px; margin: 3px;
}
"""


def label(text="", role=""):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(str(text))
    if role:
        w.setProperty("role", role)
    return w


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


def button(text, callback, name=""):
    w = QPushButton(text)
    w.setCursor(Qt.PointingHandCursor)
    if name:
        w.setObjectName(name)
    w.clicked.connect(lambda _checked=False: callback())
    return w


def row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        if widget is None:
            layout.addStretch()
        elif isinstance(widget, QBoxLayout):
            layout.addLayout(widget)
        elif isinstance(widget, tuple):
            layout.addWidget(*widget)
        else:
            layout.addWidget(widget)
    return layout


def box(parent, spacing=10, margins=0):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margins, margins, margins, margins)
    layout.setSpacing(spacing)
    return layout


def combo(items):
    w = QComboBox()
    w.addItems(items)
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    return w


def date_picker():
    edit = QDateEdit()
    edit.setDisplayFormat("yyyy-MM-dd")
    edit.setCalendarPopup(True)
    edit.setFixedWidth(142)
    edit.setMinimumDate(QDate(2009, 1, 1))
    edit.setKeyboardTracking(False)
    calendar = edit.calendarWidget()
    calendar.setStyleSheet(CALENDAR_STYLE)
    calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    calendar.setMinimumSize(292, 240)
    weekend = QTextCharFormat()
    weekend.setForeground(QColor(PINK))
    for day in (Qt.Saturday, Qt.Sunday):
        calendar.setWeekdayTextFormat(day, weekend)
    return edit


class RecordTable(QTableWidget):
    """根据实际视口（包括滚动条占用的空间）分配列宽。"""
    def __init__(self, sizes):
        super().__init__(0, len(sizes))
        self.preferred = sizes
        self.narrow_time = False
        self.stacked = False

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if not hasattr(self, "preferred"):
            return
        width = self.viewport().width()
        if len(self.preferred) == 6:
            narrow = width < 580
            stacked = width < 450
            sizes = (self.preferred if width >= 740 else
                     [153, 98, 72, 0, 78, 54] if not narrow else
                     [96, 84, 72, 0, 66, 53] if not stacked else [96, 74, 70, 0, 0, 0])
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
    item = QTableWidgetItem(text.replace("\n", " "))
    tip = text if tooltip is None else tooltip
    item.setToolTip("<qt>" + escape(tip).replace("\n", "<br>") + "</qt>")
    if color:
        item.setForeground(QColor(color))
    table.setItem(i, j, item)


class RoomRow(QStyledItemDelegate):
    """只绘制视口中的排行，滚动与拖动交给 Qt。"""
    def sizeHint(self, option, index):
        return QSize(1, 29)

    def paint(self, p, option, index):
        name, count, peak = index.data(Qt.UserRole)
        rank = index.row() + 1
        color = (CYAN, BLUE, PINK)[rank-1] if rank <= 3 else "#9dbbd8"
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(option.rect.topLeft())
        width = option.rect.width() - 6
        if option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#20334b"))
            p.drawRoundedRect(QRectF(0, 0, width, 28), 5, 5)
        font = option.font
        font.setPixelSize(12)
        p.setFont(font)
        fm = p.fontMetrics()
        start = max(31, fm.horizontalAdvance(str(index.model().rowCount())) + 12)
        amount = f"{count:,}"
        available = width - start - fm.horizontalAdvance(amount) - 14
        p.setPen(QColor(color))
        p.drawText(4, 16, f"{rank:02d}")
        p.drawText(width - fm.horizontalAdvance(amount) - 4, 16, amount)
        p.setPen(QColor(INK))
        p.drawText(start, 16, fm.elidedText(name, Qt.ElideRight, max(0, available)))
        p.setPen(Qt.NoPen)
        length = max(1, width - start - 4)
        p.setBrush(QColor("#2b3c55"))
        p.drawRoundedRect(QRectF(start, 21, length, 3), 1.5, 1.5)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(start, 21, max(3, length*count/peak), 3), 1.5, 1.5)
        p.restore()


class RoomRanking(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("block")
        layout = box(self, 4)
        layout.setContentsMargins(10, 7, 8, 6)
        self.count = label("0 间", "muted")
        layout.addLayout(row(label("互动最多的直播间", "chartTitle"), None, self.count))
        self.list = QListWidget()
        self.list.setObjectName("ranking")
        self.list.setAccessibleName("按互动数量降序排列的直播间")
        self.list.setItemDelegate(RoomRow(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.list.setMouseTracking(True)
        self.list.verticalScrollBar().setSingleStep(29)
        self.empty = label("暂无互动", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.empty, 1)
        self.rows = None
        self.set_rows([])

    def set_rows(self, rows, reset=False):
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
        for rank, (name, count) in enumerate(rows, 1):
            title = f"{rank:02d}   {name}  ·  {count:,} 条"
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, (name, count, rows[0][1]))
            item.setToolTip("<qt>" + escape(title) + "</qt>")
            self.list.addItem(item)
        self.list.doItemsLayout()
        bar.setValue(position)
        self.list.setUpdatesEnabled(True)


class Trend(QFrame):
    """按 UTC+8 展示近 14 日留痕，零值不虚构趋势。"""
    def __init__(self):
        super().__init__()
        self.setObjectName("block")
        self.setMouseTracking(True)
        self.hover_day = None
        self.data = []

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
            p.setPen(QColor(col))
            p.drawText(x, y, str(s))
        text(13, 22, "近 14 天记录", INK, 13, True)
        p.setPen(QColor("#2b3c55"))
        for y in (39, int(rect.center().y()), bottom):
            p.drawLine(16, y, w-16, y)
        if self.data and any(v for _, v in self.data):
            maximum = max(v for _, v in self.data)
            pts = [QPointF(rect.left() + rect.width()*i/(len(self.data)-1),
                           rect.bottom() - rect.height()*v/maximum)
                   for i, (_, v) in enumerate(self.data)]
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            fill = QPainterPath(path)
            fill.lineTo(pts[-1].x(), bottom+1)
            fill.lineTo(pts[0].x(), bottom+1)
            grad = QLinearGradient(0, 39, 0, bottom+1)
            grad.setColorAt(0, QColor(83,221,206,93))
            grad.setColorAt(1, QColor(83,221,206,5))
            p.fillPath(fill, grad)
            p.setPen(QPen(QColor(CYAN), 2))
            p.drawPath(path)
            p.setBrush(QColor("#142032"))
            for pt in pts:
                p.drawEllipse(pt, 2.7, 2.7)
            for i in (0, 4, 9, 13):
                text(int(pts[i].x())-14, bottom+19, self.data[i][0], DIM, 11)
            if self.hover_day is None or w >= 400:
                text(w-104, 22, f"峰值   {maximum:,} 条", CYAN)
            if self.hover_day is not None and self.hover_day < len(pts):
                pt = pts[self.hover_day]
                date, count = self.data[self.hover_day]
                p.setPen(QPen(QColor("#6ab7bb"), 1, Qt.DashLine))
                p.drawLine(QPointF(pt.x(), 34), QPointF(pt.x(), bottom+4))
                p.setPen(QPen(QColor(INK), 1.5))
                p.setBrush(QColor(CYAN))
                p.drawEllipse(pt, 4.5, 4.5)
                caption = f"{date}   ·   互动 {count:,} 条"
                width = p.fontMetrics().horizontalAdvance(caption) + 20
                right = w - (112 if w >= 400 else 9)
                left = max(102, min(pt.x() - width/2, right - width))
                tag = QRectF(left, 5, width, 25)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#20454e"))
                p.drawRoundedRect(tag, 6, 6)
                p.setPen(QColor("#a2fff3"))
                p.drawText(tag, Qt.AlignCenter, caption)
        else:
            text(22, int(rect.center().y()), "近 14 天暂无记录", DIM)
        p.end()


class Popup(QDialog):
    def __init__(self, title, parent):
        super().__init__(parent)
        self.setObjectName("ddpopup")
        self.setStyleSheet(STYLE)
        self.setWindowTitle(title)
        self.setMinimumWidth(min(480, max(300, parent.width()-24)))
        self.container = box(self, 14, 22)
        self.form = QFormLayout()
        self.form.setSpacing(12)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.container.addLayout(self.form)

    def buttons(self, accept="保存"):
        bar = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bar.button(QDialogButtonBox.Ok).setText(accept)
        bar.button(QDialogButtonBox.Ok).setObjectName("primary")
        bar.button(QDialogButtonBox.Cancel).setText("取消")
        bar.accepted.connect(self.accept)
        bar.rejected.connect(self.reject)
        self.container.addWidget(bar)


class Manual(Popup):
    def __init__(self, page):
        super().__init__("手动补录 · 当前 B 站账号", page)
        self.room = combo([])
        for rid, info in page.link.rooms.items():
            self.room.addItem("%s  ·  %d" % (info["uname"], rid), rid)
        self.room.setCurrentIndex(max(0, self.room.findData(page.room.currentData())))
        self.kind = combo(["弹幕", "礼物", "醒目留言", "上舰", "进入直播间"])
        self.date = QDateTimeEdit()
        self.date.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.date.setDateTime(QDateTime.fromString(datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                                                  "yyyy-MM-dd HH:mm:ss"))
        self.body = QLineEdit()
        self.body.setMaxLength(1000)
        self.price = QDoubleSpinBox()
        self.price.setDecimals(3)
        self.price.setRange(0, 99999999)
        self.count = QSpinBox()
        self.count.setRange(1, 999999)
        self.note = QLineEdit()
        self.note.setMaxLength(500)
        self.estimated = QCheckBox("时间或金额为估算值")
        for key, val in (("直播间", self.room), ("类型", self.kind), ("北京时间", self.date),
                         ("内容", self.body), ("总金额（元）", self.price), ("数量 / 月数", self.count),
                         ("备注", self.note)):
            self.form.addRow(key, val)
        self.form.addRow("", self.estimated)
        self.error = label("", "warn")
        self.container.addWidget(self.error)
        self.buttons("保存记录")
        self.kind.currentIndexChanged.connect(self.change)
        self.change()

    def change(self):
        i = self.kind.currentIndex()
        self.price.setEnabled(i in (1, 2, 3))
        self.price.setValue(0)
        self.count.setEnabled(i in (1, 3))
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
        return dict(time=self.date.dateTime().toString("yyyy-MM-dd HH:mm:ss"), room=self.room.currentData(),
                    type=self.kind.currentText(), content=self.body.text(), amount=self.price.value(),
                    quantity=self.count.value(), estimated=self.estimated.isChecked(), note=self.note.text())


class Settings(Popup):
    def __init__(self, page):
        super().__init__("DD轨迹设置", page)
        options = page.link.options
        self.path = label(page.link.directory or page.link.root)
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.form.addRow("数据目录", self.path)
        self.refresh = QSpinBox()
        self.refresh.setRange(1, 60)
        self.refresh.setValue(options["refresh"])
        self.refresh.setSuffix(" 秒")
        self.split = QSpinBox()
        self.split.setRange(1, 1024)
        self.split.setValue(options["split"])
        self.split.setSuffix(" MiB")
        self.form.addRow("明细刷新间隔", self.refresh)
        self.form.addRow("单个记录文件上限", self.split)
        note = label("数据按 UID 保存。请在监控室「设置 → 数据与存储」迁移数据目录。\n房间和登录由监控室管理。隐藏到托盘时暂停采集。", "muted")
        note.setWordWrap(True)
        self.container.addWidget(note)
        self.buttons()

    def values(self):
        return dict(refresh=self.refresh.value(), split=self.split.value())


class Dashboard(QWidget):
    def __init__(self, bridge):
        super().__init__()
        self.link = bridge
        self.setObjectName("ddpage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(STYLE)
        self.dialog = None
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
        self.main = main
        layout = box(main, 11, 17)
        self.avatar = label()
        self.avatar.setFixedSize(40, 40)
        self.user = FitLabel("muted")
        self.pause = button("暂停采集", bridge.pause)
        self.login = button("登录 B 站", self.sign_in, "primary")
        self.report = button("生成报告", self.export, "primary")
        self.header = row(row(self.avatar, label("DD轨迹", "title"), (self.user, 1)),
                          row(self.login, self.pause, self.report, button("设置", self.settings)))
        self.header.setStretch(0, 1)
        layout.addLayout(self.header)
        self.status = FitLabel("status")
        self.tabs = [button(text, lambda i=i: self.switch(i), "tab")
                     for i, text in enumerate(("互动记录", "直播间", "采集日志"))]
        for w in self.tabs:
            w.setCheckable(True)
        self.tabs[0].setChecked(True)
        self.add = button("＋ 补录", self.manual)
        self.nav = row(row(*self.tabs), row((self.status, 1), self.add, button("刷新", bridge.refresh)))
        self.nav.setStretch(1, 1)
        layout.addLayout(self.nav)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.records()
        self.room_list()
        self.log_panel()
        self.reset()
        self.adapt()

    def records(self):
        page = QWidget()
        page.setObjectName("blank")
        self.stack.addWidget(page)
        layout = box(page, 10)
        self.records_layout = layout
        self.metrics = []
        self.cards = []
        for name in ("记录总数", "弹幕", "消费金额", "互动直播间"):
            card = QFrame()
            card.setObjectName("block")
            card.setFixedHeight(94)
            col = box(card, 0, 10)
            number, note = label("—", "metric"), label("", "muted")
            for w in (number, note):
                w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            col.addWidget(label(name, "muted"))
            col.addWidget(number)
            col.addWidget(note)
            self.cards.append(card)
            self.metrics.append((number, note))
        self.metrics_bar = row(*(row((a, 1), (b, 1)) for a, b in (self.cards[:2], self.cards[2:])))
        self.metrics_bar.setStretch(0, 1)
        self.metrics_bar.setStretch(1, 1)
        layout.addLayout(self.metrics_bar)
        self.trend = Trend()
        self.ranking = RoomRanking()
        self.charts = row((self.trend, 3), (self.ranking, 2))
        layout.addLayout(self.charts)
        self.range = combo(["全部时间", "今天", "近 7 天", "本月", "自定义时间段"])
        self.kind = combo(["全部类型", "弹幕", "礼物", "醒目留言", "上舰", "进房", "点赞", "互动", "消费", "手动补录"])
        self.room = combo([])
        self.room.setMinimumWidth(122)
        self.room.setToolTip("默认列出所选日期内有弹幕、礼物、醒目留言、上舰或点赞的直播间。"
                             "单独选择互动类型后，列出有该类记录的直播间。")
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索主播、房间号、内容或备注")
        self.search.setMaxLength(120)
        self.search.setClearButtonEnabled(True)
        self.range.setFixedWidth(136)
        self.kind.setFixedWidth(126)
        self.choices = row(row(self.range, self.kind), (self.room, 1))
        self.filters_bar = row(self.choices, row((self.search, 1), button("重置", self.clear_filters)))
        self.filters_bar.setStretch(0, 3)
        self.filters_bar.setStretch(1, 2)
        layout.addLayout(self.filters_bar)
        self.date_bar = QWidget()
        self.start_date, self.end_date = date_picker(), date_picker()
        for edit in (self.start_date, self.end_date):
            edit.dateChanged.connect(self.date_changed)
        self.date_hint = label("北京时间，含首尾两天", "muted")
        self.date_bar.setToolTip(self.date_hint.text())
        self.dates = dates = row(row(label("开始日期", "muted"), self.start_date, None),
                                 row(label("结束日期", "muted"), self.end_date, None),
                                 self.date_hint, None)
        dates.setContentsMargins(0, 0, 0, 0)
        self.date_bar.setLayout(dates)
        self.date_bar.hide()
        layout.addWidget(self.date_bar)
        self.range.currentTextChanged.connect(lambda value: self.date_bar.setVisible(value == "自定义时间段"))
        for w in (self.range, self.kind, self.room):
            w.currentIndexChanged.connect(self.filter_changed)
        self.search.textChanged.connect(self.filter_changed)
        self.table = new_table(["北京时间", "直播间", "类型", "互动内容", "金额", "来源"],
                               [161, 132, 88, 0, 94, 78])
        self.table.setMinimumHeight(134)
        self.table.cellDoubleClicked.connect(self.details)
        self.table.setToolTip("双击记录查看详情")
        layout.addWidget(self.table, 1)
        self.count = FitLabel("muted")
        self.prev = button("上一页", lambda: self.go(self.page-1))
        self.next = button("下一页", lambda: self.go(self.page+1))
        self.jump = QSpinBox()
        self.jump.setFixedWidth(95)
        self.jump.setMinimum(1)
        self.jump.editingFinished.connect(lambda: self.go(self.jump.value()))
        self.maxpage = label("/ 1", "muted")
        self.footer = row((self.count, 1), row(self.prev, self.jump, self.maxpage, self.next))
        layout.addLayout(self.footer)

    def room_list(self):
        page = QWidget()
        page.setObjectName("blank")
        self.stack.addWidget(page)
        layout = box(page)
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
        hint = label("双击打开个人记录。添加或移除直播间请使用监控室左侧列表，移除后保留历史记录。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def log_panel(self):
        page = QWidget()
        page.setObjectName("blank")
        self.stack.addWidget(page)
        layout = box(page)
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
        self.logs.setPlaceholderText("等待账号验证或直播间开播…")
        layout.addWidget(self.logs)
        hint = label("日志仅在本次会话保留。采集连接在隐藏到托盘、退出账号或关闭监控室时停止。", "muted")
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
        margin, spacing = (9, 6) if compact else (17, 10)
        self.main.layout().setContentsMargins(margin, margin, margin, margin)
        self.main.layout().setSpacing(spacing)
        self.records_layout.setSpacing(spacing)
        for group, breakpoint in ((self.header, 480), (self.nav, 535), (self.metrics_bar, 520),
                                  (self.charts, 570), (self.filters_bar, 740), (self.choices, 455),
                                  (self.dates, 478), (self.footer, 412), (self.room_bar, 510)):
            group.setDirection(QBoxLayout.TopToBottom if width < breakpoint else QBoxLayout.LeftToRight)
            group.setSpacing(spacing)
        side = 32 if compact else 40
        self.avatar.setFixedSize(side, side)
        self.avatar.setScaledContents(True)
        self.date_hint.setVisible(width >= 650)
        self.table.setMinimumHeight(96 if tight else 134)
        chart_height = 39 + 29 * (3 if height < 730 else 4 if height < 900 else 6)
        self.trend.setFixedHeight(chart_height)
        self.ranking.setFixedHeight(chart_height)
        notes = (width >= 840 or width < 520) and not tight
        for card, (value, note) in zip(self.cards, self.metrics):
            card.setFixedHeight((84 if compact else 94) if notes else 59)
            card.layout().setContentsMargins(*([6 if compact else 10]*4))
            value.setStyleSheet("font-size: 19px;" if compact else "")
            note.setVisible(notes)

    def closeEvent(self, ev):
        self.link.button.setChecked(False)
        super().closeEvent(ev)

    def switch(self, index):
        for i, w in enumerate(self.tabs):
            w.setChecked(i == index)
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
        if self.dialog:
            self.dialog.reject()
        self.items = []
        self.names = {}
        self.version = -1
        self.day = None
        self.table.setRowCount(0)
        self.room_search.clear()
        self.rooms.setRowCount(0)
        self.logs.clear()
        self.clear_filters()
        self.render_names({})
        self.count.setText("暂无记录")
        self.maxpage.setText("/ 1")
        self.jump.setMaximum(1)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.trend.data = []
        self.trend.hover_day = None
        self.trend.update()
        self.ranking.set_rows([], reset=True)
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
        connected = list(link.states.values()).count("采集中")
        live = sum(1 for r in link.rooms.values() if r["live"] is True)
        avatar = QPixmap()
        if account.get("_avatar_data_uri"):
            avatar.loadFromData(base64.b64decode(account["_avatar_data_uri"].split(",")[-1]))
        if avatar.isNull():
            avatar.load(str(Path(link.entry).with_name("icon.png")))
        scale = self.devicePixelRatioF()
        px = round(38 * scale)
        avatar = avatar.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        avatar.setDevicePixelRatio(scale)
        self.avatar.setPixmap(avatar)
        user = "%s  ·  UID %s" % (account.get("uname", ""), uid) if uid else "监控室 B 站账号"
        self.user.setText(user)
        msg = link.message
        if not msg:
            if link.paused:
                msg = "已暂停采集"
            elif not link.rooms:
                msg = "请在左侧添加 B 站直播间"
            elif not live and not connected:
                msg = "等待开播  ·  %d 个房间" % len(link.rooms)
            elif not connected:
                msg = "正在连接  ·  %d 个直播间" % live
            else:
                msg = "●  采集中   %d / %d  间" % (connected, max(connected, live))
        self.status.setText(msg)
        self.login.setVisible(not uid and (not link.key or not link.key[1] or link.blocked))
        self.pause.setText("继续采集" if link.paused else "暂停采集")
        self.pause.setVisible(bool(uid))
        self.report.setEnabled(bool(uid) and not link.exporting)
        self.report.setText("生成中…" if link.exporting else "生成报告")
        self.add.setEnabled(bool(uid and link.rooms))
        self.path.setText(link.directory or "验证账号后显示数据目录")
        self.folder.setEnabled(bool(link.directory))
        self.assets.setText("B 币   %s     ·     直播等级   %s     ·     财富等级   %s     ·     亲密度   %s" % (
            account.get("billCoin", "—"), account.get("user_level", "—"),
            (account.get("wealth_info") or {}).get("level", "—"), account.get("user_intimacy", "—")))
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
        self.scope.setText("已添加 %d 间  ·  直播中 %d 间  ·  筛选结果 %d 间" % (
            len(self.link.rooms), sum(1 for r in self.link.rooms.values() if r["live"]), len(rows)))
        self.rooms.setRowCount(len(rows))
        for i, (rid, r) in enumerate(rows):
            live = r["live"]
            status = self.link.states.get(rid) or ("未登录" if not self.link.account else
                      "已暂停" if self.link.paused else "等待开播" if not live else "等待连接")
            put(self.rooms, i, 0, r["uname"])
            put(self.rooms, i, 1, rid, DIM)
            put(self.rooms, i, 2, "直播中" if live else "待确认" if live is None else "未开播", PINK if live else DIM)
            put(self.rooms, i, 3, r["viewers"] or "—", DIM)
            put(self.rooms, i, 4, status, CYAN if status == "采集中" else DIM)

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
            self.room.addItem(f"{name} · {rid}" if name != str(rid) else str(rid), rid)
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
            self.switch(0)

    def date_changed(self, day):
        if self.range.currentText() != "自定义时间段":
            return
        if self.start_date.date() > self.end_date.date():
            other = self.end_date if self.sender() is self.start_date else self.start_date
            other.setDate(day)
        self.filter_changed()

    def filter_changed(self):
        self.pending_room = 0
        self.page = 1
        self.debounce.start(200)

    def clear_filters(self):
        self.pending_room = 0
        self.search.clear()
        for w in (self.room, self.range, self.kind):
            w.setCurrentIndex(0)
        now = datetime.now(TZ)
        today = QDate(now.year, now.month, now.day)
        self.start_date.setDate(today.addDays(-29))
        self.end_date.setDate(today)
        self.page = 1

    def filters(self):
        options = dict(kind=self.kind.currentText(), range=self.range.currentText(),
                       search=self.search.text(), room=self.room.currentData() or 0, page=self.page)
        if options["range"] == "自定义时间段":
            options.update(start_date=self.start_date.date().toString(Qt.ISODate),
                           end_date=self.end_date.date().toString(Qt.ISODate))
        return options

    def go(self, page):
        if page != self.page and 1 <= page <= self.pages:
            self.page = page
            self.link.query()

    def results(self, data):
        self.version = data["version"]
        self.day = datetime.now().date()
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
            self.link.ctx.notify("该直播间暂无弹幕、礼物、醒目留言、上舰或点赞，可选择其他类型查询。")
        self.page, self.pages = data["page"], data["pages"]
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
            put(self.table, i, 0, self.table.timestamp(stamp), DIM, stamp)
            put(self.table, i, 1, room, INK, "%s · %d" % (room, rid))
            put(self.table, i, 2, typ, {"弹幕": CYAN, "上舰": BLUE, "礼物": GOLD, "醒目留言": PINK}.get(typ, DIM))
            put(self.table, i, 3, body, INK, body + ("\n" + note if note else ""))
            put(self.table, i, 4, "¥%.2f" % amount if amount else "—", GOLD if amount else DIM)
            put(self.table, i, 5, src, BLUE if src == "补录" else DIM)
            if self.table.stacked:
                self.table.format_content(i)
        self.table.setUpdatesEnabled(True)
        t, s = data["totals"], data["spend"]
        summary = [("{:,}".format(data["count"]), "今日 %d 条  ·  补录 %d 条" % (data["today"], t.get("manual",0))),
                   ("{:,}".format(t.get("弹幕", 0)), "进房 %d 次  ·  点赞 %d 次" % (t.get("进房",0), t.get("点赞",0))),
                   ("¥{:,.2f}".format(s["total"]), "礼物 %d  ·  SC %d  ·  上舰 %d" % (
                       t.get("礼物",0), t.get("醒目留言",0), t.get("上舰",0))),
                   (str(data["room_count"]), "实时采集 %d 条" % t.get("live",0))]
        for (number, note), (value, hint) in zip(self.metrics, summary):
            number.setText(value)
            note.setText(hint)
            number.setToolTip(value+" · "+hint)
        self.metrics[2][1].setToolTip("礼物 ¥%.2f  ·  SC ¥%.2f  ·  上舰 ¥%.2f" % (s["gift"], s["sc"], s["guard"]))
        self.count.setText("共 %d 条    ·    每页 100 条    ·    双击查看详情" % data["count"] if self.items
                           else "没有匹配记录。可重置筛选，或在「直播间」查看采集状态。")
        self.trend.data = data["trend"]
        self.trend.update()
        filters = self.filters()
        filters.pop("page")
        self.ranking.set_rows(data["top"], reset=filters != self.rank_filter)
        self.rank_filter = filters

    def export(self):
        if self.link.account and not self.link.exporting:
            self.link.exporting = True
            self.link.update_view()
            self.link.send("report", period="career")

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
        dialog = QMessageBox(QMessageBox.Question, "疑似重复记录",
            "附近已有 %d 条相似记录。确认这是另一笔互动吗？" % count,
            QMessageBox.Yes | QMessageBox.No, self)
        dialog.setDefaultButton(QMessageBox.No)
        dialog.button(QMessageBox.Yes).setText("仍然保存")
        dialog.button(QMessageBox.No).setText("取消")
        if self.prompt(dialog) == QMessageBox.Yes:
            self.link.send("manual", data=data, confirmed=True)

    def settings(self):
        form = Settings(self)
        if self.prompt(form) == QDialog.Accepted:
            self.link.apply_settings(form.values())

    def details(self, index, _column):
        stamp, rid, room, typ, text, amount, src, note = self.items[index]
        dialog = Popup("互动详情", self)
        for name, value in (("时间", stamp), ("直播间", "%s · %d" % (room, rid)),
                            ("来源", src), ("类型", typ), ("内容", text),
                            ("金额", "¥%.3f" % amount), ("备注", note or "—")):
            item = label(value)
            item.setMaximumWidth(520)
            item.setWordWrap(True)
            item.setTextInteractionFlags(Qt.TextSelectableByMouse)
            dialog.form.addRow(name, item)
        dialog.container.addWidget(button("关闭", dialog.accept))
        self.prompt(dialog)
