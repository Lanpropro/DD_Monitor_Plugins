"""软件内报告预览。仅在查看时加载 Qt WebEngine。"""
import json
from pathlib import Path

from PySide6.QtCore import QByteArray, QIODevice, QSaveFile, QTemporaryDir, QTimer, Qt, QUrl
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QBoxLayout, QFileDialog, QWidget
from ddm import theme
from ddm.ui import AnimatedDialog, SegmentedControl

from .controls import box, button, combo, icon_button, label, row


PERIODS = [("day", "日报"), ("week", "周报"), ("month", "月报"), ("year", "年报"), ("career", "生涯")]

# Draw a detached copy at a fixed width. Never alter the user's scroll position,
# selected tab, table filters or pagination in the interactive document.
SNAPSHOT = """
(() => {
    window.shareImage = '';
    const copy = document.querySelector('.wrap').cloneNode(true);
    const css = document.createElement('style');
    css.textContent = document.querySelector('style').textContent + `
        .wrap {width:1180px;background:var(--bg);color:var(--fg);
               font:14px/1.6 "Microsoft YaHei UI",sans-serif;overflow-wrap:anywhere}
        .grid {grid-template-columns:repeat(6,1fr)}
        .two {grid-template-columns:1fr 1fr}
        .scrollbox {max-height:none;overflow:visible}
        .scrollbox table {table-layout:fixed}
        .tabs,.money-filter,.money-pager,#tip,.trend-actions {display:none!important}
        .tabpane {display:block!important}
        .money-row {display:table-row!important}
        .tabpane>h2 {font-size:20px;color:var(--fg)}
    `;
    copy.prepend(css);
    for (const tab of copy.querySelectorAll('[data-tab]')) {
        const heading = document.createElement('h2');
        heading.textContent = tab.textContent;
        copy.querySelector('#pane-' + tab.dataset.tab).prepend(heading);
    }
    copy.querySelectorAll('script').forEach(el => el.remove());
    const detail = copy.querySelector('#moneyDetail .head .s');
    if (detail) detail.textContent = '按时间倒序 · ' + copy.querySelectorAll('#moneyRows .money-row').length + ' 笔';
    const holder = document.createElement('div');
    holder.style.cssText = 'position:fixed;left:-20000px;top:0';
    document.body.append(holder);
    holder.attachShadow({mode:'open'}).append(copy);
    const width = 1180, height = copy.scrollHeight + 8;
    holder.remove();
    if (height > 30000) { window.shareImage = 'large'; return; }
    const xml = new XMLSerializer().serializeToString(copy);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">
        <foreignObject width="100%" height="100%">${xml}</foreignObject></svg>`;
    const img = new Image();
    img.onerror = () => { window.shareImage = 'error'; };
    img.onload = () => {
        try {
            const canvas = document.createElement('canvas');
            canvas.width = width;
            canvas.height = height;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = getComputedStyle(document.body).backgroundColor;
            ctx.fillRect(0,0,width,height);
            ctx.drawImage(img,0,0);
            window.shareImage = canvas.toDataURL('image/png');
        } catch { window.shareImage = 'error'; }
    };
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
})();
"""


class ReportDialog(AnimatedDialog):
    def __init__(self, page, view):
        super().__init__(page)
        self.setWindowTitle("DD轨迹 · 互动报告")
        screen = page.screen().availableGeometry()
        self.resize(min(1190, screen.width()-60), min(840, screen.height()-90))
        box(self, 0).addWidget(view)


class ReportView(QWidget):
    """浮动面板原位显示，整页使用独立对话框。"""
    def __init__(self, page, period, embedded):
        super().__init__(page)
        self.link = page.link
        self.period = SegmentedControl(PERIODS, period)
        self.history = combo([])
        self.history.setAccessibleName("历史周期")
        self.history.setFixedWidth(240)
        self.period.valueChanged.connect(lambda _: self.request())
        self.history.activated.connect(lambda _: self.request(self.history.currentData()))
        self.section = SegmentedControl([("activity", "活动节奏"), ("money", "打米记录"),
                                         ("channels", "频道偏好")])
        self.section.valueChanged.connect(self.select_section)
        self.browser = QWebEngineView()
        self.browser.setContextMenuPolicy(Qt.NoContextMenu)
        for option in ("LocalContentCanAccessFileUrls", "LocalContentCanAccessRemoteUrls",
                       "JavascriptCanOpenWindows", "JavascriptCanAccessClipboard"):
            self.browser.settings().setAttribute(getattr(QWebEngineSettings, option), False)
        self.browser.loadFinished.connect(self.loaded)
        self.folder = QTemporaryDir()
        self.html = b""
        self.png = button("保存长图", lambda: self.save("png"), "primary")
        self.png.setToolTip("包含总览、活动节奏、打米记录和频道偏好")
        self.web = button("保存 HTML", lambda: self.save("html"))
        self.status = label("", "muted")
        self.status.setWordWrap(True)
        layout = box(self, 8, 10) if embedded else box(self, 12, 16)
        self.filters = row(self.period, self.history)
        footer = row((self.status, 1), self.web, self.png)
        if embedded:
            self.back = icon_button("返回 DD轨迹", "previous", page.return_from_report)
            self.filters.insertWidget(0, self.back)
            self.filters.insertStretch(2, 1)
            for control in (self.period, self.section, self.history):
                control.setProperty("settingsSolid", True)
        else:
            footer.addWidget(button("关闭", lambda: page.dialog.reject()))
        self.navigation = row(self.filters, None, self.section)
        layout.addLayout(self.navigation)
        layout.addWidget(self.browser, 1)
        layout.addLayout(footer)
        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self.check_image)
        theme.signals().changed.connect(self.restyle)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "navigation"):
            self.navigation.setDirection(QBoxLayout.TopToBottom if self.width() < 910 else QBoxLayout.LeftToRight)
            self.filters.setDirection(QBoxLayout.TopToBottom if self.width() < 580 else QBoxLayout.LeftToRight)

    def select_section(self, key):
        pane = json.dumps(key)
        self.browser.page().runJavaScript(
            f"showPane({pane});document.getElementById('pane-' + {pane}).scrollIntoView()")

    def busy(self, active, message):
        self.status.setText(message)
        self.period.setEnabled(not active)
        self.section.setEnabled(not active and bool(self.html))
        self.history.setEnabled(not active)
        self.png.setEnabled(not active and bool(self.html))
        self.web.setEnabled(not active and bool(self.html))

    def request(self, value=None):
        self.busy(True, "正在生成报告…")
        self.browser.hide()
        self.html = b""
        self.history.hide()
        self.link.exporting = True
        self.link.update_view()
        self.link.flush_watch()
        self.link.send("report", period=self.period.value(), value=value)

    def display_report(self, data):
        if "html" not in data:
            self.busy(False, data.get("message", "生成报告失败"))
            return
        self.history.clear()
        for key, title in data["options"]:
            self.history.addItem(title, key)
        self.history.setCurrentIndex(self.history.findData(data["key"]))
        self.history.setVisible(bool(data["options"]))
        self.filename = "DD轨迹-" + dict(PERIODS)[data["period"]] + (("-" + data["key"]) if data["key"] else "")
        # setHtml has a 2 MB limit. Use a private, short-lived local document.
        if not self.folder.isValid():
            self.busy(False, "无法创建临时报告目录")
            return
        path = Path(self.folder.path()) / "preview.html"
        try:
            data["html"] = self.link.page.faces.decorate(data["html"], self.link.account)
            path.write_text(data["html"], encoding="utf-8", newline="")
        except OSError:
            self.busy(False, "无法写入临时报告")
            return
        self.html = data["html"].encode("utf-8")
        self.browser.show()
        self.browser.setUrl(QUrl.fromLocalFile(str(path)))

    def loaded(self, ok):
        if not self.html:
            return
        if not ok:
            self.html = b""
            self.busy(False, "报告加载失败")
            return
        self.restyle()
        self.browser.page().runJavaScript("showPane(" + json.dumps(self.section.value()) + ");scrollTo(0,0)")
        self.busy(False, "按北京时间统计。导出包含昵称、UID、观看时长和互动明细，分享前请确认。")

    def restyle(self):
        css = f"""
        :root{{--bg:{theme.BG};--card:{theme.CONTENT};--card2:{theme.ELEVATED};
               --fg:{theme.TEXT1};--dim:{theme.TEXT2};--line:{theme.BORDER};
               --blue:{theme.ACCENT};--pink:{theme.PINK};--orange:{theme.WARNING}}}
        .hero,.avatar,.pill,.compose .track,#tip,.trend-reset{{background:var(--card2);border-color:var(--line)}}
        .hero h1{{overflow-wrap:anywhere}}
        html{{scrollbar-color:var(--line) transparent;scrollbar-width:thin}}
        .tabs{{display:none}} .tabpane{{margin-top:20px}}
        """
        self.browser.page().runJavaScript(
            "document.getElementById('ce-style')?.remove();"
            "var style=document.createElement('style');style.id='ce-style';"
            "style.textContent=" + json.dumps(css) + ";document.head.append(style)")

    def save(self, kind):
        pattern = "PNG 图片 (*.png)" if kind == "png" else "HTML 报告 (*.html)"
        filename, _ = QFileDialog.getSaveFileName(self, "保存报告", self.filename+"."+kind, pattern)
        if not filename or not self.html:
            return
        self.destination = filename
        if kind == "html":
            self.write(self.html)
        else:
            self.busy(True, "正在合成总览和三个分页…")
            self.remaining = 150
            self.browser.page().runJavaScript(SNAPSHOT)
            self.poll.start(100)

    def check_image(self):
        self.browser.page().runJavaScript("window.shareImage", self.receive_image)

    def receive_image(self, result):
        if not self.html:
            return
        self.remaining -= 1
        if not result and self.remaining:
            self.poll.start(100)
            return
        if result == "large":
            self.busy(False, "报告超过长图高度上限，请缩短周期或保存 HTML。")
        elif isinstance(result, str) and result.startswith("data:image/png;base64,"):
            self.browser.page().runJavaScript("delete window.shareImage")
            self.write(QByteArray.fromBase64(result.split(",", 1)[1].encode("ascii")))
        else:
            self.busy(False, "长图生成失败，请重试或保存 HTML。")

    def write(self, data):
        output = QSaveFile(self.destination)
        if output.open(QIODevice.WriteOnly) and output.write(data) == len(data) and output.commit():
            self.busy(False, "已保存 " + Path(self.destination).name + "，含昵称和 UID。")
        else:
            self.busy(False, "保存失败，请检查目录权限和剩余空间。")

    def shutdown(self):
        self.html = b""
        self.poll.stop()
        self.browser.stop()
        self.folder.remove()
