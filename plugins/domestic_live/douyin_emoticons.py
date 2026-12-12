"""Douyin's public emoji catalog and the composer's non-sending picker."""
import json
import re

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget)

from ddm import theme, ui
from .interaction_popup import AnchoredPopup, RefreshSpinner, picker_style

CATALOG_URL = 'https://www.douyin.com/aweme/v1/web/emoji/list/'
MAX_BYTES = 1024 * 1024
COLUMNS, CELL_SIZE = 6, 44


def catalog_entries(data):
    if not isinstance(data, dict) or data.get('status_code', 0) != 0:
        return {}
    entries = data.get('emoji_list')
    if not isinstance(entries, list):
        return {}
    catalog = {}
    for entry in entries[:512]:
        if not isinstance(entry, dict) or entry.get('hide') or not isinstance(entry.get('emoji_url'), dict):
            continue
        token = entry.get('display_name')
        urls = entry['emoji_url'].get('url_list')
        if (not isinstance(token, str) or not isinstance(urls, list)
                or not re.fullmatch(r'\[[^\[\]\x00-\x1f]{1,32}\]', token)):
            continue
        images = []
        for raw in urls:
            if not isinstance(raw, str) or raw in images:
                continue
            url = QUrl(raw)
            if (url.isValid() and url.scheme() == 'https' and not url.userInfo() and url.port(443) == 443
                    and url.host().endswith(('.douyinpic.com', '.byteimg.com', '.douyincdn.com'))):
                images.append(raw)
        if images:
            catalog.setdefault(token, images[:2])
    return catalog


class EmoticonButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        hovered = self.underMouse() or self.property('hovered') is True
        if self.property('overVideo'):
            color = '#f1f4f8' if self.isEnabled() else '#aab4c2'
            if self.isEnabled() and (hovered or self.isDown()):
                color = '#202630'
        else:
            color = theme.TEXT2 if self.isEnabled() else theme.TEXT4
            if self.isEnabled() and hovered:
                color = theme.ACCENT if theme.is_light() else theme.BG
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(.875, .875)
            painter.setPen(QPen(theme.qcolor(color), 1.7, Qt.SolidLine, Qt.RoundCap))
            painter.drawEllipse(QRectF(-8, -8, 16, 16))
            smile = QPainterPath(QPointF(-3.6, 1.8))
            smile.quadTo(0, 6, 3.6, 1.8)
            painter.drawPath(smile)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(color))
            for x in (-3, 3):
                painter.drawEllipse(QPointF(x, -2.3), .9, .9)


class EmoticonPopup(AnchoredPopup):
    def __init__(self, composer):
        super().__init__(composer)
        self.composer = composer
        self.network = QNetworkAccessManager(self)
        self.requests = set()
        self.loading = set()
        self.buttons = []
        self.emoticons = {}
        self.setWindowTitle('抖音表情')
        self.setProperty('playbackGlassPopup', True)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(310, 270)
        self.setStyleSheet(picker_style() + """
            QScrollArea, QWidget#DouyinEmotes {background: transparent; border: none;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 10, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        self.status = QLabel('抖音表情')
        header.addWidget(self.status, 1)
        self.spinner = RefreshSpinner()
        header.addWidget(self.spinner)
        self.refresh = QPushButton('刷新')
        self.refresh.setObjectName('TileCtrl')
        self.refresh.setFocusPolicy(Qt.NoFocus)
        self.refresh.setCursor(Qt.PointingHandCursor)
        self.refresh.setFixedSize(46, 24)
        self.refresh.clicked.connect(self.reload)
        header.addWidget(self.refresh)
        layout.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cells = QWidget()
        cells.setObjectName('DouyinEmotes')
        self.grid = QGridLayout(cells)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(0)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(cells)
        layout.addWidget(self.scroll, 1)
        self.scroll.verticalScrollBar().valueChanged.connect(self.load_visible)

    def paintEvent(self, event):
        paint = getattr(ui, 'paint_playback_popup', None)
        if not callable(paint):
            return super().paintEvent(event)
        with QPainter(self) as painter:
            rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            paint(self, painter, rect, theme.RADIUS_MD)

    def open_at(self, button):
        super().open_at(button)
        if not self.buttons:
            self.reload()
        else:
            self.status.setText('抖音表情')
            self.load_visible()

    def _get(self, url, done):
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(6000)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        request.setAttribute(QNetworkRequest.CookieLoadControlAttribute, QNetworkRequest.Manual)
        request.setAttribute(QNetworkRequest.CookieSaveControlAttribute, QNetworkRequest.Manual)
        reply = self.network.get(request)
        self.requests.add(reply)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > MAX_BYTES else None)

        def finished():
            reply.deleteLater()
            if reply not in self.requests:
                return
            self.requests.remove(reply)
            ok = reply.error() == QNetworkReply.NoError and reply.bytesAvailable() <= MAX_BYTES
            done(bytes(reply.readAll()) if ok else b'')

        reply.finished.connect(finished)

    def _cancel(self):
        self.loading.clear()
        while self.requests:
            self.requests.pop().abort()
        self.spinner.set_busy(False)
        self.refresh.setEnabled(True)

    def hideEvent(self, event):
        self._cancel()
        super().hideEvent(event)

    def reload(self):
        self._cancel()
        self.spinner.set_busy(True)
        self.refresh.setEnabled(False)
        self.status.setText('正在加载表情…')
        self._get(CATALOG_URL, self._loaded)

    def _loaded(self, raw):
        self.spinner.set_busy(False)
        self.refresh.setEnabled(True)
        try:
            entries = catalog_entries(json.loads(raw))
        except (ValueError, RecursionError):
            entries = {}
        if not entries:
            self.status.setText('表情加载失败，请刷新')
            self.load_visible()
            return
        self.status.setText('抖音表情')
        for button in self.buttons:
            self.grid.removeWidget(button)
            button.deleteLater()
        self.buttons.clear()
        self.emoticons = {token: urls[0] for token, urls in entries.items()}
        for i, (token, urls) in enumerate(entries.items()):
            button = QToolButton()
            button.setObjectName('EmoticonButton')
            button.setFixedSize(CELL_SIZE, CELL_SIZE)
            button.setIconSize(QSize(32, 32))
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(token)
            button.setAccessibleName(token)
            button.setText(button.fontMetrics().elidedText(token[1:-1], Qt.ElideRight, CELL_SIZE - 4))
            button.urls = urls
            button.clicked.connect(lambda checked=False, name=token: self.insert(name))
            self.buttons.append(button)
            self.grid.addWidget(button, *divmod(i, COLUMNS))
        rows = (len(entries) + COLUMNS - 1) // COLUMNS
        self.scroll.widget().setMinimumHeight(rows * CELL_SIZE)
        self.scroll.verticalScrollBar().setValue(0)
        self.load_visible()

    def load_visible(self):
        if not self.isVisible() or not self.refresh.isEnabled():
            return
        top = self.scroll.verticalScrollBar().value()
        bottom = top + self.scroll.viewport().height()
        first = top // CELL_SIZE
        end = (bottom + CELL_SIZE - 1) // CELL_SIZE
        for button in self.buttons[first * COLUMNS:end * COLUMNS]:
            if button.urls and button not in self.loading:
                self._load_icon(button)

    def _load_icon(self, button):
        self.loading.add(button)
        url = button.urls[0]

        def loaded(raw):
            self.loading.discard(button)
            image = QPixmap()
            if raw and image.loadFromData(raw):
                button.setIcon(QIcon(image))
                button.urls.clear()
                self.emoticons[button.toolTip()] = url
            else:
                button.urls.pop(0)
                if button.urls:
                    self._load_icon(button)

        self._get(url, loaded)

    def insert(self, token):
        edit = self.composer.edit
        if not self.isVisible() or edit.isReadOnly() or self.composer.closing:
            return
        # QLineEdit truncates inserts at its UTF-16 limit, even midway through a token.
        def units(text):
            return len(text.encode('utf-16-le', 'surrogatepass')) // 2

        if units(edit.text()) - units(edit.selectedText()) + units(token) > edit.maxLength():
            self.status.setText(f'最多 {edit.maxLength()} 字，表情放不下')
            return
        self.status.setText('抖音表情')
        edit.insert(token)
        edit.window().activateWindow()
        edit.setFocus(Qt.OtherFocusReason)
