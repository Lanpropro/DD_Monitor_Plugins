"""Local, bounded chat burst detector; no network or disk access."""
from collections import Counter,deque
import math,re,time,unicodedata

MAX_ROOMS=256
MAX_TEXT=240
CONTEXT_SECONDS=60
EVENT_TTL=600
BASE_WINDOW=30
MAX_EVENTS=100

REACTIONS={
 '惊讶':('？？','??','???','卧槽','我去','什么情况','怎么回事','震惊','离谱','omg','what','wtf','えっ','まじ'),
 '笑声':('哈哈','笑死','绷不住','草','www','lol','lmao','kekw','lmaoo','笑'),
 '喝彩':('666','牛逼','好强','太强','漂亮','神了','nice','pog','clap','すごい','888'),
 '紧张':('完了','寄了','救命','别死','危险','啊啊','nooo','rip','やばい'),
 '感动':('泪目','哭了','感动','舍不得','泣','tears'),
}
TOPICS={
 '游戏战况':('boss','通关','过了','团灭','翻车','击杀','血量','残血','打死','装备','大招','操作','秒了','输了','赢了','最后一关','胜利','复活'),
 '抽卡/开箱':('出货','十连','单抽','金光','抽卡','保底','歪了','爆率','开箱','出了'),
 '节目/表演':('唱歌','高音','跑调','合唱','舞蹈','歌曲','声音','演出'),
 '技术/直播状况':('掉线','黑屏','卡了','声音没了','麦克风','断流','没声音','延迟','画面'),
 '告别/情绪':('毕业','再见','告别','回忆','舍不得','泪目','感动'),
 '公告/信息':('官宣','公告','公布','通知','新衣服','新皮','新模型','新游戏','联动'),
}
URL=r'https?://\S+|www\.\S+'
EMAIL=r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b'
MENTION=r'@[\w\u4e00-\u9fff-]{1,35}'
NUMBER=r'(?<!\d)\d{7,}(?!\d)'
SPACE=r'\s+'

def clean(text):
    if not isinstance(text,str):return ''
    t=unicodedata.normalize('NFKC',text[:512]).strip()
    t = re.sub(EMAIL, '[邮箱]', t)
    t = re.sub(URL, '[链接]', t, flags=re.I)
    t = re.sub(MENTION, '[提及]', t)
    t=re.sub(NUMBER, lambda m:m[0][:8] if len(set(m[0]))==1 else '[数字]',t)
    t=''.join(c for c in t if c.isprintable() or c.isspace())
    return re.sub(SPACE, ' ',t).strip()[:140]

def reaction(text):
    a=text.casefold()
    return tuple(k for k,v in REACTIONS.items() if any(x in a for x in v))

def label_context(samples):
    # Only infer what chat is discussing, never claim actual streamer actions.
    if not samples:return '仅检测到弹幕数量变化，具体事件不明',[],[]
    count=Counter(samples)
    reactions=Counter()
    topics=Counter()
    for text,n in count.items():
        a=text.casefold()
        reactions.update({k:n for k in reaction(text)})
        topics.update({k:n for k,v in TOPICS.items() if any(word in a for word in v)})
    reaction_tags=[f'{k}×{v}' for k,v in reactions.most_common(3)]
    topic_tags=[f'{k}（{v}条提及）' for k,v in topics.most_common(2) if v>=2]
    if topic_tags:title='弹幕疑似讨论：'+'、'.join(topic_tags)+'；具体事件需要回看确认'
    elif reaction_tags:title='弹幕集中反应：'+'、'.join(reaction_tags)+'；具体事件不明'
    else:title='弹幕出现集中增长，未发现足够明确的主题'
    # Prefer recurring or informative distinct messages, no authors or user IDs.
    ranked=sorted(count,key=lambda x:(-min(5,count[x]),-min(len(x),35),x))
    examples=[(text,count[text]) for text in ranked[:6]]
    return title,reaction_tags,examples

class Room:
    def __init__(self,rid,now):
        self.rid=rid;self.connected=False;self.since=now;self.last_msg=0.
        self.buckets={};self.samples=deque(maxlen=MAX_TEXT);self.dedup=deque(maxlen=512);self.dedup_keys=set()
        self.last_alert=-1e9;self.burst=False;self.quiet_since=None;self.name=rid;self.status='未连接'
        self.recent_counts=deque(maxlen=12)
    def reset(self,now):
        self.buckets.clear();self.samples.clear();self.dedup.clear();self.dedup_keys.clear()
        self.since=now;self.burst=False;self.quiet_since=None;self.last_msg=0
    def set_connected(self,yes,now,status=''):
        if yes!=self.connected:
            self.reset(now);self.connected=yes
        if status:self.status=status
    def ingest(self,raw,now,msg_key=None):
        if not self.connected:self.set_connected(True,now,'已接收弹幕')
        text=clean(raw)
        if not text:return
        if msg_key is not None:
            if msg_key in self.dedup_keys:return
            if len(self.dedup)==self.dedup.maxlen:self.dedup_keys.discard(self.dedup[0])
            self.dedup.append(msg_key);self.dedup_keys.add(msg_key)
        self.last_msg=now
        second=int(now)
        b=self.buckets.setdefault(second,[0,0]);b[0]+=1;b[1]+=bool(reaction(text))
        self.samples.append((now,text))
    def trim(self,now):
        for sec in list(self.buckets):
            if sec<int(now)-360 or sec>now+5:del self.buckets[sec]
        while self.samples and self.samples[0][0]<now-CONTEXT_SECONDS:self.samples.popleft()
    def metric(self,now,ratio_threshold,absolute_threshold,min_count):
        self.trim(now)
        age=max(0,now-self.since)
        windows=min(8,max(0,int((age-30)//30)))
        current=0;reactions=0;previous=[0]*windows;bars=[0]*6
        for sec,(count,react) in self.buckets.items():
            delta=now-sec
            if not 0<=delta<30*(windows+1):continue
            if delta<30:
                current+=count;reactions+=react;bars[5-int(delta//5)]+=count
            else:previous[int(delta//30)-1]+=count
        # Exclude the current detection window from baseline; learn only complete preceding windows.
        baseline=0.
        if previous:
            baseline=float(previous[-1])
            for count in reversed(previous[:-1]):baseline=.25*count+.75*baseline
        ratio=current/max(2.,baseline)
        enough=windows>=2 and age>=90
        # Don't mistake startup chat backlog, a quiet room, or sustained normal traffic for a highlight.
        spike=self.connected and enough and current>=min_count and (
            (enough and ratio>=ratio_threshold and current-baseline>=min_count-2) or
            (current>=absolute_threshold and ratio>=1.5))
        if not self.connected:score=0
        elif not enough:score=0
        else:
            intensity=min(1.,max(0.,(ratio-1)/max(1.,ratio_threshold-1)))
            volume=min(1.,current/max(1,absolute_threshold))
            reaction_share=reactions/current if current else 0.
            score=round(100*(.7*intensity+.2*volume+.1*min(1.,reaction_share*2)))
            if not spike:score=min(59,score)
        return {'room':self.rid,'name':self.name,'connected':self.connected,'status':self.status,
                'count':current,'baseline':round(baseline,1) if enough else None,'ratio':round(ratio,1) if enough else None,
                'score':score,'spike':spike,'age':age,'bars':bars,'last_msg':self.last_msg}

class Engine:
    def __init__(self):
        self.rooms={};self.events=deque(maxlen=MAX_EVENTS);self.ratio=3.;self.absolute=50;self.min_count=8
        self.last_tick=0.;self.metrics=[]
    def room(self,rid,now):
        if not rid:return None
        if rid not in self.rooms:
            if len(self.rooms)>=MAX_ROOMS:
                old=next((r for r in self.rooms.values() if not r.connected),None)
                if old is None:return None
                del self.rooms[old.rid]
            self.rooms[rid]=Room(rid,now)
        return self.rooms[rid]
    def sync(self,states,now):
        # Only the host's existing clients are observed. Absence means no measurement.
        for rid,(name,connected,status) in states.items():
            r=self.room(rid,now)
            if not r:continue
            r.name=name or rid
            r.set_connected(bool(connected),now,status)
        for rid,r in list(self.rooms.items()):
            if rid not in states and r.connected:r.set_connected(False,now,'未监听')
            if not r.connected and now-r.since>EVENT_TTL:del self.rooms[rid]
    def ingest(self,rid,message,now=None):
        now=time.time() if now is None else now
        if not isinstance(message,dict) or (message.get('kind') or 'danmaku')!='danmaku' or message.get('self_sent'):return
        raw=message.get('text')
        if not isinstance(raw,str) or not raw.strip():return
        r=self.room(str(rid),now)
        if r:
            mid=message.get('message_id') or message.get('common_message_id')
            r.ingest(raw,now,hash(str(mid)) if mid else None)
    def tick(self,now=None):
        now=time.time() if now is None else now
        if now<self.last_tick:
            for r in self.rooms.values():r.reset(now)
            self.events.clear()
        self.last_tick=now
        while self.events and now-self.events[0]['time']>EVENT_TTL:self.events.popleft()
        new=[];metrics=[]
        for r in self.rooms.values():
            m=r.metric(now,self.ratio,self.absolute,self.min_count)
            metrics.append(m)
            if m['spike']:
                r.quiet_since=None
                if not r.burst and now-r.last_alert>=90:
                    title,tags,examples=label_context([t for _,t in r.samples])
                    event=dict(m,time=now,summary=title,reactions=tags,examples=examples)
                    self.events.append(event);new.append(event);r.last_alert=now;r.burst=True
            elif r.burst:
                if r.quiet_since is None:r.quiet_since=now
                elif now-r.quiet_since>=15:r.burst=False;r.quiet_since=None
        self.metrics=sorted(metrics,key=lambda m:(not m['connected'],-m['score'],-m['count'],m['room']))
        return new
    def clear(self):
        self.rooms.clear();self.events.clear();self.metrics=[]
