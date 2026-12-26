"""Bounded batch latency checks, matching FlClash 0.8.94's core limit."""
from collections import deque
import json
import logging
from urllib.parse import quote, urlencode

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest, QNetworkReply
from shiboken6 import isValid
from .configuration import TEST_TARGETS

MAX_CONCURRENT = 50
TIMEOUT_MS = 8000


class Latency(QObject):
    result = Signal(str, object, str)
    running = Signal(bool)
    detail = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = QNetworkAccessManager(self)
        self.manager.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.managers = [self.manager]
        self.active = {}
        self.pending = deque()
        self.testing = False

    def start(self, port, secret, names, target=TEST_TARGETS['google'], timeout_ms=TIMEOUT_MS):
        self.stop()
        self.port, self.secret, self.target = port, secret, target
        self.timeout_ms = timeout_ms
        self.pending = deque(dict.fromkeys(names))
        self.testing = bool(self.pending)
        self.running.emit(self.testing)
        for name in self.pending:
            self.result.emit(name, None, 'queued')
        self._next()

    def _next(self):
        while self.pending and len(self.active) < MAX_CONCURRENT:
            # Qt permits six HTTP/1 requests per host per manager. Keep that
            # transport queue separate from our explicit, cancellable queue.
            manager = next((item for item in self.managers if
                            sum(owner is item for owner, _ in self.active.values()) < 6), None)
            if manager is None:
                manager = QNetworkAccessManager(self)
                manager.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
                self.managers.append(manager)
            name = self.pending.popleft()
            query = urlencode({'url': self.target, 'timeout': self.timeout_ms})
            request = QNetworkRequest(QUrl(f'http://127.0.0.1:{self.port}/providers/proxies/subscription/'
                                          f'{quote(name, safe="")}/healthcheck?{query}'))
            request.setRawHeader(b'Authorization', ('Bearer ' + self.secret).encode())
            request.setTransferTimeout(self.timeout_ms + 2000)
            request.setAttribute(QNetworkRequest.AutoDeleteReplyOnFinishAttribute, True)
            reply = manager.get(request)
            reply.setReadBufferSize(2048)
            # A reply wrapper can be shared on Windows. Keep one slot per requested
            # node and never assign another node's response to it.
            self.active[name] = (manager, reply)
            matched = reply.request().url() == request.url()
            self.result.emit(name, None, 'testing')
            reply.finished.connect(lambda name=name, reply=reply, matched=matched: self._finished(name, reply, matched))
            reply.destroyed.connect(lambda *, name=name, reply=reply: self._finished(name, reply, False, lost=True))
        if self.testing and not self.pending and not self.active:
            self.testing = False
            self._release_managers()
            self.running.emit(False)

    def _release_managers(self):
        for manager in self.managers[1:]:
            manager.deleteLater()
        self.managers = [self.manager]

    def _finished(self, name, reply, matched, *, lost=False):
        current = self.active.get(name)
        if current is None or current[1] is not reply or not isValid(self):
            return
        del self.active[name]
        lost = lost or not isValid(reply)
        if lost or not matched:
            self.detail.emit(name, '测速响应已失效，请重试' if lost else '检测响应与节点不匹配，请重试')
            self.result.emit(name, None, 'failed')
            self._next()
            return
        delay = None
        code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) or 0
        state = 'timeout' if reply.error() == QNetworkReply.TimeoutError or code == 504 else 'failed'
        if reply.error() == QNetworkReply.NoError:
            try:
                value = json.loads(bytes(reply.readAll())).get('delay')
                if type(value) is int and 0 <= value <= 60000:
                    delay, state = value, 'ready'
            except (ValueError, AttributeError):
                pass
        if state != 'ready':
            detail = ('内核测速超时（HTTP 504）' if code == 504 else
                      '等待内核测速响应超时' if state == 'timeout' else
                      {401: '内核鉴权失败', 404: '节点接口未找到', 503: '检测失败（503）'}.get(code, '测试失败'))
            self.detail.emit(name, detail)
            logging.getLogger('ddm.proxy_control').info('proxy latency error http=%s transport=%s',
                code, reply.error().value)
        self.result.emit(name, delay, state)
        self._next()

    def stop(self):
        was_testing = self.testing
        active, self.active = self.active, {}
        pending, self.pending = self.pending, deque()
        for name, (_, reply) in active.items():
            if isValid(reply):
                reply.abort()
            self.result.emit(name, None, 'idle')
        for name in pending:
            self.result.emit(name, None, 'idle')
        self._release_managers()
        self.testing = False
        if was_testing:
            self.running.emit(False)
