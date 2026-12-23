"""功能栏锚定面板。和整页共用同一个 Dashboard。"""
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QKeySequence, QPainter, QPen, QRegion, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QVBoxLayout, QWidget
from ddm import theme
from ddm.ui import continuous_path, settings_color


class Panel(QFrame):
    def __init__(self, bridge):
        super().__init__(bridge.ctx.window, Qt.Widget)
        self.bridge = bridge
        self.setProperty("customControlSurface", True)
        theme.signals().changed.connect(self.update)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        # 标签等未处理的按下事件不能再冒泡到主窗口，被外部点击过滤器误收起。
        self.setAttribute(Qt.WA_NoMousePropagation)
        QVBoxLayout(self).setContentsMargins(1, 1, 1, 1)
        escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        escape.setContext(Qt.WidgetWithChildrenShortcut)
        escape.activated.connect(self.escape)
        self.hide()

    def place(self):
        anchor, window = self.bridge.button, self.parentWidget()
        point = (anchor.mapTo(window, QPoint(anchor.width()+8, -8)) if anchor.isVisible()
                 else QPoint(60, 46))
        w, h = min(760, window.width()-16), min(680, window.height()-16)
        self.setGeometry(max(8, min(point.x(), window.width()-w-8)),
                         max(8, min(point.y(), window.height()-h-8)), w, h)
        self.raise_()

    def open(self):
        self.layout().addWidget(self.bridge.page)
        self.place()
        self.show()
        self.bridge.page.show()
        self.bridge.page.setFocus()
        self.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)

    def escape(self):
        if not self.bridge.page.return_from_report():
            self.dismiss()

    def dismiss(self):
        # WebEngine 首次加载会临时隐藏原生父控件，只有显式收起才销毁报告。
        self.bridge.page.return_from_report()
        self.bridge.button.setChecked(False)
        self.hide()

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, widget, event):
        if (event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and event.key() == Qt.Key_Escape and self.bridge.page.report_view
                and isinstance(widget, QWidget) and self.isAncestorOf(widget)
                and not QApplication.activePopupWidget()):
            # 报告浏览器也会截获 Esc，先处理面板内的返回。
            event.accept()
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                self.bridge.page.return_from_report()
            return True
        if event.type() == QEvent.Resize and widget is self.parentWidget():
            self.place()
        elif event.type() == QEvent.MouseButtonPress and isinstance(widget, QWidget):
            if (self.bridge.page.dialog or QApplication.activePopupWidget()
                    or widget is self or self.isAncestorOf(widget) or widget is self.bridge.button):
                return False
            if widget.window() is self.window():
                self.dismiss()
        return False

    def resizeEvent(self, event):
        path = continuous_path(self.rect(), theme.RADIUS_LG)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        super().resizeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = continuous_path(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), theme.RADIUS_LG)
        # 原生子窗口由圆角遮罩裁切，整个可见区域都用主题色铺底。
        p.fillRect(self.rect(), theme.qcolor(settings_color("background")))
        p.setPen(QPen(theme.qcolor(theme.BORDER_STRONG), 1))
        p.drawPath(path)
        p.end()
