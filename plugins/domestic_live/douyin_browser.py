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
        task = dict(webRid=request['room'].split(':', 1)[1], roomId=request['params']['room_id'],
                    senderUid=request['params'].get('_sender_uid', ''), text=request['params']['content'])
        state = dict(phase='inspect', polling=False, since=None, holding=False, epoch=0,
                     input_at=None, fallback_used=False)
        request['prepare_reason'] = 'page'
        review = dict(since=None, text='')
        delivery = self.platform._chat_delivery
        opened, last_stage = time.monotonic(), None
        # Distinguish a host-confirmed in-process session from startup restoration without reading its contents.
        sessions = getattr(self.context.window, '_platform_login_sessions', None)
        in_memory = 'douyin' in sessions if isinstance(sessions, dict) else 'unknown'
        def trace(stage):
            nonlocal last_stage
            if last_stage == stage:
                return
            last_stage = stage
            log = getattr(self.context, 'log', None)
            if callable(log):
                log(f"[douyin官网] 房间={request['room']} 阶段={stage} 耗时={time.monotonic() - opened:.2f}s")

        def ensure_receiver():
            # The wall stops its receiver when the last display/recording subscription closes.
            for client in delivery.receivers:
                if client.room_id == request['room']:
                    return client
            if 'receiver' not in state:
                client = self.platform.danmaku_client(request['room'], self)
                state['receiver'] = client
                client.start()
                trace('temporary_receiver')
            return state['receiver']

        def stop_receiver():
            client = state.pop('receiver', None)
            if client is not None:
                client.finished.connect(client.deleteLater)
                client.stop()
                if not client.isRunning():
                    client.deleteLater()

        def check_send_response(on_result, early):
            after = state.get('observed_at')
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
                        trace('send_http 状态=' + ','.join(map(str, statuses)))
                        if len(statuses) == 1:
                            result['timingStatus'] = statuses[0]
                on_result(result if isinstance(result, dict) else {})
            code = 'JSON.stringify((%s)(%s,"receipt"))' % (SCRIPT, json.dumps(dict(webRid=task['webRid'], after=after)))
            if early:
                # A rejected request may have no message ID at all.
                code = ('((r) => r?.hasMessageId || r?.http === 403 ? (' + code +
                        ') : null)(window.__ddmSendReceipt?.read())')
            page.runJavaScript(code, recorded)

        def page_loading():
            request['page_loaded'] = False
            trace('page_loading')

        def page_loaded(ok):
            request['page_loaded'] = ok
            trace('page_loaded' if ok else 'page_load_failed')

        connections = [dialog.browser.loadStarted.connect(page_loading),
                       dialog.browser.loadFinished.connect(page_loaded)]
        timer, review_timer = QTimer(dialog), QTimer(dialog)
        timer.setObjectName('ddm-chat-poll')
        review_timer.setObjectName('ddm-review-receiver')
        timer.setInterval(150)
        review_timer.setInterval(500)
        def observe_review():
            original = self.platform._chat_delivery.find_own(request['room'], task['senderUid'], task['text'], state['since'])
            if self.platform._chat_delivery.has_own_since(request['room'], task['senderUid'], review['since'], original):
                review_timer.stop()
                dialog.status.setText(review['text'] + '\n软件独立接收：已收到本人新增弹幕（至少1条）；原软件请求仍未确认。')
                trace('review_self_broadcast')
        review_timer.timeout.connect(observe_review)
        def retain_for_review():
            if not self._review_enabled or review['since'] is not None:
                return
            request['manual_review'] = state['holding'] = True
            timer.stop()
            stop_receiver()
            review['since'] = time.monotonic()
            feedback = (request['result'] or {}).get('feedback', submission_feedback({}))
            review['text'] = (feedback +
                              '如果官网聊天区已显示这条弹幕，请点「官网已显示」。'
                              '如果官网要求登录，请点「重新登录」，软件会保留草稿。')
            dialog.setWindowTitle('抖音 · 官网发送核对')
            dialog.read_button.setText('官网已显示')
            dialog.read_button.setEnabled(True)
            dialog.forget_button.show()
            dialog.status.setText(review['text'])
            samples = self.platform._chat_delivery.sample_count(request['room'], state['since'])
            trace(f'native_unconfirmed_review samples={samples}')
            review_timer.start()
        request['retain_for_review'] = retain_for_review

        def reauthenticate():
            if self.active is dialog and review['since'] is not None:
                self.reauthenticate()

        connections.append(dialog.forget_button.clicked.connect(reauthenticate))

        def reload_page(stage):
            state.update(polling=False, epoch=state['epoch'] + 1)
            # Fence off the previous document while the new page is still loading.
            task['documentEpoch'] = state['epoch']
            page.scripts().remove(script)
            script.setSourceCode(RECEIPT_SCRIPT + f"\nwindow.__ddmChatEpoch = {state['epoch']};")
            page.scripts().insert(script)
            request['page_loaded'] = False
            request['prepare_reason'] = 'page'
            trace(stage)
            dialog.browser.load(room_url)

        def recover_stalled_load():
            if (request['done'].is_set() or request['cancelled']() or self.closed
                    or request['page_loaded'] or request['prepare_reason'] != 'page' or state['phase'] != 'inspect'
                    or state.get('login_since') is not None or time.monotonic() >= request['deadline']):
                return
            reload_page('auto_reload_before_input')

        def retry():
            if review['since'] is not None and not request['cancelled']():
                trace('seen_on_site_by_user')
                self.seen_on_site.emit(request['cancelled'])
                dialog.accept()
                return
            if state['phase'] != 'inspect' or request.get('submitted') or request['done'].is_set():
                return
            request['deadline'] = time.monotonic() + PREPARATION_TIMEOUT
            reload_page('user_reload_before_submit')
        connections.append(dialog.read_button.clicked.connect(retry))

        def find_broadcast():
            return delivery.find_own(request['room'], task['senderUid'], task['text'], state['since'],
                                     message_id=state.get('message_id', ''))

        def trace_match(stage):
            mid = state.get('message_id')
            layer = delivery.match_layer(request['room'], task['senderUid'], task['text'],
                                         state['since'], mid) if mid else 'no_receipt_id'
            trace(f'{stage} layer={layer}')

        def trace_dual(*, final=False):
            # Observe on the existing polling schedule. A Common-only hit must not end the watch.
            if state.get('dual_reported'):
                return
            layer = 'cancelled' if self.closed else delivery.dual_layer(
                request['room'], task['senderUid'], task['text'], state['since'], state['message_id'])
            if layer != 'none' or final:
                state['dual_reported'] = True
                trace(f'dual_result layer={layer}')

        def watch_accepted():
            # The monitor belongs to the composer, not the closing WebEngine dialog.
            watcher = QTimer(self)
            def check():
                if not self.closed:
                    if find_broadcast():
                        trace_match('background_broadcast')
                    elif time.monotonic() - state['since'] < DELIVERY_TIMEOUT:
                        trace_dual()
                        ensure_receiver()
                        return
                    else:
                        summary = delivery.match_summary(request['room'], task['senderUid'], task['text'],
                                                         state['since'], state['message_id'])
                        trace(f'background_unmatched {summary}')
                trace_dual(final=True)
                watcher.stop()
                self._background_checks.discard(check)
                stop_receiver()
                watcher.deleteLater()
            self._background_checks.add(check)
            watcher.timeout.connect(check)
            watcher.start(150)

        def finish_submission(result, found, early):
            if request['done'].is_set() or request['cancelled']():
                return
            accepted = accepted_message_id(result)
            raw = result.get('officialReceipt')
            receipt = official_receipt(raw)
            forbidden = (receipt.get('clicked') is True and receipt.get('requests') == 1
                         and receipt.get('http') == 403)
            if early and not (accepted or forbidden):
                state['polling'] = False
                return
            if 'http' not in receipt and 'timingStatus' in result:
                receipt['http'] = result['timingStatus']
            # On a fresh connection Douyin may replay previous messages with identical text.
            # Keep the exact ID in memory only. Only log the fields allowed by official_receipt().
            mid = raw.get('messageId') if isinstance(raw, dict) else None
            if receipt.get('requests') == 1 and isinstance(mid, str) and re.fullmatch(r'[1-9][0-9]{0,19}', mid):
                state['message_id'] = mid
            match = find_broadcast()
            rejected = (receipt.get('platformStatus', 0) != 0 or receipt.get('http', 200) not in range(200, 300)
                        or receipt.get('requests', 0) > 1)
            if rejected:
                match = ''
            elif not state.get('message_id') and (state['connection'] is None or
                    (receipt.get('requests') and 'platformStatus' not in receipt)):
                match = ''
            if (not match and not accepted and not rejected and found and
                    time.monotonic() - state['since'] < DELIVERY_TIMEOUT):
                state['polling'] = False
                return
            fields = ' '.join(f'{key}={value}' for key, value in {**receipt, **receipt_diagnostics(result)}.items())
            trace(f'send_receipt {fields} dualAttempt={bool(accepted)} pid={os.getpid()} memorySession={in_memory}')
            timer.stop()
            if accepted:
                trace_dual(final=bool(match))
            if accepted and not match:
                request['result'] = {'accepted_id': accepted}
                trace('official_accepted')
                watch_accepted()
                request['done'].set()
                return
            stop_receiver()
            if match:
                request['result'] = {'broadcast_id': match}
                trace_match('native_broadcast')
            elif result.get('loginRequired') is True:
                trace('login_required_after_submit')
                request['result'] = {'error': 'login_required_after_submit'}
            elif forbidden:
                trace('official_rejected http=403')
                request['result'] = {'error': 'forbidden'}
            else:
                request['result'] = {'error': 'native_unconfirmed', 'feedback': submission_feedback(receipt)}
                if self._review_enabled:
                    retain_for_review()
                else:
                    samples = self.platform._chat_delivery.sample_count(request['room'], state['since'])
                    trace(f'native_unconfirmed samples={samples}')
            request['done'].set()

        def preparation_timed_out():
            if request.get('submitted') or time.monotonic() < request['deadline']:
                return False
            trace(f"prepare_timeout phase={request['prepare_reason']} loaded={request['page_loaded']} "
                  f"editor={request.get('editor_state', 'unknown')}")
            request['result'] = {'error': 'prepare_timeout'}
            request['done'].set()
            dialog.accept()
            return True

        def poll():
            if self._active_request is not request:
                return
            if request['cancelled']() or self.closed:
                page.runJavaScript('window.__ddmChatCancelled=true')
                dialog.reject()
                return
            if request['done'].is_set() or preparation_timed_out() or state['polling']:
                return
            receiver = ensure_receiver()
            if request.get('submitted'):
                if receiver.connection is not state['connection']:
                    state['connection'] = None
                found = find_broadcast()
                early = not found and time.monotonic() - state['since'] < DELIVERY_TIMEOUT
                state['polling'] = True
                state['epoch'] += 1
                check = state['epoch']
                def complete(result):
                    if check == state['epoch']:
                        state['epoch'] += 1
                        finish_submission(result, found, early)
                check_send_response(complete, early)
                QTimer.singleShot(500, dialog, lambda: complete({}))
                return
            state['polling'] = True
            epoch, action = state['epoch'], state['phase']
            def received(raw):
                if epoch != state['epoch']:
                    return
                state['polling'] = False
                if request['done'].is_set() or request['cancelled']() or self.closed:
                    return
                try:
                    result = json.loads(raw) if isinstance(raw, str) else raw
                except (TypeError, ValueError):
                    result = None
                if not isinstance(result, dict):
                    return
                now = time.monotonic()
                if result.get('reason') == 'login_required':
                    since = state.setdefault('login_since', now)
                    trace('prepare_login_required')
                    if now - since >= 2:
                        request['result'] = {'error': 'login_required'}
                        request['done'].set()
                        dialog.accept()
                    return
                state.pop('login_since', None)
                if result.get('error'):
                    request['result'] = result
                    if result['error'] == 'official_draft_exists' and self._review_enabled:
                        trace('official_draft_exists ' + draft_shape_summary(result.get('draft_shape')))
                        request['manual_review'] = state['holding'] = True
                        timer.stop()
                        stop_receiver()
                        dialog.setWindowTitle('抖音 · 输入框核对')
                        dialog.status.setText('检测到官网输入框包含内容，本次未执行输入或发送。原草稿已保留，可在下方核对。')
                        dialog.read_button.setText('自动发送已停止')
                        dialog.read_button.setEnabled(False)
                        request['done'].set()
                        return
                    request['done'].set()
                    dialog.accept()
                    return
                if action == 'insert':
                    outcome = result.get('inserted')
                    trace('browser_input_' + ('accepted' if outcome is True else
                                               'rejected' if outcome is False else 'skipped'))
                    state['phase'] = 'verify'
                    return
                if not result.get('ready'):
                    reason = result.get('reason')
                    known = ('page', 'context', 'identity', 'chat_init', 'editor', 'input_empty', 'button_unavailable')
                    request['prepare_reason'] = reason if reason in known else 'unknown'
                    stage = 'prepare_' + request['prepare_reason']
                    if reason == 'editor':
                        detail = result.get('editorState')
                        if isinstance(detail, str) and detail in EDITOR_HINTS:
                            request['editor_state'] = detail
                            stage += ' editor=' + detail
                    trace(stage)
                    # Start one bounded chat wait when the live session appears. DOM updates cannot renew it.
                    if action == 'inspect' and reason in ('identity', 'chat_init', 'editor') and not request.get('room_ready'):
                        request['room_ready'] = True
                        request['deadline'] = now + CHAT_READY_TIMEOUT
                        trace('room_ready_waiting_for_chat')
                    if action == 'verify' and reason in ('input_empty', 'button_unavailable'):
                        elapsed = time.monotonic() - state['input_at']
                        if elapsed >= INPUT_TIMEOUT:
                            request['result'] = {'error': reason}
                            request['done'].set()
                            dialog.accept()
                        elif reason == 'input_empty' and not state['fallback_used'] and elapsed >= INPUT_FALLBACK_DELAY:
                            state.update(phase='insert', fallback_used=True)
                    return
                if action == 'inspect':
                    if preparation_timed_out():
                        return
                    # Leave time to verify the exact draft if the editor appeared just before timeout.
                    request['deadline'] = max(request['deadline'], now + INPUT_TIMEOUT)
                    request.pop('editor_state', None)
                    state['phase'] = 'focus'
                    timer.setInterval(60)
                    dialog.read_button.setEnabled(False)
                    dialog.browser.setFocus(Qt.OtherFocusReason)
                    dialog.status.setText('正在将软件草稿输入官网，请勿操作下方输入框。')
                    trace('native_focus')
                elif action == 'focus':
                    state.update(phase='verify', input_at=time.monotonic())
                    commit_text(dialog.browser, task['text'])
                    trace('native_input')
                else:
                    if preparation_timed_out():
                        return
                    request['submitted'] = True
                    timer.setInterval(100)
                    state.update(since=time.monotonic(), observed_at=result.get('observedAt'),
                                 connection=receiver.connection)
                    request['deadline'] = time.monotonic() + DELIVERY_TIMEOUT + 2
                    click_send_button(dialog.browser, result['buttonX'], result['buttonY'])
                    dialog.status.setText('官网已执行输入发送，正在等待软件独立接收确认，请勿重复发送。')
                    trace(f"native_submit_button domComplete={result.get('domComplete') is True} "
                          f"qtLoaded={request['page_loaded']}")
                    if on_submit := request.get('on_submit'):
                        on_submit()
            code = 'JSON.stringify((%s)(%s,%s))' % (SCRIPT, json.dumps(task), json.dumps(action))
            page.runJavaScript(code, received)
        timer.timeout.connect(poll)
        def finished(_result):
            trace('page_closed')
            timer.stop()
            if not (request['result'] or {}).get('accepted_id'):
                stop_receiver()
            review_timer.stop()
            request['done'].set()
            if self.active is dialog:
                self.active = self._active_request = None
            dialog.deleteLater()
        connections.append(dialog.finished.connect(finished))

        def park():
            # The background broadcast watcher belongs to the composer, not this document.
            state['epoch'] += 1
            for connection in connections:
                QObject.disconnect(connection)
            for old_timer in (timer, review_timer):
                old_timer.stop()
                old_timer.deleteLater()
            self.active = self._active_request = None
            dialog.hide()
            if not page.isVisible() and not page.isLoading():
                page.setLifecycleState(page.LifecycleState.Frozen)
            self._keep_idle(_IdlePage(request['room'], identity, session, dialog, script))
            trace('page_parked')
        request['park'] = park
        if idle:
            trace('page_reused' if idle.session else 'page_preloaded')
        else:
            dialog.browser.load(room_url)
        QTimer.singleShot(round(LOAD_RECOVERY_DELAY * 1000), timer, recover_stalled_load)
        timer.start()
        dialog.show()
        if idle:
            poll()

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
