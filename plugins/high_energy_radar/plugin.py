"""High energy radar for DD Monitor CE; native and optional history events."""
from ddm import plugins as api
from PySide6.QtCore import Qt,QTimer,QUrl,QRectF,QSize,QEvent,QPoint,QVariantAnimation,QEasingCurve
from PySide6.QtGui import QColor,QIcon,QPainter,QPixmap,QDesktopServices,QPen,QFont,QFontMetrics
from PySide6.QtWidgets import (QApplication,QDialog,QComboBox,QVBoxLayout,QHBoxLayout,QLabel,QCheckBox,QSpinBox,QDoubleSpinBox,
    QPushButton,QToolButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QPlainTextEdit,QSplitter,QWidget,QFileDialog,QFrame,QAbstractButton)
from ddm.playback_badges import _TopBadge
from shiboken6 import isValid
import importlib.util,time,sys
from pathlib import Path
_theme_spec=importlib.util.spec_from_file_location(__name__+'_ui',Path(__file__).resolve().parent/'src'/'theme_ui.py')
ui=importlib.util.module_from_spec(_theme_spec)
_theme_spec.loader.exec_module(ui)
_check_spec=importlib.util.spec_from_file_location(__name__+'_conditions',Path(__file__).resolve().parent/'src'/'conditions.py')
checks=importlib.util.module_from_spec(_check_spec)
_check_spec.loader.exec_module(checks)
ACCENT=(('#ac4809', '#913900', '#7d3200', '#ffffff'), ('#ffb364', '#ffc48a', '#ed9948', '#291b0d'))
_spec=importlib.util.spec_from_file_location(__name__+'_energy_core',Path(__file__).resolve().parent/'src'/'energy_core.py')
core=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(core)

NOTICE_INTERVAL=10
CARD_DURATION_MS=4000
CARD_LEAVE_MS=1000
NOTICE_POSITIONS={'br':'右下角','bl':'左下角','tr':'右上角','tl':'左上角','native':'DD 原生通知'}

def stamp(t):
    return time.strftime('%H:%M:%S',time.localtime(t))
def icon(light=False):
    pix=QPixmap(48,48);pix.fill(Qt.GlobalColor.transparent)
    p=QPainter(pix);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor('#b94d06' if light else '#f1a052'));p.drawEllipse(4,4,40,40)
    p.setBrush(QColor('#fff3e6' if light else '#352633'));p.drawEllipse(9,9,30,30)
    p.setPen(QColor('#a64509' if light else '#ffb85f'))
    from PySide6.QtGui import QPen
    p.setPen(QPen(QColor('#a64509' if light else '#ffb85f'),3))
    p.drawLine(13,28,19,28);p.drawLine(19,28,22,14);p.drawLine(22,14,27,35);p.drawLine(27,35,30,22);p.drawLine(30,22,35,22);p.end()
    return QIcon(pix)

def host_states(host):
    clients=getattr(host,'_danmaku_clients',None)
    status=getattr(host,'_danmaku_status',{})
    if not isinstance(clients,dict):return None
    names={}
    tiles=list(getattr(getattr(host,'wall',None),'tiles',[]))+list(getattr(getattr(host,'picture_in_picture',None),'parallel_tiles',[]))
    ids=set(map(str,clients))
    for tile in tiles:
        room=getattr(tile,'room',{}) or {};rid=str(room.get('room_id') or '')
        if rid:names[rid]=str(room.get('uname') or rid)
    sidebar=getattr(host,'sidebar',None)
    try:
        for room in sidebar.rooms():
            rid=str(room.get('room_id') or '')
            if rid in ids:names[rid]=str(room.get('uname') or rid)
    except (AttributeError,RuntimeError,TypeError):pass
    states={}
    for rid in ids|set(names):
        s=str(status.get(rid) or '')
        if rid not in ids:s='未监听（开启该路弹幕）'
        elif not s:s='连接中'
        states[rid]=(names.get(rid,rid),rid in ids and s=='已连接',s)
    return states

def timeline_position(timeline,when):
    """Map an actual cached wall-clock interval, never guess across gaps."""
    for clip,offset in zip(timeline.clips,timeline.offsets):
        first=clip.captured_until-clip.duration
        if first<=when<clip.captured_until:return offset+when-first
    return None

def native_target(context,event):
    """Query without opening the player. Share the same checks with the panel."""
    rid=event['room']
    wall=context.wall
    row=wall.find(rid)
    if not row:return None,'房间不在当前画面墙。'
    info=wall.replay(row)
    when=event['time']
    for start,end in info['ranges']:
        if start<=when<end:
            return (row,info['cache_id'],max(start,when-30)),''
    if info['ranges']:return None,'爆点不在当前可回放时段内，可能已过期或位于缓存缺口。'
    reason=checks.replay_problem(context.window,rid)
    return None,reason or {'buffering':'等待形成完整回放片段','capture_failed':'该房间缓存失败',
                           'unindexed':'等待回放索引'}.get(info.get('reason'),'该房间未建立回放源')

def replay_marker(host,event,context=None):
    # User initiates playback from an already enabled local cache.
    # No configure/start-cache/record/export/network calls are made by this plugin.
    rid=event['room'];replay=getattr(host,'wall_replay',None)
    audio=getattr(host,'_ddm_audio_v1',None)
    native=getattr(context,'supports',lambda _:False)('replay')
    if audio and audio.available(rid):
        result=audio.marker(rid,event['time'])
        if result[0] or not native or not getattr(host,'_tile_of',lambda _:None)(rid):return result
    reason=checks.replay_problem(host,rid)
    if native:
        # Use CE's own time ranges, including instant buffers without a source.
        # A stale tile, changed cache or a gap must never seek a different room.
        try:
            plan,message=native_target(context,event)
            if plan is None:return False,message
            row,cache_id,target=plan
            if context.wall.replay(row,'seek',at=target,cache_id=cache_id):
                return True,f"已定位至爆点前 {round(event['time']-target)} 秒。"
            return False,'DD 未能打开该段缓存。'
        except (RuntimeError,KeyError,ValueError,AttributeError,TypeError,OSError):
            return False,'直播格或回放缓存已变化，请重新选择爆点。'
    if reason:return False,reason
    if replay is None or rid not in getattr(replay,'sources',{}):return False,'该房间未开启 CE 回放缓存，只能查看弹幕线索。'
    tile=host._tile_of(rid)
    if tile is None:return False,'房间不在当前画面墙。'
    try:
        view=replay._reviews.get(rid)
        timeline=replay._timeline(rid,getattr(view,'snapshot',None))
        if not timeline.clips:return False,'回放缓存尚未形成完整片段。'
        point=timeline_position(timeline,event['time'])
        if point is None:return False,'爆点尚未进入缓存或已过期；没有可用片段，不会启动新录制。'
        pre=timeline_position(timeline,event['time']-30)
        if pre is None:pre=max(timeline.start,point-2)
        if view is None:replay.toggle_review(tile);view=replay._reviews.get(rid)
        if view is None:return False,'CE 未能打开已有回放。'
        # The newly opened view can have shifted its absolute timeline offset;
        # remap against its own snapshot before seeking.
        snap=view.snapshot
        anchor=event['time']-30
        target=timeline_position(snap,anchor)
        if target is None:
            point=timeline_position(snap,event['time'])
            if point is None:return False,'回放片段已变化，无法定位。'
            target=max(snap.start,point-2)
        view.seek(int(target))
        return True,'已在 CE 已有缓存中定位爆点前约 '+str(round(event['time']-anchor if timeline_position(snap,anchor) is not None else 2))+' 秒。'
    except (AttributeError,RuntimeError,KeyError,ValueError,OSError):return False,'当前 CE 版本的回放定位接口不可用。'


def visible_wall_tiles(host):
    """Only the current visible video tiles, never hidden/PiP/chat panes."""
    out=[]
    for tile in getattr(getattr(host,'wall',None),'tiles',()):
        if not isinstance(tile,QWidget) or not isValid(tile) or not tile.isVisible():continue
        if tile.property('pictureInPictureTemporary') or tile.property('pictureInPicture'):continue
        room=getattr(tile,'room',{}) or {}
        out.append(tile)
    return sorted(out,key=lambda tile:(tile.geometry().top(),tile.geometry().left()))

def wall_target(host,rid):
    for i,tile in enumerate(visible_wall_tiles(host),1):
        if rid and str((getattr(tile,'room',{}) or {}).get('room_id') or '')==str(rid):return tile,f'画面墙第{i}格'
    return None,'未上墙'

def burst_location(host,rid):
    tiles=visible_wall_tiles(host)
    def matches(tile):
        return str((getattr(tile,'room',{}) or {}).get('room_id') or '')==str(rid)
    for index,tile in enumerate(tiles,1):
        if not matches(tile):continue
        if getattr(host.wall,'fullscreen_tile',None) is tile or getattr(host,'_fullscreen_tile',None) is tile:
            return '全屏'
        # Use tile centers, so a wide tile in a mixed layout still has a useful direction.
        centers=[t.geometry().center() for t in tiles]
        def axis(values,value,low,high):
            lo,hi=min(values),max(values)
            if hi-lo<4:return ''
            pos=(value-lo)/(hi-lo)
            return low if pos<1/3 else high if pos>2/3 else ''
        center=centers[index-1]
        x=axis([c.x() for c in centers],center.x(),'左','右')
        y=axis([c.y() for c in centers],center.y(),'上','下')
        direction=x+y or ('中间' if len(tiles)>1 else '墙内')
        return f'{direction}·第{index}格'
    pip=getattr(host,'picture_in_picture',None)
    if any(matches(t) for t in getattr(pip,'parallel_tiles',())):return '画中画'
    for tile in getattr(getattr(host,'wall',None),'tiles',()):
        if not isinstance(tile,QWidget) or not isValid(tile) or not matches(tile):continue
        if tile.property('pictureInPicture') or tile.property('pictureInPictureTemporary'):return '画中画'
        return '墙内·未显示'
    return '墙外'

def burst_notice(host,event):
    where=burst_location(host,event['room'])
    name=' '.join(str(event.get('name') or event['room']).split())
    if len(name)>14:name=name[:13]+'…'
    clue=event.get('summary') or '主题待确认'
    ratio=event.get('ratio')
    multiple=f' · 平时的{ratio:g}倍' if ratio else ''
    return f"【{where}】{name} · {clue} · {stamp(event['time'])} · 30秒{event['count']}条{multiple}"

try:
    from ddm import motion,motion_profile
except ImportError:
    motion=motion_profile=None
try:
    from ddm import room_artwork
except ImportError:
    room_artwork=None


def theme_number(name,default):
    try:return int(getattr(ui.ce,name))
    except (AttributeError,ValueError,TypeError):return default


def notice_limits(host):
    """Reserve both bars even when the player has temporarily hidden them."""
    tile=getattr(host,'_fullscreen_tile',None) or getattr(getattr(host,'wall',None),'fullscreen_tile',None)
    full=tile is not None or host.isFullScreen()
    top=max(64,theme_number('TILE_CONTROL_HEIGHT',36)+30) if full else 20
    bottom=max(88 if full else 72,theme_number('TILE_CONTROL_HEIGHT',36)+32)
    if isinstance(tile,QWidget) and isValid(tile):
        bar=getattr(tile,'bottom',None)
        if isinstance(bar,QWidget) and isValid(bar):
            bottom=max(bottom,bar.height()+20)
        controls=getattr(tile,'controls',None)
        if isinstance(controls,QWidget) and isValid(controls):
            # CE can use a full-tile transparent container for its buttons.
            if controls.height()<host.height()/2:top=max(top,controls.height()+20)
            for button in controls.findChildren(QAbstractButton):
                y=button.mapToGlobal(QPoint(0,0)).y()-host.mapToGlobal(QPoint(0,0)).y()
                if 0<=y<host.height()/3:top=max(top,y+button.height()+12)
                if host.height()*2/3<y<host.height():bottom=max(bottom,host.height()-y+12)
    return top,bottom


def artwork_for(host,event):
    if room_artwork is None:return None
    try:
        rid=str(event['room'])
        tile=getattr(host,'_tile_of',lambda _:None)(rid)
        room=getattr(tile,'room',None)
        if not room:
            sidebar=getattr(host,'sidebar',None)
            room=next((r for r in getattr(sidebar,'rooms',lambda:[])() if str(r.get('room_id'))==rid),None)
        return room_artwork.RoomArtwork([dict(room or {'room_id':rid,'platform':'bilibili'})])
    except (RuntimeError,AttributeError,KeyError,TypeError,ValueError,OSError,ImportError):
        return None


def profile_value(key,default):
    try:return int(motion_profile.value('notice',key))
    except (AttributeError,KeyError,TypeError,ValueError):return default

def can_show_card(host):
    opts=checks.options(host)
    fullscreen=(host.isFullScreen() or getattr(host,'_fullscreen_tile',None) is not None
                or getattr(getattr(host,'wall',None),'fullscreen_tile',None) is not None)
    return (host.isVisible() and not host.isMinimized() and host.width()>=380 and host.height()>=300
            and opts.get('notice_banner_enabled') is not False
            and not (fullscreen and opts.get('notice_hide_fullscreen')))


class BurstCard(QFrame):
    """Use an owned, non-activating window above native video surfaces."""
    def __init__(self,owner,event):
        host=owner.context.window
        super().__init__(host,Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.use_native_title_bar=True
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_StyledBackground)
        self.owner=owner
        self.burst=event
        self.setObjectName('BurstCard')
        self.setFixedWidth(min(340,host.width()-24))
        box=QVBoxLayout(self);box.setContentsMargins(12,7,12,10);box.setSpacing(4)
        def row():
            r=QHBoxLayout();r.setSpacing(5);box.addLayout(r);return r
        def label(layout,text,role=''):
            obj=QLabel();obj.setTextFormat(Qt.PlainText);obj.setText(text)
            obj.setObjectName(role);layout.addWidget(obj)
            return obj
        title=row()
        # Vector flame stays visible on machines without an emoji font.
        from PySide6.QtGui import QPainterPath
        flame=QPixmap(48,48);flame.fill(Qt.transparent)
        painter=QPainter(flame);painter.setRenderHint(QPainter.Antialiasing)
        path=QPainterPath();path.moveTo(20,2);path.cubicTo(36,8,29,19,37,20)
        path.lineTo(39,13);path.cubicTo(53,41,30,50,17,44)
        path.cubicTo(2,38,4,24,13,15);path.lineTo(14,23);path.cubicTo(21,18,24,11,20,2)
        painter.fillPath(path,QColor('#f06520'))
        path=QPainterPath();path.moveTo(25,21);path.cubicTo(23,30,10,34,21,44)
        path.cubicTo(33,49,39,32,25,21);painter.fillPath(path,QColor('#ffca45'));painter.end()
        label(title,'').setPixmap(flame.scaled(18,18,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        label(title,'高能雷达','heading')
        title.addStretch()
        label(title,stamp(event['time']),'muted')
        dismiss=QPushButton('×');dismiss.setAccessibleName('关闭高能提醒')
        dismiss.setObjectName('dismiss');dismiss.clicked.connect(self.dismiss);title.addWidget(dismiss)
        focus=row()
        self.headline=label(focus,'','topic')
        focus.addStretch()
        self.badge=label(focus,'','category')
        name=' '.join(str(event.get('name') or event['room']).split())
        where=burst_location(host,event['room']).replace('·',' · ')
        self.location=where+' · '+name
        self.subject=label(box,self.location,'subject')
        numbers=row()
        compact=event['count']>=10000 or (event.get('ratio') or 0)>=1000
        label(numbers,'30 秒' if compact else '30 秒内')
        label(numbers,f"{event['count']:,}",'number')
        label(numbers,'条' if compact else '条弹幕')
        if event.get('ratio'):
            label(numbers,' · 平时的')
            label(numbers,f"{event['ratio']:.1f} 倍",'number')
        numbers.addStretch()
        self.reaction_line=label(box,'','muted')
        buttons=row()
        self.play=QPushButton('回看爆点');self.play.setObjectName('play')
        self.details=QPushButton('查看详情')
        buttons.addWidget(self.play,1);buttons.addWidget(self.details,1)
        self.play.clicked.connect(lambda:self.choose(True))
        self.details.clicked.connect(lambda:self.choose(False))
        for b in self.findChildren(QPushButton):
            b.setCursor(Qt.PointingHandCursor);b.setFocusPolicy(Qt.NoFocus)
        self.artwork=artwork_for(host,event)
        self.progress=1.;self.leaving=False
        self.hovered=False;self.pinned=False;self.slot=0
        self.anchor=QPoint()
        self.animation=QVariantAnimation(self)
        curve=QEasingCurve.OutCubic
        if motion_profile:
            try:curve=motion_profile.curve('notice',curve)
            except (AttributeError,KeyError,TypeError,ValueError):pass
        self.animation.setEasingCurve(curve)
        self.animation.valueChanged.connect(self.frame)
        self.animation.finished.connect(self.finished)
        self.watch=ui.Watch(self,host,self.paint_theme)
        self.timeout=QTimer(self);self.timeout.setSingleShot(True)
        self.timeout.setTimerType(Qt.PreciseTimer)
        self.timeout.setInterval(CARD_DURATION_MS)
        self.timeout.timeout.connect(self.fade_out)
        host.installEventFilter(self)
    def paint_theme(self,light):
        def color(name,fallback):
            try:
                val=ui.ce.qcolor(getattr(ui.ce,name))
                if val.isValid():return val.name()
            except (AttributeError,TypeError,ValueError):pass
            return fallback
        bg=color('ELEVATED','#ffffff' if light else '#222a36')
        fg=color('TEXT1','#192435' if light else '#f0f4fc')
        dim=color('TEXT2','#52627a' if light else '#b0bdd1')
        edge=color('BORDER','#ccd4e0' if light else '#414e62')
        accent=color('ACCENT','#116bb0' if light else '#52c7e8')
        soft=color('CONTENT','#edf2fa' if light else '#344156')
        ink='#121922' if QColor(accent).lightness()>135 else '#ffffff'
        self.card_bg=QColor(bg);self.card_edge=QColor(edge)
        self.radius=theme_number('RADIUS_LG',13)
        self.surface=None
        self.setStyleSheet(f"""
            QFrame#BurstCard {{background:transparent;border:none;}}
            QLabel {{font-size:13px;color:{fg};background:transparent;border:none;padding:0;}}
            QLabel#heading {{font-size:14px;font-weight:700;}}
            QLabel#subject {{font-size:14px;font-weight:600;}}
            QLabel#number {{font-size:20px;font-weight:800;color:{accent};}}
            QLabel#muted {{color:{dim};font-size:12px;}}
            QLabel#topic {{font-size:17px;font-weight:700;color:{accent};}}
            QLabel#category {{font-size:12px;font-weight:600;padding:2px 6px;
                              color:{fg};background:{soft};border-radius:6px;}}
            QPushButton {{background:{soft};color:{fg};border:1px solid {edge};border-radius:{theme_number('RADIUS_MD',8)}px;
                         font-size:13px;font-weight:600;padding:3px 7px;min-height:18px;}}
            QPushButton#play {{background:{accent};color:{ink};border-color:{accent};}}
            QPushButton#dismiss {{background:transparent;border:none;color:{dim};font-size:18px;padding:0 4px;}}
            QPushButton:hover, QPushButton#play:hover, QPushButton#dismiss:hover {{background:{fg};color:{bg};}}
        """)
        self.refresh_summary()
    def refresh_summary(self):
        event=self.burst
        self.displayed=event.get('summary','')
        for widget in (self.headline,self.badge,self.subject,self.reaction_line):widget.ensurePolished()
        width=self.width()-self.layout().contentsMargins().left()-self.layout().contentsMargins().right()-2
        self.subject.setText(self.subject.fontMetrics().elidedText(self.location,Qt.ElideRight,width))
        badge=event.get('badge','')
        self.badge.setText(badge)
        self.badge.setVisible(bool(badge))
        available=width-(self.badge.sizeHint().width()+14 if badge else 0)
        title=event.get('headline') or self.displayed or '主题待确认'
        fm=self.headline.fontMetrics()
        if title.startswith('「') and title.endswith('」'):
            # Long comments often put the punch line at the end. Keep the
            # strongest shared phrase in view, with the full quote on hover.
            room=available-fm.horizontalAdvance('「」')
            quote=title[1:-1]
            shown=fm.elidedText(quote,Qt.ElideRight,room)
            for term,_ in event.get('keywords',[]):
                start=quote.casefold().find(term)
                if start<0:continue
                if term not in shown.casefold():
                    shown=fm.elidedText(quote,Qt.ElideLeft,room)
                    if term not in shown.casefold():
                        shown='…'+fm.elidedText(quote[start:],Qt.ElideRight,room-fm.horizontalAdvance('…'))
                break
            shown='「'+shown+'」'
        else:shown=fm.elidedText(title,Qt.ElideRight,available)
        self.headline.setText(shown)
        self.headline.setAccessibleName(title)
        self.headline.setToolTip(title if shown!=title else '')
        tags='   '.join(event.get('reactions',[])[:3])
        self.reaction_line.setText('观众反应   '+tags)
        self.reaction_line.setVisible(bool(tags))
    def background(self):
        # Cache the native banner blur for this card, never sample live frames.
        if self.surface is not None and self.surface.size()==self.size():return self.surface
        surface=QPixmap(self.size());surface.fill(Qt.transparent)
        p=QPainter(surface);p.setRenderHint(QPainter.Antialiasing)
        box=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        p.setBrush(self.card_bg);p.setPen(Qt.NoPen)
        p.drawRoundedRect(box,self.radius,self.radius)
        if self.artwork is not None:
            p.save()
            try:
                src=room_artwork.notice_source(self,self.artwork)
                if src is not None and not src.isNull():
                    frost=room_artwork.notice_frost(self,self.artwork)
                    room_artwork.paint_room_background(p,self.rect(),src,self.radius,
                        focus=self.artwork.banner is not None,frost=frost)
                    tint=QColor(self.card_bg);tint.setAlpha(185)
                    p.setBrush(tint);p.setPen(Qt.NoPen);p.drawRoundedRect(box,self.radius,self.radius)
            except (AttributeError,TypeError,ValueError,RuntimeError,ImportError):pass
            finally:p.restore()
        p.end();self.surface=surface
        return surface
    def paintEvent(self,event):
        bg=self.background()
        painter=QPainter(self);painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(1-self.owner.transparency/100)
        painter.drawPixmap(0,0,bg)
        painter.setOpacity(1);painter.setBrush(Qt.NoBrush);painter.setPen(self.card_edge)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),self.radius,self.radius)
        painter.end()
    def frame(self,value):
        self.progress=float(value)
        self.setWindowOpacity(self.progress)
        self.place(self.anchor)
    def place(self,point):
        self.anchor=point
        dx=round(profile_value('distance',24)*(1-self.progress))
        self.move(point+QPoint(dx if self.owner.position.endswith('r') else -dx,0))
    def animate(self,target,duration):
        self.animation.stop()
        self.animation.setDuration(duration)
        self.animation.setStartValue(self.progress);self.animation.setEndValue(target)
        self.animation.start()
    def present(self):
        animated=motion and motion.enabled()
        if animated:self.frame(0.)
        self.timeout.start(CARD_DURATION_MS)
        self.show();self.raise_()
        if animated and not self.hovered:self.animate(1.,160)
    def enterEvent(self,event):
        super().enterEvent(event)
        if self not in self.owner.cards:return
        self.hovered=self.pinned=True
        self.timeout.stop()
        if self.leaving or self.progress<1.:
            self.leaving=False
            self.animation.stop()
            self.frame(1.)
    def leaveEvent(self,event):
        super().leaveEvent(event)
        if not self.hovered:return
        self.hovered=False
        if self in self.owner.cards and not self.leaving:
            self.timeout.start(CARD_LEAVE_MS)
    def fade_out(self):
        if self.leaving or self.hovered:return
        self.leaving=True
        if motion and motion.enabled():self.animate(0.,profile_value('close',160))
        else:self.dismiss()
    def finished(self):
        if self.leaving:self.dismiss()
    def eventFilter(self,obj,event):
        if event.type() in (QEvent.Move,QEvent.Resize,QEvent.WindowStateChange,QEvent.Hide):
            if event.type()==QEvent.Hide or not can_show_card(obj):self.dismiss()
            else:self.owner.arrange_cards()
        return False
    def choose(self,play):
        self.dismiss()
        if play:self.owner.open_event(self.burst)
        else:self.owner.event_details(self.burst)
    def dismiss(self):
        if self not in self.owner.cards:return
        self.owner.cards.remove(self)
        self.owner.context.window.removeEventFilter(self)
        self.animation.stop();self.hide();self.timeout.stop();self.deleteLater()
        self.owner.arrange_cards()


def highlight_color():
    try:
        color=ui.ce.qcolor(ui.ce.ACCENT)
        if color.isValid():return color
    except (AttributeError,TypeError,ValueError):pass
    return QApplication.palette().highlight().color()


class EnergyHighlight(_TopBadge):
    """Native CE per-pixel-alpha badge, no layout/selection/playback changes."""
    def __init__(self,tile,event):
        super().__init__(tile)
        self.name='';self.mark='';self.accent=highlight_color()
        self.setObjectName('HighEnergyHighlight')
        self.setProperty('transparentPlaybackBadge',True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents,True)
        self.setAttribute(Qt.WA_NoSystemBackground,True)
        self.setFocusPolicy(Qt.NoFocus)
        self.set_event(event)
    def set_event(self,event):
        name=str(event.get('name') or event.get('room') or '')[:80]
        mark=f"高能 {int(event.get('score') or 0)}分"
        color=highlight_color()
        if (name,mark,color)!=(self.name,self.mark,self.accent):
            self.name=name;self.mark=mark;self.accent=color;self.update()
    def showEvent(self,event):
        super().showEvent(event)
        if sys.platform=='win32' and QApplication.platformName()=='windows':
            # Layered child must pass mouse input through even on painted pixels.
            import ctypes
            u=ctypes.windll.user32
            hwnd=int(self.winId())
            u.GetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int]
            u.GetWindowLongW.restype=ctypes.c_long
            u.SetWindowLongW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_long]
            u.SetWindowLongW.restype=ctypes.c_long
            style=u.GetWindowLongW(hwnd,-20)
            u.SetWindowLongW(hwnd,-20,style|0x20)
    def _layered_render_key(self):
        return (self.width(),self.height(),self.name,self.mark,self.accent.rgba())
    def _render_badge(self,painter):
        self.paint_badge(painter)
    def paint_badge(self,p):
        if self.width()<20 or self.height()<20:return
        p.setRenderHint(QPainter.Antialiasing,True)
        w,h=self.width(),self.height()
        p.setPen(QPen(self.accent,4));p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(2,2,w-4,h-4),5,5)
        font=QFont(self.font());font.setPixelSize(13 if w>=180 else 11);font.setBold(True)
        p.setFont(font);fm=QFontMetrics(font)
        text=f'{self.mark} · {self.name}'
        text=fm.elidedText(text,Qt.ElideRight,max(10,w-24))
        bw=min(w-12,fm.horizontalAdvance(text)+16)
        bh=fm.height()+10
        y=30 if h>80 else 5
        box=QRectF(w-bw-6,y,bw,bh)
        p.setPen(Qt.NoPen);p.setBrush(self.accent);p.drawRoundedRect(box,5,5)
        def linear(v):
            return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
        r,g,b,_=self.accent.getRgbF()
        luminance=.2126*linear(r)+.7152*linear(g)+.0722*linear(b)
        p.setPen(Qt.black if luminance>.179 else Qt.white)
        p.drawText(box,Qt.AlignCenter,text)

class WallHighlights:
    def __init__(self,host):
        self.host=host;self.active={};self.overlays={}
        self.timer=QTimer(host);self.timer.setInterval(200);self.timer.timeout.connect(self.refresh)
    def flash(self,event,now=None):
        tile,_=wall_target(self.host,event['room'])
        if tile is None:return False
        now=time.monotonic() if now is None else now
        self.active[str(event['room'])]=(dict(event),now+10)
        self.refresh(now)
        if not self.timer.isActive():self.timer.start()
        return True
    def _remove(self,rid):
        ov=self.overlays.pop(rid,None)
        if ov is not None and isValid(ov):ov.hide();ov.deleteLater()
    def refresh(self,now=None):
        now=time.monotonic() if now is None else now
        for rid,(event,expiry) in list(self.active.items()):
            tile,_=wall_target(self.host,rid)
            if now>=expiry or tile is None:
                self.active.pop(rid,None);self._remove(rid);continue
            ov=self.overlays.get(rid)
            if ov is None or not isValid(ov) or ov.parentWidget() is not tile:
                self._remove(rid);ov=EnergyHighlight(tile,event);self.overlays[rid]=ov
                ov.setGeometry(tile.rect());ov.show()
            elif ov.geometry()!=tile.rect():ov.setGeometry(tile.rect())
            ov.set_event(event)
            if not ov.isVisible():ov.show()
            ov.raise_()
        if not self.active:self.timer.stop()
    def clear(self):
        self.active.clear()
        for rid in list(self.overlays):self._remove(rid)
        self.timer.stop()
    def close(self):
        self.clear();self.timer.deleteLater()

def action_icon(kind,color):
    pix=QPixmap(48,48)
    pix.fill(Qt.transparent)
    p=QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2,2)
    p.setPen(QPen(QColor(color),1.9,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    if kind=='play':
        p.drawEllipse(2,2,20,20)
        p.drawLine(10,8,16,12);p.drawLine(16,12,10,16);p.drawLine(10,16,10,8)
    elif kind=='locate':
        p.drawEllipse(5,5,14,14);p.drawEllipse(10,10,4,4)
        for xy in [(12,2,12,5),(12,19,12,22),(2,12,5,12),(19,12,22,12)]:p.drawLine(*xy)
    elif kind=='stop':
        p.drawRoundedRect(5,5,14,14,3,3)
    elif kind=='save':
        p.drawLine(12,3,12,15);p.drawLine(7,10,12,15);p.drawLine(17,10,12,15)
        p.drawLine(4,15,4,20);p.drawLine(4,20,20,20);p.drawLine(20,15,20,20)
    elif kind=='copy':
        p.drawRoundedRect(8,8,13,13,2,2)
        p.drawLine(4,15,3,15);p.drawLine(3,15,3,3);p.drawLine(3,3,15,3);p.drawLine(15,3,15,4)
    elif kind=='open':
        for xy in [(10,5,4,5),(4,5,4,20),(4,20,19,20),(19,20,19,14),(12,12,21,3),(14,3,21,3),(21,3,21,10)]:p.drawLine(*xy)
    elif kind=='clear':
        for xy in [(3,6,21,6),(9,3,15,3),(5,6,6,21),(6,21,18,21),(18,21,19,6),(10,10,10,17),(14,10,14,17)]:p.drawLine(*xy)
    p.end()
    return QIcon(pix)

class Panel(QDialog):
    def __init__(self,owner):
        super().__init__(owner.context.window);self.owner=owner;self.setWindowTitle('高能雷达 · 实时弹幕爆点');self.setWindowIcon(icon());self.resize(1060,700);self.setModal(False)
        self.selected_event=None;self.selected_room=None;self.mode='events';self.rendering=False
        box=QVBoxLayout(self);box.setContentsMargins(16,14,16,14)
        box.setSpacing(9)
        controls=QHBoxLayout();controls.setSpacing(12);box.addLayout(controls)
        head=QLabel('高能雷达');head.setProperty('role','heading');controls.addWidget(head,1)
        self.enabled=QCheckBox('后台检测');self.enabled.setChecked(owner.enabled);self.enabled.toggled.connect(owner.set_enabled);controls.addWidget(self.enabled)
        controls.addWidget(QLabel('检测范围'))
        self.scope=QComboBox()
        self.scope.addItem('仅画面墙','wall')
        self.scope.addItem('画面墙 + 有预录的墙外房间','audio')
        self.scope.addItem('全部已连接弹幕','all')
        self.scope.activated.connect(lambda i:owner.set_scope(self.scope.itemData(i)))
        controls.addWidget(self.scope)
        self.notify=QCheckBox('高能提醒');self.notify.setChecked(owner.notify);self.notify.toggled.connect(owner.set_notify);controls.addWidget(self.notify)
        self.settings_btn,self.settings_box,settings=ui.preferences(controls,'检测与提醒设置')
        self.summary=QLabel();self.summary.setWordWrap(True);box.addWidget(self.summary)
        box.addWidget(self.settings_box)
        self.health=checks.NoticeBar(self,owner.context.window)
        box.addWidget(self.health)
        notices=QHBoxLayout();notices.setSpacing(12);settings.addLayout(notices)
        notices.addWidget(ui.section('通知位置'))
        self.position=QComboBox()
        for key,title in NOTICE_POSITIONS.items():self.position.addItem(title,key)
        self.position.setAccessibleName('通知位置')
        self.position.setToolTip('四角卡片显示 4 秒，悬停时保持显示，移开 1 秒后淡出。DD 原生通知的位置和时长由软件控制，点击可回看。')
        self.position.setCurrentIndex(self.position.findData(owner.position))
        self.position.currentIndexChanged.connect(lambda _:owner.set_position(self.position.currentData()))
        notices.addWidget(self.position)
        notices.addWidget(QLabel('背景透明度'))
        self.transparency=QSpinBox();self.transparency.setRange(0,60)
        self.transparency.setSuffix('%');self.transparency.setSingleStep(5)
        self.transparency.setValue(owner.transparency)
        self.transparency.setEnabled(owner.position!='native')
        self.transparency.setToolTip('只改变卡片背景的透明度，0% 为不透明。横幅模糊沿用 DD 通知设置。')
        self.transparency.valueChanged.connect(owner.set_transparency);notices.addWidget(self.transparency)
        self.throttle=QCheckBox(f'防刷屏（{NOTICE_INTERVAL}秒）')
        self.throttle.setToolTip('开启后所有房间共用提醒间隔，等待期间只推送最高分爆点。关闭后每个新爆点分别提醒。')
        self.throttle.setChecked(owner.throttle)
        self.throttle.toggled.connect(owner.set_throttle)
        notices.addWidget(self.throttle)
        self.highlight=QCheckBox('画面墙高亮');self.highlight.setChecked(owner.highlight)
        self.highlight.toggled.connect(owner.set_highlight);notices.addWidget(self.highlight)
        notices.addStretch(1)
        controls=QHBoxLayout();controls.setSpacing(12);settings.addLayout(controls)
        controls.addWidget(ui.section("触发条件"))
        controls.addWidget(QLabel('倍数阈值'))
        self.ratio=QDoubleSpinBox();self.ratio.setRange(1.5,8.0);self.ratio.setSingleStep(.5);self.ratio.setDecimals(1);self.ratio.setValue(owner.engine.ratio)
        self.ratio.valueChanged.connect(lambda v:owner.adjust('ratio',v));controls.addWidget(self.ratio)
        controls.addWidget(QLabel('30 秒条数阈值'))
        self.absolute=QSpinBox();self.absolute.setRange(20,500);self.absolute.setValue(owner.engine.absolute);self.absolute.valueChanged.connect(lambda v:owner.adjust('absolute',v));controls.addWidget(self.absolute)
        controls.addWidget(QLabel('最少弹幕'))
        self.minimum=QSpinBox();self.minimum.setRange(4,50);self.minimum.setValue(owner.engine.min_count);self.minimum.valueChanged.connect(lambda v:owner.adjust('min_count',v));controls.addWidget(self.minimum)
        for spin in (self.ratio,self.absolute,self.minimum,self.transparency):
            spin.lineEdit().setFrame(False)
            spin.lineEdit().setStyleSheet('QLineEdit {border:none; background:transparent; padding:0; margin:0; min-height:0;}')
            spin.setMinimumHeight(spin.fontMetrics().height()+16)
        controls.addStretch(1)
        clear=QPushButton('清空记录');clear.clicked.connect(self.clear_events);clear.setToolTip('清空本次保存在内存中的爆点记录')
        clear.setProperty('role','danger')
        clear.setAutoDefault(False)
        self.actions={'clear':clear}
        split=QSplitter(Qt.Orientation.Vertical);box.addWidget(split,1)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(8)
        def section(title,action=None):
            widget=QWidget()
            layout=QVBoxLayout(widget);layout.setContentsMargins(0,0,0,0);layout.setSpacing(5)
            row=QHBoxLayout();layout.addLayout(row)
            row.addWidget(ui.section(title),1)
            if action:row.addWidget(action)
            split.addWidget(widget)
            return layout
        self.rank=self.table(['主播 / 房间','高能指数','30秒弹幕','基线/30秒','倍数','30秒趋势','状态']);section('实时排行').addWidget(self.rank)
        self.rank.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.events=self.table(['时间','主播 / 房间','高能指数','弹幕/30秒','爆点摘要']);section('爆点记录  ·  最近 10 分钟',clear).addWidget(self.events)
        self.events.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Interactive)
        self.events.setColumnWidth(1,196)
        self.events.setWordWrap(False)
        self.rank.itemSelectionChanged.connect(self.select_rank);self.events.itemSelectionChanged.connect(self.select_event)
        self.details=QPlainTextEdit();self.details.setReadOnly(True);self.details.setMaximumBlockCount(50);self.details.setPlaceholderText('选择一个爆点查看弹幕线索；没有弹幕时不猜具体事件。');section('弹幕线索').addWidget(self.details);split.setSizes([205,190,140])
        self.result=QLabel()
        self.result.setWordWrap(True);self.result.setProperty("role","hint");box.addWidget(self.result)
        actions=QHBoxLayout();actions.setSpacing(8);box.addLayout(actions)
        for kind,title,fn in [('locate','定位画面',self.locate),('open','打开直播间',self.open_room),
                              ('copy','复制标记',self.copy_mark),('stop','停止回听',self.stop_listening),
                              ('save','保存爆点',self.save_marker),('play','回看爆点',self.replay)]:
            if kind=='stop':actions.addStretch(1)
            b=QPushButton(title)
            b.setAutoDefault(False)
            b.setIconSize(QSize(17,17))
            b.setProperty('role','primary' if kind=='play' else 'action')
            if kind=='play':b.setMinimumWidth(124)
            b.clicked.connect(fn);actions.addWidget(b)
            self.actions[kind]=b
        self.stop_button=self.actions['stop']
        self.save_button=self.actions['save']
        self.details.setToolTip('“疑似”表示从多条匿名弹幕推测。引号内是弹幕原话片段。相关条数按弹幕计算，不代表人数。')
        ui.bind_panel(self,owner.context.window,ACCENT,icon,self.apply_theme)
    def apply_theme(self,light,text,ink,warn):
        for key,button in self.actions.items():
            color=ink if key=='play' else warn if key=='clear' else text
            button.setIcon(action_icon(key,color))
        self._rank_rows={};self._event_rows={}
        self.render()
    @staticmethod
    def table(headers):
        t=QTableWidget(0,len(headers));t.setHorizontalHeaderLabels(headers);t.verticalHeader().hide()
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);t.setAlternatingRowColors(True)
        h=t.horizontalHeader();h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents);h.setStretchLastSection(True)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        return t
    def put(self,t,row,col,text,key,score=None):
        item=t.item(row,col)
        label=str(text)
        if item is None:
            item=QTableWidgetItem(label)
            t.setItem(row,col,item)
        elif item.text()!=label:item.setText(label)
        if item.data(Qt.ItemDataRole.UserRole)!=key:item.setData(Qt.ItemDataRole.UserRole,key)
        if score is not None:
            color=QColor(('#aa4007' if score>=60 else '#55647b') if self.light_mode else ('#ffad70' if score>=60 else '#bbc6d8'))
            if item.foreground().color()!=color:item.setForeground(color)
    def clear_events(self):
        self.owner.clear_cards();self.owner.engine.events.clear();self.selected_event=None;self.render()
    def select_rank(self):
        if self.rendering:return
        items=self.rank.selectedItems()
        if items:self.mode='rank';self.selected_room=items[0].data(Qt.ItemDataRole.UserRole);self.refresh_detail()
    def select_event(self):
        if self.rendering:return
        items=self.events.selectedItems()
        if items:self.mode='events';self.selected_event=items[0].data(Qt.ItemDataRole.UserRole);self.refresh_detail()
    def render(self):
        eng=self.owner.engine;metrics=eng.metrics;events=list(reversed(eng.events));self.rendering=True
        self.rank.setUpdatesEnabled(False);self.events.setUpdatesEnabled(False)
        try:
            host=self.owner.context.window
            reason=self.owner.audio_reason()
            item=self.scope.model().item(1)
            item.setEnabled(self.owner.can_audio())
            item.setToolTip(reason or '仅额外检测最近 5 秒有声音的房间')
            current=self.owner.effective_scope()
            self.scope.setCurrentIndex(self.scope.findData(current))
            extra=' · '+reason if reason else ''
            if current!=self.owner.scope:extra+='，当前仅检测画面墙'
            audio=getattr(host,'_ddm_audio_v1',None)
            stop=callable(getattr(audio,'stop_audio',None))
            self.stop_button.setEnabled(stop)
            self.stop_button.setVisible(stop and getattr(audio,"player",None) is not None)
            self.stop_button.setToolTip('' if stop else '停止回听需启用声音预录')
            self.summary.setText(f"弹幕连接 {sum(m['connected'] for m in metrics)} / {len(metrics)} 路    ·    近 10 分钟 {len(events)} 次爆点    ·    {'检测中' if self.owner.enabled else '已暂停'}{extra}")
            if not hasattr(self,'_rank_rows') or self.rank.rowCount()!=len(metrics):self._rank_rows={}
            if self.rank.rowCount()!=len(metrics):self.rank.setRowCount(len(metrics))
            audio=getattr(host,'_ddm_audio_v1',None)
            for i,m in enumerate(metrics):
                name=f"{m['name']} / {m['room']}";mx=max(1,*m['bars']);bars=''.join('▁▂▃▄▅▆▇█'[min(7,int(x/mx*7))] for x in m['bars'])
                status=m['status'] if not m['connected'] else f"学习中 · 剩 {max(0,90-int(m.get('age',0)))} 秒" if m['baseline'] is None else '爆发' if m['spike'] else '监听中'
                if callable(getattr(audio,'recent',None)) and audio.recent(m['room']):status+=' · 有声音'
                vals=[name,m['score'] if m['connected'] else '—',m['count'] if m['connected'] else '—',m['baseline'] if m['baseline'] is not None else '—',m['ratio'] if m['ratio'] is not None else '—',bars,status]
                signature=(tuple(vals),m['room'],m['score'])
                if self._rank_rows.get(i)!=signature:
                    for c,value in enumerate(vals):self.put(self.rank,i,c,value,m['room'],m['score'] if c==1 else None)
                    self._rank_rows[i]=signature
                if m['room']==self.selected_room and not self.rank.item(i,0).isSelected():self.rank.selectRow(i)
            if not hasattr(self,'_event_rows') or self.events.rowCount()!=len(events):self._event_rows={}
            if self.events.rowCount()!=len(events):self.events.setRowCount(len(events))
            if events and self.selected_event not in {f"{e['room']}|{e['time']}" for e in events}:self.selected_event=f"{events[0]['room']}|{events[0]['time']}"
            for i,e in enumerate(events):
                key=f"{e['room']}|{e['time']}"
                signature=(key,e['summary'])
                if self._event_rows.get(i)==signature:
                    if key==self.selected_event and not self.events.item(i,0).isSelected():self.events.selectRow(i)
                    continue
                self._event_rows[i]=signature
                for c,value in enumerate([stamp(e['time']),f"{e['name']} / {e['room']}",e['score'],e['count'],e['summary']]):
                    self.put(self.events,i,c,value,key,e['score'] if c==2 else None)
                topic=self.events.item(i,4)
                font=topic.font();font.setBold(True);topic.setFont(font)
                topic.setToolTip(e['summary']+('\n'+'  ·  '.join('「'+t+'」' for t in e['evidence']) if e.get('evidence') else ''))
                if key==self.selected_event:self.events.selectRow(i)
        finally:
            self.rank.setUpdatesEnabled(True);self.events.setUpdatesEnabled(True);self.rendering=False
        self.refresh_detail()
    def selected_burst(self):
        return next((e for e in self.owner.engine.events if f"{e['room']}|{e['time']}"==self.selected_event),None)
    def current_room(self):
        e=self.selected_burst()
        return self.selected_room if self.mode=='rank' else e['room'] if e else None
    def update_conditions(self,event):
        host=self.owner.context.window
        audio=getattr(host,'_ddm_audio_v1',None)
        issues=[]
        if self.owner.enabled:
            metrics=self.owner.engine.metrics
            if not any(m['connected'] for m in metrics):
                if any(m.get('status')=='连接中' for m in metrics):
                    issues.append((2,'等待弹幕连接，连接后开始学习基线',''))
                elif self.owner.current_wall()-{''} or self.owner.effective_scope()=='all':
                    issues.append((1,'当前范围没有已连接的弹幕，请检查房间弹幕连接和检测范围','danmaku'))
            if self.owner.notify:
                settings=checks.options(host)
                if settings.get('notice_banner_enabled') is False:
                    issues.append((1,'DD 已关闭通知横幅，仍会记录爆点','notifications'))
                elif settings.get('notice_hide_fullscreen') and getattr(host,'_fullscreen_tile',None) is not None:
                    issues.append((2,'全屏时 DD 隐藏通知，爆点仍可在雷达中查看','notifications'))
        reason=checks.replay_off(host)
        play=save='请先选择一个爆点'
        if event:
            rid=event['room'];when=event['time']
            reason=checks.replay_problem(host,rid)
            play=reason
            save='保存爆点需启用声音预录及前置 VUP 雷达'
            covered=False
            if callable(getattr(audio,'parts',None)) and callable(getattr(audio,'export',None)):
                try:
                    parts=audio.parts(rid)
                    covered=any(p['start']<=when<p['end'] for p in parts)
                    save='' if covered else '爆点时刻暂无可导出的缓存'
                    if getattr(audio,'saving',False):save='正在保存上一个片段'
                except (AttributeError,RuntimeError,KeyError,ValueError,TypeError,OSError):
                    save='暂时无法读取导出缓存'
            # An audio clip can be played after placement, even before CE has a video source.
            audio_ready=covered and callable(getattr(audio,'available',None)) and audio.available(rid)
            if not audio_ready and getattr(self.owner.context,'supports',lambda _:False)('replay'):
                try:_,play=native_target(self.owner.context,event)
                except (AttributeError,RuntimeError,KeyError,ValueError,OSError,TypeError):
                    play='暂时无法读取回放时间轴'
            elif not play and not audio_ready:
                wall=getattr(host,'wall_replay',None)
                if not checks.source_exists(host,rid):
                    play='该房间未建立回放源，请检查即时回放范围和路数'
                elif callable(getattr(wall,'_timeline',None)):
                    try:
                        view=getattr(wall,'_reviews',{}).get(rid)
                        snap=wall._timeline(rid,getattr(view,'snapshot',None))
                        if not snap or not snap.clips:play='等待形成完整回放片段'
                        elif timeline_position(snap,when) is None:
                            play='爆点已早于缓存起点' if when<min(c.captured_until-c.duration for c in snap.clips) else '爆点尚未写入或位于缓存缺口'
                        elif callable(getattr(host,'_tile_of',None)) and host._tile_of(rid) is None:
                            play='房间不在画面墙，请先上墙'
                    except (AttributeError,RuntimeError,KeyError,ValueError,OSError,TypeError):
                        play='暂时无法读取回放时间轴'
            if play:
                issues.append((1,'回看受限 · '+play+('。仍可保存已有片段' if not save else ''),'recording' if reason or '回放源' in play else ''))
        elif reason:
            issues.append((1,reason+'。高能检测仍可使用','recording'))
        for button,text in ((self.actions['play'],play),(self.save_button,save)):
            button.setEnabled(not text)
            button.setToolTip(text)
        self.health.display(issues)
    def refresh_detail(self):
        e=self.selected_burst() if self.mode=='events' else None
        self.update_conditions(e)
        if e:
            info=e
            meta=f"{stamp(e['time'])} · {e['name']} · 高能 {e['score']}/100 · 30 秒内 {e['count']} 条"
            if e.get('baseline') is not None:meta+=f" · 基线 {e['baseline']:g} 条"
            if e.get('ratio'):meta+=f" · 平时的 {e['ratio']:g} 倍"
        else:
            rid=self.current_room();room=self.owner.engine.rooms.get(rid)
            if not room:self.details.clear();return
            info=core.context_at(room.samples,time.time())
            meta=room.name+' · 最近 30 秒'
        title=info['summary']
        if info.get('category') and info.get('mentions',0)>1:title+=f" · {info['mentions']} 条相关弹幕"
        lines=[title]
        if info.get('evidence'):lines.append('推测依据   '+'  ·  '.join('「'+t+'」' for t in info['evidence']))
        if info.get('keywords'):lines.append('热词   '+'   '.join(f'{word} ×{count}' for word,count in info['keywords']))
        if info.get('reactions'):lines.append('观众反应   '+'   '.join(info['reactions']))
        lines.append(meta)
        if info['examples']:lines.append('代表弹幕 · 匿名样本')
        lines.extend(f"  ×{count}   {text}" for text,count in info['examples'])
        if e:lines.append('建议从 '+stamp(e['time']-30)+' 开始回看')
        text='\n'.join(lines)
        if self.details.toPlainText()!=text:self.details.setPlainText(text)
    def locate(self):
        rid=self.current_room();host=self.owner.context.window
        if not rid:return
        tile,where=wall_target(host,rid)
        if tile is None:self.result.setText('房间当前未上墙。');return
        e=self.selected_burst() if self.mode=='events' else None
        if e is None:
            metric=next((m for m in self.owner.engine.metrics if m['room']==rid),{})
            e={'room':rid,'name':tile.room.get('uname') or rid,'score':metric.get('score',0)}
        self.owner.highlights.flash(e);self.result.setText(where)
        self.hide();self.owner.set_checked(False)
    def replay(self):
        event=self.selected_burst() if self.mode=='events' else None
        if not event:self.result.setText('请先选择一个爆点。');return
        ok,msg=replay_marker(self.owner.context.window,event,self.owner.context);self.result.setText(msg)
        audio=getattr(self.owner.context.window,'_ddm_audio_v1',None)
        if ok and getattr(audio,'player',None) is None:self.hide();self.owner.set_checked(False)
    def stop_listening(self):
        audio=getattr(self.owner.context.window,'_ddm_audio_v1',None)
        if audio:audio.stop_audio()
    def save_marker(self):
        event=self.selected_burst() if self.mode=='events' else None
        audio=getattr(self.owner.context.window,'_ddm_audio_v1',None)
        if not event:self.result.setText('请先选择一个爆点。');return
        if not audio:self.result.setText('请启用新版声音预录。');return
        rid=event['room'];when=event['time']
        if not any(p['start']<=when<p['end'] for p in audio.parts(rid)):
            self.result.setText('爆点尚未进入缓存或已过期。');return
        folder=QFileDialog.getExistingDirectory(self,'保存爆点前后各 30 秒（仅保存已有缓存）')
        if folder:
            if not hasattr(audio,'set_channels'):audio.show_panel(rid)
            audio.export(folder,rid,when-30,when+30)
    def copy_mark(self):
        e=self.selected_burst() if self.mode=='events' else None
        if e:QApplication.clipboard().setText(f"{e['room']} {time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(e['time']))} | {e['summary']}");self.result.setText('已复制房间、爆点时间和线索。')
    def open_room(self):
        rid=self.current_room()
        if not rid:return
        try:
            host=self.owner.context.window;tile=host._tile_of(rid);room=dict(tile.room) if tile else {'room_id':rid}
            url=host.room_placement.room_browser_url(room)
            if isinstance(url,str) and url.startswith(('https://','http://')):QDesktopServices.openUrl(QUrl(url));return
        except (AttributeError,RuntimeError):pass
        if rid.isdigit():QDesktopServices.openUrl(QUrl('https://live.bilibili.com/'+rid))
    def closeEvent(self,event):
        self.owner.set_checked(False);event.accept()

class HighEnergyPlugin(api.Plugin):
    def on_load(self,context):
        self.context=context;self.panel=None;self.button=None;self.timer=None;self.highlights=None
        default='audio' if context.setting('audio_enabled',True) else 'wall'
        self.scope=context.setting('detection_scope',default)
        if self.scope not in ('wall','audio','all'):self.scope=default
        self.wall_ids=self.current_wall()
        self.engine=core.Engine();self.enabled=bool(context.setting('enabled',True));self.notify=bool(context.setting('notify',True));self.highlight=bool(context.setting('wall_highlight',True))
        for key,default,low,high in (('ratio',3.,1.5,8.),('absolute',50,20,500),('min_count',8,4,50)):
            try:v=max(low,min(high,float(context.setting(key,default))))
            except (ValueError,TypeError):v=default
            setattr(self.engine,key,v if key=='ratio' else int(v))
        self.throttle=bool(context.setting('notice_throttle',False))
        self.last_notice=0.;self.pending=[];self.cards=[]
        self.native_cards={}
        try:self.transparency=max(0,min(60,int(context.setting('notice_transparency',15))))
        except (ValueError,TypeError):self.transparency=15
        self.position=context.setting('notice_position','br')
        if self.position not in NOTICE_POSITIONS:self.position='br'
        if context.window is None:return
        self.button=QToolButton(context.window);self.button.setText('高能雷达');ui.bind_icon(self.button,self.context.window,icon);self.button.setCheckable(True);self.button.clicked.connect(self.toggle)
        if not context.register_workspace_control('high_energy_radar',self.button,priority=31):
            self.button.deleteLater();self.button=None;return
        self.receive=self.offwall_message
        context.window._ddm_energy_v1=self.receive
        self.highlights=WallHighlights(context.window)
        # Passive bridge for future VUP status panel; no raw text or account fields.
        self.bridge=lambda:{m['room']:{'score':m['score'],'count':m['count'],'connected':m['connected']} for m in self.engine.metrics}
        context.window._high_energy_radar_snapshot=self.bridge
        self.timer=QTimer(context.window);self.timer.setInterval(1000);self.timer.timeout.connect(self.tick);self.timer.start();self.set_running()
        context.log('高能雷达已加载，复用宿主及弹幕历史事件')
    def current_wall(self):
        wall=getattr(self.context.window,'wall',None)
        return {str((getattr(t,'room',None) or {}).get('room_id') or '') for t in getattr(wall,'tiles',())
                if not isinstance(t,QWidget) or not (t.property('pictureInPicture') or t.property('pictureInPictureTemporary'))}
    def audio_reason(self):
        host=self.context.window
        history=getattr(host,'_ddm_history_v1',None)
        audio=getattr(host,'_ddm_audio_v1',None)
        feed=getattr(host,'_ddm_offwall_v1',None)
        missing=[]
        if not callable(feed):missing.append('VUP 雷达')
        if not callable(getattr(audio,'recent',None)):missing.append('声音预录')
        if missing:return '预录范围需启用'+'、'.join(missing)
        if not getattr(audio,'enabled',True):return '声音预录为 0 路'
        if not history or not getattr(history,'offwall',False) or not getattr(history,'enabled',False):
            return '墙外仅检测已有连接，启用弹幕历史的墙外订阅可扩大范围'
        return getattr(feed,'status',lambda:'')()
    def can_audio(self):
        host=self.context.window
        audio=getattr(host,'_ddm_audio_v1',None)
        if not callable(getattr(host,'_ddm_offwall_v1',None)) or not getattr(audio,'enabled',False):return False
        return callable(getattr(audio,'recent',None))
    def effective_scope(self):
        return 'wall' if self.scope=='audio' and not self.can_audio() else self.scope
    def set_scope(self,value):
        self.scope=value
        self.context.set_setting('detection_scope',value)
        self.pending.clear()
        self.tick()
    def set_audio(self,on):
        self.set_scope('audio' if on else 'wall')
    def accepts_extra(self,rid):
        if self.scope=='all':return True
        return self.effective_scope()=='audio' and self.context.window._ddm_audio_v1.recent(rid)
    def offwall_message(self,rid,message):
        if self.enabled and self.accepts_extra(rid):self.engine.ingest(rid,message)
    def on_event(self,event,payload):
        if event=='settings.changed' and self.panel and self.panel.isVisible():
            self.panel.render()
            return
        if not getattr(self,'enabled',False) or not isinstance(payload,dict):return
        if event==api.EVENT_DANMAKU:
            rid=str(payload.get('room_id') or '')
            if rid and (rid in self.wall_ids or self.accepts_extra(rid)):self.engine.ingest(rid,payload.get('message'))
        elif event=='room.offline':
            room=payload.get('room') or {};rid=str(room.get('room_id') or '')
            if rid in self.engine.rooms:self.engine.rooms[rid].set_connected(False,time.time(),'已下播')
    def tick(self):
        if self.cards and not can_show_card(self.context.window):self.clear_cards()
        now=time.time()
        if self.enabled:
            states=host_states(self.context.window)
            host=self.context.window
            audio=getattr(host,'_ddm_audio_v1',None)
            history=getattr(host,'_ddm_history_v1',None)
            self.wall_ids=self.current_wall()
            if states is not None and self.scope!='all':
                states={rid:state for rid,state in states.items() if rid in self.wall_ids or self.accepts_extra(rid)}
            if self.effective_scope()!='wall' and callable(getattr(history,'states',None)):
                if states is None:states={}
                for rid,state in history.states().items():
                    if self.accepts_extra(rid) and (rid not in states or states[rid][0]==rid):
                        states[rid]=state
            if states is not None:self.engine.sync(states,now)
            else:
                for r in self.engine.rooms.values():
                    if r.connected and r.last_msg and now-r.last_msg>90:r.set_connected(False,now,'弹幕事件已停止')
            new=self.engine.tick(now)
            for key,(event,shown) in tuple(self.native_cards.items()):
                if now-event['time']>4:
                    self.native_cards.pop(key,None)
                elif event.get('summary')!=shown:
                    self.native_notice(event)
            for card in tuple(self.cards):
                if card.displayed!=card.burst.get('summary',''):
                    card.refresh_summary()
                    card.adjustSize()
            if self.cards:self.arrange_cards()
            if self.highlight and self.highlights:
                for e in new:self.highlights.flash(e)
            if self.notify:self.send_notices(new,now)
        if self.panel and self.panel.isVisible():self.panel.render()
    def set_throttle(self,on):
        self.throttle=bool(on)
        self.context.set_setting('notice_throttle',self.throttle)
        self.last_notice=0.
        if not self.throttle and self.pending and self.enabled and self.notify:
            self.send_notices([],time.time())
    def send_notices(self,new,now):
        self.pending.extend(new)
        self.pending=[e for e in self.pending if now-e['time']<=30]
        if not self.pending:return
        if self.throttle:
            if now-self.last_notice<NOTICE_INTERVAL:return
            outgoing=[max(self.pending,key=lambda e:e['score'])]
            self.last_notice=now
        else:
            outgoing=self.pending
        self.pending=[]
        for event in outgoing:
            if self.highlight and self.highlights and not any(e is event for e in new):
                self.highlights.flash(event)
            host=self.context.window
            if self.position!='native' and can_show_card(host):
                card=BurstCard(self,event)
                card.adjustSize()
                if card.height()+sum(notice_limits(host))<=host.height():
                    self.cards.insert(0,card)
                    self.arrange_cards()
                    if card in self.cards:card.present()
                    continue
                host.removeEventFilter(card);card.deleteLater()
            if not self.native_notice(event):
                self.context.notify('高能雷达 · 点击回看 '+burst_notice(self.context.window,event),kind='info',on_click=lambda *_,event=event:self.open_event(event))
    def native_notice(self,event):
        send=getattr(self.context,'notify_card',None)
        if not callable(send):return False
        rid=event['room']
        key=f"burst-{rid}-{event['time']}"
        location=burst_location(self.context.window,rid)
        name=' '.join(str(event.get('name') or rid).split())
        clue=event.get('summary') or '主题待确认'
        text=f"{clue}\n30 秒内 {event['count']} 条弹幕"
        if event.get('ratio'):text+=f" · 平时的 {event['ratio']:g} 倍"
        def closed(reason):
            if reason!='replaced':self.native_cards.pop(key,None)
        try:
            ok=send(text,title='高能雷达 · '+name,subtitle=location+' · '+stamp(event['time']),
                    key=key,group='高能雷达',duration_ms=CARD_DURATION_MS,on_close=closed,
                    actions=(('回看爆点',lambda:self.open_event(event)),
                             ('查看详情',lambda:self.event_details(event))))
        except (TypeError,ValueError,RuntimeError):return False
        if ok:self.native_cards[key]=(event,event.get('summary'))
        return bool(ok)
    def clear_native(self):
        self.native_cards.clear()
        dismiss=getattr(self.context,'dismiss_notification',None)
        if callable(dismiss):
            try:dismiss(group='高能雷达',history=False)
            except (TypeError,ValueError,RuntimeError):pass
    def set_transparency(self,value):
        self.transparency=value
        self.context.set_setting('notice_transparency',value)
        for card in self.cards:card.update()
    def set_position(self,key):
        if key not in NOTICE_POSITIONS:return
        self.position=key
        if self.panel:self.panel.transparency.setEnabled(key!='native')
        self.context.set_setting('notice_position',key)
        if key=='native':self.clear_cards()
        else:self.clear_native();self.arrange_cards()
    def arrange_cards(self):
        host=self.context.window
        origin=host.mapToGlobal(QPoint(0,0))
        bottom=self.position.startswith('b')
        top,lower=notice_limits(host)
        available=host.height()-top-lower
        occupied=[]
        # Keep the button under the pointer even if other notices arrive or
        # expire. Reserve its slot through the one-second re-entry window.
        for card in sorted(self.cards,key=lambda c:(not c.hovered,not c.pinned)):
            offset=min(card.slot,available-card.height()) if card.pinned else 0
            for start,end in sorted(occupied):
                if offset+card.height()+8<=start:break
                offset=max(offset,end+8)
            if len(occupied)>=3 or offset<0 or offset+card.height()>available or card.width()+20>host.width():
                self.cards.remove(card);host.removeEventFilter(card)
                card.animation.stop();card.timeout.stop();card.hide();card.deleteLater()
                continue
            card.slot=offset
            occupied.append((offset,offset+card.height()))
            x=host.width()-card.width()-16 if self.position.endswith('r') else 16
            y=host.height()-lower-offset-card.height() if bottom else top+offset
            card.place(origin+QPoint(x,y))
    def clear_cards(self):
        for card in tuple(self.cards):card.dismiss()
    def event_details(self,event):
        if self.panel is None:self.panel=Panel(self)
        self.panel.mode='events';self.panel.selected_event=f"{event['room']}|{event['time']}"
        self.show_panel()
        selected=self.panel.selected_burst()
        matched=selected and (selected['room'],selected['time'])==(event['room'],event['time'])
        self.panel.result.setText('' if matched else '该爆点已过期')
        if matched and self.panel.events.selectedItems():
            self.panel.events.scrollToItem(self.panel.events.selectedItems()[0])
    def open_event(self,event):
        if self.highlight and self.highlights:self.highlights.flash(event)
        ok,msg=replay_marker(self.context.window,event,self.context)
        if ok:
            if self.panel:self.panel.hide()
            self.set_checked(False)
            return
        self.event_details(event)
        self.panel.result.setText(f"{stamp(event['time'])} · {event['room']} · {msg}")
    def set_highlight(self,on):
        self.highlight=bool(on);self.context.set_setting('wall_highlight',self.highlight)
        if not on and self.highlights:self.highlights.clear()
    def set_enabled(self,on):
        self.enabled=bool(on);self.context.set_setting('enabled',self.enabled)
        if not on:
            self.engine.clear();self.pending.clear();self.clear_cards()
            self.clear_native()
            if self.highlights:self.highlights.clear()
        self.set_running()
    def set_notify(self,on):
        self.notify=bool(on);self.context.set_setting('notify',self.notify)
        if not on:self.pending.clear();self.clear_cards();self.clear_native()
    def adjust(self,key,val):
        setattr(self.engine,key,val);self.context.set_setting(key,val)
    def set_running(self):
        if self.button:self.button.setProperty('workspaceRunning',self.enabled);self.button.update()
    def set_checked(self,on):
        if self.button:self.button.setChecked(on)
    def toggle(self,*args):
        if self.panel and self.panel.isVisible():self.panel.hide();self.set_checked(False)
        else:self.show_panel()
    def show_panel(self):
        if self.panel is None:self.panel=Panel(self)
        self.panel.render();self.panel.show();self.panel.raise_();self.panel.activateWindow();self.set_checked(True)
    def on_unload(self):
        self.enabled=False
        self.clear_native()
        if hasattr(self,'receive') and getattr(self.context.window,'_ddm_energy_v1',None) is self.receive:
            del self.context.window._ddm_energy_v1
        if self.timer:self.timer.stop();self.timer.deleteLater();self.timer=None
        if self.highlights:self.highlights.close();self.highlights=None
        if self.panel:self.panel.close();self.panel.deleteLater();self.panel=None
        if self.button:self.context.unregister_workspace_control('high_energy_radar');self.button=None
        if getattr(self.context.window,'_high_energy_radar_snapshot',None) is getattr(self,'bridge',None):
            delattr(self.context.window,'_high_energy_radar_snapshot')
        self.engine.clear();self.pending.clear();self.clear_cards()
plugin=HighEnergyPlugin()
