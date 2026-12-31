"""Per-tile spatial audio; only reversible, labelled native playback filters."""
from pathlib import Path
import importlib.util,sys,time
_theme_spec=importlib.util.spec_from_file_location(__name__+'_ui',Path(__file__).resolve().parent/'src'/'theme_ui.py')
ui=importlib.util.module_from_spec(_theme_spec)
_theme_spec.loader.exec_module(ui)
_check_spec=importlib.util.spec_from_file_location(__name__+'_conditions',Path(__file__).resolve().parent/'src'/'conditions.py')
checks=importlib.util.module_from_spec(_check_spec)
_check_spec.loader.exec_module(checks)
ACCENT=(('#006980', '#02546a', '#024752', '#ffffff'), ('#52c7e8', '#81def5', '#36b4d8', '#102731'))
from ddm import plugins as api
from PySide6.QtCore import Qt,QPoint,QTimer,QObject,QEvent,Signal
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QCheckBox,QComboBox,QSlider,QToolButton,QPushButton
from PySide6.QtGui import QIcon,QPixmap,QPainter,QColor,QPen
from shiboken6 import isValid
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('_ddm_wall_spatial_core',ROOT/'src'/'spatial_core.py')
core=importlib.util.module_from_spec(spec);sys.modules[spec.name]=core;spec.loader.exec_module(core)
class Events(QObject):
    """Only Qt's GUI thread may touch tiles. libmpv callbacks just post signals."""
    filters=Signal(object)
    def __init__(self,owner):
        super().__init__(owner.context.window)
        self.owner=owner
        self.filters.connect(self.refresh_filter,Qt.QueuedConnection)
    def refresh_filter(self,link):
        owner=self.owner
        if owner and owner.links.get(link.player) is link:
            link.verify_after=0
            owner.request()
    def eventFilter(self,obj,event):
        owner=self.owner
        if not owner or not owner.enabled:return False
        kind=event.type()
        if kind in (QEvent.ChildAdded,QEvent.ChildRemoved):
            # A 1.1.7 switch constructs a second video surface under this tile.
            # Defer until the new player has been assigned by SmoothSwitch.
            if obj in owner.tiles:owner.request()
        elif kind in (QEvent.Move,QEvent.Resize,QEvent.Show,QEvent.Hide,QEvent.ParentChange):
            owner.layout_timer.start()
        elif kind==QEvent.DynamicPropertyChange and bytes(event.propertyName()) in (
                b'fullscreen',b'pictureInPicture',b'pictureInPictureTemporary'):
            owner.request()
        return False


class Link:
    def __init__(self,player,events=None):
        self.player=player;self.native=player.player
        self.applied=None;self.pending=None;self.pending_value=None
        self.verify_after=0.;self.session=None;self.normalized=False;self.setting=None
        self.retry=0;self.fallback=False;self.error=False
        self.events=events
        self.closed=False
        # The host owns libmpv and may terminate it before tile.removed is emitted.
        # Do not register native property observers: their unobserve call can
        # dereference a freed handle. Qt state events, command completion and
        # the periodic filter verification already cover the required refreshes.
    def native_alive(self):
        player=self.player
        if isinstance(player,QObject) and not isValid(player):return False
        if getattr(player,'_released',False) or getattr(player,'player',None) is not self.native:return False
        if self.native is None:return False
        # python-mpv stores its handle on the instance; do not use dynamic
        # property access to query an already terminated libmpv client.
        try:handle=object.__getattribute__(self.native,'__dict__').get('handle',True)
        except AttributeError:handle=True
        return bool(handle)
    def alive(self):
        return not self.closed and self.native_alive()
    def changed(self,*args):
        events=self.events
        if events:
            try:events.filters.emit(self)
            except RuntimeError:pass
    def close(self):
        # Pure Python teardown, safe even after the host destroyed the player.
        self.closed=True
        self.events=None
        self.pending=None
    def busy(self):
        if self.pending is None:return False
        try:
            if not self.pending.done():return True
            error=self.pending.cancelled() or self.pending.exception(timeout=0) is not None
        except Exception:error=True
        self.pending=None
        if error:
            self.error=True;self.retry=time.monotonic()+3
            if self.pending_value and 'sofalizer' in self.pending_value:self.fallback=True
        else:self.applied=self.pending_value;self.error=False
        return False
    def present(self):
        if not self.alive():return False
        try:return core.has_label(self.native.af)
        except Exception:return self.applied is not None
    def configure(self,mode,x,y,strength,sofa,gain,force):
        if not self.alive() or self.busy():return False
        setting=getattr(self.player,'volume_normalization',None)
        session=getattr(self.player,'play_session',None)
        current=None
        if force or setting!=self.setting or session!=self.session or time.monotonic()>=self.verify_after:
            self.setting=setting
            try:filters=self.native.af
            except Exception:return False
            if isinstance(filters,(tuple,list)):
                labels=[str(f.get('label','')).lstrip('@') if isinstance(f,dict) else str(f).split(':')[0].lstrip('@') for f in filters]
            else:
                import re
                labels=re.findall(r'@([a-zA-Z0-9_]+):',str(filters))
            current=core.LABEL in labels
            self.normalized='ddm_meter' in labels and 'ddm_gain' in labels
            # mpv replaces an existing label in place, even with af pre.
            if current and self.normalized and labels.index(core.LABEL)>labels.index('ddm_meter'):
                return self.issue(None,True,True)
            force=True
        want=core.filter_spec(mode,x,y,strength,sofa,gain,self.normalized)
        return self.issue(want,force,current)
    def issue(self,want,force=False,current=None):
        if not self.alive() or self.busy():return False
        now=time.monotonic()
        session=getattr(self.player,'play_session',None)
        if not force and session==self.session and self.applied==want and now<self.verify_after:return False
        self.session=session
        self.verify_after=now+4.
        if current is None:current=self.present()
        if want is None and not current:self.applied=None;return False
        if want is not None and current and self.applied==want:return False
        if now<self.retry:return False
        try:
            if want is None:f=self.native.command_async('af','remove','@'+core.LABEL)
            else:f=self.native.command_async('af','pre' if self.normalized else 'add',want)
            self.pending=f;self.pending_value=want
            if f is None:self.applied=want
            elif self.events and hasattr(f,'add_done_callback'):f.add_done_callback(self.changed)
            return True
        except Exception:
            self.error=True;self.retry=time.monotonic()+3
            if want and 'sofalizer' in want:self.fallback=True
            return False
class Panel(QDialog):
    def __init__(self,owner):
        super().__init__(owner.context.window)
        self.owner=owner;self.setWindowTitle('画面墙空间音频');self.resize(520,390)
        v=QVBoxLayout(self)
        self.on=QCheckBox('开启空间定位（直播和即时回放）');self.on.setChecked(owner.enabled)
        self.mode=QComboBox();self.mode.addItems(['耳机 · HRTF 上下左右','音箱 · 左右声道']);self.mode.setCurrentIndex(0 if owner.mode=='hrtf' else 1)
        self.slider=QSlider(Qt.Horizontal);self.slider.setRange(0,100);self.slider.setValue(owner.strength)
        self.val=QLabel(f'{owner.strength}%');row=QHBoxLayout();row.addWidget(QLabel('空间强度'));row.addWidget(self.slider,1);row.addWidget(self.val)
        self.gain=QSlider(Qt.Horizontal);self.gain.setRange(-12,12);self.gain.setValue(owner.gain)
        self.gain_val=QLabel(f'{owner.gain:+d} dB')
        grow=QHBoxLayout();grow.addWidget(QLabel('增益'));grow.addWidget(self.gain,1);grow.addWidget(self.gain_val)
        self.gain.valueChanged.connect(lambda x:self.gain_val.setText(f'{x:+d} dB'))
        self.gain.valueChanged.connect(owner.defer_gain)
        self.gain.sliderReleased.connect(lambda:owner.set_gain(self.gain.value()))
        self.note=QLabel('单格全屏时声音居中，退出后恢复原位置。\n耳机模式建议关闭系统空间音效。手动声道优先。')
        self.note.setWordWrap(True);self.status=QLabel();self.status.setWordWrap(True)
        v.addWidget(self.on);v.addWidget(self.mode);v.addLayout(row);v.addLayout(grow);v.addWidget(self.note);v.addWidget(self.status)
        self.health=checks.NoticeBar(self,owner.context.window);v.addWidget(self.health)
        reset=QPushButton('恢复默认强度');v.addWidget(reset);reset.clicked.connect(lambda:self.slider.setValue(85))
        self.on.toggled.connect(owner.set_enabled);self.mode.currentIndexChanged.connect(lambda i:owner.set_mode('hrtf' if i==0 else 'pan'))
        self.slider.valueChanged.connect(lambda x:self.val.setText(f'{x}%'))
        self.slider.sliderReleased.connect(lambda:owner.set_strength(self.slider.value()))
        self.slider.valueChanged.connect(owner.defer_strength)
        self.note.setProperty('role','hint')
        v.setContentsMargins(18,16,18,16);v.setSpacing(10)
        ui.bind_panel(self,owner.context.window,ACCENT,make_icon)
        self.update_status()
    def update_status(self):
        a=self.owner
        normalized=sum(l.normalized for l in a.links.values())
        self.gain.setEnabled(not normalized or normalized<len(a.links))
        self.gain_val.setText('由 DD 均衡控制' if not self.gain.isEnabled() else f'{self.gain.value():+d} dB')
        self.status.setText(f'已定位 {a.active_count} 路 · '+('HRTF' if a.mode=='hrtf' else '左右声道') if a.enabled else '空间定位已关闭')
        issues=[]
        if a.enabled:
            if a.manual_count:issues.append((1,f'{a.manual_count} 路已手动指定声道，空间定位已跳过。请在对应直播格恢复默认声道',''))
            if a.mode=='hrtf' and a.fallback_count:
                issues.append((1,f'{a.fallback_count} 路 HRTF 不可用，已改用左右声道。请检查 KEMAR 数据与播放器滤镜',''))
            if normalized:issues.append((2,f'{normalized} 路由 DD 均衡控制音量，已自动跳过插件增益和限幅','playback'))
            elif not a.links and checks.options(a.context.window).get('volume_normalization') is True:
                issues.append((2,'DD 音量均衡已开启，播放时以实际滤镜为准','playback'))
        self.health.display(issues)
        self.fit_text()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'health'):self.fit_text()
    def fit_text(self):
        for label in (self.note,self.status,self.health.label):
            if label is self.health.label and not self.health.issues:continue
            width=label.width() if self.isVisible() else max(160,self.width()-160)
            # QLabel.heightForWidth includes the prior minimum. Measure only text.
            metrics=label.fontMetrics()
            bounds=metrics.boundingRect(0,0,max(100,width-4),10000,Qt.TextWordWrap | Qt.TextWrapAnywhere,label.text())
            height=max(metrics.lineSpacing(),bounds.height())+6
            if label.minimumHeight()!=height:label.setMinimumHeight(height)
    def closeEvent(self,event):
        self.owner.button.setChecked(False);super().closeEvent(event)
def make_icon(light=False):
    pix=QPixmap(24,24);pix.fill(Qt.transparent);p=QPainter(pix);p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor('#006980' if light else '#52c7e8'),2));p.drawArc(3,3,18,18,0,180*16);p.drawRoundedRect(3,12,5,8,2,2);p.drawRoundedRect(16,12,5,8,2,2);p.end();return QIcon(pix)
class SpatialPlugin(api.Plugin):
    def on_load(self,context):
        self.context=context;self.panel=None;self.button=None;self.timer=None;self.slider_timer=None;self.gain_timer=None
        self.events=self.dispatch=self.layout_timer=None
        self.watched={};self.tiles=set();self.aux={};self.closed=False
        self.links={};self.wall_coords={};self.full_tile=None;self.active_count=0;self.fallback_count=0;self.manual_count=0
        self.enabled=bool(context.setting('enabled',True))
        self.mode=context.setting('mode','hrtf')
        if self.mode not in ('hrtf','pan'):self.mode='hrtf'
        try:self.strength=int(core.clamp(int(context.setting('strength',85)),0,100))
        except (ValueError,TypeError):self.strength=85
        try:self.gain=int(core.clamp(int(context.setting('gain_db',0)),-12,12))
        except (ValueError,TypeError):self.gain=0
        self.sofa=ROOT/'assets'/'kemar.sofa'
        if context.window is None:return
        self.button=QToolButton(context.window);self.button.setText('空间音频');ui.bind_icon(self.button,self.context.window,make_icon);self.button.setCheckable(True);self.button.clicked.connect(self.toggle)
        if not context.register_workspace_control('wall_spatial_audio',self.button,priority=33):
            self.button.deleteLater();self.button=None;return
        self.events=Events(self)
        self.dispatch=QTimer(self.events);self.dispatch.setSingleShot(True)
        self.dispatch.timeout.connect(self.tick)
        self.layout_timer=QTimer(self.events);self.layout_timer.setSingleShot(True)
        self.layout_timer.setInterval(80);self.layout_timer.timeout.connect(self.request)
        self.timer=QTimer(context.window);self.timer.setInterval(4000);self.timer.timeout.connect(self.tick)
        context.window._ddm_spatial_v1=self
        self.slider_timer=QTimer(context.window);self.slider_timer.setSingleShot(True);self.slider_timer.setInterval(400)
        self.slider_timer.timeout.connect(lambda:self.set_strength(self.pending_strength))
        self.gain_timer=QTimer(context.window);self.gain_timer.setSingleShot(True);self.gain_timer.setInterval(400)
        self.gain_timer.timeout.connect(lambda:self.set_gain(self.pending_gain))
        self.set_running();self.request()
        context.log('画面墙空间音频已加载，跟随直播格、无感切换和即时回放')
    def request(self,*_):
        if self.dispatch is not None and not self.closed and not self.dispatch.isActive():
            self.dispatch.start(0)
    def watch(self,tiles,players,views,switch_timers=()):
        # The replay button is checked after the host has attached its new
        # view. Bind the view's own player even when live playback is muted.
        for tile in self.tiles-tiles:
            if isValid(tile):tile.removeEventFilter(self.events)
        for tile in tiles-self.tiles:
            tile.installEventFilter(self.events)
        self.tiles=tiles
        wanted=set()
        for objects,name in ((players,'stateChanged'),(views,'historyChanged'),
                             (switch_timers,'timeout'),
                             ([getattr(t,'replay_button',None) for t in tiles],'toggled')):
            for obj in objects:
                if obj is None or not isValid(obj) or not hasattr(obj,name):continue
                key=(id(obj),name)
                wanted.add(key)
                if key in self.watched:continue
                try:
                    signal=getattr(obj,name)
                    signal.connect(self.request)
                    self.watched[key]=(obj,signal)
                except (AttributeError,RuntimeError,TypeError):pass
        for key in self.watched.keys()-wanted:
            obj,signal=self.watched.pop(key)
            if isinstance(obj,QObject) and not isValid(obj):continue
            try:signal.disconnect(self.request)
            except (RuntimeError,TypeError):pass

    def bind_audio(self,tile,player):
        """Optional playback endpoint for the audio-only portion of a replay."""
        if self.closed or not self.enabled or getattr(tile,'audio_channel',0):return False
        if not self.strength and not self.gain:return False
        if tile not in self.coordinates():return False
        self.aux[tile]=player
        self._tick(False)
        return True
    def unbind_audio(self,tile,player):
        if self.aux.get(tile) is player:self.aux.pop(tile,None)
        link=self.links.pop(player,None)
        if link:link.close()
        self.request()
    def set_running(self):
        if self.button:self.button.setProperty('workspaceRunning',self.enabled);self.button.update()
        if self.timer:
            if self.enabled:self.timer.start()
            else:self.timer.stop()
    def set_enabled(self,on):
        self.enabled=bool(on);self.context.set_setting('enabled',self.enabled);self.set_running();self.tick(force=True)
        if not self.enabled:self.watch(set(),[],[])
    def set_mode(self,mode):
        self.mode=mode;self.context.set_setting('mode',mode)
        for l in self.links.values():l.fallback=False;l.retry=0
        self.tick(force=True)
    def set_strength(self,v):
        self.strength=int(core.clamp(v,0,100));self.context.set_setting('strength',self.strength)
        if self.slider_timer:self.slider_timer.stop()
        self.tick(force=True)
    def defer_strength(self,v):
        self.pending_strength=v
        if self.slider_timer:self.slider_timer.start()
    def set_gain(self,v):
        self.gain=int(core.clamp(v,-12,12));self.context.set_setting('gain_db',self.gain)
        if self.gain_timer:self.gain_timer.stop()
        self.tick(force=True)
    def defer_gain(self,v):
        self.pending_gain=v
        if self.gain_timer:self.gain_timer.start()
    def toggle(self,*args):
        if self.panel and self.panel.isVisible():self.panel.hide();self.button.setChecked(False)
        else:
            if self.panel is None:self.panel=Panel(self)
            self.panel.show();self.panel.raise_();self.panel.activateWindow();self.button.setChecked(True)
    def boxes(self):
        host=self.context.window;wall=getattr(host,'wall',None);rects={}
        if wall is None:return rects
        for t in list(wall.tiles):
            if not isValid(t) or t.isHidden() or t.property('pictureInPictureTemporary') or t.property('pictureInPicture'):continue
            pos=t.mapToGlobal(QPoint(0,0));w=t.width();h=t.height()
            if w>10 and h>10:rects[t]=(pos.x(),pos.y(),w,h)
        return rects
    def coordinates(self):
        host=self.context.window;wall=getattr(host,'wall',None)
        if wall is None:return {}
        full=getattr(wall,'fullscreen_tile',None)
        if full is None:full=getattr(host,'_fullscreen_tile',None)
        presentation=getattr(host,'_fullscreen_presentation',None)
        if full is None:full=getattr(presentation,'tile',None)
        self.full_tile=full
        if full is not None:
            tiles=set(wall.tiles)
            # Reconstruct the hidden slots when loaded during fullscreen.
            # Never overwrite the wall layout with the centered playback position.
            if full not in self.wall_coords and getattr(presentation,'tile',None) is full:
                saved=getattr(presentation,'_geometry',None)
                visible={t for t,v in getattr(presentation,'_visible',[]) if v}
                visible.update(getattr(presentation,'_covered_tiles',[]));visible.add(full)
                boxes={}
                for t in tiles & visible:
                    if not isValid(t) or t.property('pictureInPictureTemporary') or t.property('pictureInPicture'):continue
                    r=saved if t is full else t.geometry()
                    if r is not None and r.width()>10 and r.height()>10:boxes[t]=(r.x(),r.y(),r.width(),r.height())
                if full in boxes:self.wall_coords=core.positions(boxes)
            # Process the foreground room first, even when several filters need updating.
            coords={}
            if full in tiles and isValid(full) and not full.property('pictureInPictureTemporary') and not full.property('pictureInPicture'):
                coords[full]=(0,0)
            coords.update((t,xy) for t,xy in self.wall_coords.items() if t is not full and t in tiles and isValid(t))
            return coords
        coords=core.positions(self.boxes())
        if coords:self.wall_coords=coords
        return coords
    def tick(self,force=False):
        host=self.context.window
        if host is None or getattr(host,'_closing',False):return
        try:self._tick(force)
        except Exception:
            if not getattr(self,'warned',False):self.context.log('空间音频：画面墙接口不兼容，暂停定位');self.warned=True
    def _tick(self,force):
        if self.closed:return
        if not self.enabled and not self.links:
            if self.panel and self.panel.isVisible():self.panel.update_status()
            return
        host=self.context.window;coords=self.coordinates()
        tiles={t for t in getattr(getattr(host,'wall',None),'tiles',()) if isValid(t)}
        self.manual_count=0
        desired={};players=getattr(host,'players',{})
        reviews=getattr(getattr(host,'wall_replay',None),'_reviews',{})
        views=[];observed=[];manual=set()
        switches=getattr(host,'_smooth_switches',{})
        timers=[];incoming=set()
        for t in tiles if self.enabled else ():
            rid=str((getattr(t,'room',None) or {}).get('room_id') or '')
            if not rid:continue
            view=getattr(t,'_replay_view',None) or reviews.get(rid)
            if view is not None and (getattr(view,'tile',None) is not t or str(getattr(view,'_room_id',rid))!=rid):
                view=None
            if view is not None:views.append(view)
            switch=switches.get(t)
            pending=None
            if (switch is not None and getattr(switch,'room',None)==rid and
                    getattr(switch,'original',None) is players.get(t)):
                pending=getattr(switch,'player',None)
                if pending is not None:
                    incoming.add(pending)
                    timers.append(getattr(switch,'timer',None))
            # Leave the live filter ready while DD mutes it in history mode.
            for player in (self.aux.get(t),getattr(view,'player',None),players.get(t),pending):
                if player is None or (isinstance(player,QObject) and not isValid(player)) or getattr(player,'_released',False) or getattr(player,'silent',False):continue
                observed.append(player)
                if t not in coords or player.player is None or (not self.strength and not self.gain):continue
                if getattr(t,'audio_channel',0) or getattr(player,'audio_channel',0):
                    manual.add(t);continue
                if getattr(player,'state','idle') not in ('playing','frozen','connecting','buffering'):continue
                desired[player]=t
        self.manual_count=len(manual)
        self.watch(tiles if self.enabled else set(),observed,views,timers)
        for player,link in list(self.links.items()):
            if not link.alive():
                link.close();self.links.pop(player,None);continue
            if player not in desired and not link.busy():
                if link.present():link.issue(None,current=True)
                else:link.close();self.links.pop(player,None)
        sofa_available=self.sofa.is_file() if desired else False
        for player,tile in desired.items():
            x,y=coords[tile]
            link=self.links.get(player)
            if link is None:link=self.links[player]=Link(player,self.events)
            if not link.alive():
                link.close();self.links.pop(player,None);continue
            if link.busy():continue
            mode='pan' if link.fallback or not sofa_available else self.mode
            # CE can reapply its normalizer just before crossfade. During
            # preparation verify only the incoming filter on CE's own timer.
            link.configure(mode,x,y,self.strength,self.sofa,self.gain,force or player in incoming)
        self.active_count=len({desired[p] for p,l in self.links.items() if p in desired and l.applied and not l.error})
        self.fallback_count=len({desired[p] for p,l in self.links.items() if p in desired and (l.fallback or not sofa_available)})
        if self.panel and self.panel.isVisible():self.panel.update_status()
    def on_event(self,event,payload):
        if event=='app.closing':
            self.stop_listening()
        elif self.enabled and event in ('app.started','stream.resolved','tile.added','tile.removed',
                                        'tile.playing','tile.stopped','settings.changed','wall.changed'):
            self.request()
    def stop_listening(self):
        if self.closed:return
        self.closed=True
        if self.timer:self.timer.stop()
        if self.events:
            self.dispatch.stop();self.layout_timer.stop()
            self.watch(set(),[],[])
            self.events.owner=None
        for link in self.links.values():link.close()
        if getattr(self.context.window,'_ddm_spatial_v1',None) is self:del self.context.window._ddm_spatial_v1
    def on_unload(self):
        self.stop_listening()
        self.enabled=False
        if self.events:self.events.deleteLater();self.events=self.dispatch=self.layout_timer=None
        if self.timer:self.timer.stop();self.timer.deleteLater();self.timer=None
        if self.slider_timer:self.slider_timer.stop();self.slider_timer.deleteLater();self.slider_timer=None
        if self.gain_timer:self.gain_timer.stop();self.gain_timer.deleteLater();self.gain_timer=None
        if self.context.window and not getattr(self.context.window,'_closing',False):
            for player,l in list(self.links.items()):
                if l.native_alive():
                    try:l.native.command_async('af','remove','@'+core.LABEL)
                    except Exception:pass
        self.links.clear();self.aux.clear()
        if self.panel:self.panel.close();self.panel.deleteLater();self.panel=None
        if self.button:self.context.unregister_workspace_control('wall_spatial_audio');self.button=None
plugin=SpatialPlugin()
