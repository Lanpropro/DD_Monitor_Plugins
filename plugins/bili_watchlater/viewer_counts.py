"""Anonymous, per-part online viewer totals. Playback ticks consume cached results."""
from __future__ import annotations

import json
import re
import time

from PySide6.QtCore import QTimer, QUrl, QUrlQuery
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from .bili_api import UA
from .models import safe_int, valid_bvid


def viewer_label(payload) -> str:
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return ""
    data = payload.get("data")
    switches = data.get("show_switch") if isinstance(data, dict) else None
    if not isinstance(switches, dict) or switches.get("total") is not True:
        return ""
    # Keep Bilibili's own rounding (e.g. 4000+, 1.2万+). count is web-only.
    total = str(data.get("total", "")).strip()
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?[万亿]?\+?", total):
        return ""
    return total


class ViewerCounts:
    def __init__(self):
        self._manager = None
        self._cache = {}
        self._pending = {}

    def get(self, bvid, cid, visible=True) -> str:
        key = valid_bvid(bvid), safe_int(cid)
        if not key[0] or key[1] <= 0:
            return ""
        deadline, label = self._cache.get(key, (0, ""))
        if time.monotonic() < deadline or key in self._pending:
            return label
        if not visible or len(self._pending) >= 2:
            return ""
        if self._manager is None:
            self._manager = QNetworkAccessManager()
        url = QUrl("https://api.bilibili.com/x/player/online/total")
        query = QUrlQuery()
        query.addQueryItem("bvid", key[0])
        query.addQueryItem("cid", str(key[1]))
        url.setQuery(query)
        request = QNetworkRequest(url)
        request.setRawHeader(b"User-Agent", UA.encode())
        request.setRawHeader(b"Referer", b"https://www.bilibili.com/")
        request.setAttribute(QNetworkRequest.CookieLoadControlAttribute, QNetworkRequest.Manual)
        request.setAttribute(QNetworkRequest.CookieSaveControlAttribute, QNetworkRequest.Manual)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        reply = self._manager.get(request)
        self._pending[key] = reply
        reply.setReadBufferSize(8192)
        reply.finished.connect(lambda: self._finished(key, reply))
        QTimer.singleShot(5000, reply, reply.abort)
        return label

    def _finished(self, key, reply):
        reply.deleteLater()
        if self._pending.pop(key, None) is not reply:
            return
        label = ""
        if reply.error() == QNetworkReply.NoError and reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200:
            try:
                label = viewer_label(json.loads(bytes(reply.readAll())))
            except ValueError:
                pass
        self._cache[key] = time.monotonic() + 60, label
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))

    def shutdown(self):
        pending, self._pending = self._pending, {}
        for reply in pending.values():
            reply.abort()
        self._cache.clear()
        if self._manager is not None:
            self._manager.deleteLater()
            self._manager = None
