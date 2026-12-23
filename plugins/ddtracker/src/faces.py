"""在界面线程复用本体缓存，缺图时使用主播名首字。"""
import re

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from ddm.ui import circular_pixmap

from .report import avatar_html


def data_uri(pixmap):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    pixmap.save(buffer, "PNG")
    return "data:image/png;base64," + bytes(buffer.data().toBase64()).decode("ascii")


class Faces:
    def __init__(self):
        self.profile = None
        self.rooms = {}
        self.icons = {}

    def refresh(self, link):
        provider = getattr(link.ctx, "local_bili_avatars", None)
        if not provider or not link.account:
            return False
        result = provider(link.account["generation"])
        if not isinstance(result, tuple):
            return False
        profile, rooms = result
        if (self.profile.cacheKey() if self.profile else None) == (profile.cacheKey() if profile else None) and (
                self.rooms.keys() == rooms.keys()
                and all(self.rooms[k].cacheKey() == face.cacheKey() for k, face in rooms.items())):
            return False
        self.profile, self.rooms = profile, rooms
        self.icons.clear()
        return True

    def icon(self, rid, name):
        key = str(rid)
        if key not in self.icons:
            original = self.rooms.get(key)
            if not original:
                original = QPixmap(64, 64)
                colors = ("#397ba4", "#7671af", "#348879", "#b96574", "#996533")
                original.fill(QColor(colors[int(rid) % len(colors)]))
                p = QPainter(original)
                font = p.font()
                font.setPixelSize(31)
                font.setBold(True)
                p.setFont(font)
                p.setPen(Qt.white)
                p.drawText(original.rect(), Qt.AlignCenter, str(name or "?")[0])
                p.end()
            self.icons[key] = QIcon(circular_pixmap(original, 64))
        return self.icons[key]

    def decorate(self, html, account):
        if self.profile:
            avatar = data_uri(circular_pixmap(self.profile, 136))
            html = html.replace(avatar_html(account), avatar_html({"_avatar_data_uri": avatar}), 1)
        # One embedded image per channel even when a room appears in many payments.
        rules = []
        for rid in set(re.findall(r"data-channel='([0-9]+)'", html)):
            if rid in self.rooms:
                image = data_uri(circular_pixmap(self.rooms[rid], 44))
                rules.append(f"[data-channel='{rid}']::before{{content:'';display:inline-block;"
                             f"background:url({image}) center/cover;width:20px;height:20px;"
                             "vertical-align:middle;margin-right:6px}")
        return html.replace("</style>", "".join(rules) + "</style>", 1)
