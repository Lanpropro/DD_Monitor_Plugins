"""Real Qt native-input regression on isolated pages; no accounts or real messages."""
import argparse
from contextlib import nullcontext
import importlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

parser = argparse.ArgumentParser()
parser.add_argument("--host", type=Path, required=True)
parser.add_argument("--plugins-dir", type=Path)
args = parser.parse_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ["DDM_NO_SAVE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QWidget
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineUrlRequestInterceptor
from PySide6.QtWebEngineWidgets import QWebEngineView
from ddm.plugins import PluginManager
APP = QApplication.instance() or QApplication([])
APP.setQuitOnLastWindowClosed(False)
MANAGER = PluginManager(plugins_dir=str(args.plugins_dir or Path(__file__).resolve().parents[1] / "plugins"), enabled=["domestic_live"])
MANAGER.load()
module = importlib.import_module("ddm_plugin_domestic_live.douyin_browser")
delivery_module = importlib.import_module("ddm_plugin_domestic_live.douyin_interaction")


class BlockNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        info.block(info.requestUrl().scheme() not in ("data", "about"))


class BrowserTests(unittest.TestCase):
    def test_reload_discards_old_document_callback_without_touching_new_poll(self):
        owner = SimpleNamespace(platform=SimpleNamespace(_chat_delivery=object()),
                                context=SimpleNamespace(window=SimpleNamespace()))
        request = dict(room='douyin:123', params=dict(room_id='123', content='draft'))
        dialog, page = Mock(), Mock()
        submission = module._SendSession(owner, request, (), (), dialog, Mock(), page, 'fixture')
        submission.reload_page('retry')
        dialog.browser.load.assert_called_once_with('fixture')
        submission.state['polling'] = True
        submission.received('{"buttonX":1,"buttonY":2}', 0, 'verify', Mock())
        self.assertTrue(submission.state['polling'])
        self.assertNotIn('submitted', request)
        self.assertEqual(submission.task['documentEpoch'], 1)


    def exercise(self, *, text="中文🙂 hello", uid="42", room="999999", duplicate=False,
                 existing="", mismatch=False, receive="matched", cancel_before=False,
                 cancel_input=False, close_before=False, reload_before=False, late_context=False,
                 textarea=False, wrong_origin=False, official_scaffold=False, scaffold_text="\u200b",
                 official_terminal=False, ignore_native_input=False, reject_browser_input=False, disable_send=False,
                 send_http_status=None, confirm_site=False, reauthenticate=False, login_prompt=None,
                 covered_button=False, zoom=1.0, release=False, receipt_transport=None, stalled_load=False,
                 stall_first_load=False, temporary=False, drop_subscription=False, background=None,
                 delayed_dom=False, layer="outer", missing_load_signal=False, swap_editor=False,
                 preload=False, repeat=None, editor_state=None, denied='text'):
        dialogs, logs, snapshots = [], [], []
        tracker = delivery_module.BroadcastReceipts()
        subscribed = Mock(room_id='douyin:123', connection=object())
        if not temporary:
            tracker.receivers.add(subscribed)
        temporary_client = Mock(room_id='douyin:123', connection=None)
        temporary_client.start.side_effect = lambda: tracker.receivers.add(temporary_client)
        temporary_client.stop.side_effect = lambda: tracker.receivers.discard(temporary_client)
        cancellation = threading.Event()
        if cancel_before:
            cancellation.set()
        receipt_probe = module.RECEIPT_SCRIPT
        send_reply = ''
        if receipt_transport == 'fetch':
            receipt_probe = '''window.fetch = (url) => Promise.resolve(new Response(JSON.stringify({
                status_code: url.includes('/chat/') ? 0 : 98,
                data: {msg_id_str: '7560000000000000001', content_self_see_status: 1, content: 'private-body'}
            }), {status: 200, headers: {'content-type': 'application/json'}}));\n''' + receipt_probe
            send_reply = '''fetch('/webcast/room/stats/');
                fetch('/webcast/room/chat/?secret=private-query').then(response => response.json())
                .then(body => window.siteStatus = body.status_code);'''
        elif receipt_transport == 'forbidden':
            receipt_probe = "window.fetch = () => Promise.resolve(new Response('private-body',{status:403}));\n" + receipt_probe
            send_reply = "fetch('/webcast/room/chat/?secret=private-query');"
            if denied in ('empty_xhr', 'html_xhr', 'json_xhr'):
                mime, body = {'empty_xhr': ('', ''), 'html_xhr': ('text/html', '<html>private-body</html>'),
                              'json_xhr': ('application/json', '{"status_code":23,"msg":"private-body"}')}[denied]
                receipt_probe = '''window.XMLHttpRequest = class extends EventTarget {
                    open() {}
                    getResponseHeader() {return %s;}
                    send() {
                        this.status=403; this.responseText=%s;
                        this.responseURL='https://live.douyin.com/webcast/room/chat/?secret=private-query';
                        queueMicrotask(() => this.dispatchEvent(new Event('loadend')));
                    }
                };''' % (json.dumps(mime), json.dumps(body)) + module.RECEIPT_SCRIPT
                send_reply = "const x=new XMLHttpRequest();x.open('GET','/webcast/room/chat/');x.send();"
            if denied in ('pending', 'invalid'):
                receipt_probe = '''window.fetch=()=>Promise.resolve({
                    status:403, redirected:true, headers:new Headers({'content-type':'application/json'}),
                    clone:()=>({json:()=>%s})
                });''' % ('new Promise(()=>{})' if denied=='pending' else
                           "Promise.reject(Error('private-body'))") + module.RECEIPT_SCRIPT
        elif receipt_transport == 'xhr':
            receipt_probe = '''window.XMLHttpRequest = class extends EventTarget {
                open() {}
                send() {
                    this.status = 200;
                    this.responseText = JSON.stringify({status_code: 23, message: 'private-body'});
                    queueMicrotask(() => this.dispatchEvent(new Event('loadend')));
                }
            };\n''' + receipt_probe
            send_reply = '''const xhr = new XMLHttpRequest();
                xhr.open('GET', '/webcast/room/chat/?secret=private-query');
                xhr.addEventListener('loadend', () => window.siteStatus = JSON.parse(xhr.responseText).status_code);
                xhr.send();'''
        editor = '<textarea></textarea>' if textarea else '<div contenteditable="true"></div>'
        html = """<html><body><script>
        window.calls=0;window.events=[];
        window.__STORE__={roomStore:{roomInfo:{roomId:%s}},userStore:{userInfo:{id_str:%s}}};
        </script><div id="chatInput">%s<button class="webcast-chatroom___send-btn" disabled>Send</button></div>
        <script>
        const box=document.querySelector('#chatInput [contenteditable],#chatInput textarea');
        const button=document.querySelector('button');
        if(box.tagName==='TEXTAREA')box.value=%s;else box.textContent=%s;
        %s
        %s
        box.addEventListener('input',e=>{window.events.push({type:'input',trusted:e.isTrusted});button.disabled=false;%s});
        box.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();window.events.push({type:e.key,trusted:e.isTrusted});}});
        button.addEventListener('click',e=>{window.events.push({type:'send-click',trusted:e.isTrusted});
            window.calls++;window.sent=box.value??box.textContent;%s%s});
        %s
        %s
        %s
        %s
        %s
        %s
        %s
        </script></body></html>""" % (json.dumps(room),json.dumps("0" if late_context else uid),editor,json.dumps(existing),json.dumps(existing),
            "box.insertAdjacentHTML('afterbegin',"+json.dumps('<span data-zero-space="true" contenteditable="false">'+scaffold_text+'</span>')+");" if official_scaffold else "",
            "box.insertAdjacentHTML('beforeend',"+json.dumps('<span data-string="true" data-enter="true" contenteditable="false">'+scaffold_text+'</span>')+");" if official_terminal else "",
            "if(box.tagName==='TEXTAREA')box.value='changed';else box.textContent='changed';" if mismatch else "",
            ("document.body.insertAdjacentHTML('beforeend','<button>请登录后进入直播间</button>');"
             if login_prompt == 'after_submit' else
             "window.sent=window.sent.replace(/\\u200b/g,'');" if official_scaffold or official_terminal else ""),
            send_reply,
            """const r=button.getBoundingClientRect(), cover=document.createElement('div');
                cover.style.cssText=`position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px`;
                document.body.append(cover);""" if covered_button else "",
            "document.execCommand=()=>false;" if reject_browser_input else "",
            "box.addEventListener('input',()=>button.disabled=true);" if disable_send else "",
            "document.querySelector('#chatInput').appendChild(box.cloneNode(true));" if duplicate else "",
            "setTimeout(()=>{window.__STORE__.userStore.userInfo.id_str='42';},%d);" %
            (2400 if late_context == 'slow' else 300) if late_context else "",
            ("document.body.insertAdjacentHTML('beforeend','<button>请登录后进入直播间</button>');"
             if login_prompt == 'before_submit' else
             "box.style.display='none';setTimeout(()=>box.style.display='block',450);" if reload_before else ""),
            """performance.getEntriesByType = () => [
                {name: '/webcast/room/chat/?secret=do-not-log', startTime: 0, responseStatus: 429},
                {name: '/webcast/room/stats/', startTime: performance.now(), responseStatus: 418},
                {name: 'https://invalid.example/webcast/room/chat/', startTime: performance.now(), responseStatus: 401},
                {name: '/webcast/room/chat/?secret=do-not-log', startTime: performance.now(), responseStatus: %d}
            ];""" % send_http_status if send_http_status else "")
        if repeat:
            receipt_probe = receipt_probe.replace("'7560000000000000001'",
                "(window.calls === 1 ? '7560000000000000001' : '7560000000000000009')")
            html=html.replace(
                "window.siteStatus = body.status_code", "(window.siteStatus = body.status_code,box.textContent='')")
        if delayed_dom:
            html = html.replace('</script></body>', """
                window.readyForChat = false;
                Object.defineProperty(document, 'readyState', {get: () => window.readyForChat ? 'complete' : 'loading'});
                box.addEventListener('input', () => {if (!window.readyForChat) window.premature = true;});
                setTimeout(() => window.readyForChat = true, 1150);
                </script></body>""")
        if editor_state:
            setup = {
                'no_chat': "document.querySelector('#chatInput').remove()",
                'unmounted': "box.remove()",
                'hidden': "box.style.display='none'",
                'disabled': "box.setAttribute('aria-disabled','true')",
                'readonly': "box.readOnly=true",
                'late': "box.style.display='none';setTimeout(()=>box.style.display='block',600)",
            }[editor_state]
            html = html.replace('</script></body>', setup + ';</script></body>')
        if swap_editor:
            html = html.replace('</script></body>', """
                const skeleton=box.cloneNode(true);
                box.replaceWith(skeleton);
                </script></body>""")
        def log_stage(line):
            logs.append(line)
            if swap_editor and '阶段=native_focus ' in line:
                dialogs[0].browser.page().runJavaScript('skeleton.replaceWith(box)')
        class Dialog(QDialog):
            def __init__(self,*a,**kw):
                super().__init__()
                self.setGeometry(-8000,-8000,1100,720)
                self.status=QLabel(self)
                self.remember=QPushButton(self)
                self.forget_button=QPushButton(self)
                self.forget_button.clicked.connect(lambda: None)
                self.read_button=QPushButton(self)
                self.read_button.clicked.connect(lambda:None)
                self.browser=QWebEngineView(self)
                self.browser.setGeometry(0,80,1050,580)
                self.profile=QWebEngineProfile(self)
                self.block=BlockNetwork(self.profile)
                self.profile.setUrlRequestInterceptor(self.block)
                self.browser.setPage(QWebEnginePage(self.profile,self.browser))
                self.browser.setZoomFactor(zoom)
                follow=QWebEngineScript();follow.setName('ddm-follow-list')
                follow.setInjectionPoint(QWebEngineScript.DocumentCreation)
                follow.setWorldId(QWebEngineScript.MainWorld)
                follow.setSourceCode('window.forbiddenHook=true;')
                self.browser.page().scripts().insert(follow)
                self.loads=0
                def load(url):
                    self.loads+=1
                    if stalled_load or (stall_first_load and self.loads == 1):
                        return
                    if (late_context == 'slow' and self.loads == 1) or missing_load_signal:
                        # The room is available before the last page subresource finishes.
                        self.browser.loadFinished.disconnect()
                    self.browser.setHtml(html,QUrl('https://invalid.example/123' if wrong_origin else 'https://live.douyin.com/123'))
                self.browser.load=load
                dialogs.append(self)
                if close_before:QTimer.singleShot(250,self.reject)
                if reload_before:QTimer.singleShot(200,self.read_button.click)
            def deleteLater(self):
                pass
        parent=QWidget()
        parent.snapshot = Mock(return_value=('douyin:123', ('session-1',)))
        request_login = Mock(return_value=True)
        with patch.object(module.sys, 'frozen', release, create=True):
            platform = SimpleNamespace(room_url=lambda _: 'https://live.douyin.com/123', _chat_delivery=tracker,
                                       danmaku_client=Mock(return_value=temporary_client),
                                       normalize=lambda r: 'douyin:123' if r == 'douyin:uid_101' else r)
            window=SimpleNamespace(_platform_login_sessions={'douyin':{'cookies':['private-cookie']}} if release else {})
            bridge=module.BrowserChat(platform,SimpleNamespace(window=window,log=log_stage,request_login=request_login),parent)
        site_confirmations = []
        bridge.seen_on_site.connect(site_confirmations.append)
        outcome={}; observed=False; cancelled=cancellation.is_set
        submitted = []
        def incoming():
            event={'message_id':'7560000000000000001','uid':'42','text':text}
            if layer in ('common','both'):
                event['common_message_id']=event['message_id']
            if layer == 'common':
                event['message_id']='7560000000000000002'
            return event
        window_states = []
        native_visible = None
        if APP.platformName() == 'windows':
            from ctypes import windll
            from ctypes.wintypes import HWND
            native_visible = lambda dialog: windll.user32.IsWindowVisible(HWND(dialog.effectiveWinId() or 0))
        def worker_body():
            try:
                outcome['result']=bridge.request('douyin:123',{'room_id':'999999','content':text,'_sender_uid':'42'},cancelled,
                                                 on_submit=lambda: submitted.append(time.monotonic()))
            except Exception as error:outcome['error']=error
            finally:bridge.finish(cancelled,delivery_unconfirmed=isinstance(outcome.get('error'),delivery_module.DeliveryUnconfirmed))
        def snapshot(data):
            nonlocal observed
            if not isinstance(data,str):return
            try:state=json.loads(data)
            except ValueError:return
            snapshots.append(state)
            if drop_subscription and state.get('events'):
                tracker.receivers.discard(subscribed)
            if cancel_input and state.get('events'):cancellation.set()
            if state.get('calls') and not observed:
                observed=True
                event=incoming()
                if receive=='wrong_uid':event['uid']='24'
                if receive=='wrong_text':event['text']='another message'
                if receive=='old_id':event['message_id']='7560000000000000123'
                if receive=='same_text_twice':
                    tracker.observe('douyin:123', dict(event, message_id='7560000000000000123'))
                if receive not in ('none','delayed'):tracker.observe('douyin:124' if receive=='wrong_room' else 'douyin:123',event)
        driver=QTimer();driver.setInterval(20)
        def inspect():
            if dialogs:
                dialog = dialogs[0]
                hidden = dialog.testAttribute(Qt.WA_DontShowOnScreen)
                if native_visible is not None:
                    hidden = hidden and not native_visible(dialog)
                window_states.append(hidden)
                dialog.browser.page().runJavaScript('JSON.stringify({width:innerWidth,height:innerHeight,calls:window.calls,events:window.events||[],sent:window.sent,hook:!!window.forbiddenHook,draft:typeof box === "undefined" ? null : box.value??box.textContent,siteStatus:window.siteStatus,premature:window.premature})',snapshot)
        driver.timeout.connect(inspect)
        try:
            with (patch('ddm.platform_login.PlatformFollowDialog',Dialog),
                  patch.object(module, 'RECEIPT_SCRIPT', receipt_probe),
                  patch.object(module, 'PREPARATION_TIMEOUT', 2.2) if late_context == 'slow' else
                  patch.object(module, 'PREPARATION_TIMEOUT', 1.3) if stalled_load or stall_first_load or uid == '0' else nullcontext(),
                  patch.object(module, 'CHAT_READY_TIMEOUT', 1.3)
                  if editor_state or uid == '0' else nullcontext(),
                  patch.object(module, 'LOAD_RECOVERY_DELAY', .5) if stalled_load or stall_first_load else
                  patch.object(module, 'LOAD_RECOVERY_DELAY', .9) if uid == '0' or late_context == 'slow' else nullcontext(),
                  patch.object(module,'DELIVERY_TIMEOUT',8 if receipt_transport=='forbidden' else 1.25 if background else .35,create=True),
                  patch.object(module,'INPUT_TIMEOUT',1.4),
                  patch.object(module,'INPUT_FALLBACK_DELAY',.3),
                  patch.object(module,'commit_text') if ignore_native_input else nullcontext()):
                if preload:
                    self.assertIs(bridge.preload('douyin:123'), True)
                    self.assertIsNone(bridge.preload('douyin:123'))
                    self.assertEqual(len(dialogs),1)
                    parent.snapshot.assert_called_once_with()
                    self.assertIsNone(bridge.active)
                    self.assertTrue(bridge.has_unused_preload())
                    QTest.qWait(450)
                    inspect();QTest.qWait(80)
                    if not stall_first_load:
                        self.assertGreater(snapshots[-1]['width'], 0)
                        self.assertGreater(snapshots[-1]['height'], 0)
                        self.assertFalse(snapshots[-1]['events'])
                        self.assertEqual(snapshots[-1]['calls'],0)
                    self.assertFalse(submitted)
                    if preload=='clear':
                        bridge.discard_idle()
                    elif preload=='failed':
                        dialogs[0].browser.loadFinished.emit(False)
                        self.assertIsNone(bridge._idle)
                worker=threading.Thread(target=worker_body);worker.start();driver.start()
                end=time.monotonic()+(11 if receipt_transport=='forbidden' else 7)
                while worker.is_alive() and time.monotonic()<end:QTest.qWait(20)
                if worker.is_alive():cancellation.set();bridge.shutdown();QTest.qWait(250)
                worker.join(1);self.assertFalse(worker.is_alive())
                QTest.qWait(100);inspect();QTest.qWait(50)
                if cancel_before:
                    self.assertFalse(dialogs);self.assertIn('error',outcome);return
                if preload in ('clear','failed'):
                    self.assertEqual(len(dialogs),2)
                    self.assertEqual(len(submitted),1)
                    self.assertEqual(outcome.get('result'), {'accepted_id':'7560000000000000001'}, logs)
                    self.assertEqual(snapshots[-1]['calls'], 0)
                    return
                self.assertEqual(len(dialogs),1)
                self.assertTrue(snapshots)
                self.assertTrue(all(window_states))
                state=snapshots[-1]
                if editor_state and editor_state != 'late':
                    self.assertEqual(state['calls'], 0)
                    self.assertFalse(state['events'])
                    self.assertFalse(submitted)
                    self.assertIsNone(bridge.active)
                    self.assertEqual(dialogs[0].loads, 1)
                    self.assertTrue(any('phase=editor loaded=True editor=' + editor_state in l for l in logs), logs)
                    message = str(outcome.get('error'))
                    self.assertIn('本次未提交', message)
                    self.assertIn('草稿已保留', message)
                    hint = {'no_chat':'未显示聊天输入区', 'unmounted':'尚未显示输入框',
                            'hidden':'输入框不可见', 'readonly':'输入框为只读', 'disabled':'输入框已禁用'}
                    self.assertIn(hint[editor_state], message)
                    self.assertNotIn(text, str(logs))
                    return
                expected_send=not (uid!='42' or stalled_load or room!='999999' or duplicate or existing or mismatch or cancel_input
                                   or close_before or wrong_origin or reject_browser_input or disable_send or covered_button
                                   or login_prompt == 'before_submit'
                                   or ((official_scaffold or official_terminal) and scaffold_text!="\u200b"))
                self.assertEqual(state.get('calls',0),1 if expected_send else 0,(state,outcome,logs))
                self.assertEqual(len(submitted), int(expected_send))
                if swap_editor:
                    focus=next(i for i,line in enumerate(logs) if '阶段=native_focus ' in line)
                    self.assertTrue(any('阶段=prepare_editor editor=replaced ' in line for line in logs[focus+1:]),logs)
                if delayed_dom:
                    self.assertFalse(state.get('premature'),logs)
                    self.assertTrue(any('prepare_chat_init' in line for line in logs),logs)
                if receipt_transport == 'forbidden':
                    self.assertLess(time.monotonic()-submitted[0],2.5,logs)
                    self.assertTrue(any('domComplete=True qtLoaded=' in line for line in logs))
                    self.assertIsInstance(outcome.get('error'),delivery_module.InteractionError)
                    self.assertNotIsInstance(outcome['error'],delivery_module.DeliveryUnconfirmed)
                    self.assertIn('HTTP 403',str(outcome['error']))
                    self.assertIn('草稿已保留',str(outcome['error']))
                    self.assertIsNone(bridge.active)
                    self.assertFalse(bridge.show_review('douyin:123'))
                    self.assertTrue(any('阶段=official_rejected http=403' in line for line in logs),logs)
                    record = next(line for line in logs if '阶段=send_receipt ' in line)
                    for field in ('http=403', 'requests=1', 'afterClick=True', 'loginPrompt=False',
                                  f'memorySession={release}', f'pid={os.getpid()}'):
                        self.assertIn(field,record)
                    if denied.endswith('_xhr'):
                        self.assertIn('transport=xhr',record)
                        self.assertIn('finalChat=True',record)
                        self.assertIn('bodyState=' + {'empty_xhr':'empty', 'html_xhr':'invalid', 'json_xhr':'parsed'}[denied],record)
                        if denied=='html_xhr':self.assertIn('bodyType=html',record)
                        if denied=='json_xhr':self.assertIn('platformStatus=23',record)
                    else:
                        self.assertIn('transport=fetch',record)
                        if denied=='text':
                            self.assertIn('bodyType=text',record)
                            self.assertIn('bodyState=skipped',record)
                        else:
                            self.assertIn('redirected=True',record)
                            self.assertIn('bodyState='+denied,record)
                    self.assertEqual(sum('dualAttempt=False' in line for line in logs),1)
                    self.assertFalse(any('阶段=dual_result' in line for line in logs))
                    self.assertFalse(any('阶段=official_accepted' in line or '阶段=native_broadcast' in line for line in logs))
                    self.assertNotIn('private-',str(logs))
                    self.assertNotIn(text,str(logs))
                    if temporary:temporary_client.stop.assert_called_once()
                    return
                if background:
                    self.assertEqual(outcome.get('result'), {'accepted_id':'7560000000000000001'}, logs)
                    self.assertIsNone(bridge.active)
                    self.assertFalse(dialogs[0].isVisible())
                    self.assertTrue(any('阶段=official_accepted ' in line for line in logs), logs)
                    self.assertEqual(sum('dualAttempt=True' in line for line in logs),1,logs)
                    self.assertFalse(bridge.has_unused_preload())
                    self.assertFalse(any('native_unconfirmed' in line for line in logs))
                    self.assertFalse(any('阶段=background_' in line for line in logs), logs)
                    temporary_client.stop.assert_not_called()
                    if repeat:
                        self.assertEqual(dialogs[0].loads, 1)
                        driver.stop()
                        if repeat=='expiry':
                            bridge._idle_timer.start(20)
                            QTest.qWait(100)
                        elif repeat=='session':
                            parent.snapshot.return_value=('douyin:123', ('session-2',))
                        elif repeat=='other_room':
                            bridge.preload('douyin:456')
                            self.assertEqual(len(dialogs),2)
                            return
                        text='second message'
                        outcome.clear()
                        cancelled=threading.Event().is_set
                        second=threading.Thread(target=worker_body);second.start()
                        end=time.monotonic()+5
                        while second.is_alive() and time.monotonic()<end:QTest.qWait(15)
                        second.join(.1);self.assertFalse(second.is_alive())
                        QTest.qWait(80)
                        reused=repeat=='same'
                        self.assertEqual(len(dialogs),1 if reused else 2,logs)
                        self.assertEqual(sum(d.loads for d in dialogs),len(dialogs))
                        self.assertEqual(len(submitted),2)
                        self.assertEqual(outcome.get('result'),{'accepted_id':
                            '7560000000000000009' if reused else '7560000000000000001'},(outcome,logs))
                        self.assertEqual(sum('阶段=page_reused ' in line for line in logs),int(reused),logs)
                        self.assertEqual(sum('阶段=page_preloaded ' in line for line in logs),int(bool(preload)),logs)
                        self.assertNotIn(text,str(logs))
                        self.assertIsNone(bridge.active)
                        bridge.shutdown()
                        self.assertFalse(bridge._background_checks)
                        self.assertIsNone(bridge._idle)
                        return
                    if receive == 'delayed':
                        tracker.observe('douyin:123', incoming())
                    if background == 'shutdown':
                        bridge.shutdown()
                    else:
                        end=time.monotonic()+2
                        while not any('阶段=background_' in line for line in logs) and time.monotonic()<end:
                            QTest.qWait(30)
                        self.assertEqual(sum(f'阶段=background_{background} ' in line for line in logs),1,logs)
                    expected = ('cancelled' if background == 'shutdown' else 'common' if layer == 'common'
                                else 'message_id' if background == 'broadcast' else 'none')
                    comparison = [line for line in logs if '阶段=dual_result ' in line]
                    self.assertEqual(len(comparison),1,logs)
                    self.assertIn('layer=' + expected + ' ', comparison[0])
                    self.assertNotIn('7560000000000000002',str(logs))
                    if receive == 'old_id' or layer == 'common':
                        self.assertTrue(any('idSeen=False senderTextSeen=True' in line for line in logs))
                    if receive == 'wrong_text':
                        self.assertTrue(any('idSeen=True senderTextSeen=False' in line for line in logs))
                    self.assertEqual(len(submitted),1)
                    if background == 'broadcast':
                        self.assertTrue(any('阶段=background_broadcast layer=message_id ' in line for line in logs),logs)
                    self.assertFalse(bridge.show_review('douyin:123'))
                    self.assertNotIn(text,'\n'.join(logs))
                    self.assertNotIn('7560000000000000001','\n'.join(logs))
                    if temporary:
                        temporary_client.stop.assert_called_once()
                    subscribed.stop.assert_not_called()
                    return
                if temporary or drop_subscription:
                    platform.danmaku_client.assert_called_once_with('douyin:123', bridge)
                    temporary_client.start.assert_called_once()
                    temporary_client.stop.assert_called_once()
                else:
                    platform.danmaku_client.assert_not_called()
                subscribed.stop.assert_not_called()
                if stalled_load or stall_first_load:
                    self.assertEqual(dialogs[0].loads, 2)
                    self.assertEqual(sum('阶段=auto_reload_before_input ' in line for line in logs), 1)
                if uid == '0' or late_context == 'slow':
                    self.assertEqual(dialogs[0].loads, 1, 'A loaded page must not be reloaded automatically')
                self.assertFalse(state['hook'],'The follow-list script must not run in the sender page')
                self.assertTrue(all(e['trusted'] for e in state['events']))
                self.assertFalse(any(e['type'] == 'Enter' for e in state['events']))
                if expected_send:
                    self.assertEqual(state['sent'],text)
                    self.assertEqual(sum(e['type'] == 'send-click' for e in state['events']), 1)
                if login_prompt:
                    self.assertIsInstance(outcome.get('error'), delivery_module.LoginRequired)
                    self.assertIn('未确认' if expected_send else '未提交', str(outcome['error']))
                    self.assertIsNone(bridge.active)
                elif expected_send and receive in ('matched', 'same_text_twice'):
                    self.assertEqual(outcome.get('result'),{'broadcast_id':'7560000000000000001'})
                    expected_layer = 'message_id' if receipt_transport else 'no_receipt_id'
                    self.assertTrue(any(f'阶段=native_broadcast layer={expected_layer} ' in line for line in logs),logs)
                    compared = receipt_transport == 'fetch'
                    self.assertEqual(sum('dualAttempt=True' in line for line in logs), int(compared))
                    comparison = [line for line in logs if '阶段=dual_result ' in line]
                    self.assertEqual(len(comparison),int(compared))
                    if compared:
                        self.assertIn('layer=' + ('both' if layer == 'both' else 'message_id') + ' ', comparison[0])
                    self.assertIsNone(bridge.active)
                elif expected_send:
                    self.assertIsInstance(outcome.get('error'),delivery_module.DeliveryUnconfirmed)
                    samples = int(receive in ('wrong_uid', 'wrong_text', 'old_id', 'history', 'rejected'))
                    stage = 'native_unconfirmed' if release else 'native_unconfirmed_review'
                    self.assertTrue(any(f'阶段={stage} samples={samples} ' in line for line in logs), logs)
                    if release:
                        self.assertIsNone(bridge.active)
                        self.assertFalse(dialogs[0].isVisible())
                        self.assertNotIn('官网核对', str(outcome['error']))
                        followup = dict(room='douyin:123', params={'room_id': '999999', 'content': text, '_sender_uid': '42'},
                                        done=threading.Event(), cancelled=lambda: False, result=None)
                        bridge.open(followup)
                        self.assertEqual(len(dialogs), 2)
                        self.assertIs(bridge.active, dialogs[1])
                        self.assertTrue(dialogs[1].testAttribute(Qt.WA_DontShowOnScreen))
                        bridge.active.reject()
                        self.assertTrue(followup['done'].is_set())
                        self.assertIsNone(bridge.active)
                        return
                    self.assertTrue(dialogs[0].isVisible())
                    self.assertTrue(dialogs[0].read_button.isEnabled())
                    self.assertEqual(dialogs[0].read_button.text(), '官网已显示')
                    self.assertFalse(bridge.show_review('douyin:124'))
                    self.assertFalse(bridge.show_review('douyin:uid_102'))
                    self.assertTrue(dialogs[0].testAttribute(Qt.WA_DontShowOnScreen))
                    if confirm_site:
                        self.assertTrue(bridge.show_review('douyin:uid_101'))
                    if reauthenticate != 'notice':
                        blocked=dict(room='douyin:123',params={},done=threading.Event(),cancelled=lambda:False)
                        bridge.open(blocked)
                        self.assertEqual(blocked['result']['error'],'review_open')
                        self.assertFalse(dialogs[0].testAttribute(Qt.WA_DontShowOnScreen))
                    if confirm_site:
                        dialogs[0].read_button.click()
                        self.assertEqual(site_confirmations, [cancelled])
                        self.assertIsNone(bridge.active)
                        inspect();QTest.qWait(50)
                        self.assertEqual(snapshots[-1]['calls'], 1)
                    if reauthenticate:
                        if reauthenticate == 'notice':
                            self.assertTrue(bridge.reauthenticate())
                        else:
                            self.assertTrue(dialogs[0].forget_button.isVisible())
                            self.assertEqual(dialogs[0].forget_button.text(), '重新登录')
                            dialogs[0].forget_button.click()
                        request_login.assert_called_once_with('douyin', reauthenticate=True)
                        self.assertFalse(site_confirmations)
                        self.assertIsNone(bridge.active)
                        inspect();QTest.qWait(50)
                        self.assertEqual(snapshots[-1]['calls'], 1)
                else:
                    self.assertIn('error',outcome)
                    if stalled_load or uid == '0':
                        stage = '官网页面加载' if stalled_load else '直播间页面准备'
                        self.assertIn(f'{stage}超时，本次未提交', str(outcome['error']))
                        self.assertIn('草稿已保留', str(outcome['error']))
                        if uid == '0':
                            self.assertIn('登录身份', str(outcome['error']))
                        self.assertTrue(any('阶段=prepare_timeout ' in line for line in logs), logs)
                        self.assertIsNone(bridge.active)
                    if reject_browser_input or disable_send or covered_button:
                        self.assertIn('本次未提交弹幕', str(outcome['error']))
                        self.assertIn('未收到文字' if reject_browser_input else '发送按钮未就绪', str(outcome['error']))
                    if '已有草稿' in str(outcome['error']) and release:
                        self.assertIsNone(bridge.active)
                        self.assertFalse(dialogs[0].isVisible())
                        self.assertNotIn('已保留官网窗口', str(outcome['error']))
                    elif '已有草稿' in str(outcome['error']):
                        self.assertTrue(dialogs[0].isVisible(),'Preflight rejection must retain the original editor')
                        self.assertFalse(dialogs[0].read_button.isEnabled())
                        self.assertIs(bridge.active,dialogs[0])
                        summary=next(line for line in logs if 'official_draft_exists' in line)
                        self.assertIn('raw_length=',summary)
                        self.assertIn('read_length=',summary)
                        if existing=='\n':self.assertIn('lf=1',summary)
                        if existing.strip():self.assertNotIn(existing,summary)
                        dialogs[0].reject();self.assertIsNone(bridge.active)

                if reload_before:self.assertEqual(dialogs[0].loads,2)
                if ignore_native_input:
                    accepted = 'browser_input_rejected' if reject_browser_input else 'browser_input_accepted'
                    self.assertEqual(sum(accepted in line for line in logs), 1)
                if disable_send:
                    self.assertEqual(state['draft'], text)
                    self.assertEqual(sum(event['type'] == 'input' for event in state['events']), 1)
                    self.assertLessEqual(sum('browser_input_' in line for line in logs), 1)
                if send_http_status:
                    responses = [line for line in logs if '阶段=send_http' in line]
                    self.assertEqual(len(responses),1)
                    self.assertIn(f'状态={send_http_status} ', responses[0])
                    self.assertIn(f'HTTP {send_http_status}', str(outcome['error']))
                    self.assertTrue(any('transport=timing' in line for line in logs),logs)
                    self.assertNotIn('do-not-log', responses[0])
                if receipt_transport:
                    expected_status = 0 if receipt_transport == 'fetch' else 23
                    receipt = next(line for line in logs if '阶段=send_receipt ' in line)
                    for value in ('clicked=True', 'requests=1', 'http=200', f'platformStatus={expected_status}'):
                        self.assertIn(value, receipt)
                    self.assertEqual(state['siteStatus'], expected_status)
                    self.assertIn('transport=' + receipt_transport,receipt)
                    self.assertIn('bodyState=parsed',receipt)
                    self.assertNotIn('private-', receipt)
                    self.assertNotIn('7560000000000000123', receipt)
                    self.assertIn(f'hasMessageId={receipt_transport == "fetch"}', receipt)
                    if receipt_transport == 'fetch':
                        self.assertIn('selfSee=1', receipt)
                    else:
                        self.assertIn('状态码 23', str(outcome['error']))
                self.assertNotIn(text,'\n'.join(logs))
                self.assertNotIn('7560000000000000001','\n'.join(logs))
        finally:
            driver.stop();bridge.shutdown()
            for dialog in dialogs:
                dialog.browser.setPage(QWebEnginePage(dialog.browser));QDialog.deleteLater(dialog)
            parent.deleteLater();QTest.qWait(50)

    def test_editor_timeout_never_submits_and_explains_why(self):
        for state in ('no_chat', 'unmounted', 'hidden', 'disabled', 'readonly'):
            with self.subTest(state=state):
                self.exercise(editor_state=state, textarea=(state=='readonly'))
    def test_temporarily_hidden_editor_waits_then_submits_once(self):
        self.exercise(editor_state='late')
    def test_warm_page_preloads_without_typing_then_reuses_one_document(self):
        self.exercise(receive='none',receipt_transport='fetch',background='unmatched',preload=True,repeat='same')
    def test_warm_page_releases_on_session_change(self):
        self.exercise(receive='none',receipt_transport='fetch',background='unmatched',repeat='session')
    def test_warm_page_stalled_preload_can_still_recover_once(self):
        self.exercise(preload=True,stall_first_load=True)
    def test_warm_page_failed_preload_is_discarded(self):
        self.exercise(receive='none',receipt_transport='fetch',preload='failed')
    def test_warm_page_expires(self):
        self.exercise(receive='none',receipt_transport='fetch',background='unmatched',repeat='expiry')
    def test_warm_page_different_room_cannot_use_previous_document(self):
        self.exercise(receive='none',receipt_transport='fetch',background='unmatched',repeat='other_room')
    def test_warm_page_clear_before_send_discards_preload(self):
        self.exercise(receive='none',receipt_transport='fetch',preload='clear')
    def test_http_403_ends_early_and_does_not_hold_the_next_attempt(self):
        self.exercise(receive='none',receipt_transport='forbidden',temporary=True)
    def test_forbidden_response_diagnostics_never_change_the_result_or_delay_on_a_hung_body(self):
        for denied in ('empty_xhr','html_xhr','json_xhr','invalid','pending'):
            with self.subTest(denied=denied):
                self.exercise(receive='none',receipt_transport='forbidden',denied=denied,release=True)
    def test_receipt_diagnostics_are_closed_and_never_influence_acceptance(self):
        raw = dict(clicked=True, requests=1, http=200, platformStatus=0, hasMessageId=True,
                   messageId='7560000000000000001', bodyType='private-body', bodyState=['parsed'],
                   transport='private-url', afterClick=1, redirected='private-query', finalChat=None)
        result = dict(officialReceipt=raw, statuses=[200], loginRequired=False)
        self.assertEqual(module.accepted_message_id(result),raw['messageId'])
        info = module.receipt_diagnostics(result)
        self.assertNotIn('private-',str(info))
        self.assertNotIn(raw['messageId'],str(info))
        self.assertNotIn('afterClick',info)
        self.assertNotIn('bodyState',info)
        self.assertEqual(info['timing'],'agree')
        self.assertEqual(module.receipt_diagnostics(dict(result,statuses=[403]))['timing'],'different')
        self.assertEqual(module.receipt_diagnostics(dict(result,statuses=[200,403]))['timing'],'multiple')
        self.assertEqual(module.receipt_diagnostics(dict(result,statuses=[]))['timing'],'missing')
        self.assertEqual(module.receipt_diagnostics(dict(result,loginRequired=True))['loginPrompt'],True)
        self.assertEqual(module.receipt_diagnostics(dict(result,officialReceipt=dict(raw,afterClick=False)))['afterClick'],False)
    def test_http_403_beats_same_text_in_release(self):
        self.exercise(receive='matched',receipt_transport='forbidden',release=True)
    def test_delayed_dom_prevents_premature_typing(self):
        self.exercise(delayed_dom=True)
    def test_replaced_editor_must_stabilize_before_input(self):
        self.exercise(swap_editor=True)
    def test_reloaded_chat_ready_before_load_finished(self):
        self.exercise(stall_first_load=True,missing_load_signal=True)
    def test_secondary_id_alone_cannot_confirm_immediate_broadcast(self):
        self.exercise(receipt_transport='fetch',background='unmatched',layer='common')
    def test_secondary_id_alone_cannot_confirm_delayed_broadcast(self):
        self.exercise(receive='delayed',receipt_transport='fetch',background='unmatched',layer='common')
    def test_equal_id_fields_are_reported_without_guessing_origin(self):
        self.exercise(receipt_transport='fetch',layer='both')
    def test_native_unicode_input_and_single_send_click(self):self.exercise()
    def test_mixed_douyin_emoji_tokens_are_sent_once(self):
        self.exercise(text='前[比心][比心]后🙂', official_terminal=True)
    def test_no_subscription_temporarily_receives_and_stops(self):
        self.exercise(temporary=True, receipt_transport='fetch')
    def test_closing_danmaku_while_typing_starts_temporary_receiver(self):
        self.exercise(drop_subscription=True, receipt_transport='fetch')
    def test_cancel_stops_temporary_receiver_before_any_submission(self):
        self.exercise(temporary=True, cancel_input=True)
    def test_unconfirmed_review_does_not_leave_temporary_receiver_running(self):
        self.exercise(temporary=True, receive='none')
    def test_previous_same_text_with_different_receipt_does_not_confirm(self):
        self.exercise(temporary=True, receive='old_id', receipt_transport='fetch', background='unmatched')
    def test_accepted_different_text_does_not_claim_broadcast(self):
        self.exercise(receive='wrong_text', receipt_transport='fetch', background='unmatched')
    def test_strict_receipt_requires_single_success_and_exact_id(self):
        raw = dict(clicked=True, requests=1, http=200, platformStatus=0, hasMessageId=True,
                   messageId='7560000000000000001', selfSee=0)
        result = dict(officialReceipt=raw, statuses=[200], loginRequired=False)
        self.assertEqual(module.accepted_message_id(result), raw['messageId'])
        for key, value in (('clicked',False), ('requests',2), ('requests',True), ('http',403),
                           ('platformStatus',23), ('platformStatus',False), ('hasMessageId',False),
                           ('messageId','0'), ('messageId',42), ('messageId','1'*21)):
            self.assertFalse(module.accepted_message_id(dict(result,officialReceipt={**raw,key:value})))
        for key in ('clicked','requests','http','platformStatus','hasMessageId','messageId'):
            incomplete = {k:v for k,v in raw.items() if k != key}
            self.assertFalse(module.accepted_message_id(dict(result,officialReceipt=incomplete)))
        self.assertFalse(module.accepted_message_id(dict(result,loginRequired=True)))
        self.assertFalse(module.accepted_message_id(dict(result,statuses=[200,403])))
        self.assertIn('HTTP 403',module.submission_feedback(dict(raw,http=403)))
        self.assertNotIn('已受理',module.submission_feedback({'platformStatus':0}))
    def test_acceptance_releases_input_and_observes_late_broadcast(self):
        self.exercise(receive='delayed', receipt_transport='fetch', background='broadcast')
    def test_accepted_without_broadcast_releases_temporary_receiver(self):
        self.exercise(temporary=True, receive='none', receipt_transport='fetch', background='unmatched')
    def test_accepted_shutdown_stops_temporary_receiver(self):
        self.exercise(temporary=True, receive='none', receipt_transport='fetch', background='shutdown')
    def test_accepted_in_release_does_not_require_manual_review(self):
        self.exercise(receive='delayed', receipt_transport='fetch', background='broadcast',release=True)
    def test_fresh_connection_history_without_receipt_does_not_confirm(self):
        self.exercise(temporary=True, receive='history')
    def test_official_rejection_wins_over_unrelated_same_text(self):
        self.exercise(receive='rejected', receipt_transport='xhr')
    def test_official_receipt_selects_matching_id_among_identical_texts(self):
        self.exercise(receive='same_text_twice', receipt_transport='fetch')
    def test_click_accounts_for_browser_zoom(self):self.exercise(zoom=1.25)
    def test_empty_editor_uses_browser_editing_once(self):self.exercise(ignore_native_input=True)
    def test_empty_after_fallback_reports_no_submission(self):
        self.exercise(ignore_native_input=True,reject_browser_input=True)
    def test_disabled_send_button_reports_no_submission(self):self.exercise(disable_send=True)
    def test_covered_send_button_reports_no_submission(self):self.exercise(covered_button=True)
    def test_official_empty_zero_space_node_is_not_a_draft(self):self.exercise(official_scaffold=True)
    def test_official_empty_terminal_node_is_not_a_draft(self):self.exercise(official_terminal=True)
    def test_terminal_node_does_not_hide_real_draft(self):self.exercise(official_terminal=True,existing='existing draft')
    def test_terminal_marker_with_real_text_is_not_overwritten(self):self.exercise(official_terminal=True,scaffold_text='draft\u200b')
    def test_official_zero_space_node_does_not_hide_a_real_draft(self):self.exercise(official_scaffold=True,existing='existing draft')
    def test_unmarked_zero_width_draft_is_not_overwritten(self):self.exercise(existing='\u200b')
    def test_marked_node_containing_real_text_is_not_overwritten(self):self.exercise(official_scaffold=True,scaffold_text='\u200bdraft')
    def test_native_textarea_input(self):self.exercise(textarea=True)
    def test_late_login_context_waits_without_an_extra_click(self):self.exercise(late_context=True)
    def test_progressing_room_does_not_reload_while_waiting_for_identity(self):
        self.exercise(late_context='slow')
    def test_website_load_timeout_reports_that_nothing_was_submitted(self):self.exercise(stalled_load=True)
    def test_first_stalled_website_load_recovers_and_submits_once(self):self.exercise(stall_first_load=True)
    def test_website_context_timeout_closes_the_page_before_submission(self):self.exercise(uid='0')
    def test_wrong_account_never_enters_text(self):self.exercise(uid='43')
    def test_wrong_room_never_enters_text(self):self.exercise(room='888888')
    def test_wrong_origin_never_enters_text(self):self.exercise(wrong_origin=True)
    def test_multiple_visible_editors_are_rejected(self):self.exercise(duplicate=True)
    def test_existing_official_draft_is_not_overwritten(self):self.exercise(existing='existing draft')
    def test_newline_content_is_diagnosed_without_sending(self):self.exercise(existing='\n')

    def test_draft_shape_summary_only_logs_bounded_integer_counts(self):
        self.assertEqual(module.draft_shape_summary({'raw_length':5,'read_length':True,'lf':'secret','other':-1,'br_nodes':1000001,'text':'private','uid':'42'}),'raw_length=5')
        self.assertEqual(module.draft_shape_summary('private'),'shape_unavailable')
        self.assertEqual(module.draft_shape_summary({}),'shape_unavailable')
    def test_changed_editor_text_is_not_submitted(self):self.exercise(mismatch=True)
    def test_cancel_before_open_never_loads_page(self):self.exercise(cancel_before=True)
    def test_cancel_after_typing_never_clicks_send(self):self.exercise(cancel_input=True)
    def test_user_close_before_ready_never_submits(self):self.exercise(close_before=True,reload_before=True)
    def test_reload_before_typing_still_submits_once(self):self.exercise(reload_before=True)
    def test_no_broadcast_retains_page_and_does_not_retry(self):self.exercise(receive='none')
    def test_visible_login_prompt_prevents_submission(self):
        self.exercise(login_prompt='before_submit')
    def test_login_lost_after_submit_does_not_resend(self):
        self.exercise(receive='none', login_prompt='after_submit')
    def test_site_confirmation_closes_the_review_without_sending_again(self):
        self.exercise(receive='none', confirm_site=True)
    def test_reauthentication_from_review_does_not_confirm_or_send_again(self):
        self.exercise(receive='none', reauthenticate=True)
    def test_reauthentication_from_notice_closes_the_hidden_review(self):
        self.exercise(receive='none', reauthenticate='notice')
    def test_release_discards_unconfirmed_page_before_the_next_explicit_send(self):
        self.exercise(receive='none', release=True)
    def test_release_closes_page_that_already_contains_an_official_draft(self):
        self.exercise(existing='official draft', release=True)
    def test_records_fetch_receipt_even_when_broadcast_confirms(self):
        self.exercise(receipt_transport='fetch')
    def test_records_xhr_rejection_without_logging_the_response_body(self):
        self.exercise(receive='none', receipt_transport='xhr')
    def test_unconfirmed_send_only_logs_the_matching_http_status(self):
        self.exercise(receive='none', send_http_status=403)
    def test_other_user_does_not_confirm_submission(self):self.exercise(receive='wrong_uid')
    def test_other_room_does_not_confirm_submission(self):self.exercise(receive='wrong_room')
    def test_other_text_does_not_confirm_submission(self):self.exercise(receive='wrong_text')

if __name__=='__main__':unittest.main(argv=[sys.argv[0]],verbosity=2)
