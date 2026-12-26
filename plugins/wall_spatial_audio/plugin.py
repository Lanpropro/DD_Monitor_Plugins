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
from PySide6.QtCore import Qt,QPoint,QTimer
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QCheckBox,QComboBox,QSlider,QToolButton,QPushButton
from PySide6.QtGui import QIcon,QPixmap,QPainter,QColor,QPen
from shiboken6 import isValid
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('_ddm_wall_spatial_core',ROOT/'src'/'spatial_core.py')
core=importlib.util.module_from_spec(spec);sys.modules[spec.name]=core;spec.loader.exec_module(core)
class Link:
    def __init__(self,player):
        self.player=player;self.native=player.player
        self.applied=None;self.pending=None;self.pending_value=None
        self.verify_after=0.;self.session=None;self.normalized=False;self.setting=None
        self.retry=0;self.fallback=False;self.error=False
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
        try:return core.has_label(self.native.af)
        except Exception:return self.applied is not None
    def configure(self,mode,x,y,strength,sofa,gain,force):
        if self.busy():return False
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
        if self.busy():return False
        now=time.monotonic()
        session=getattr(self.player,'play_session',None)
        if not force and session==self.session and self.applied==want and now<self.verify_after:return False
        self.session=session
        self.verify_after=now+2.
        if current is None:current=self.present()
        if want is None and not current:self.applied=None;return False
        if want is not None and current and self.applied==want:return False
        if time.monotonic()<self.retry and want is not None:return False
        try:
            if want is None:f=self.native.command_async('af','remove','@'+core.LABEL)
            else:f=self.native.command_async('af','pre' if self.normalized else 'add',want)
            self.pending=f;self.pending_value=want
            if f is None:self.applied=want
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
        self.on=QCheckBox('开启空间定位（仅画面墙播放）');self.on.setChecked(owner.enabled)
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
        self.links={};self.wall_coords={};self.full_tile=None;self.last_geometry=None;self.stable=0;self.active_count=0;self.fallback_count=0;self.manual_count=0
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
        self.timer=QTimer(context.window);self.timer.setInterval(500);self.timer.timeout.connect(self.tick);self.timer.start()
        self.slider_timer=QTimer(context.window);self.slider_timer.setSingleShot(True);self.slider_timer.setInterval(400)
        self.slider_timer.timeout.connect(lambda:self.set_strength(self.pending_strength))
        self.gain_timer=QTimer(context.window);self.gain_timer.setSingleShot(True);self.gain_timer.setInterval(400)
        self.gain_timer.timeout.connect(lambda:self.set_gain(self.pending_gain))
        self.set_running();context.log('画面墙空间音频 1.0.11 已加载：仅处理现有播放器声音')
    def set_running(self):
        if self.button:self.button.setProperty('workspaceRunning',self.enabled);self.button.update()
    def set_enabled(self,on):
        self.enabled=bool(on);self.context.set_setting('enabled',self.enabled);self.set_running();self.tick(force=True)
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
        if not self.enabled and not self.links:
            if self.panel and self.panel.isVisible():self.panel.update_status()
            return
        previous_full=self.full_tile
        host=self.context.window;coords=self.coordinates()
        sig=tuple(sorted((id(t),round(x,2),round(y,2)) for t,(x,y) in coords.items()))
        if sig!=self.last_geometry:self.last_geometry=sig;self.stable=0
        else:self.stable+=1
        stable=force or self.full_tile is not previous_full or self.stable>=1
        self.manual_count=0
        desired={};players=getattr(host,'players',{})
        if self.enabled and (self.strength>0 or self.gain!=0):
            for t,(x,y) in coords.items():
                player=players.get(t)
                if player is None or not getattr(t,'room',{}).get('room_id'):continue
                if getattr(player,'_released',False) or getattr(player,'silent',False) or player.player is None:continue
                if int(getattr(player,'audio_channel',0))!=0:
                    self.manual_count+=1
                    continue
                if getattr(player,'state','idle') not in ('playing','frozen','connecting','buffering'):continue
                desired[player]=(x,y)
        for player,link in list(self.links.items()):
            if getattr(player,'_released',False) or getattr(player,'player',None) is not link.native:
                self.links.pop(player,None);continue
            if player not in desired and not link.busy():
                if link.present():link.issue(None)
                else:self.links.pop(player,None)
        budget=3
        sofa_available=self.sofa.is_file() if desired else False
        for player,(x,y) in desired.items():
            link=self.links.get(player)
            if link is None:link=self.links[player]=Link(player)
            if link.busy() or not stable:continue
            mode='pan' if link.fallback or not sofa_available else self.mode
            if budget>0 and link.configure(mode,x,y,self.strength,self.sofa,self.gain,force):budget-=1
        self.active_count=sum(l.applied is not None and not l.error for p,l in self.links.items() if p in desired)
        self.fallback_count=sum(l.fallback or not sofa_available for p,l in self.links.items() if p in desired)
        if self.panel and self.panel.isVisible():self.panel.update_status()
    def on_event(self,event,payload):
        if event=='settings.changed':
            if self.panel and self.panel.isVisible():self.panel.update_status()
        elif event==api.EVENT_CLOSING and self.timer:self.timer.stop()
    def on_unload(self):
        self.enabled=False
        if self.timer:self.timer.stop();self.timer.deleteLater();self.timer=None
        if self.slider_timer:self.slider_timer.stop();self.slider_timer.deleteLater();self.slider_timer=None
        if self.gain_timer:self.gain_timer.stop();self.gain_timer.deleteLater();self.gain_timer=None
        if self.context.window and not getattr(self.context.window,'_closing',False):
            for player,l in list(self.links.items()):
                if getattr(player,'player',None) is l.native:
                    try:l.native.command_async('af','remove','@'+core.LABEL)
                    except Exception:pass
        self.links.clear()
        if self.panel:self.panel.close();self.panel.deleteLater();self.panel=None
        if self.button:self.context.unregister_workspace_control('wall_spatial_audio');self.button=None
plugin=SpatialPlugin()
