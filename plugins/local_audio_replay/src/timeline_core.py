"""Audio index and wall-cache timestamp mapping. No network or capture."""
import math
from pathlib import Path
LIMIT=32
EXTENSIONS={'.wav','.mp3','.aac','.m4a','.flac','.ogg','.opus','.wma','.mka'}
def local_audio_path(value):
    if not isinstance(value,str) or not value or '://' in value or value.startswith(('\\\\','//')):return None
    try:
        p=Path(value)
        if not p.is_absolute():return None
        p=p.resolve(strict=True)
        if str(p).startswith(('\\\\','//')) or p.suffix.lower() not in EXTENSIONS or not p.is_file():return None
        return p
    except (OSError,ValueError,RuntimeError):return None
def valid_room(value):
    if not isinstance(value,str):return False
    return 0<len(value)<=100 and all(c.isalnum() or c in ':_-.' for c in value)
def record(room,path,start,duration,name=''):
    p=local_audio_path(path)
    if not p or not valid_room(room):return None
    try:start=float(start);duration=float(duration)
    except (TypeError,ValueError):return None
    if not math.isfinite(start) or not math.isfinite(duration) or start<0 or not 0<duration<=86400:return None
    return dict(room=room,path=str(p),start=start,end=start+duration,name=str(name or room)[:100])
def put(records,item):
    if not item:return False
    rid=item['room']
    if rid not in records and len(records)>=LIMIT:return False
    records[rid]=item
    return True
def segments(record,snapshot):
    """Prefer native AV wherever it exists. Preserve actual holes, no reconstruction."""
    out=[]
    if snapshot is not None:
        for clip,offset in zip(snapshot.clips,snapshot.offsets):
            try:a=float(clip.captured_until)-float(clip.duration);b=float(clip.captured_until);o=float(offset)
            except (ValueError,TypeError,AttributeError):continue
            if math.isfinite(a) and math.isfinite(b) and math.isfinite(o) and b>a:out.append(dict(kind='video',start=a,end=b,offset=o,path=getattr(clip,'path','')))
    if record:
        a,b=record['start'],record['end']
        # Local audio is shown before the first retained video, not after it.
        if out:b=min(b,min(x['start'] for x in out))
        if b>a:out.append(dict(kind='audio',start=a,end=b,offset=0.))
    return sorted(out,key=lambda x:x['start'])
def target(parts,t):
    for part in parts:
        if part['start']<=t<part['end']:
            return part['kind'],part['offset']+t-part['start'],part['end']
    return None

def combine(record,snapshot,spans):
    parts=segments(None,snapshot)
    # Prefer CE, then live audio, then the user's file. Split around holes.
    for source in list(spans)+segments(record,snapshot):
        if 'chunks' in source:source=dict(source,automatic=True)
        remain=[source]
        for used in parts:
            next_parts=[]
            for piece in remain:
                a,b=piece['start'],piece['end']
                if b<=used['start'] or a>=used['end']:
                    next_parts.append(piece)
                    continue
                if a<used['start']:next_parts.append(dict(piece,end=used['start']))
                if b>used['end']:
                    next_parts.append(dict(piece,start=used['end'],offset=piece['offset']+used['end']-a))
            remain=next_parts
        parts.extend(remain)
    return sorted(parts,key=lambda p:p['start'])

def anchor(parts,when):
    # Only walk backwards through continuous media.
    start=None
    for p in reversed(parts):
        if start is None:
            if not p['start']<=when<p['end']:continue
        elif p['end']<start-.05:break
        start=p['start']
    return max(when-30,start) if start is not None else None
