"""Send through the official editor using native Qt input, then verify real broadcast."""
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QInputMethodEvent, QMouseEvent
from PySide6.QtWebEngineCore import QWebEngineScript
from .douyin_interaction import DeliveryUnconfirmed
from .interaction_models import InteractionError, LoginRequired

SCRIPT = (Path(__file__).parent / 'douyin_native.js').read_text(encoding='utf-8')
RECEIPT_SCRIPT = (Path(__file__).parent / 'douyin_send_receipt.js').read_text(encoding='utf-8')
PREPARATION_TIMEOUT = 20
CHAT_READY_TIMEOUT = 12
LOAD_RECOVERY_DELAY = 10
DELIVERY_TIMEOUT = 8
IDLE_PAGE_MS = 60_000
INPUT_FALLBACK_DELAY = .30
INPUT_TIMEOUT = 5


def draft_shape_summary(shape):
    if not isinstance(shape, dict):
        return 'shape_unavailable'
    keys = ('raw_length read_length rendered_length zero_nodes ignored_zero_nodes '
            'string_nodes enter_nodes br_nodes placeholder lf cr tab space nbsp zwsp bom other').split()
    return ' '.join(f'{key}={shape[key]}' for key in keys
                    if type(shape.get(key)) is int and 0 <= shape[key] <= 1000000) or 'shape_unavailable'


def official_receipt(result):
    if not isinstance(result, dict):
        return {}
    fields = ('clicked', 'hasMessageId')
    receipt = {key: result[key] for key in fields if type(result.get(key)) is bool}
    for key, minimum, maximum in (('requests', 0, 1000), ('http', 0, 599),
                                  ('platformStatus', -2147483648, 2147483647), ('selfSee', 0, 1000)):
        value = result.get(key)
        if type(value) is int and minimum <= value <= maximum:
            receipt[key] = value
    return receipt


def receipt_diagnostics(result):
    # Deliberately separate from official_receipt(): no diagnostic affects acceptance or retries.
    raw = result.get('officialReceipt')
    raw = raw if isinstance(raw, dict) else {}
    fields = {key: raw[key] for key in ('afterClick', 'redirected', 'finalChat') if type(raw.get(key)) is bool}
    for key, allowed in (('transport', ('fetch', 'xhr')),
                         ('bodyType', ('json', 'html', 'text', 'other', 'unknown')),
                         ('bodyState', ('pending', 'parsed', 'invalid', 'empty', 'skipped', 'unavailable'))):
        if raw.get(key) in allowed:
            fields[key] = raw[key]
    if type(result.get('loginRequired')) is bool:
        fields['loginPrompt'] = result['loginRequired']
    statuses = result.get('statuses')
    if not isinstance(statuses, list) or not statuses:
        fields['timing'] = 'missing'
    elif len(statuses) > 1:
        fields['timing'] = 'multiple'
    elif type(raw.get('http')) is not int:
        fields['timing'] = 'only'
        fields.setdefault('transport', 'timing')
    else:
        fields['timing'] = 'agree' if raw['http'] == statuses[0] else 'different'
    return fields


def accepted_message_id(result):
    raw = result.get('officialReceipt')
    receipt = official_receipt(raw)
    http = receipt.get('http')
    statuses = result.get('statuses', [])
    if (result.get('loginRequired') is not False or receipt.get('clicked') is not True
            or receipt.get('requests') != 1 or receipt.get('hasMessageId') is not True
            or http not in range(200, 300) or receipt.get('platformStatus') != 0
            or not isinstance(statuses, list) or any(status != http for status in statuses)):
        return ''
    mid = raw.get('messageId')
    return mid if isinstance(mid, str) and re.fullmatch(r'[1-9][0-9]{0,19}', mid) else ''


def submission_feedback(receipt):
    status, http = receipt.get('platformStatus'), receipt.get('http')
    if http is not None and (http == 0 or http >= 400):
        return f'抖音官网发言请求失败（HTTP {http}）。' if http else '抖音官网发言请求未收到响应。'
    if status == 0:
        return '抖音官网发言回执不完整或不一致，发送未确认。'
    if status is not None:
        return f'抖音官网返回状态码 {status}，发送未确认。'
    if http is None and receipt.get('requests') == 0 and receipt.get('clicked') is True:
        return '官网收到了发送按钮点击，但未观察到弹幕请求。'
    if http is None and receipt.get('requests') == 0 and receipt.get('clicked') is False:
        return '官网未报告收到发送按钮点击，发送未确认。'
    return '已尝试通过抖音官网发送，监控室尚未匹配到这条弹幕的广播。'


EDITOR_HINTS = {
    'no_chat': '官网未显示聊天输入区。',
    'unmounted': '官网聊天区尚未显示输入框。',
    'hidden': '官网聊天输入框不可见。',
    'disabled': '官网聊天输入框已禁用。',
    'readonly': '官网聊天输入框为只读。',
    'replaced': '官网正在刷新聊天输入框。',
}


def preparation_timeout_message(request):
    stage = '直播间页面准备' if request['page_loaded'] or request.get('room_ready') else '官网页面加载'
    hint = {'chat_init': '官网聊天组件尚未就绪。',
            'identity': '官网尚未返回登录身份，请在软件内确认抖音登录状态。',
            'editor': EDITOR_HINTS.get(request.get('editor_state'), '官网聊天输入框尚未就绪。')}
    return f'抖音{stage}超时，本次未提交，草稿已保留。' + hint.get(request.get('prepare_reason'), '')


def commit_text(browser, text):
    event = QInputMethodEvent()
    event.setCommitString(text)
    QCoreApplication.sendEvent(browser.focusProxy() or browser, event)


def click_send_button(browser, x, y):
    target = browser.focusProxy() or browser
    zoom = browser.zoomFactor()
    position = QPointF(x * zoom, y * zoom)
    if target is not browser:
        position = target.mapFrom(browser, position)
    screen_position = target.mapToGlobal(position)
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
        QCoreApplication.sendEvent(target, QMouseEvent(kind, position, screen_position,
                                                       Qt.LeftButton, buttons, Qt.NoModifier))


class _IdlePage(NamedTuple):
    room: str
    identity: int | None
    session: tuple | None
    dialog: QObject
    script: QWebEngineScript


class BrowserChat(QObject):
    requested = Signal(object)
    completed = Signal(object, bool)
    seen_on_site = Signal(object)

    def __init__(self, platform, context, parent):
        super().__init__(parent)
        self.platform, self.context = platform, context
        self.active = None
        self._active_request = None
        self.closed = False
        self._background_checks = set()
        self._idle = None
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self.discard_idle)
        self._review_enabled = not getattr(sys, 'frozen', False)
        self.requested.connect(self.open)
        self.completed.connect(self.close_request)

    def _identity_key(self):
        snapshot = getattr(self.parent(), 'snapshot', None)
        # Never keep a second copy of account cookies on the idle dialog.
        return hash(snapshot()) if snapshot else None

    def _release_idle(self):
        idle, self._idle = self._idle, None
        self._idle_timer.stop()
        if getattr(self.platform, '_idle_chat', None) is self:
            self.platform._idle_chat = None
        return idle

    def has_unused_preload(self):
        return self._idle is not None and self._idle.session is None

    def discard_idle(self):
        if self._idle:
            dialog = self._release_idle().dialog
            dialog.accept()
            dialog.deleteLater()

    def _keep_idle(self, page):
        # Bound hidden WebEngine pages across all composers on the wall.
        previous = getattr(self.platform, '_idle_chat', None)
        if previous is not None:
            previous.discard_idle()
        self.platform._idle_chat = self
        self._idle = page
        self._idle_timer.start(IDLE_PAGE_MS)

    def preload(self, room_id):
        if self.closed or self.active is not None:
            return
        room = self.platform.normalize(room_id)
        if not re.fullmatch(r'douyin:[1-9][0-9]{0,19}', room):
            return
        # Check the account again at send time, not on every edit.
        if self._idle and self._idle.room == room:
            self._idle_timer.start(IDLE_PAGE_MS)
            return
        self.discard_idle()
        identity = self._identity_key()
        dialog, script = self._make_dialog()
        self._keep_idle(_IdlePage(room, identity, None, dialog, script))
        # WA_DontShowOnScreen keeps this off the desktop. Without show(), WebEngine
        # gives the room a 0 x 0 viewport until the user clicks send.
        dialog.show()
        dialog.browser.loadFinished.connect(self._preload_finished)
        dialog.browser.load(QUrl(self.platform.room_url(room)))
        return True

    def _preload_finished(self, ok):
        if not ok and self._idle and self._idle.dialog.browser is self.sender():
            self.discard_idle()

    def finish(self, cancelled, *, delivery_unconfirmed=False):
        if not self.closed:
            self.completed.emit(cancelled, delivery_unconfirmed)

    def show_review(self, room):
        request = self._active_request
        if request is None or not request.get('manual_review'):
            return False
        if request['room'] != room and (not str(room).startswith('douyin:uid_') or
                                       request['room'] != self.platform.normalize(room)):
            return False
        dialog = self.active
        if dialog.testAttribute(Qt.WA_DontShowOnScreen):
            dialog.hide()
            dialog.setAttribute(Qt.WA_DontShowOnScreen, False)
            dialog.setAttribute(Qt.WA_ShowWithoutActivating, False)
            dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return True

    def reauthenticate(self):
        self.discard_idle()
        if not self.context.request_login('douyin', reauthenticate=True):
            return False
        if self._active_request is not None and self._active_request.get('manual_review'):
            self.active.reject()
        return True

    def close_request(self, cancelled, delivery_unconfirmed=False):
        if self._active_request is not None and self._active_request['cancelled'] is cancelled:
            request = self._active_request
            result = request.get('result') or {}
            if (not self.closed and not cancelled() and not request.get('manual_review')
                    and (result.get('accepted_id') or result.get('broadcast_id'))):
                request['park']()
                return
            self.active.browser.page().runJavaScript('window.__ddmChatCancelled=true')
            if delivery_unconfirmed and not cancelled():
                self._active_request['retain_for_review']()
            if not self._active_request.get('manual_review') or cancelled():
                self.active.accept()

    def request(self, room, params, cancelled, *, on_submit=None):
        request = dict(room=room, params=dict(params), cancelled=cancelled,
                       done=threading.Event(), result=None, deadline=time.monotonic() + PREPARATION_TIMEOUT,
                       submitted=False, page_loaded=False, on_submit=on_submit)
        self.requested.emit(request)
        while not request['done'].wait(.1):
            if cancelled():
                request['done'].set()
                if not request['submitted']:
                    raise InteractionError('抖音官网发送已取消，本次未提交，草稿已保留。')
                raise InteractionError('抖音官网发送核对已取消，请在直播间核对结果。')
            if time.monotonic() > request['deadline'] + 1:
                request['done'].set()
                if not request['submitted']:
                    raise InteractionError(preparation_timeout_message(request))
                raise DeliveryUnconfirmed('抖音发送确认超时，草稿已保留，请在直播间核对结果。')
        result = request['result']
        if isinstance(result, dict) and (result.get('broadcast_id') or result.get('accepted_id')):
            return result
        code = result.get('error', 'cancelled') if isinstance(result, dict) else 'cancelled'
        if code == 'forbidden':
            raise InteractionError('抖音官网拒绝了发言请求（HTTP 403）。草稿已保留，未自动重发。')
        if code == 'native_unconfirmed':
            action = '点「查看详情」可打开官网核对。' if self._review_enabled else '草稿已保留，请先在直播间核对。'
            raise DeliveryUnconfirmed(result['feedback'] + action)
        if code == 'login_required':
            raise LoginRequired('内嵌抖音网页需要重新登录，本次未提交，草稿已保留。')
        if code == 'login_required_after_submit':
            raise LoginRequired('提交后内嵌抖音网页提示登录，发送未确认。草稿已保留，请先核对官网，再重新登录。')
        if code == 'input_empty':
            raise InteractionError('抖音官网输入框未收到文字，本次未提交弹幕，软件草稿已保留。')
        if code == 'button_unavailable':
            raise InteractionError('抖音官网发送按钮未就绪，本次未提交弹幕，软件草稿已保留。')
        if code == 'prepare_timeout':
            raise InteractionError(preparation_timeout_message(request))
        if code == 'official_draft_exists' and not self._review_enabled:
            raise InteractionError('抖音官网输入框已有草稿，本次未提交。软件草稿已保留，请在官网核对后再试。')
        labels = {'review_open': '已打开上一次的官网核对窗口，核对或关闭后可再次发送，本次未提交',
                  'wrong_room_page': '官网页面与目标直播间不匹配，本次未提交',
                  'wrong_room_session': '官网当前直播与目标直播不一致，本次未提交',
                  'account_mismatch': '官网账号与所选账号不一致，本次未提交',
                  'ambiguous_editor': '官网出现多个输入框，本次未提交',
                  'official_draft_exists': '官网输入框已有草稿，已保留官网窗口，本次未覆盖或提交',
                  'input_focus_lost': '官网输入焦点已变化，本次未提交',
                  'input_mismatch': '官网输入内容与软件草稿不一致，本次未提交',
                  'cancelled_before_send': '提交前已取消', 'cancelled': '窗口已关闭或请求已取消'}
        raise InteractionError('抖音官网输入发送未确认：' + labels.get(code, '官网输入未就绪或返回未知状态') + '。')

    def _make_dialog(self):
        from ddm.platform_login import PlatformFollowDialog
        dialog = PlatformFollowDialog(self.platform, self.parent(), login_only=True,
                                      defer_login=True, owner=self.context.window)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.setAttribute(Qt.WA_ShowWithoutActivating)
        dialog.setWindowTitle('抖音 · 官网输入发送')
        dialog.resize(1100, 720)
        dialog.status.setWordWrap(True)
        dialog.status.setText('正在准备官网输入环境，软件将自动输入并发送；如有登录或验证，请在下方完成。')
        dialog.remember.hide()
        dialog.forget_button.hide()
        dialog.forget_button.clicked.disconnect()
        dialog.forget_button.setText('重新登录')
        dialog.read_button.setText('重新加载环境')
        dialog.read_button.clicked.disconnect()
        dialog.read_button.setEnabled(True)
        page = dialog.browser.page()
        for script in page.scripts().find('ddm-follow-list'):
            page.scripts().remove(script)
        script = QWebEngineScript()
        script.setName('ddm-douyin-send-receipt')
        script.setInjectionPoint(QWebEngineScript.DocumentCreation)
        script.setWorldId(QWebEngineScript.MainWorld)
        script.setSourceCode(RECEIPT_SCRIPT)
        page.scripts().insert(script)
        page.setAudioMuted(True)
        return dialog, script

    def open(self, request):
        if self.closed or request['done'].is_set() or request['cancelled']():
            request['done'].set()
            return
        if self._active_request is not None and self._active_request.get('manual_review'):
            self.show_review(self._active_request['room'])
            request['result'] = {'error': 'review_open'}
            request['done'].set()
            return
        identity = self._identity_key()
        session = (request['params'].get('_sender_uid'), request['params']['room_id'])
        if self._idle and (self._idle.room != request['room'] or self._idle.identity != identity
                           or self._idle.session not in (None, session)):
            self.discard_idle()
        room_url = QUrl(self.platform.room_url(request['room']))
        idle = self._release_idle()
        if idle:
            dialog, script = idle.dialog, idle.script
            page = dialog.browser.page()
            page.setLifecycleState(page.LifecycleState.Active)
            # about:blank also reports isLoading() == False if navigation never started.
            request['page_loaded'] = page.url() == room_url and not page.isLoading()
        else:
            dialog, script = self._make_dialog()
            page = dialog.browser.page()
        dialog.read_button.setEnabled(True)
        self.active, self._active_request = dialog, request
        submission = _SendSession(self, request, identity, session, dialog, script, page, room_url)
        submission.start(idle)

    def shutdown(self):
        self.closed = True
        self.discard_idle()
        for check in tuple(self._background_checks):
            check()
        if self.active is not None:
            self.active.reject()
        for client in self.findChildren(QThread, options=Qt.FindDirectChildrenOnly):
            client.stop()
            client.wait()


class _SendSession:
    """One submission and its callbacks, including review and late broadcasts."""

    def __init__(self, owner, request, identity, session, dialog, script, page, room_url):
        self.owner = owner
        self.request = request
        self.identity, self.session = identity, session
        self.dialog, self.script, self.page = dialog, script, page
        self.room_url = room_url
        self.task = dict(webRid=self.request['room'].split(':', 1)[1], roomId=self.request['params']['room_id'],
                         senderUid=self.request['params'].get('_sender_uid', ''), text=self.request['params']['content'])
        self.state = dict(phase='inspect', polling=False, since=None, holding=False, epoch=0,
                          input_at=None, fallback_used=False)
        self.request['prepare_reason'] = 'page'
        self.review = dict(since=None, text='')
        self.delivery = self.owner.platform._chat_delivery
        self.opened, self.last_stage = time.monotonic(), None
        # Distinguish a host-confirmed in-process session from startup restoration without reading its contents.
        sessions = getattr(self.owner.context.window, '_platform_login_sessions', None)
        self.in_memory = 'douyin' in sessions if isinstance(sessions, dict) else 'unknown'

    def start(self, idle):
        self.connections = [self.dialog.browser.loadStarted.connect(self.page_loading),
                            self.dialog.browser.loadFinished.connect(self.page_loaded)]
        self.timer, self.review_timer = QTimer(self.dialog), QTimer(self.dialog)
        self.timer.setObjectName('ddm-chat-poll')
        self.review_timer.setObjectName('ddm-review-receiver')
        self.timer.setInterval(150)
        self.review_timer.setInterval(500)
        self.review_timer.timeout.connect(self.observe_review)
        self.request['retain_for_review'] = self.retain_for_review
        self.connections.append(self.dialog.forget_button.clicked.connect(self.reauthenticate))
        self.connections.append(self.dialog.read_button.clicked.connect(self.retry))
        self.timer.timeout.connect(self.poll)
        self.connections.append(self.dialog.finished.connect(self.finished))
        self.request['park'] = self.park
        if idle:
            self.trace('page_reused' if idle.session else 'page_preloaded')
        else:
            self.dialog.browser.load(self.room_url)
        QTimer.singleShot(round(LOAD_RECOVERY_DELAY * 1000), self.timer, self.recover_stalled_load)
        self.timer.start()
        self.dialog.show()
        if idle:
            self.poll()

    def trace(self, stage):
        if self.last_stage == stage:
            return
        self.last_stage = stage
        log = getattr(self.owner.context, 'log', None)
        if callable(log):
            log(f"[douyin官网] 房间={self.request['room']} 阶段={stage} 耗时={time.monotonic() - self.opened:.2f}s")

    def ensure_receiver(self):
        # The wall stops its receiver when the last display/recording subscription closes.
        for client in self.delivery.receivers:
            if client.room_id == self.request['room']:
                return client
        if 'receiver' not in self.state:
            client = self.owner.platform.danmaku_client(self.request['room'], self.owner)
            self.state['receiver'] = client
            client.start()
            self.trace('temporary_receiver')
        return self.state['receiver']

    def stop_receiver(self):
        client = self.state.pop('receiver', None)
        if client is not None:
            client.finished.connect(client.deleteLater)
            client.stop()
            if not client.isRunning():
                client.deleteLater()

    def check_send_response(self, on_result, early):
        after = self.state.get('observed_at')
        if not isinstance(after, (int, float)):
            on_result({})
            return
        def recorded(raw):
            try:
                result = json.loads(raw) if isinstance(raw, str) else None
            except ValueError:
                result = None
            statuses = result.get('statuses') if isinstance(result, dict) else None
            if isinstance(statuses, list):
                statuses = sorted({value for value in statuses if type(value) is int and 100 <= value <= 599})
                if statuses:
                    self.trace('send_http 状态=' + ','.join(map(str, statuses)))
                    if len(statuses) == 1:
                        result['timingStatus'] = statuses[0]
            on_result(result if isinstance(result, dict) else {})
        code = 'JSON.stringify((%s)(%s,"receipt"))' % (SCRIPT, json.dumps(dict(webRid=self.task['webRid'], after=after)))
        if early:
            # A rejected request may have no message ID at all.
            code = ('((r) => r?.hasMessageId || r?.http === 403 ? (' + code +
                    ') : null)(window.__ddmSendReceipt?.read())')
        self.page.runJavaScript(code, recorded)

    def page_loading(self):
        self.request['page_loaded'] = False
        self.trace('page_loading')

    def page_loaded(self, ok):
        self.request['page_loaded'] = ok
        self.trace('page_loaded' if ok else 'page_load_failed')

    def observe_review(self):
        original = self.owner.platform._chat_delivery.find_own(self.request['room'], self.task['senderUid'], self.task['text'], self.state['since'])
        if self.owner.platform._chat_delivery.has_own_since(self.request['room'], self.task['senderUid'], self.review['since'], original):
            self.review_timer.stop()
            self.dialog.status.setText(self.review['text'] + '\n软件独立接收：已收到本人新增弹幕（至少1条）；原软件请求仍未确认。')
            self.trace('review_self_broadcast')

    def retain_for_review(self):
        if not self.owner._review_enabled or self.review['since'] is not None:
            return
        self.request['manual_review'] = self.state['holding'] = True
        self.timer.stop()
        self.stop_receiver()
        self.review['since'] = time.monotonic()
        feedback = (self.request['result'] or {}).get('feedback', submission_feedback({}))
        self.review['text'] = (feedback +
                          '如果官网聊天区已显示这条弹幕，请点「官网已显示」。'
                          '如果官网要求登录，请点「重新登录」，软件会保留草稿。')
        self.dialog.setWindowTitle('抖音 · 官网发送核对')
        self.dialog.read_button.setText('官网已显示')
        self.dialog.read_button.setEnabled(True)
        self.dialog.forget_button.show()
        self.dialog.status.setText(self.review['text'])
        samples = self.owner.platform._chat_delivery.sample_count(self.request['room'], self.state['since'])
        self.trace(f'native_unconfirmed_review samples={samples}')
        self.review_timer.start()

    def reauthenticate(self):
        if self.owner.active is self.dialog and self.review['since'] is not None:
            self.owner.reauthenticate()

    def reload_page(self, stage):
        self.state.update(polling=False, epoch=self.state['epoch'] + 1)
        # Fence off the previous document while the new page is still loading.
        self.task['documentEpoch'] = self.state['epoch']
        self.page.scripts().remove(self.script)
        self.script.setSourceCode(RECEIPT_SCRIPT + f"\nwindow.__ddmChatEpoch = {self.state['epoch']};")
        self.page.scripts().insert(self.script)
        self.request['page_loaded'] = False
        self.request['prepare_reason'] = 'page'
        self.trace(stage)
        self.dialog.browser.load(self.room_url)

    def recover_stalled_load(self):
        if (self.request['done'].is_set() or self.request['cancelled']() or self.owner.closed
                or self.request['page_loaded'] or self.request['prepare_reason'] != 'page' or self.state['phase'] != 'inspect'
                or self.state.get('login_since') is not None or time.monotonic() >= self.request['deadline']):
            return
        self.reload_page('auto_reload_before_input')

    def retry(self):
        if self.review['since'] is not None and not self.request['cancelled']():
            self.trace('seen_on_site_by_user')
            self.owner.seen_on_site.emit(self.request['cancelled'])
            self.dialog.accept()
            return
        if self.state['phase'] != 'inspect' or self.request.get('submitted') or self.request['done'].is_set():
            return
        self.request['deadline'] = time.monotonic() + PREPARATION_TIMEOUT
        self.reload_page('user_reload_before_submit')

    def find_broadcast(self):
        return self.delivery.find_own(self.request['room'], self.task['senderUid'], self.task['text'], self.state['since'],
                                 message_id=self.state.get('message_id', ''))

    def trace_match(self, stage):
        mid = self.state.get('message_id')
        layer = self.delivery.match_layer(self.request['room'], self.task['senderUid'], self.task['text'],
                                     self.state['since'], mid) if mid else 'no_receipt_id'
        self.trace(f'{stage} layer={layer}')

    def trace_dual(self, *, final=False):
        # Observe on the existing polling schedule. A Common-only hit must not end the watch.
        if self.state.get('dual_reported'):
            return
        layer = 'cancelled' if self.owner.closed else self.delivery.dual_layer(
            self.request['room'], self.task['senderUid'], self.task['text'], self.state['since'], self.state['message_id'])
        if layer != 'none' or final:
            self.state['dual_reported'] = True
            self.trace(f'dual_result layer={layer}')

    def watch_accepted(self):
        # The monitor belongs to the composer, not the closing WebEngine dialog.
        watcher = QTimer(self.owner)
        def check():
            if not self.owner.closed:
                if self.find_broadcast():
                    self.trace_match('background_broadcast')
                elif time.monotonic() - self.state['since'] < DELIVERY_TIMEOUT:
                    self.trace_dual()
                    self.ensure_receiver()
                    return
                else:
                    summary = self.delivery.match_summary(self.request['room'], self.task['senderUid'], self.task['text'],
                                                     self.state['since'], self.state['message_id'])
                    self.trace(f'background_unmatched {summary}')
            self.trace_dual(final=True)
            watcher.stop()
            self.owner._background_checks.discard(check)
            self.stop_receiver()
            watcher.deleteLater()
        self.owner._background_checks.add(check)
        watcher.timeout.connect(check)
        watcher.start(150)

    def finish_submission(self, result, found, early):
        if self.request['done'].is_set() or self.request['cancelled']():
            return
        accepted = accepted_message_id(result)
        raw = result.get('officialReceipt')
        receipt = official_receipt(raw)
        forbidden = (receipt.get('clicked') is True and receipt.get('requests') == 1
                     and receipt.get('http') == 403)
        if early and not (accepted or forbidden):
            self.state['polling'] = False
            return
        if 'http' not in receipt and 'timingStatus' in result:
            receipt['http'] = result['timingStatus']
        # On a fresh connection Douyin may replay previous messages with identical text.
        # Keep the exact ID in memory only. Only log the fields allowed by official_receipt().
        mid = raw.get('messageId') if isinstance(raw, dict) else None
        if receipt.get('requests') == 1 and isinstance(mid, str) and re.fullmatch(r'[1-9][0-9]{0,19}', mid):
            self.state['message_id'] = mid
        match = self.find_broadcast()
        rejected = (receipt.get('platformStatus', 0) != 0 or receipt.get('http', 200) not in range(200, 300)
                    or receipt.get('requests', 0) > 1)
        if rejected:
            match = ''
        elif not self.state.get('message_id') and (self.state['connection'] is None or
                (receipt.get('requests') and 'platformStatus' not in receipt)):
            match = ''
        if (not match and not accepted and not rejected and found and
                time.monotonic() - self.state['since'] < DELIVERY_TIMEOUT):
            self.state['polling'] = False
            return
        fields = ' '.join(f'{key}={value}' for key, value in {**receipt, **receipt_diagnostics(result)}.items())
        self.trace(f'send_receipt {fields} dualAttempt={bool(accepted)} pid={os.getpid()} memorySession={self.in_memory}')
        self.timer.stop()
        if accepted:
            self.trace_dual(final=bool(match))
        if accepted and not match:
            self.request['result'] = {'accepted_id': accepted}
            self.trace('official_accepted')
            self.watch_accepted()
            self.request['done'].set()
            return
        self.stop_receiver()
        if match:
            self.request['result'] = {'broadcast_id': match}
            self.trace_match('native_broadcast')
        elif result.get('loginRequired') is True:
            self.trace('login_required_after_submit')
            self.request['result'] = {'error': 'login_required_after_submit'}
        elif forbidden:
            self.trace('official_rejected http=403')
            self.request['result'] = {'error': 'forbidden'}
        else:
            self.request['result'] = {'error': 'native_unconfirmed', 'feedback': submission_feedback(receipt)}
            if self.owner._review_enabled:
                self.retain_for_review()
            else:
                samples = self.owner.platform._chat_delivery.sample_count(self.request['room'], self.state['since'])
                self.trace(f'native_unconfirmed samples={samples}')
        self.request['done'].set()

    def preparation_timed_out(self):
        if self.request.get('submitted') or time.monotonic() < self.request['deadline']:
            return False
        self.trace(f"prepare_timeout phase={self.request['prepare_reason']} loaded={self.request['page_loaded']} "
              f"editor={self.request.get('editor_state', 'unknown')}")
        self.request['result'] = {'error': 'prepare_timeout'}
        self.request['done'].set()
        self.dialog.accept()
        return True

    def poll(self):
        if self.owner._active_request is not self.request:
            return
        if self.request['cancelled']() or self.owner.closed:
            self.page.runJavaScript('window.__ddmChatCancelled=true')
            self.dialog.reject()
            return
        if self.request['done'].is_set() or self.preparation_timed_out() or self.state['polling']:
            return
        receiver = self.ensure_receiver()
        if self.request.get('submitted'):
            if receiver.connection is not self.state['connection']:
                self.state['connection'] = None
            found = self.find_broadcast()
            early = not found and time.monotonic() - self.state['since'] < DELIVERY_TIMEOUT
            self.state['polling'] = True
            self.state['epoch'] += 1
            check = self.state['epoch']
            def complete(result):
                if check == self.state['epoch']:
                    self.state['epoch'] += 1
                    self.finish_submission(result, found, early)
            self.check_send_response(complete, early)
            QTimer.singleShot(500, self.dialog, lambda: complete({}))
            return
        self.state['polling'] = True
        epoch, action = self.state['epoch'], self.state['phase']
        code = 'JSON.stringify((%s)(%s,%s))' % (SCRIPT, json.dumps(self.task), json.dumps(action))
        self.page.runJavaScript(code, lambda raw: self.received(raw, epoch, action, receiver))

    def received(self, raw, epoch, action, receiver):
        if epoch != self.state['epoch']:
            return
        self.state['polling'] = False
        if self.request['done'].is_set() or self.request['cancelled']() or self.owner.closed:
            return
        try:
            result = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            result = None
        if not isinstance(result, dict):
            return
        now = time.monotonic()
        if result.get('reason') == 'login_required':
            since = self.state.setdefault('login_since', now)
            self.trace('prepare_login_required')
            if now - since >= 2:
                self.request['result'] = {'error': 'login_required'}
                self.request['done'].set()
                self.dialog.accept()
            return
        self.state.pop('login_since', None)
        if result.get('error'):
            self.request['result'] = result
            if result['error'] == 'official_draft_exists' and self.owner._review_enabled:
                self.trace('official_draft_exists ' + draft_shape_summary(result.get('draft_shape')))
                self.request['manual_review'] = self.state['holding'] = True
                self.timer.stop()
                self.stop_receiver()
                self.dialog.setWindowTitle('抖音 · 输入框核对')
                self.dialog.status.setText('检测到官网输入框包含内容，本次未执行输入或发送。原草稿已保留，可在下方核对。')
                self.dialog.read_button.setText('自动发送已停止')
                self.dialog.read_button.setEnabled(False)
                self.request['done'].set()
                return
            self.request['done'].set()
            self.dialog.accept()
            return
        if action == 'insert':
            outcome = result.get('inserted')
            self.trace('browser_input_' + ('accepted' if outcome is True else
                                       'rejected' if outcome is False else 'skipped'))
            self.state['phase'] = 'verify'
            return
        if not result.get('ready'):
            reason = result.get('reason')
            known = ('page', 'context', 'identity', 'chat_init', 'editor', 'input_empty', 'button_unavailable')
            self.request['prepare_reason'] = reason if reason in known else 'unknown'
            stage = 'prepare_' + self.request['prepare_reason']
            if reason == 'editor':
                detail = result.get('editorState')
                if isinstance(detail, str) and detail in EDITOR_HINTS:
                    self.request['editor_state'] = detail
                    stage += ' editor=' + detail
            self.trace(stage)
            # Start one bounded chat wait when the live session appears. DOM updates cannot renew it.
            if action == 'inspect' and reason in ('identity', 'chat_init', 'editor') and not self.request.get('room_ready'):
                self.request['room_ready'] = True
                self.request['deadline'] = now + CHAT_READY_TIMEOUT
                self.trace('room_ready_waiting_for_chat')
            if action == 'verify' and reason in ('input_empty', 'button_unavailable'):
                elapsed = time.monotonic() - self.state['input_at']
                if elapsed >= INPUT_TIMEOUT:
                    self.request['result'] = {'error': reason}
                    self.request['done'].set()
                    self.dialog.accept()
                elif reason == 'input_empty' and not self.state['fallback_used'] and elapsed >= INPUT_FALLBACK_DELAY:
                    self.state.update(phase='insert', fallback_used=True)
            return
        if action == 'inspect':
            if self.preparation_timed_out():
                return
            # Leave time to verify the exact draft if the editor appeared just before timeout.
            self.request['deadline'] = max(self.request['deadline'], now + INPUT_TIMEOUT)
            self.request.pop('editor_state', None)
            self.state['phase'] = 'focus'
            self.timer.setInterval(60)
            self.dialog.read_button.setEnabled(False)
            self.dialog.browser.setFocus(Qt.OtherFocusReason)
            self.dialog.status.setText('正在将软件草稿输入官网，请勿操作下方输入框。')
            self.trace('native_focus')
        elif action == 'focus':
            self.state.update(phase='verify', input_at=time.monotonic())
            commit_text(self.dialog.browser, self.task['text'])
            self.trace('native_input')
        else:
            if self.preparation_timed_out():
                return
            self.request['submitted'] = True
            self.timer.setInterval(100)
            self.state.update(since=time.monotonic(), observed_at=result.get('observedAt'),
                         connection=receiver.connection)
            self.request['deadline'] = time.monotonic() + DELIVERY_TIMEOUT + 2
            click_send_button(self.dialog.browser, result['buttonX'], result['buttonY'])
            self.dialog.status.setText('官网已执行输入发送，正在等待软件独立接收确认，请勿重复发送。')
            self.trace(f"native_submit_button domComplete={result.get('domComplete') is True} "
                  f"qtLoaded={self.request['page_loaded']}")
            if on_submit := self.request.get('on_submit'):
                on_submit()

    def finished(self, _result):
        self.trace('page_closed')
        self.timer.stop()
        if not (self.request['result'] or {}).get('accepted_id'):
            self.stop_receiver()
        self.review_timer.stop()
        self.request['done'].set()
        if self.owner.active is self.dialog:
            self.owner.active = self.owner._active_request = None
        self.dialog.deleteLater()

    def park(self):
        # The background broadcast watcher belongs to the composer, not this document.
        self.state['epoch'] += 1
        for connection in self.connections:
            QObject.disconnect(connection)
        for old_timer in (self.timer, self.review_timer):
            old_timer.stop()
            old_timer.deleteLater()
        self.owner.active = self.owner._active_request = None
        self.dialog.hide()
        if not self.page.isVisible() and not self.page.isLoading():
            self.page.setLifecycleState(self.page.LifecycleState.Frozen)
        self.owner._keep_idle(_IdlePage(self.request['room'], self.identity, self.session, self.dialog, self.script))
        self.trace('page_parked')
