"""AAC-only RAM ring. All network and process reads run off the GUI thread."""
from collections import deque
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

WINDOW = 180
MAX_BYTES = 192 * 1024**2
FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
RATES = (96000,88200,64000,48000,44100,32000,24000,22050,16000,12000,11025,8000,7350)


def executable():
    bundled = Path(sys.executable).with_name('ffmpeg.exe')
    return str(bundled) if bundled.is_file() else shutil.which('ffmpeg')


class Ring:
    def __init__(self):
        self.window = WINDOW
        self.rows = {}
        self.size = 0

    def prune(self, now):
        for rid, q in list(self.rows.items()):
            while q and q[0][1]<=now-self.window:
                self.size -= len(q.popleft()[2])
            if not q:
                del self.rows[rid]
        while self.size>MAX_BYTES:
            rid = min(self.rows, key=lambda r:self.rows[r][0][1])
            q = self.rows[rid]
            self.size -= len(q.popleft()[2])
            if not q:
                del self.rows[rid]

    def add(self, rid, end, duration, data):
        self.rows.setdefault(rid,deque()).append((end-duration,end,data))
        self.size += len(data)
        if self.size>MAX_BYTES:
            self.prune(end)

    def spans(self, rid, now):
        spans = []
        for start,end,data in self.rows.get(rid,()):
            if end<=now-self.window:
                continue
            if not spans or abs(start-spans[-1]['end'])>.001:
                spans.append(dict(kind='audio',start=max(start,now-self.window),end=end,
                                  offset=max(0.,now-self.window-start),chunks=[]))
            spans[-1]['chunks'].append(data)
            spans[-1]['end'] = end
        return spans


class MixedStream(Exception):
    """The CDN ignored the audio-only request."""


def flv_blocks(stream,cancelled=lambda:False):
    """Read FLV tags in order. Discard video in bounded reads and wrap AAC-LC in ADTS."""
    def take(n):
        if cancelled():raise EOFError()
        data=stream.read(n)
        if len(data)!=n:raise EOFError()
        return data

    def skip(n):
        while n:
            size=min(n,65536)
            take(size)
            n-=size

    header=take(9)
    if header[:3]!=b'FLV':raise ValueError('FLV')
    if header[4]&1:raise MixedStream()
    offset=int.from_bytes(header[5:9],'big')
    if not 9<=offset<=65536:raise ValueError('header')
    skip(offset-9+4)
    config=None
    chunk=bytearray()
    seconds=0.
    while True:
        tag=take(11)
        size=int.from_bytes(tag[1:4],'big')
        if tag[0]==9:raise MixedStream()
        if size>65536:raise ValueError('metadata')
        if tag[0]!=8:
            skip(size+4)
            continue
        if size<3 or size>8193:raise ValueError('audio tag')
        payload=take(size)
        skip(4)
        if payload[0]>>4!=10:raise ValueError('not AAC')
        if payload[1]==0:
            if size<4:raise ValueError('ASC')
            profile=(payload[2]>>3)-1
            rate=((payload[2]&7)<<1)|(payload[3]>>7)
            channels=(payload[3]>>3)&15
            if not (0<=profile<=3 and rate<len(RATES) and 1<=channels<=7):
                raise ValueError('unsupported AAC')
            config=(profile,rate,channels)
        elif config and payload[1]==1:
            profile,rate,channels=config
            length=size+5
            if length>8191:raise ValueError('frame')
            chunk.extend((255,241,(profile<<6)|(rate<<2)|(channels>>2),
                          ((channels&3)<<6)|(length>>11),(length>>3)&255,
                          ((length&7)<<5)|31,252))
            chunk.extend(payload[2:])
            seconds+=1024/RATES[rate]
            if seconds>=.5:
                yield seconds,bytes(chunk)
                seconds=0.
                chunk.clear()


def resolve(rid, cancelled):
    from ddm.bili_request_policy import request_json
    import requests
    headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
             'Referer':'https://live.bilibili.com/'}
    params=dict(room_id=rid,protocol='0,1',format='0,1,2',codec='0,1',qn=80,
                platform='web',ptype=8,only_audio=1)
    response=request_json('streams',requests.get,
        'https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo',
        params=params,headers=headers,timeout=8)
    if response.get('code')!=0:raise ValueError('play info')
    data=response.get('data') or {}
    play=(data.get('playurl_info') or {}).get('playurl') or {}
    for stream in play.get('stream',[]):
        if stream.get('protocol_name')!='http_stream':continue
        for fmt in stream.get('format',[]):
            if fmt.get('format_name')!='flv':continue
            for codec in fmt.get('codec',[]):
                for info in codec.get('url_info',[]):
                    if info['host'].startswith('https://'):
                        return info['host']+codec['base_url']+info['extra'],headers
    raise MixedStream()


class Pool:
    def __init__(self, resolver=resolve):
        self.resolve = resolver
        self.lock = threading.RLock()
        self.ring = Ring()
        self.jobs = {}
        self.retry = {}
        self.names = {}
        self.slots = threading.BoundedSemaphore(32)
        self.lookups = threading.BoundedSemaphore(3)
        self.next_start = 0.
        self.cooldown = 0.
        self.received = 0

    def sync(self, rows):
        now = time.time()
        wanted = {r['room']:r['name'] for r in rows[:32]}
        with self.lock:
            self.ring.prune(now)
            self.names.update(wanted)
            self.names = {k:v for k,v in self.names.items() if k in wanted or k in self.ring.rows}
            for rid,job in list(self.jobs.items()):
                if rid not in wanted or now-job['last']>35:
                    self.jobs.pop(rid)
                    job['cancel'].set()
                    if rid in wanted:self.retry[rid]=(now+30,'超时',30)
            self.retry = {k:v for k,v in self.retry.items() if k in wanted}
            if now<max(self.next_start,self.cooldown):
                return
            for rid in wanted:
                if rid in self.jobs or self.retry.get(rid,(0,))[0]>now:
                    continue
                if not self.slots.acquire(False):
                    break
                job = dict(cancel=threading.Event(),last=now,state='取流中')
                self.jobs[rid]=job
                self.next_start=now+.9
                threading.Thread(target=self.run,args=(rid,job),daemon=True).start()
                break

    def run(self,rid,job):
        error = '流已结束'
        cancelled = job['cancel'].is_set
        try:
            with self.lookups:
                if cancelled() or time.time()<self.cooldown:return
                url, headers = self.resolve(rid,cancelled)
            if cancelled():return
            if not url.startswith(('https://','http://')):raise ValueError('scheme')
            import requests
            with requests.get(url,headers=headers,stream=True,timeout=(6,10)) as response:
                if response.status_code in (412,429,503):
                    self.cooldown=time.time()+max(120,int(response.headers.get('Retry-After','0') or 0))
                response.raise_for_status()
                def counted():
                    previous=0
                    for block in flv_blocks(response.raw,cancelled):
                        pos=response.raw.tell()
                        with self.lock:self.received+=pos-previous
                        previous=pos
                        yield block
                self.consume(rid,job,counted())
        except Exception as exc:
            error = type(exc).__name__
            if error=='RequestPaused':self.cooldown=time.time()+120
        finally:
            with self.lock:
                if self.jobs.get(rid) is job:
                    self.jobs.pop(rid)
                    delay=min(120,self.retry.get(rid,(0,'',5))[2]*2)
                    if error=='MixedStream':delay=180
                    self.retry[rid]=(time.time()+delay,error,delay)
            self.slots.release()


    def consume(self,rid,job,stream):
        cancelled=job['cancel'].is_set
        end = None
        for duration,data in stream:
            now = time.time()
            with self.lock:
                if cancelled():return
                q = self.ring.rows.get(rid)
                if end is None or now-end-duration>2:
                    end = max(now-duration,q[-1][1] if q else 0.)
                end += duration
                # Bound startup bursts. Discard buffered lead instead of dating it in the future.
                if end>now+1:
                    end-=duration
                    continue
                self.ring.add(rid,end,duration,data)
                job.update(last=now,state='缓存中')
                self.retry.pop(rid,None)


def excerpt(part,start,end):
    # Trim compressed audio at AAC frame boundaries without decoding.
    lo = part['offset']+start-part['start']
    hi = lo+end-start
    clock = 0.
    for chunk in part['chunks']:
        pos = 0
        while pos<len(chunk):
            h = chunk[pos:pos+7]
            size = ((h[3]&3)<<11) | (h[4]<<3) | (h[5]>>5)
            if clock>=hi:return
            if clock>=lo-.0001:yield chunk[pos:pos+size]
            clock += 1024*((h[6]&3)+1)/RATES[(h[2]>>2)&15]
            pos += size


def save(folder,parts,start,end,local):
    """One file per continuous interval and media type. Keep gaps in the index."""
    import tempfile
    import json
    from urllib.parse import urlsplit
    base=Path(tempfile.mkdtemp(prefix=time.strftime('DD-%Y%m%d-%H%M%S-',time.localtime(start)),dir=folder))
    index=[]
    groups=[]
    for piece in parts:
        if piece['end']<=start or piece['start']>=end:continue
        if (groups and piece['kind']=='video' and groups[-1][-1]['kind']=='video'
                and abs(piece['start']-groups[-1][-1]['end'])<.05):
            groups[-1].append(piece)
        else:groups.append([piece])
    for group in groups:
        p=group[0]
        a,b=max(start,p['start']),min(end,group[-1]['end'])
        name=base/('%03d'%len(index))
        if 'chunks' in p:
            path=name.with_suffix('.aac')
            with path.open('wb') as dest:dest.writelines(excerpt(p,a,b))
        else:
            video=p['kind']=='video'
            path=name.with_suffix('.mkv' if video else '.m4a')
            cmd=[executable(),'-nostdin','-v','error','-protocol_whitelist','file']
            with tempfile.TemporaryDirectory(dir=base) as work:
                if video:
                    import requests
                    manifest=Path(work)/'clips.txt'
                    with manifest.open('w',encoding='ascii') as listing, requests.Session() as session:
                        session.trust_env=False
                        for number,clip in enumerate(group):
                            src=str(clip['path'])
                            tmp=Path(work)/f'{number}.ts'
                            if urlsplit(src).scheme=='http':
                                if urlsplit(src).hostname not in ('127.0.0.1','localhost','::1'):raise ValueError('source')
                                with session.get(src,stream=True,timeout=5,allow_redirects=False) as res:
                                    if res.status_code!=200:raise FileNotFoundError()
                                    with tmp.open('wb') as dest:shutil.copyfileobj(res.raw,dest)
                            elif Path(src).is_file():shutil.copyfile(src,tmp)
                            else:raise FileNotFoundError()
                            listing.write(f"file '{tmp.name}'\n")
                    cmd+=['-f','concat','-i',str(manifest)]
                else:
                    if not local or not Path(local).is_file():raise FileNotFoundError()
                    cmd+=['-i',str(local)]
                offset=a-p['start']+(0 if video else p['offset'])
                cmd+=['-ss',str(offset),'-t',str(b-a)]
                cmd+=['-c:v','libx264','-preset','veryfast','-threads','2'] if video else ['-vn']
                subprocess.run(cmd+['-c:a','aac',str(path)],capture_output=True,creationflags=FLAGS,timeout=300,check=True)
        if not path.stat().st_size:raise ValueError('empty')
        index.append(dict(file=path.name,start=a,end=b))
    if not index:raise ValueError('expired')
    (base/'clips.json').write_text(json.dumps(index,indent=2),encoding='utf8')
    return str(base)
