"""Geometry and playback filters only; no stream access or recording."""
LABEL='ddm_wall_spatial'
# Shared KEMAR diffuse-field correction: identical EQ on both ears retains ILD/ITD.
HRTF_EQ=",firequalizer=delay=0.025:accuracy=5:zero_phase=1:gain_entry='entry(0,24.0);entry(31,24.0);entry(45,24.0);entry(63,23.0);entry(90,16.0);entry(125,11.8);entry(180,10.8);entry(250,10.9);entry(355,11.0);entry(500,10.5);entry(710,8.0);entry(1000,6.4);entry(1250,3.7);entry(1600,-1.8);entry(2000,-8.0);entry(2500,-8.9);entry(3150,-6.4);entry(4000,-4.3);entry(5000,-0.8);entry(6300,2.4);entry(8000,2.7);entry(10000,6.8);entry(12500,11.4);entry(16000,16.9);entry(20000,24.0);entry(22050,24.0)',alimiter=limit=0.95:level=false:latency=true"
def clamp(x,lo,hi):return min(hi,max(lo,x))
def positions(rects):
    centers={key:(x+w/2,y+h/2) for key,(x,y,w,h) in rects.items() if w>0 and h>0}
    if not centers:return {}
    xl=min(x for x,y in centers.values()); xr=max(x for x,y in centers.values())
    yt=min(y for x,y in centers.values()); yb=max(y for x,y in centers.values())
    return {key:(0 if xr-xl<1 else clamp(2*(x-xl)/(xr-xl)-1,-1,1),
                 0 if yb-yt<1 else clamp(1-2*(y-yt)/(yb-yt),-1,1)) for key,(x,y) in centers.items()}
def angles(x,y,strength):
    k=clamp(strength/100,0,1)
    return round(-55*x*k/5)*5,round(35*y*k/5)*5
def filter_spec(mode,x,y,strength,sofa,gain_db=0,normalized=False):
    k=clamp(strength/100,0,1)
    gain=clamp(float(gain_db),-12,12)
    f=''
    if k>0 and mode=='hrtf':
        a,e=angles(x,y,strength)
        path=str(sofa).replace('\\','/').replace(':','\\:')
        f=(f"aformat=channel_layouts=stereo,sofalizer=sofa='{path}':type=freq:gain=-3:"
           f"speakers=FL {a+6} {e}|FR {a-6} {e}")+HRTF_EQ
    elif k>0:
        s=round(clamp(x*k,-1,1),2)
        if abs(s)<.005:pass
        elif s<0:
            q=-s; f=f"pan=stereo|c0={1-.5*q:.4f}*c0+{.5*q:.4f}*c1|c1={1-q:.4f}*c1"
        else:
            q=s; f=f"pan=stereo|c0={1-q:.4f}*c0|c1={.5*q:.4f}*c0+{1-.5*q:.4f}*c1"
    if normalized:
        # The host measures both ears together and limits after its gain stage.
        f=f.removesuffix(',alimiter=limit=0.95:level=false:latency=true')
    elif gain:
        limiter='alimiter=limit=0.95:level=false:latency=true'
        if f.endswith(','+limiter):f=f[:-(len(limiter)+1)]
        f+=(',' if f else '')+f'volume={gain:.1f}dB,'+limiter
    if not f:return None
    return '@'+LABEL+':lavfi=['+f+']'
def has_label(value):
    if isinstance(value,(list,tuple)):
        return any(isinstance(v,dict) and str(v.get('label','')).lstrip('@')==LABEL or
                   isinstance(v,str) and ('@'+LABEL+':') in v for v in value)
    return ('@'+LABEL+':') in str(value)
