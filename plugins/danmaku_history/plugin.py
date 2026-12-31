"""Bounded in-memory chat history. Shares native and off-wall chat."""
from ddm import plugins as api
from ddm.danmaku_filter import event_blocked
from PySide6.QtCore import QTimer,Qt,QPoint,QSignalBlocker
from PySide6.QtGui import QIcon,QPixmap,QPainter,QPen,QColor,QPolygon
from PySide6.QtWidgets import QToolButton,QDialog,QVBoxLayout,QLabel,QCheckBox
from shiboken6 import isValid
from pathlib import Path
import importlib.util,weakref,time,queue
_theme_spec=importlib.util.spec_from_file_location(__name__+'_ui',Path(__file__).resolve().parent/'src'/'theme_ui.py')
ui=importlib.util.module_from_spec(_theme_spec)
_theme_spec.loader.exec_module(ui)
_check_spec=importlib.util.spec_from_file_location(__name__+'_conditions',Path(__file__).resolve().parent/'src'/'conditions.py')
checks=importlib.util.module_from_spec(_check_spec)
_check_spec.loader.exec_module(checks)
ACCENT=(('#146894', '#10537f', '#094368', '#ffffff'), ('#76d6ff', '#87dfff', '#55bee0', '#112434'))
_spec=importlib.util.spec_from_file_location(__name__+'_history_core',Path(__file__).resolve().parent/'src'/'history_core.py')
core=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(core)
def history_icon(light=False):
    pix=QPixmap(48,48)
    pix.fill(Qt.transparent)
    p=QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    ink=QColor('#17283e')
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#19729e' if light else '#76d6ff'))
    p.drawRoundedRect(2,4,39,30,8,8)
    p.drawPolygon(QPolygon([QPoint(9,32),QPoint(9,42),QPoint(21,32)]))
    p.setBrush(QColor('#ffffff') if light else ink)
    p.drawRoundedRect(9,12,23,4,2,2)
    p.drawRoundedRect(9,21,11,4,2,2)
    p.setBrush(ink)
    p.drawEllipse(20,19,28,28)
    p.setBrush(QColor('#ffcb72'))
    p.drawEllipse(23,22,22,22)
    p.setPen(QPen(ink,3,Qt.SolidLine,Qt.RoundCap))
    p.drawLine(34,27,34,33)
    p.drawLine(34,33,39,36)
    p.end()
    return QIcon(pix)

class Plugin(api.Plugin):
    def on_load(self,context):
        self.context=context;self.history=core.History();self.seen=weakref.WeakKeyDictionary();self.hooks=[];self.timer=None;self.button=None;self.panel=None
        self.enabled=bool(context.setting('enabled',True));host=context.window
        if host is None:return
        self.clients={};self.inbox=queue.Queue(4096);self.retry={};self.next_sync=0;self.next_fill=0
        self.shared=None;self.capacity_retry=0.
        if getattr(context,'supports',lambda _:False)('danmaku'):
            service=context.rooms
            if all(callable(getattr(service,k,None)) for k in ('watch','unwatch','status')):
                self.shared=service
        self.offwall=bool(context.setting('offwall',True))
        self.follow_audio=bool(context.setting('follow_audio',True))
        host._ddm_history_v1=self
        self.button=QToolButton(host);ui.bind_icon(self.button,self.context.window,history_icon);self.button.setText('弹幕历史');self.button.setToolTip('最近3分钟，每房间最多30条');self.button.clicked.connect(self.show_panel)
        if not context.register_workspace_control('danmaku_history',self.button,priority=33):
            self.button.deleteLater();self.button=None
        self.timer=QTimer(host);self.timer.setInterval(250);self.timer.timeout.connect(self.tick);self.timer.start()
        self.attach_hooks()
    def attach_hooks(self):
        host=self.context.window;panes=getattr(getattr(host,'wall',None),'pane_danmaku',None)
        if panes is None:return
        for obj,name in ((host,'sync_danmaku'),(panes,'open_for_tile'),(panes,'toggle_floating'),(panes,'choose_source')):
            if any(o is obj and n==name for o,n,_,_ in self.hooks):continue
            original=getattr(obj,name,None)
            if not callable(original):continue
            def wrapped(*a,_original=original,**kw):
                result=_original(*a,**kw)
                self.fill()
                return result
            setattr(obj,name,wrapped);self.hooks.append((obj,name,original,wrapped))
    def on_event(self,event,payload):
        if event=='danmaku.status' and self.shared is not None and isinstance(payload,dict):
            item=self.clients.get(str(payload.get('room_id') or ''))
            if item:item[2]=payload.get('status') or '连接中'
            return
        if event=='settings.changed' and self.panel and self.panel.isVisible():
            self.check_conditions()
            return
        if not getattr(self,'enabled',False) or event!=api.EVENT_DANMAKU or not isinstance(payload,dict):return
        rid=str(payload.get('room_id') or '')
        if rid not in getattr(self.context.window,'_danmaku_clients',{}) and not (
                self.shared is not None and rid in self.clients):return
        self.history.add(rid,payload.get('message'))
    def replay_comments(self,rid,start,end):
        return [(t,e['text'][:200]) for t,e in self.replay_events(rid,start,end)]
    def replay_events(self,rid,start,end):
        if not self.enabled:return []
        self.history.prune()
        base=time.time()-time.monotonic()
        settings=self.context.window.settings
        return [(base+t,dict(e)) for t,e in self.history.timeline
                if e['room_id']==rid and start<=base+t<end and not event_blocked(e,rid,settings)]
    def states(self):
        return {rid:(item[1],item[2]=='已连接',item[2]) for rid,item in self.clients.items()}

    def subscription_limit(self):
        audio=getattr(self.context.window,'_ddm_audio_v1',None)
        return getattr(audio,'limit',32) if self.follow_audio else 32
    def subscription_issue(self):
        return ('DD 共享订阅名额暂不可用，稍后自动重试'
                if self.capacity_retry>time.monotonic() else '')
    def sync_shared(self,wanted,now):
        # DD owns the connection. Releasing our lease leaves wall and other
        # plugin listeners intact. A full shared budget must not spawn sockets.
        for rid in self.clients.keys()-wanted.keys():
            try:self.shared.unwatch(rid)
            except RuntimeError:
                if not getattr(self.context.window,'_closing',False):continue
            self.clients.pop(rid,None)
            self.capacity_retry=0.
        if not wanted:self.capacity_retry=0.
        for rid,name in wanted.items():
            if rid in self.clients:
                self.clients[rid][1]=name
                continue
            if rid in self.retry or now<self.capacity_retry:continue
            try:state=self.shared.watch(rid,chat=True,stats=False)
            except ValueError:
                self.retry[rid]=now+60
                continue
            except RuntimeError:
                self.capacity_retry=now+10
                break
            self.clients[rid]=[None,name,state.get('status') or '连接中',None]
            self.capacity_retry=0.
            break
    def sync_clients(self,now):
        host=self.context.window
        feed=getattr(host,'_ddm_offwall_v1',None)
        wanted={}
        if self.enabled and self.offwall and callable(feed) and not getattr(host,'_closing',False):
            try:
                rows=feed.plan('history') if hasattr(feed,'plan') else feed()[:self.subscription_limit()]
                wanted={r['room']:r['name'] for r in rows if self.shared is not None or r['room'] not in getattr(host,'_danmaku_clients',{})}
            except (TypeError,AttributeError,KeyError,RuntimeError):pass
        self.retry={k:t for k,t in self.retry.items() if t>now}
        if self.shared is not None:
            self.sync_shared(wanted,now)
            return
        for rid in set(self.clients)-wanted.keys():
            self.clients.pop(rid)[0].stop()
        for rid,name in wanted.items():
            if rid in self.clients or rid in self.retry:continue
            try:
                from ddm.danmaku import DanmakuClient
                client=DanmakuClient(rid)
                token=object()
                def push(value=None,r=rid,key=token,q=self.inbox):
                    try:q.put_nowait((r,key,value))
                    except queue.Full:pass
                for signal in (client.message,client.status,client.finished):signal.connect(push)
                self.clients[rid]=[client,name,'连接中',token]
                client.start()
            except Exception as exc:
                self.clients.pop(rid,None);self.retry[rid]=now+60
                self.context.log('墙外弹幕不可用 '+type(exc).__name__)
            break  # stagger connections

    def drain(self):
        host=self.context.window
        deadline=time.perf_counter()+.003
        for i in range(512):
            if i%16==0 and time.perf_counter()>=deadline:break
            try:rid,key,event=self.inbox.get_nowait()
            except queue.Empty:break
            item=self.clients.get(rid)
            if not item or item[3] is not key:continue
            if event is None:
                self.clients.pop(rid);self.retry[rid]=time.monotonic()+30
            elif isinstance(event,str):item[2]=event
            elif isinstance(event,dict) and rid not in getattr(host,'_danmaku_clients',{}):
                item[2]='已连接'
                msg=dict(event,room_id=rid)
                self.history.add(rid,msg)
                sink=getattr(host,'_ddm_energy_v1',None)
                if callable(sink) and not event_blocked(msg,rid,host.settings):sink(rid,msg)

    def tick(self):
        now=time.monotonic()
        if now>=self.next_sync:
            self.next_sync=now+1
            self.sync_clients(now)
            self.history.prune(now)
            self.attach_hooks()
        if self.enabled and self.shared is None:self.drain()
        interval=16 if self.enabled and not self.inbox.empty() else 250
        if self.timer.interval()!=interval:self.timer.setInterval(interval)
        if interval==16 and now<self.next_fill:return
        self.next_fill=now+.25
        self.fill()
        if self.panel and self.panel.isVisible():
            feed=getattr(self.context.window,'_ddm_offwall_v1',None)
            ready=callable(feed)
            self.extra.setEnabled(ready and self.enabled)
            audio=hasattr(self.context.window,'_ddm_audio_v1')
            self.follow.setEnabled(self.extra.isEnabled() and self.offwall and audio)
            hint=getattr(feed,'status',lambda:'')() if ready else '墙外订阅需安装并启用 VUP 雷达'
            if not audio:hint+=(' · ' if hint else '')+'安装声音预录后可跟随路数'
            if audio and self.subscription_limit()==0:hint+=' 预录为 0 路，取消跟随即可单独订阅'
            self.hint.setText(hint)
            self.check_conditions()
            self.count.setText(f'墙外订阅 {len(self.clients)}/{self.subscription_limit()} · 已收到历史：{len(self.history.rooms)} 个房间 / {sum(len(q) for q in self.history.rooms.values())} 条')
    def check_conditions(self):
        host=self.context.window
        issues=[]
        if self.enabled:
            if issue:=self.subscription_issue():issues.append((1,issue,'danmaku'))
            clients=getattr(host,'_danmaku_clients',None)
            rooms=checks.wall_rooms(host)
            if isinstance(clients,dict) and rooms:
                missing=len(set(rooms)-set(map(str,clients)))
                if missing:issues.append((1,f'{missing} 个墙内房间没有弹幕连接，无法补入这些房间的历史。请检查对应房间的弹幕监听','danmaku'))
            if self.offwall and getattr(getattr(host,'_ddm_audio_v1',None),'enabled',False):
                hidden=checks.hidden_comments(host)
                if hidden:issues.append((2,hidden+'。浮窗历史仍可用','danmaku'))
        self.health.display(issues)
    def fill(self):
        if not self.enabled:return
        host=self.context.window
        panes=getattr(getattr(host,'wall',None),'pane_danmaku',None)
        if panes is None or getattr(host,'_closing',False):return
        for panel,floating in list(getattr(panes,'floating',{}).items()):
            if not isValid(panel):continue
            rid=str(getattr(panel,'_linked_room_id','') or '')
            old=self.seen.get(panel)
            if old==rid:continue
            if not rid:self.seen[panel]='';continue
            try:
                # No mixed-room seeding; native source chooser owns its history.
                picker=getattr(panel,'source_picker',None)
                if picker is not None and set(getattr(picker.mix,'active',()))-{rid}:continue
                target=panes.target(panel)
                if target is None or str(target.room.get('room_id') or '')!=rid:continue
                self.seen[panel]=rid
                blocks=list(getattr(panel,'_blocks',[]))
                # Moving a populated docked panel to float is not a new panel.
                if old is None and floating.cell is not None and blocks:continue
                events=[e for e in self.history.get(rid) if not event_blocked(e,rid,host.settings)]
                if not events:continue
                # CE 1.1.7 may already have prepended platform history. Its
                # document handles overlap by message ID or timestamp + user.
                prior=[]
                for row in blocks:
                    if not row.get('history'):break
                    prior.append(row)
                live=blocks[len(prior):]
                if any(row.get('room_id')!=rid for row in prior):continue
                if not live:
                    panel.add_events(events)
                else:
                    if any(str(x.get('room_id') or '')!=rid for x in blocks):continue
                    prefix=core.overlap_prefix(events,live)
                    if prefix:
                        doc=panel.document_control
                        entries=[panel._event_entry(e) for e in prefix]
                        if prior and callable(getattr(doc,'_overlap',None)):
                            for entry in entries:
                                match=doc._overlap(entry,prior)
                                if match is not None:prior.pop(match)
                        n=int(getattr(panel,'max_blocks',3000))
                        doc.render_all(history=(prior+entries+live)[-n:])
                        if hasattr(panel,'_received'):panel._received+=len(entries)
                        if hasattr(panel,'_refresh_count'):panel._refresh_count()
            except (AttributeError,RuntimeError,ValueError,TypeError,KeyError):
                # Fail closed; normal live panel remains usable.
                continue
    def show_panel(self,*_):
        if self.panel is None:
            self.panel=QDialog(self.context.window);self.panel.setWindowTitle('弹幕浮窗历史');box=QVBoxLayout(self.panel)
            label=QLabel('已接收弹幕 · 最近3分钟 / 每房间最多30条\n墙外按 VUP 排序新增最多 32 路弹幕连接；不保存到磁盘；软件重启清空。');label.setWordWrap(True);box.addWidget(label)
            self.health=checks.NoticeBar(self.panel,self.context.window)
            box.addWidget(self.health)
            self.switch=QCheckBox('启用历史补入');self.switch.setChecked(self.enabled);self.switch.toggled.connect(self.set_enabled);box.addWidget(self.switch)
            self.extra=extra=QCheckBox('按 VUP 排序订阅墙外弹幕（最多 32 路）');extra.setChecked(self.offwall)
            extra.toggled.connect(self.set_offwall);box.addWidget(extra)
            self.follow=QCheckBox('跟随声音预录路数')
            self.follow.setChecked(self.follow_audio);self.follow.toggled.connect(self.set_follow);box.addWidget(self.follow)
            self.hint=QLabel();self.hint.setWordWrap(True);box.addWidget(self.hint)
            self.count=QLabel();box.addWidget(self.count)
            self.hint.setProperty('role','hint')
            box.setContentsMargins(20,18,20,18);box.setSpacing(12)
            ui.bind_panel(self.panel,self.context.window,ACCENT,history_icon)
        self.panel.show();self.panel.raise_();self.tick()
    def reflect_settings(self):
        if self.panel is not None:
            for button,value in ((self.extra,self.offwall),(self.follow,self.follow_audio)):
                with QSignalBlocker(button):button.setChecked(value)
    def set_follow(self,on):
        self.follow_audio=bool(on);self.context.set_setting('follow_audio',self.follow_audio)
        self.reflect_settings()
        self.sync_clients(time.monotonic())
    def set_offwall(self,on):
        self.offwall=on;self.context.set_setting('offwall',on)
        self.reflect_settings()
        feed=getattr(self.context.window,'_ddm_offwall_v1',None)
        if on and hasattr(feed,'start_if_needed'):feed.start_if_needed()
        self.sync_clients(time.monotonic())
    def set_enabled(self,on):
        self.enabled=bool(on);self.context.set_setting('enabled',self.enabled)
        if not on:self.sync_clients(time.monotonic());self.history.clear();self.seen.clear()
    def on_unload(self):
        self.enabled=False
        if getattr(self.context.window,'_ddm_history_v1',None) is self:
            del self.context.window._ddm_history_v1
        if hasattr(self,'clients'):self.sync_clients(time.monotonic())
        if self.timer:self.timer.stop();self.timer.deleteLater()
        for obj,name,original,wrapped in reversed(self.hooks):
            if getattr(obj,name,None) is wrapped:setattr(obj,name,original)
        self.hooks.clear();self.history.clear();self.seen.clear()
        if self.panel:self.panel.close();self.panel.deleteLater()
        if self.button:self.context.unregister_workspace_control('danmaku_history')
plugin=Plugin()
