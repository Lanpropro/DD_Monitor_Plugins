from collections import deque
import time
WINDOW=180
LIMIT=30
def key(event):
    return (str(event.get('room_id') or ''),str(event.get('uid') or event.get('user_id') or event.get('author_id') or ''),str(event.get('uname') or ''),str(event.get('text') or ''),str(event.get('kind') or 'danmaku'))
def overlap_prefix(history,existing):
    """Existing first messages may overlap the cached tail after a timer race.
    Return only the missing prefix. Never guess if there is no proven overlap.
    """
    if not existing:return list(history)
    hs=[key(x) for x in history];es=[key(x) for x in existing]
    for n in range(min(len(hs),len(es)),0,-1):
        if hs[-n:]==es[:n]:return list(history[:-n])
    return []
class History:
    def __init__(self):self.rooms={};self.timeline=deque(maxlen=16000);self.next_prune=0
    def prune(self,now=None):
        now=time.monotonic() if now is None else now
        while self.timeline and now-self.timeline[0][0]>WINDOW:self.timeline.popleft()
        for rid,q in list(self.rooms.items()):
            while q and now-q[0][0]>WINDOW:q.popleft()
            if not q:self.rooms.pop(rid,None)
    def add(self,rid,event,now=None):
        now=time.monotonic() if now is None else now
        rid=str(rid or '')
        if not rid or not isinstance(event,dict) or (event.get('kind') or 'danmaku')!='danmaku':return
        if event.get('history'):return
        text=event.get('text')
        if not isinstance(text,str) or not text.strip():return
        if now>=self.next_prune:
            self.prune(now)
            self.next_prune=now+1
        q=self.rooms.setdefault(rid,deque(maxlen=LIMIT))
        while q and now-q[0][0]>WINDOW:q.popleft()
        # Retain only displayed text and fields needed for the existing user,
        # room and level filters; no raw packets, account tokens or disk writes.
        copy={'kind':'danmaku','room_id':rid,'text':text[:4096]}
        for k in ('uid','user_id','author_id','platform','uname','color','message_id','common_message_id','timestamp','bili_room_id','bili_anchor_uid','bili_glory_level'):
            v=event.get(k)
            if isinstance(v,(str,int,float,bool)):copy[k]=v[:256] if isinstance(v,str) else v
        medal=event.get('bili_fan_medal')
        if isinstance(medal,dict):
            copy['bili_fan_medal']={k:v for k,v in medal.items() if k in ('worn','owner_uid','room_id','level') and isinstance(v,(str,int,bool))}
        mid=copy.get('message_id') or copy.get('common_message_id')
        if mid and any((e.get('message_id') or e.get('common_message_id'))==mid and key(e)==key(copy) for _,e in q):return
        q.append((now,copy))
        self.timeline.append((now,copy))
    def get(self,rid,now=None):
        now=time.monotonic() if now is None else now
        return [dict(event) for t,event in self.rooms.get(str(rid),()) if now-t<=WINDOW]
    def clear(self):self.rooms.clear();self.timeline.clear()
