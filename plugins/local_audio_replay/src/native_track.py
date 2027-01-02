"""Prepend audio using CE's native ReplaySlider and per-tile playback rate."""
import math
import time
import threading
from contextlib import contextmanager

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QSignalBlocker, Qt, QTimer, QUrl, QObject, Signal
from PySide6.QtGui import QColor, QPainter, QFont, QFontMetricsF, QPixmap
from PySide6.QtWidgets import QWidget, QStyle, QLabel
from shiboken6 import isValid


class AudioScreen(QWidget):
    """Static black backing. CE renders comments on its existing video layer."""
    def __init__(self,video):
        super().__init__(video.parentWidget() or video)
        self.video=video
        self._caption=None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WA_NativeWindow)
        self.hide()

    def eventFilter(self,obj,event):
        if event.type() in (QEvent.Resize,QEvent.Move):self.align()
        return False

    def align(self):
        self.setGeometry(self.video.rect() if self.parentWidget() is self.video else self.video.geometry())
        self.setMask(self.video.mask())

    def begin(self):
        self.video.installEventFilter(self)
        self.align()
        self.show()
        self.raise_()

    def clear(self):
        if isValid(self.video):self.video.removeEventFilter(self)
        self.hide()
        self._caption=None

    def caption(self):
        # Cache just the ink area, never a second full-size video surface.
        dpr=self.devicePixelRatioF()
        key=(self.width(),self.height(),dpr)
        if self._caption is not None and self._caption[0]==key:return self._caption[1]
        size=max(8,min(96,round(min(self.width()*.078,self.height()*.155))))
        rows=[]
        for text,px,tracking,alpha in (('SOUND ONLY',size,106,105),
                                       ('纯音频',max(7,round(size*.62)),130,128)):
            font=QFont('Microsoft YaHei UI' if text=='纯音频' else 'Segoe UI')
            font.setWeight(QFont.Weight.DemiBold)
            font.setPixelSize(px)
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing,tracking)
            bounds=QFontMetricsF(font).tightBoundingRect(text)
            rows.append((text,font,bounds,alpha))
        gap=max(3,round(size*.46))
        width=math.ceil(max(row[2].width() for row in rows))+8
        height=math.ceil(sum(row[2].height() for row in rows))+gap+8
        pix=QPixmap(math.ceil(width*dpr),math.ceil(height*dpr))
        pix.setDevicePixelRatio(dpr);pix.fill(Qt.black)
        p=QPainter(pix);p.setRenderHint(QPainter.TextAntialiasing)
        y=4
        for text,font,bounds,alpha in rows:
            p.setFont(font);p.setPen(QColor(205,211,220,alpha))
            p.drawText(round(width/2-bounds.center().x()),round(y-bounds.top()),text)
            y+=bounds.height()+gap
        p.end()
        self._caption=(key,pix)
        return pix

    def paintEvent(self,event):
        p=QPainter(self)
        p.fillRect(event.rect(),Qt.black)
        if self.width()>=96 and self.height()>=48:
            pix=self.caption()
            size=pix.deviceIndependentSize()
            p.drawPixmap(round((self.width()-size.width())/2),round((self.height()-size.height())/2),pix)
        p.end()


class ReplayComments:
    """Use the same add_event entry point as TileReplayView.update_position."""
    def __init__(self,tile,events,begin):
        self.overlay=tile.video_danmaku
        self.events=events
        self.index=0
        self.begin=begin
        layer=self.overlay
        self.original=layer.add_event
        self.active=layer.active
        self.paused=layer.paused
        self.local=vars(layer).get('add_event')
        # Live messages keep arriving on this tile during an audio-only seek.
        self.ignore=lambda *_args,**_kwargs:None
        layer.add_event=self.ignore
        layer.clear_comments()
        layer.set_active(True)
        layer.set_paused(False)
        if hasattr(tile,'raise_overlays'):tile.raise_overlays()
        else:layer.raise_()

    def advance(self,ms):
        now=self.begin+ms/1000
        if not isValid(self.overlay):return
        while self.index<len(self.events) and self.events[self.index][0]<=now:
            stamp,event=self.events[self.index]
            self.index+=1
            if now-stamp<1.5:self.original(event)

    def pause(self,paused):
        if isValid(self.overlay):self.overlay.set_paused(paused)

    def close(self):
        layer=self.overlay
        if not isValid(layer):return
        if layer.add_event is self.ignore:
            if self.local is None:del layer.add_event
            else:layer.add_event=self.local
        layer.clear_comments()
        layer.set_active(self.active)
        layer.set_paused(self.paused)
        self.events=[]


class SpatialAudio(QObject):
    """One local-only libmpv endpoint while playing the green timeline segment."""
    positionChanged=Signal(int)
    playbackStateChanged=Signal(object)
    ended=Signal(bool)
    clock=Signal(int)
    state='connecting'
    audio_channel=0
    silent=False
    _released=False

    def __init__(self,track,spatial):
        super().__init__(track)
        self.tile=track.view.tile
        self.spatial=spatial
        self.player=None
        self.ms=0
        self.paused=True
        self.level=None
        self.muted=None
        self.clock.connect(self.advance,Qt.QueuedConnection)
        # A room replacement can destroy the entire slider before the next
        # sync_tracks pass. The libmpv handle is not a QObject child.
        self.destroyed.connect(lambda *_: self.stop())

    def prepare(self,data):
        import mpv
        # Open media paused, with the output muted until the tile's volume and
        # filter have been bound. No video output, stream URL or temporary file.
        self.player=mpv.MPV(config=False,vo='null',vid='no',audio_channels='stereo',
                            idle=True,pause=True,mute=True,input_default_bindings=False,
                            ytdl=False,load_scripts=False)
        @self.player.python_stream('replay.aac',size=len(data))
        def stream():
            for i in range(0,len(data),65536):yield data[i:i+65536]
        @self.player.property_observer('time-pos')
        def progress(_,value):
            if value is not None and not self._released:
                try:self.clock.emit(max(0,round(value*1000)))
                except RuntimeError:pass
        @self.player.event_callback('end-file')
        def complete(event):
            if not self._released:
                try:self.ended.emit(event.data.reason!=0)
                except RuntimeError:pass
        if not self.spatial.bind_audio(self.tile,self):raise RuntimeError('No spatial output')
        self.player.play(stream.stream_uri)

    def advance(self,ms):
        if not self._released:
            self.ms=ms
            self.positionChanged.emit(ms)

    def position(self):return self.ms
    def volume(self):return self.level if self.level is not None else -1.
    def isMuted(self):return self.muted
    def setMuted(self,value):
        self.muted=value
        self.player.mute=value
    def setVolume(self,value):
        self.level=value
        # Match DD's linear amplitude slider on libmpv's cubic volume scale.
        self.player.volume=100*value**(1/3)
    def isPlaying(self):return not self.paused and not self._released
    def setPlaybackRate(self,rate):
        if not self._released:self.player.speed=rate
    def pause(self):
        from PySide6.QtMultimedia import QMediaPlayer
        self.player.pause=True
        self.paused=True
        self.playbackStateChanged.emit(QMediaPlayer.PausedState)
    def play(self):
        from PySide6.QtMultimedia import QMediaPlayer
        self.player.pause=False
        self.paused=False
        self.state='playing'
        self.playbackStateChanged.emit(QMediaPlayer.PlayingState)
    def stop(self):
        if self._released:return
        self._released=True
        native,self.player=self.player,None
        try:self.spatial.unbind_audio(self.tile,self)
        except (AttributeError,RuntimeError):pass
        if native is None:return
        try:native.mute=True
        except (RuntimeError,ValueError,AttributeError):pass
        # Termination may wait for an audio driver. Do not block DD's GUI.
        threading.Thread(target=native.terminate,daemon=True,name='ReplayAudioClose').start()


class Track(QWidget):
    def __init__(self, owner, rid, view):
        super().__init__(view.slider)
        self.owner, self.rid, self.view = owner, rid, view
        self.bar = view.slider
        self.sync = view._sync_slider
        self.original_seek = view.seek
        self.origin = None
        self.pieces = []
        self.player = self.output = self.buffer = None
        self.live = None
        self.switching=False
        self.live_comments = None
        self.screen=None
        self.note = self.new_note()
        self.set_light(False)
        if hasattr(owner,'bind_track_theme'):owner.bind_track_theme(self)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.bar.valueChanged.disconnect(view.seek)
        self.bar.valueChanged.connect(self.seek)
        view.latest.clicked.connect(self.stop_audio)
        self.speed_menu=getattr(view,'speed_menu',None)
        self.rate=None
        if self.speed_menu is not None:self.speed_menu.triggered.connect(self.sync_speed)
        self.bar.installEventFilter(self)
        view.tile.pause_button.installEventFilter(self)
        view._sync_slider = self.sync_slider
        self.old_tip = self.bar.toolTip()
        self.show()
        self.refresh()

    def new_note(self):
        note=QLabel(self.view.tile.video)
        note.setAlignment(Qt.AlignCenter)
        note.setAttribute(Qt.WA_TransparentForMouseEvents)
        note.hide()
        return note

    def sync_surface(self):
        video=self.view.tile.video
        if not isValid(video):return
        if not isValid(self.note) or self.note.parentWidget() is not video:
            if isValid(self.note):self.note.deleteLater()
            self.note=self.new_note()
            self.set_light(self.light)
        if self.screen is not None and (not isValid(self.screen) or self.screen.video is not video):
            if isValid(self.screen):
                self.screen.clear()
                self.screen.deleteLater()
            self.screen=None
            if self.player:
                self.screen=AudioScreen(video)
                self.screen.begin()
                if hasattr(self.view.tile,'raise_overlays'):self.view.tile.raise_overlays()

    def sync_speed(self,*_):
        # Both backends report media time. The comments and slider must not
        # multiply that clock by the speed again.
        rate=getattr(self.view,'_speed',1.)
        if self.player and self.rate!=rate:
            self.player.setPlaybackRate(rate)
            self.rate=rate

    def set_light(self,light):
        self.light=light
        bg,fg=('#e9fff0','#09552f') if light else ('#11191d','#77de98')
        if isValid(self.note):self.note.setStyleSheet(f'background:{bg};color:{fg};font-size:14px;border-radius:6px;padding:6px;')
        self.update()

    def eventFilter(self, obj, event):
        if obj is self.bar:
            if event.type()==QEvent.Resize:self.setGeometry(self.bar.rect())

        elif self.player and obj is self.view.tile.pause_button:
            if event.type()==QEvent.MouseButtonRelease and event.button()==Qt.LeftButton:
                if self.player.isPlaying():self.player.pause()
                else:self.player.play()
                return True
            if event.type()==QEvent.MouseButtonPress and event.button()==Qt.LeftButton:return True
        return False

    def refresh(self):
        self.sync_surface()
        snap=self.view.snapshot
        # The host's offsets may be non-zero after trimming the oldest clip.
        if snap.clips:
            first=snap.clips[0]
            self.origin=first.captured_until-first.duration-snap.offsets[0]
            self.boundary=snap.offsets[0]
        else:
            self.origin=time.time()
            self.boundary=0.
        self.pieces=[(p['start']-self.origin,min(self.boundary,p['end']-self.origin))
                     for p in self.owner.parts(self.rid)
                     if p['kind']=='audio' and p['start']<self.origin+self.boundary]
        self.setGeometry(self.bar.rect())
        tip='绿色为上墙前声音，蓝色为画面和声音。拖动同一滑块回放。' if self.pieces else self.old_tip
        if self.bar.toolTip()!=tip:self.bar.setToolTip(tip)
        self.update()

    def sync_slider(self, position):
        self.sync(position)
        if not isValid(self.bar) or self.origin is None:return
        if self.pieces or self.player:
            with QSignalBlocker(self.bar):
                if not self.bar.isSliderDown():
                    if self.pieces:
                        self.bar.setEnabled(True)
                        self.bar.setMinimum(math.floor(self.pieces[0][0]))
                    if self.player:
                        self.sync_speed()
                        current=self.begin+self.player.position()/1000
                        self.bar.setValue(round(current-self.origin))
                        self.volume()
                        self.view.latest.setEnabled(True)
                seconds=self.bar.maximum()-self.bar.minimum()
                self.view.scale.set_duration(seconds)
                if self.view.status.isVisible():
                    self.view.status.setText(('仅声音 ' if self.player else '已缓存 ')+f'{seconds//60:02d}:{seconds%60:02d}')
        signature=(self.bar.minimum(),self.bar.maximum(),self.bar.sliderPosition())
        if signature!=getattr(self,'signature',None):
            self.signature=signature
            self.update()

    def paintEvent(self,event):
        if not self.pieces or not self.bar.isEnabled():return
        low,high=self.bar.minimum(),self.bar.maximum()
        if high<=low:return
        painter=QPainter(self)
        length=self.bar.style().pixelMetric(QStyle.PM_SliderLength,None,self.bar)
        def x(value):
            return round(length/2+(self.width()-length)*(value-low)/(high-low))
        mid=self.height()//2
        def segment(a,b,color):
            a,b=max(low,a),min(high,b)
            if b>a:painter.fillRect(x(a),mid-3,x(b)-x(a),6,QColor(color))
        segment(low,self.boundary,'#b5bec9' if self.light else '#485059')
        for a,b in self.pieces:segment(a,b,'#118150' if self.light else '#63bc72')
        segment(self.boundary,high,'#2464c7' if self.light else '#5894e5')
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor("#263344") if self.light else Qt.NoPen)
        painter.setBrush(QColor('#ffffff'))
        painter.drawEllipse(x(self.bar.sliderPosition())-6,mid-6,12,12)
        painter.end()

    def seek(self, position):
        if self.origin is None or position>=self.boundary:
            with self.handoff():
                self.stop_audio()
                self.original_seek(position)
            return
        when=self.origin+position
        if self.pieces and position<self.pieces[0][0] and position==self.bar.minimum():
            when=self.origin+self.pieces[0][0]+.05
        self.play(when)

    def volume(self):
        tile=self.view.tile
        muted=bool(tile.muted)
        volume=max(0.,min(1.,float(tile.volume)/100))
        if self.output.isMuted()!=muted:self.output.setMuted(muted)
        if abs(self.output.volume()-volume)>.0001:self.output.setVolume(volume)

    @contextmanager
    def handoff(self):
        # Keep the live player muted across audio -> video -> audio. Otherwise
        # a brief piece of the current livestream can leak between the two.
        previous=self.switching
        self.switching=True
        try:yield
        finally:
            self.switching=previous
            if not previous and not self.player and getattr(self.owner,'mute_hook',None):
                history=self.view.in_history
                if callable(history):history=history()
                if not history:self.owner.wall._set_live_mute(self.rid,None)

    def play(self,when,spatial=True):
        with self.handoff():return self._play(when,spatial)

    def _play(self,when,spatial):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        self.stop_audio()
        piece=next((p for p in self.owner.parts(self.rid)
                    if p['kind']=='audio' and p['start']<=when<p['end']),None)
        if not piece:
            self.message('此处无声音缓存')
            return False
        history=self.view.in_history
        if callable(history):history=history()
        if history:
            # CE resets speed on return to live. Here we stay in replay.
            speed=getattr(self.view,'_speed',1.)
            self.view._return_to_live()
            if speed!=1 and hasattr(self.view,'_set_speed'):self.view._set_speed(speed)
        self.owner.stop_audio()
        self.begin,self.end=when,piece['end']
        data=self.owner.audio_bytes(piece,when) if 'chunks' in piece else None
        effect=getattr(self.owner.context.window,'_ddm_spatial_v1',None)
        player=None
        if (spatial and data and getattr(effect,'enabled',False) and callable(getattr(effect,'unbind_audio',None)) and
                not getattr(self.view.tile,'audio_channel',0) and callable(getattr(effect,'bind_audio',None))):
            endpoint=SpatialAudio(self,effect)
            try:
                endpoint.ended.connect(self.spatial_ended,Qt.QueuedConnection)
                endpoint.prepare(data)
                player=self.player=self.output=endpoint
            except Exception as error:
                endpoint.stop()
                endpoint.deleteLater()
                log=getattr(self.owner.context,'log',None)
                if log:log('纯声音空间定位不可用，使用默认回放 · '+type(error).__name__)
        if player is None:
            player=self.player=QMediaPlayer(self)
            self.output=QAudioOutput(player)
            player.setAudioOutput(self.output)
            player.mediaStatusChanged.connect(lambda status:self.finished(player) if status==QMediaPlayer.EndOfMedia else None)
            player.errorOccurred.connect(lambda *_:self.failed(player))
        self.volume()
        if not isinstance(player,SpatialAudio):
            if data is not None:
                self.buffer=QBuffer(player)
                self.buffer.setData(data)
                self.buffer.open(QIODevice.ReadOnly)
                player.setSourceDevice(self.buffer,QUrl('memory.aac'))
            else:
                item=self.owner.records[self.rid]
                player.setSource(QUrl.fromLocalFile(item['path']))
                player.setPosition(round((when-item['start'])*1000))
                player.positionChanged.connect(lambda pos:self.finished(player) if pos>=(self.end-item['start'])*1000 else None)
        if self.player is not player:return False
        self.live=self.owner.context.window.players.get(self.view.tile)
        if getattr(self.owner,'mute_hook',None):
            self.owner.wall._set_live_mute(self.rid,self.live)
        elif self.live:self.live.set_replay_muted(True)
        history=getattr(self.owner.context.window,'_ddm_history_v1',None)
        fetch=getattr(history,'replay_events',None)
        if fetch:comments=fetch(self.rid,when,self.end)
        else:
            legacy=getattr(history,'replay_comments',None)
            comments=[(t,dict(kind='danmaku',room_id=self.rid,text=text))
                      for t,text in (legacy(self.rid,when,self.end) if legacy else [])]
        self.sync_surface()
        if self.screen is None:self.screen=AudioScreen(self.view.tile.video)
        self.screen.begin()
        self.live_comments=ReplayComments(self.view.tile,comments,when)
        player.positionChanged.connect(self.live_comments.advance)
        player.playbackStateChanged.connect(lambda state:self.live_comments.pause(state==QMediaPlayer.PausedState)
                                            if self.player is player and self.live_comments else None)
        self.sync_speed()
        player.play()
        return self.player is player

    def spatial_ended(self,error):
        player=self.sender()
        if player is None or self.player is not player:return
        if error:self.play(self.begin+player.position()/1000,spatial=False)
        else:self.finished(player)

    def finished(self,player):
        if self.player is not player:return
        with self.handoff():self.continue_playback()

    def continue_playback(self):
        self.stop_audio()
        if self.owner.video_active(self.rid):
            # During placement CE may still be collecting its first clip. The
            # audio buffer may have grown while the original excerpt played.
            point=self.end+.05
            if self.owner.seek_video(self.rid,point):return
            if any(p['kind']=='audio' and p['start']<=point<p['end'] and p['end']-point>.1
                   for p in self.owner.parts(self.rid)):
                if self.play(point):return
        if hasattr(self.view,'_set_speed') and isValid(self.bar):self.view._set_speed(1)

    def message(self,text):
        self.sync_surface()
        if not isValid(self.note):return
        self.note.setText(text)
        self.note.adjustSize()
        self.note.show()
        self.note.raise_()
        QTimer.singleShot(1800,self.note,lambda:self.note.hide() if not self.player else None)

    def failed(self,player):
        if self.player is player:
            self.stop_audio()
            self.message('音频解码失败')

    def stop_audio(self,*_):
        player,self.player=self.player,None
        self.rate=None
        if self.screen is not None and isValid(self.screen):self.screen.clear()
        if self.live_comments:
            self.live_comments.close()
            self.live_comments=None
        if player and isValid(player):
            player.stop()
            player.deleteLater()
        if player and getattr(self.owner,'mute_hook',None):
            self.owner.wall._set_live_mute(self.rid,None)
        elif self.live and isValid(self.live):self.live.set_replay_muted(False)
        self.live=self.buffer=self.output=None
        if isValid(self.note):self.note.hide()

    def detach(self):
        self.stop_audio()
        if self.screen is not None and isValid(self.screen):self.screen.deleteLater()
        if isValid(self.note):self.note.deleteLater()
        if self.speed_menu is not None and isValid(self.speed_menu):
            self.speed_menu.triggered.disconnect(self.sync_speed)
        if not isValid(self.bar):return
        self.view._sync_slider=self.sync
        self.bar.removeEventFilter(self)
        if isValid(self.view.tile.pause_button):self.view.tile.pause_button.removeEventFilter(self)
        self.bar.setToolTip(self.old_tip)
        self.bar.valueChanged.disconnect(self.seek)
        self.bar.valueChanged.connect(self.original_seek)
        if isValid(self.view.latest):self.view.latest.clicked.disconnect(self.stop_audio)
        self.hide()
        self.deleteLater()
