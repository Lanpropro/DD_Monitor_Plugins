"""Prebuffer off-wall audio and extend CE's own replay controls."""
from ddm import plugins as api
from PySide6.QtCore import QTimer
from collections import deque
import importlib.util,threading,queue,time
from pathlib import Path
_theme_spec=importlib.util.spec_from_file_location(__name__+'_ui',Path(__file__).resolve().parent/'src'/'theme_ui.py')
ui=importlib.util.module_from_spec(_theme_spec)
_theme_spec.loader.exec_module(ui)
_check_spec=importlib.util.spec_from_file_location(__name__+'_conditions',Path(__file__).resolve().parent/'src'/'conditions.py')
checks=importlib.util.module_from_spec(_check_spec)
_check_spec.loader.exec_module(checks)
_spec=importlib.util.spec_from_file_location(__name__+'_core',Path(__file__).resolve().parent/'src'/'timeline_core.py')
core=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(core)
_spec=importlib.util.spec_from_file_location(__name__+'_capture',Path(__file__).resolve().parent/'src'/'capture.py')
capture=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(capture)
_spec=importlib.util.spec_from_file_location(__name__+'_track',Path(__file__).resolve().parent/'src'/'native_track.py')
native=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(native)
def existing_snapshot(host,rid):
    wall=getattr(host,'wall_replay',None)
    if wall is None or rid not in getattr(wall,'sources',{}):return None
    try:return wall._timeline(rid)
    except (AttributeError,RuntimeError,KeyError,ValueError,OSError):return None
class Plugin(api.Plugin):
    def on_load(self,context):
        self.context=context;self.records={};self.pending=None;self.mute_hook=None;self.wall=None;self.original=None;self.poll=None
        default=32 if context.setting('auto_audio',True) else 0
        try:self.limit=max(0,min(32,int(context.setting('channels',default))))
        except (TypeError,ValueError):self.limit=default
        self.enabled=self.limit>0
        self.pool=capture.Pool();self.results=queue.Queue();self.saving=False;self.handover={};self.tracks={}
        for item in context.setting('records',[]) or []:
            if not isinstance(item,dict):continue
            try:r=core.record(item['room'],item['path'],item['start'],item['end']-item['start'],item.get('name',''))
            except (KeyError,TypeError):continue
            core.put(self.records,r)
        if context.window is None:return
        try:self.last_limit=self.limit or max(1,min(32,int(context.setting('last_channels',32))))
        except (TypeError,ValueError):self.last_limit=32
        self.short_since=None
        self.reported_issue=''
        self.samples=deque([(time.monotonic(),0)],maxlen=6)
        context.window._ddm_audio_v1=self
        self.poll=QTimer(context.window);self.poll.setInterval(1000);self.poll.timeout.connect(self.tick);self.poll.start()
        if self.ready():self.attach()
    def attach(self):
        wall=getattr(self.context.window,'wall_replay',None)
        if wall is None or wall is self.wall or not callable(getattr(wall,"toggle_review",None)):return
        self.wall=wall;self.original=wall.toggle_review;wall.toggle_review=self.toggle_review
        mute=getattr(wall,'_set_live_mute',None)
        if callable(mute):
            def keep_muted(room_id,player):
                track=self.tracks.get(room_id)
                if (track and (track.player or track.switching) and
                        getattr(wall,'_reviews',{}).get(room_id) is track.view):
                    player=host.players.get(track.view.tile,player)
                return mute(room_id,player)
            host=self.context.window
            self.mute_hook=(mute,keep_muted)
            wall._set_live_mute=keep_muted
    def bind_track_theme(self,track):
        track.theme_watch=ui.Watch(track,self.context.window,track.set_light)
    def toggle_review(self,tile):
        result=self.original(tile)
        self.sync_tracks()
        return result
    @staticmethod
    def audio_bytes(piece,when):
        return b''.join(capture.excerpt(piece,when,piece['end']))
    def sync_tracks(self):
        reviews=getattr(self.wall,'_reviews',{})
        for rid,track in list(self.tracks.items()):
            if reviews.get(rid) is not track.view:
                self.tracks.pop(rid)
                track.detach()
        for rid,view in list(reviews.items()):
            if rid in self.tracks:self.tracks[rid].refresh()
            elif (self.available(rid) or rid in self.records) and hasattr(view,'_sync_slider'):
                try:self.tracks[rid]=native.Track(self,rid,view)
                except (TypeError,RuntimeError,AttributeError) as exc:
                    self.context.log('时间轴不兼容 '+str(exc)[:120])
    def ready(self):
        feed=getattr(self.context.window,'_ddm_offwall_v1',None)
        return callable(feed) and getattr(feed,'audio_controls',False)
    def configure(self,*_):
        feed=getattr(self.context.window,'_ddm_offwall_v1',None)
        if self.ready():feed.open_panel()
        else:self.notice('请安装或升级 VUP 雷达到 1.5.0，在墙外监控中设置声音预录。')
    def window_seconds(self):
        settings=getattr(self.context.window,'settings',{})
        try:
            value=settings.get('recording_replay_minutes')
            if value is not None:
                from ddm.wall_replay_settings import cache_minutes
                minutes=int(cache_minutes(value))
                if minutes>0:return 60*minutes
        except (ImportError,AttributeError,ValueError,TypeError,OverflowError):pass
        return capture.WINDOW
    def monitor_stats(self):
        now=time.time()
        with self.pool.lock:
            ring=self.pool.ring
            active=sum(bool(ring.rows.get(rid)) and ring.rows[rid][-1][1]>now-5 for rid in self.pool.jobs)
            first,latest=self.samples[0],self.samples[-1]
            speed=(latest[1]-first[1])/max(.001,latest[0]-first[0])
            return active,speed,ring.window,ring.size
    def capture_warning(self):
        if self.short_since is None or time.monotonic()-self.short_since<60:return ''
        with self.pool.lock:
            if self.pool.cooldown>time.time():return '音频请求处于冷却期，稍后自动重试'
            mixed=sum(r[1]=='MixedStream' for r in self.pool.retry.values())
            if mixed:return f'{mixed} 个候选房间未提供纯音频流，已跳过并等待重试'
        return '部分候选房间超过 60 秒未稳定写入音频，正在等待或重试'
    def check_conditions(self):
        reason=checks.replay_off(self.context.window) if self.enabled and self.ready() else ''
        if reason!=self.reported_issue:
            self.reported_issue=reason
            if reason:self.notice('声音预录仍可缓存和导出，无法自动回听。'+reason+'，或在 VUP 雷达暂停预录。')
    def on_event(self,event,payload):
        if event=='settings.changed' and self.poll:self.check_conditions()
        if self.poll and event in ('stream.resolved','tile.playing'):
            tile=payload.get('tile')
            rid=str((getattr(tile,'room',None) or {}).get('room_id') or '')
            track=self.tracks.get(rid)
            if track and self.mute_hook and track.player and track.view.tile is tile:
                # The live core may be created after off-wall replay has begun.
                if self.wall._reviews.get(rid) is track.view:
                    self.wall._set_live_mute(rid,self.context.window.players.get(tile))
                    track.sync_surface()
            pending=self.pending
            if pending and pending[0]==rid:
                # Let the host finish installing the tile before entering replay.
                QTimer.singleShot(0,self.poll,lambda:self.resume_ready(pending))
    def resume_ready(self,pending):
        if self.pending is pending and self.poll and self.ready() and not getattr(self.context.window,'_closing',False):
            self.resume_marker()
    def set_channels(self,count):
        self.limit=max(0,min(32,int(count)))
        self.enabled=self.limit>0
        if self.limit:self.last_limit=self.limit
        self.context.set_setting('last_channels',self.last_limit)
        self.context.set_setting('channels',self.limit)
        feed=getattr(self.context.window,'_ddm_offwall_v1',None)
        if self.enabled and hasattr(feed,'start_if_needed'):feed.start_if_needed()
        self.tick()

    def show_panel(self,rid=None):
        # Compatibility with High Energy 1.2.0 which called this before export.
        if not isinstance(rid,str):self.configure()

    def candidates(self):
        if not self.ready():return []
        feed=getattr(self.context.window,'_ddm_offwall_v1',None)
        try:
            if hasattr(feed,'plan'):return feed.plan('audio')
            return feed()[:self.limit] if callable(feed) else []
        except (AttributeError,TypeError,ValueError,RuntimeError,KeyError):return []
    def tick(self):
        host=self.context.window
        feed=getattr(host,'_ddm_offwall_v1',None)
        now=time.monotonic()
        self.check_conditions()
        window=self.window_seconds()
        with self.pool.lock:
            self.pool.ring.window=window
            if now-self.samples[-1][0]>=.8:self.samples.append((now,self.pool.received))
        if self.saving and not self.results.empty():
            self.saving=False
            self.notice(self.results.get())
        if not self.ready():
            self.pool.sync([])
            self.short_since=None
            self.handover.clear()
            self.pending=None
            if self.tracks:self.sync_tracks()
            return
        self.attach()
        self.sync_tracks()
        if self.pending and not getattr(host,'_closing',False):self.resume_marker()
        active=self.enabled and not getattr(host,'_closing',False)
        rows=self.candidates() if active else []
        # Hold an existing input briefly until the first complete native segment.
        # Handover consumes an existing slot, never a 33rd stream.
        feed=getattr(host,'_ddm_offwall_v1',None)
        selected={r['room'] for r in rows}
        now=time.monotonic()
        with self.pool.lock:running=set(self.pool.jobs)
        for rid in set(self.handover)-running:self.handover.pop(rid)
        keep=[]
        if active and callable(feed) and hasattr(host,'_tile_of'):
            for rid in running-selected:
                tile=host._tile_of(rid)
                if tile is None or not (tile.room or {}).get('live'):continue
                if now>=self.handover.setdefault(rid,now+15):continue
                snap=existing_snapshot(host,rid)
                if snap and any(c.captured_until>time.time()-5 for c in snap.clips):continue
                keep.append(dict(room=rid,name=self.pool.names.get(rid,rid)))
        for rid in selected:self.handover.pop(rid,None)
        wanted=(keep+rows)[:self.limit]
        self.pool.sync(wanted)
        if wanted and self.monitor_stats()[0]<len(wanted):
            if self.short_since is None:self.short_since=now
        else:self.short_since=None
    def notice(self,message):
        notify=getattr(self.context,'notify',None)
        if notify:notify(message,kind='info')
        else:self.context.log(message)
    def available(self,rid):
        with self.pool.lock:
            q=self.pool.ring.rows.get(rid)
            return bool(q and q[-1][1]>time.time()-self.pool.ring.window)
    def recent(self,rid):
        with self.pool.lock:
            q=self.pool.ring.rows.get(rid)
            return bool(q and q[-1][1]>time.time()-5)
    def parts(self,rid):
        with self.pool.lock:spans=self.pool.ring.spans(rid,time.time())
        return core.combine(self.records.get(rid),existing_snapshot(self.context.window,rid),spans)
    def export(self,folder,rid,start,end):
        if self.saving:self.notice('正在保存，请稍候。');return
        parts=self.parts(rid)
        local=self.records.get(rid,{}).get('path')
        self.saving=True
        def run():
            try:message='已保存至 '+capture.save(folder,parts,start,end,local)
            except Exception as exc:message='导出未完成，缓存可能已过期或编码器不可用 · '+type(exc).__name__
            self.results.put(message)
        threading.Thread(target=run,daemon=True).start()
    def marker(self,rid,when):
        host=self.context.window
        reason=checks.replay_problem(host,rid)
        if reason:return False,reason
        if core.anchor(self.parts(rid),when) is None:return False,'爆点没有对应缓存。'
        tile=host._tile_of(rid)
        if not tile:
            place=getattr(host,'_place_live_notice_rooms',None)
            if not callable(place):return False,'当前版本无法上墙。'
            row=next((r for r in self.candidates() if r['room']==rid),None)
            name=row['name'] if row else self.pool.names.get(rid,rid)
            room=dict(room_id=rid,uname=name,title='',live=True,platform='bilibili')
            self.pending=None
            place([room])
        self.pending=(rid,when,time.monotonic()+60)
        self.resume_marker()
        return True,'已请求原生回看，墙满时请选择替换位置。'

    def resume_marker(self):
        host=self.context.window
        rid,when,deadline=self.pending
        reason=checks.replay_problem(host,rid)
        if reason:
            self.pending=None;self.notice(reason);return
        tile=host._tile_of(rid)
        if not tile:
            placement=getattr(host,'room_placement',None)
            replacement=getattr(placement,'replacement',None)
            pending=getattr(replacement,'replacement_rooms',None)
            if pending is not None and not any(str(r.get('room_id'))==rid for r in pending):
                self.pending=None
                return
        if time.monotonic()>=deadline:
            self.pending=None
            if tile is None:self.notice('等待上墙超时，请重新选择爆点。')
            else:
                limit=checks.max_tiles(host)
                note=checks.follow_block(host) or (f'检查即时回放上限（{limit} 格）及房间回放开关' if limit else '请检查该直播格的即时回放开关和缓存状态')
                self.notice('直播格尚未建立回放源。'+note)
            return
        if tile is None:return
        if not self.wall or rid not in self.wall.sources:
            self.pending=(rid,when,min(deadline,time.monotonic()+20))
            return
        parts=self.parts(rid)
        point=core.anchor(parts,when)
        self.pending=None
        if point is None:
            self.notice('等待上墙期间爆点缓存已过期。')
            return
        if not self.video_active(rid):self.toggle_review(tile)
        else:self.sync_tracks()
        track=self.tracks.get(rid)
        if core.target(parts,point)[0]=='audio':
            ok=track is not None and track.play(point)
        else:ok=self.seek_video(rid,point)
        if not ok:self.notice('未能定位爆点，请检查原生回放时间轴。')

    def stop_audio(self):
        self.pending=None
        for track in list(self.tracks.values()):
            if track.player:track.stop_audio()
    def seek_video(self,rid,when):
        wall=getattr(self.context.window,'wall_replay',None)
        if wall is None:return False
        tile=self.context.window._tile_of(rid);snap=existing_snapshot(self.context.window,rid)
        part=core.target(core.segments(None,snap),when)
        if tile is None or part is None or part[0]!='video':return False
        view=wall._reviews.get(rid)
        if view is None:
            if self.original is None:return False
            self.original(tile);view=wall._reviews.get(rid)
        if view is None:return False
        part=core.target(core.segments(None,view.snapshot),when)
        if part is None:return False
        track=self.tracks.get(rid)
        if track:
            with track.handoff():
                track.stop_audio()
                view.seek(int(part[1]))
        else:view.seek(int(part[1]))
        return True
    def video_active(self,rid):
        return rid in getattr(getattr(self.context.window,'wall_replay',None),'_reviews',{})
    def on_unload(self):
        self.stop_audio()
        if self.poll:self.poll.stop();self.poll.deleteLater()
        if getattr(self.context.window,'_ddm_audio_v1',None) is self:del self.context.window._ddm_audio_v1
        for track in list(self.tracks.values()):track.detach()
        self.tracks.clear()
        self.pool.sync([])
        with self.pool.lock:self.pool.ring=capture.Ring()
        if self.mute_hook and self.wall._set_live_mute is self.mute_hook[1]:self.wall._set_live_mute=self.mute_hook[0]
        if self.wall and self.original and self.wall.toggle_review==self.toggle_review:self.wall.toggle_review=self.original
plugin=Plugin()
