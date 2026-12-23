"""监控室组件和 DD轨迹单页设置。"""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QRectF, QPointF
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QBoxLayout, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QSizePolicy, QSpinBox, QVBoxLayout, QWidget)
from ddm import theme, ui
from ddm.ui import (ActionButton, AnimatedDialog, HintLabel, SegmentedControl, SelectControl, SettingsSurface,
                    StepperControl, TitleLabel)

from .rooms import SCOPES


def label(text="", role=""):
    w = TitleLabel() if role == "title" else HintLabel() if role == "muted" else QLabel()
    w.setWordWrap(False)
    w.setTextFormat(Qt.PlainText)
    w.setText(str(text))
    w.setProperty("role", role)
    return w


def button(text, callback, name=""):
    w = ActionButton(text)
    if name == "primary":
        w.setObjectName("PrimaryButton")
    w.clicked.connect(lambda _checked=False: callback())
    return w


class GlyphButton(ActionButton):
    """按主题色绘制 18 像素线性图标，状态和按钮名称同步。"""
    def __init__(self, kind):
        super().__init__("")
        self.kind = kind
        self.setFixedSize(34, 34)
        self.setObjectName("NavigationButton")

    def set_action(self, kind, name):
        self.kind = kind
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(1 if self.isEnabled() else .35)
        color = theme.ACCENT if self.underMouse() and self.isEnabled() else theme.TEXT2
        painter.setPen(QPen(theme.qcolor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.translate(self.width()/2, self.height()/2)
        if self.kind in ("previous", "next"):
            painter.scale(1 if self.kind == "next" else -1, 1)
            painter.drawLine(-2, -5, 3, 0)
            painter.drawLine(-2, 5, 3, 0)
        elif self.kind == "today":
            painter.drawRoundedRect(QRectF(-7, -6, 14, 13), 2, 2)
            painter.drawLine(-7, -2, 7, -2)
            for x in (-3, 3):
                painter.drawLine(x, -8, x, -5)
            painter.setBrush(painter.pen().color())
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QPointF(0, 2.5), 2, 2)
        elif self.kind == "report":
            painter.drawRoundedRect(QRectF(-7, -7, 14, 14), 2.5, 2.5)
            for x, top in [(-3.5, 1), (0, -4), (3.5, -1)]:
                painter.drawLine(QPointF(x, 3.5), QPointF(x, top))
        elif self.kind == "manual":
            outline = QPainterPath()
            outline.moveTo(0, -6)
            outline.lineTo(-5, -6)
            outline.quadTo(-7, -6, -7, -4)
            outline.lineTo(-7, 5)
            outline.quadTo(-7, 7, -5, 7)
            outline.lineTo(4, 7)
            outline.quadTo(6, 7, 6, 5)
            outline.lineTo(6, 1)
            painter.drawPath(outline)
            nib = QPainterPath()
            nib.moveTo(-3, 3)
            for x, y in [(-2, 0), (5, -7), (7, -5), (0, 2)]:
                nib.lineTo(x, y)
            nib.closeSubpath()
            painter.drawPath(nib)
        else:
            painter.drawEllipse(QRectF(-7.5, -7.5, 15, 15))
            if self.kind == "pause":
                for x in (-2, 2):
                    painter.drawLine(x, -3, x, 3)
            else:
                play = QPainterPath()
                play.moveTo(-1.5, -3.5)
                play.lineTo(3.5, 0)
                play.lineTo(-1.5, 3.5)
                play.closeSubpath()
                painter.drawPath(play)


def icon_button(name, kind, callback):
    if kind == "refresh":
        w = ui.RefreshButton(size=34, object_name="NavigationButton")
        w.setFixedSize(34, 34)
    elif kind in ("previous", "next", "pause", "report", "manual", "today"):
        w = GlyphButton(kind)
    else:
        w = ui.NavigationButton(name, kind)
    w.setAccessibleName(name)
    w.setToolTip(name)
    w.clicked.connect(lambda _checked=False: callback())
    return w


class RoomSelect(getattr(ui, "SearchSelectControl", SelectControl)):
    def __init__(self, *, toggle=False):
        if hasattr(ui, "SearchSelectControl"):
            super().__init__(placeholder="搜索主播或房间号", empty_text="没有匹配的主播", show_icons=True)
        else:
            super().__init__()
            self.setProperty("showItemIcons", True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName("直播间")
        self.opened_room = None
        if toggle:
            self.activated.connect(self.toggle_room)

    def showPopup(self):
        self.opened_room = self.currentData()
        super().showPopup()

    def toggle_room(self, index):
        if self.opened_room and self.itemData(index) == self.opened_room:
            self.setCurrentIndex(0)
        self.opened_room = None


class MetricGraphic(QWidget):
    """近七天沿用明细查询的北京时间序列。"""
    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.days = []
        self.set_compact(False)

    def set_compact(self, compact):
        self.compact = compact
        width = (72 if compact else 90) if self.kind == "记录总数" else 48
        self.setFixedSize(width, 44 if compact else 64)

    def set_days(self, trend):
        self.days = trend[-7:]
        self.setToolTip("\n".join(f"{date}  {count} 条" for date, count in self.days))
        self.setAccessibleName("近 7 天记录 " + self.toolTip())
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.kind == "记录总数":
            if self.compact:
                painter.scale(.8, .8)
            peak = max([1] + [count for _, count in self.days])
            painter.setPen(Qt.NoPen)
            for i, (_, count) in enumerate(self.days):
                height = max(4, 34*count/peak) if count else 3
                painter.setBrush(theme.qcolor(theme.ACCENT if count else theme.TEXT3))
                painter.setOpacity(1 if count else .45)
                painter.drawRoundedRect(QRectF(2 + i*13, 40-height, 8, height), 2, 2)
            if self.compact:
                return
            painter.setOpacity(1)
            painter.setPen(theme.qcolor(theme.TEXT2))
            font = painter.font()
            font.setPixelSize(12)
            painter.setFont(font)
            painter.drawText(0, 44, 86, 20, Qt.AlignRight | Qt.AlignVCenter, "近 7 天")
        else:
            if self.compact:
                painter.translate(0, -9)
            chat = self.kind == "弹幕"
            painter.setPen(QPen(theme.qcolor(theme.ACCENT), 1.8,
                                Qt.SolidLine, Qt.RoundCap))
            painter.drawRoundedRect(QRectF(6, 19, 34, 24), 5, 5)
            if chat:
                painter.drawLine(14, 27, 32, 27)
                painter.drawLine(14, 35, 25, 35)
            else:
                painter.drawLine(7, 27, 39, 27)
                painter.drawLine(29, 35, 34, 35)


def combo(items):
    w = SelectControl()
    w.addItems(items)
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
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


class Popup(AnimatedDialog):
    def __init__(self, title, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(min(480, max(300, parent.width()-24)))
        self.container = box(self, 14, 20)

    def fields(self):
        form = QFormLayout()
        form.setSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.container.addLayout(form)
        return form

    def buttons(self, accept="保存"):
        self.save = button(accept, self.accept, "primary")
        self.cancel = button("取消", self.reject)
        self.container.addLayout(row(None, self.cancel, self.save))


class Settings(Popup):
    def __init__(self, page):
        super().__init__("DD轨迹设置", page)
        options = page.link.options
        self.setMinimumWidth(500)
        self.mode = SegmentedControl([("page", "整页"), ("panel", "浮动面板")], options["mode"])
        self.container.addLayout(row(label("打开方式", "chartTitle"), None, self.mode))
        recording = self.group("互动记录")
        self.scope = combo(list(SCOPES.values()))
        self.scope.setFixedWidth(178)
        self.scope.setCurrentIndex(list(SCOPES).index(options["scope"]))
        recording.addLayout(row(label("自动记录范围"), None, self.scope))
        self.hint = HintLabel()
        recording.addWidget(self.hint)
        self.scope.currentIndexChanged.connect(self.describe)
        self.describe(self.scope.currentIndex())
        self.refresh = self.number(recording, "明细刷新间隔", options["refresh"], 60, " 秒")

        storage = self.group("数据与存储")
        self.split = self.number(storage, "单个记录文件上限", options["split"], 1024, " MiB")
        storage.addWidget(HintLabel("记录按账号分开保存。达到上限后，新记录会写入下一个文件。"))
        path = str(page.link.directory or page.link.root)
        self.path = QLineEdit(path)
        self.path.setAccessibleName("数据目录")
        self.path.setToolTip(path)
        self.path.setReadOnly(True)
        self.path.setCursorPosition(len(path))
        folder = button("打开目录", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        folder.setEnabled(Path(path).is_dir())
        storage.addLayout(row((self.path, 1), folder))
        self.container.addWidget(HintLabel("更改范围只影响之后的自动记录。手动补录和历史记录不受影响。"))
        self.buttons()

    def group(self, title):
        surface = SettingsSurface()
        group = box(surface, 10, 14)
        group.addWidget(label(title, "chartTitle"))
        self.container.addWidget(surface)
        return group

    @staticmethod
    def number(layout, title, value, maximum, suffix):
        spin = QSpinBox()
        spin.setAccessibleName(title)
        spin.setRange(1, maximum)
        spin.setSuffix(suffix)
        spin.setValue(value)
        layout.addLayout(row(label(title), None, StepperControl(spin)))
        return spin

    def describe(self, index):
        self.hint.setText(("记录在监控室内完成的互动，不含手机等其他设备上的操作。",
                           "仅记录你在监控室左侧关注列表中主播的直播间内完成的互动。",
                           "仅记录当前画面墙上的直播间互动。移出画面墙后停止记录。")[index])

    def values(self):
        return dict(mode=self.mode.value(), refresh=self.refresh.value(), split=self.split.value(),
                    scope=list(SCOPES)[self.scope.currentIndex()])
