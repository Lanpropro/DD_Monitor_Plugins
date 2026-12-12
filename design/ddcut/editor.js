(() => {
  const {state,icon,go,toast,modal,fmt,esc,queue} = window.DD;
  const rates = [.5, 1, 1.5, 2, 5];
  const labels = {video:'视频',audio:'音频',sticker:'贴纸',text:'文字',subtitle:'字幕'};
  const resolutions = {
    '16/9':['1280 × 720','1920 × 1080','3840 × 2160'],
    '9/16':['720 × 1280','1080 × 1920','2160 × 3840'],
    '1/1':['1080 × 1080','1920 × 1920'],
    '4/3':['960 × 720','1440 × 1080']
  };
  const captionStyles = ['白字暗底','白字描边','暖黄暗底'];
  const defaultKeys = {play:'Space',back:'J',forward:'L',split:'S',knife:'C',select:'V',track:'T',
    snap:'N',zoom_in:'=',zoom_out:'-',zoom_fit:'0',remove:'Delete',duplicate:'Ctrl+D',
    undo:'Ctrl+Z',redo:'Ctrl+Shift+Z',save:'Ctrl+S'};
  const clipId = () => Math.random().toString(36).slice(2);
  const clamp = (n,min,max) => Math.max(min,Math.min(max,n));
  const end = clip => clip.start + clip.length;
  const seconds = n => (+n).toFixed(2);
  const mediaFor = id => state.media.find(m => m.id === id);
  const lengthOf = clips => Math.max(0, ...clips.map(end));
  const stickerChoices = [...'😀😍🤗🥳🤣🤩😭🥹😱😡👍👏🎉🔥💡⭐💙💥🎵🍓🐈🎤🌈⚡'];
  const textStyles = [['标准标题','#ffffff'],['强调字幕','#ffe569'],['清新薄荷','#79f5d5'],['樱花粉','#ffa0ce'],['天空蓝','#88ddff'],['荧光紫','#c9abff']];
  const tool = (key,name,title,extra='') => `<button type="button" data-ed="${key}" title="${title}" aria-label="${title}" class="icon-btn ${extra}">${icon(name,16)}</button>`;
  const btn = (key,title,extra='') => `<button type="button" data-ed="${key}" class="btn ${extra}">${title}</button>`;
  const tabs = (key,items,active) => `<div class="ed-tabs">${items.map((name,i)=>`<button class="${active===i?'active':''}" data-${key}="${i}">${name}</button>`).join('')}</div>`;
  function addPair(clips,media,start,offset,length) {
    for (const type of ['video','audio']) {
      clips.push({id:clipId(),type,lane:type==='video'?'v1':'a1',name:media.title,media:media.id,
        start,offset,length,x:50,y:50,size:100,opacity:100,rotation:0,volume:100});
    }
  }
  function newEdit(project,source) {
    const clips=[];
    let position=0;
    const ranges=project.ranges?.filter(r=>r.end>r.start);
    for(const range of ranges?.length?ranges:[{start:0,end:source.duration}]) {
      addPair(clips,source,position,range.start,range.end-range.start);
      position+=range.end-range.start;
    }
    const resolution=project.resolution||'1920 × 1080';
    const ratio=Object.keys(resolutions).find(key=>resolutions[key].includes(resolution))||'16/9';
    return {clips,videoCount:2,audioCount:2,ratio,fps:30,resolution,captionStyle:captionStyles[0],
      codec:'H.264',snap:true,media:[source.id],burn:false};
  }
  // Keep the latest project's working selection and history out of saved project data.
  let lastSession;
  window.DD.pages.editor = root => {
    const project=state.project || state.projects[0] || {id:Date.now(),title:'未命名工程',mediaId:state.active,ranges:[]};
    state.project=project;
    const source=mediaFor(project.mediaId) || mediaFor(state.active) || state.media[0];
    if (!source&&!project.edit) {
      root.innerHTML=`<div class="ed-empty">请先在素材库中添加视频。${btn('library','打开素材库')}</div>`;
      root.querySelector('button').onclick=()=>go('library');
      return;
    }
    let edit=project.edit ??= newEdit(project,source);
    let time=clamp(project.playhead || 0,0,lengthOf(edit.clips));
    const session=lastSession?.project===project ? lastSession : {};
    let selected=session.selected ?? new Set(edit.clips.filter(c=>c.type==='video').slice(0,1).map(c=>c.id));
    let {assetPage=0,inspector=0,assetId=source?.id,zoom=1}=session;
    let playing=false,rate=1,volume=50,muted=false;
    let knife=false,motion=false,scale=1,frame=0,lastTime=0,gesture=null,holdTimeout,holdRepeat;
    const {undo=[],redo=[]}=session;
    const events = new AbortController();
    const on=(el,type,fn,options={})=>el.addEventListener(type,fn,{signal:events.signal,...options});
    const single=()=>selected.size===1?edit.clips.find(c=>selected.has(c.id)):null;
    const duration=()=>lengthOf(edit.clips);
    const widthSeconds=()=>Math.max(10,duration());
    const $=selector=>root.querySelector(selector);
    const el=key=>$(`[data-ed="${key}"]`);
    const shortcut=key=>state.settings?.keys?.[`project_${key}`] ?? defaultKeys[key];
    const keyTool=(key,name,title)=>tool(key,name,`${title}${shortcut(key)?' · '+shortcut(key):''}`);
    let compact = root.clientWidth < 975;
    let wideSides = {left:true, right:true};
    root.innerHTML=`<section class="ed ${compact?'no-left':''}">
      <div class="ed-top">
        <aside class="panel ed-side ed-left">
          <div class="row ed-head"><h3>工程素材</h3><span class="spacer"></span>
            ${tool('import','import','导入素材')}${tool('left','panel-left-close','收起素材栏')}</div>
          <div class="ed-asset-tabs"></div><div class="ed-scroll ed-assets"></div>
          <div class="row ed-foot">${btn('projects','工程列表')}${btn('append','添加到轨道')}</div>
        </aside>
        <section class="panel ed-screen">
          <div class="row ed-head">
            ${tool('left','panel-left-open','展开素材栏','ed-open-left')}
            ${tool('projects','folder-open','工程列表')}
            <input class="ed-title" maxlength="80" value="${esc(project.title)}" aria-label="工程名称">
            <select class="ed-scale" aria-label="预览比例">
              <option value="1">适应窗口</option><option value=".75">75%</option><option value="1.25">125%</option><option value="1.5">150%</option><option value="2">200%</option>
            </select>${tool('fullscreen','maximize','全屏预览')}
            ${tool('right','panel-right-open','展开检查器','ed-open-right')}
          </div>
          <div class="ed-view"><div class="ed-canvas" tabindex="-1"></div></div>
        </section>
        <aside class="panel ed-side ed-right">
          <div class="row ed-head"><h3>工程检查器</h3><span class="spacer"></span>${tool('right','panel-right-close','收起检查器')}</div>
          <div class="ed-inspector-tabs"></div><div class="ed-scroll ed-inspector"></div>
          <div class="row ed-foot">${btn('save','保存工程')}${btn('saveAs','另存为')}${btn('export','导出视频','primary')}</div>
        </aside>
      </div>
      <section class="panel ed-bottom">
        <div class="ed-bar">
          <div class="ed-zone"><div class="ed-time"></div></div>
          <div class="ed-playgroup">
            <div class="ed-zone">${tool('mute','volume-2','静音')}<input class="ed-volume" type="range" min="0" max="100" value="50" aria-label="预览音量"><span class="ed-volume-value">50%</span>
              <button class="icon-btn" title="后退 5 秒 · ${shortcut('back')}" data-ed="back">−5</button></div>
            ${tool('play','play','播放 / 暂停 · '+shortcut('play'),'ed-play')}
            <div class="ed-zone"><button class="icon-btn" title="前进 5 秒 · ${shortcut('forward')}" data-ed="forward">+5</button>
              <div class="ed-rate"><input type="range" aria-label="播放速度" min="0" max="4" value="1">
                ${rates.map((r,i)=>`<button data-rate="${i}" class="${r===1?'active':''}">${r}×</button>`).join('')}</div></div>
          </div>
          <div class="ed-zone">${keyTool('zoom_out','zoom-out','缩小')}<span class="ed-zoom">1×</span>${keyTool('zoom_in','zoom-in','放大')}${keyTool('zoom_fit','fold-horizontal','完整工程')}</div>
        </div>
        <div class="ed-work">
          <div class="ed-tools">${keyTool('select','mouse-pointer-2','选择')}${keyTool('knife','scissors','剃刀')}
            ${keyTool('track','plus','添加轨道')}${keyTool('undo','undo-2','撤销')}${keyTool('redo','redo-2','重做')}
            ${keyTool('duplicate','copy','复制片段')}${keyTool('remove','trash-2','删除片段')}${keyTool('snap','magnet','吸附')}</div>
          <div class="ed-scrolltracks"><div class="ed-tracks" tabindex="-1"></div></div>
        </div>
      </section>
      <input type="file" class="ed-srt-file" accept=".srt" hidden>
    </section>`;
    const page=$('.ed'),canvas=$('.ed-canvas'),tracks=$('.ed-tracks'),scroll=$('.ed-scrolltracks');
    function assets() {
      $('.ed-asset-tabs').innerHTML=tabs('asset',['素材','贴纸','文字','素材库'],assetPage);
      const list=$('.ed-assets');
      el('append').hidden=assetPage===1||assetPage===2;
      if(assetPage===1) {
        list.innerHTML=`<label class="ed-field"><span>动态贴纸</span><input type="checkbox" id="ed-motion" ${motion?'checked':''}></label>
          <div class="ed-grid">${stickerChoices.map((s,i)=>`<button draggable="true" data-sticker="${i}" title="点击添加，或拖入画面">${s}</button>`).join('')}</div>`;
      } else if(assetPage===2) {
        list.innerHTML=btn('newText','＋ 添加文字','ed-stack-btn')+`<div class="ed-grid ed-text-grid">${textStyles.map(([text,color],i)=>`<button style="color:${color}" draggable="true" data-text="${i}">${text}</button>`).join('')}</div>`;
      } else {
        const files=assetPage===0?edit.media.map(mediaFor).filter(Boolean):state.media.filter(m=>!m.hidden);
        if(!files.some(item=>item.id===assetId))assetId=files[0]?.id;
        el('append').disabled=!files.length;
        list.innerHTML=files.map(m=>`<div class="ed-card ${assetId===m.id?'active':''}" data-media="${m.id}" draggable="true" title="${esc(m.title)}">
          <div class="ed-cover" style="background-image:url('${esc(m.src)}')"><span>${fmt(m.duration)}</span></div>
          <div class="ed-truncate">${esc(m.title)}<small>${esc(m.author||m.kind)}</small></div>
          ${tool('addMedia','plus','添加到轨道')}</div>`).join('') || '<div class="ed-empty">暂无可用素材</div>';
      }
    }
    function field(key,label,value,type='number',attrs='') {
      const control=Array.isArray(type)?`<select data-field="${key}">${type.map(v=>`<option ${v==value?'selected':''}>${esc(String(v))}</option>`).join('')}</select>`
        :`<input data-field="${key}" type="${type}" value="${esc(String(value))}" ${attrs} ${type==='checkbox'&&value?'checked':''}>`;
      return `<label class="ed-field"><span>${label}</span>${control}</label>`;
    }
    const group=(title,content)=>`<div class="ed-group"><h3 class="ed-truncate">${esc(title)}</h3>${content}</div>`;
    function inspect() {
      $('.ed-inspector-tabs').innerHTML=tabs('inspect',['属性','字幕','工程'],inspector);
      const list=$('.ed-inspector'), c=single();
      let html='';
      if(inspector===2) {
        html=group('画布与来源',field('ratio','画布比例',edit.ratio,['16/9','9/16','1/1','4/3'])+field('fps','工程帧率',edit.fps,[24,25,30,50,60])+field('burn','压制来源弹幕',edit.burn,'checkbox'))
          +group('导出设置',field('resolution','分辨率',edit.resolution,resolutions[edit.ratio])+field('codec','视频编码',edit.codec,['H.264','H.265','AV1']));
      } else if(inspector===1) {
        const captions=edit.clips.filter(c=>c.type==='subtitle').sort((a,b)=>a.start-b.start);
        html=`<div class="row ed-rowbtn">${btn('recognition','自动识别字幕','primary')}${btn('newCaption','添加字幕')}</div>
            <div class="row ed-rowbtn">${btn('importSrt','导入 SRT')}${btn('exportSrt','导出 SRT')}</div>`;
        if(c?.type==='subtitle')html+=group('编辑字幕',textInput(c)+field('captionStyle','字幕样式',c.captionStyle||captionStyles[0],captionStyles)+timing(c));
        html+=captions.map(s=>`<button data-caption="${s.id}" class="ed-caption ${s===c?'active':''}"><time>${fmt(s.start)}</time><span>${esc(s.name)}</span></button>`).join('') || '<p class="ed-empty">暂无字幕</p>';
      } else if(c) {
        const audio=c.type==='audio';
        let details=['text','subtitle'].includes(c.type)?textInput(c):'';
        if(audio) details+=field('volume','音量 %',c.volume,'number','min="0" max="200"');
        else {
          details+=field('size',c.type==='text'||c.type==='subtitle'?'字号':'缩放 %',c.size,'number','min="1" max="300" step="0.1"');
          details+=field('opacity','不透明度 %',c.opacity,'number','min="0" max="100"');
          details+=field('rotation','旋转 °',c.rotation,'number','min="-360" max="360"');
          if(c.type==='text') details+=field('color','文字颜色',c.color,'color');
          if(c.type==='sticker') details+=field('animated','动态贴纸',c.animated,'checkbox');
          details+=`<div class="row ed-rowbtn">${btn('center','居中')}${btn('resetTransform','重置')}</div>`;
        }
        html=group(labels[c.type]+' · '+c.name,details)+group('时间',timing(c));
      } else if(selected.size) {
        html=group(`已选择 ${selected.size} 个片段`,`<div class="row ed-rowbtn">${btn('clear','取消选择')}${btn('deleteSelection','删除所选')}</div>`);
      } else html=`<div class="ed-empty">${icon('mouse-pointer-2',24)}选择轨道上的片段</div>`;
      list.innerHTML=html;
    }
    function textInput(c) {
      return `<textarea aria-label="文字内容" data-field="name" class="ed-subtitle">${esc(c.name)}</textarea>`;
    }
    function timing(c) {
      return field('start','起点 / 秒',seconds(c.start),'number','min="0" step="0.1"')+field('length','时长 / 秒',seconds(c.length),'number','min="0.1" step="0.1"');
    }
    function updateButtons() {
      el('remove').disabled=!selected.size;
      el('duplicate').disabled=!single();
      el('undo').disabled=!undo.length;
      el('redo').disabled=!redo.length;
      el('export').disabled=!edit.clips.length;
      el('snap').classList.toggle('active',edit.snap);
      el('select').classList.toggle('active',!knife);
      el('knife').classList.toggle('active',knife);
      tracks.classList.toggle('ed-knife',knife);
      for(const tile of tracks.querySelectorAll('.ed-clip')) tile.classList.toggle('chosen',selected.has(tile.dataset.clip));
    }
    function choose(ids,reveal=true) {
      selected=new Set(ids);
      if(reveal) inspector=single()?.type==='subtitle'?1:0;
      inspect();
      updateButtons();
      draw();
    }
    const lanes=()=>[
      ...(edit.clips.some(c=>c.type==='subtitle')?['s1']:[]),
      ...Array.from({length:edit.videoCount},(_,i)=>'v'+(edit.videoCount-i)),
      ...Array.from({length:edit.audioCount},(_,i)=>'a'+(i+1))
    ];
    const labelWidth=()=>parseFloat(getComputedStyle(page).getPropertyValue('--ed-label'));
    const scaleTime=()=>Math.max(1,tracks.clientWidth-labelWidth())/widthSeconds();
    const laneName=id=>({v:'视频 ',a:'音频 ',s:'字幕'}[id[0]]+(id[0]==='s'?'':id.slice(1)));
    function timeline() {
      const span=widthSeconds();
      const w=Math.max(100,(scroll.clientWidth-labelWidth())*zoom);
      tracks.style.width=w+labelWidth()+'px';
      tracks.style.minWidth='0';
      const interval=[.1,.2,.5,1,2,5,10,15,30,60,120,300,600,1200,1800,3600,7200].find(n=>n*w/span>=80)||14400;
      const ticks=[];
      for(let i=0;i<5*span/interval;i++) {
        const t=i*interval/5;
        const label=interval<1?seconds(t)+'s':fmt(t).slice(t>=3600?0:3);
        ticks.push(`<div class="ed-tick ${i%5?'':'big'}" style="left:${100*t/span}%">${i%5?'':`<span>${label}</span>`}</div>`);
      }
      const ruler=`<div class="ed-track ed-ruler"><div class="ed-lane-label">时间轴</div><div class="ed-lane">${ticks.join('')}</div></div>`;
      tracks.innerHTML=ruler+lanes().map(lane=>`<div class="ed-track">
          <div class="ed-lane-label">${icon(({v:'film',a:'music',s:'captions'})[lane[0]],14)} ${laneName(lane)}</div>
          <div class="ed-lane" data-lane="${lane}">${edit.clips.filter(c=>c.lane===lane).map(c=>`<div class="ed-clip"
             data-type="${c.type}" data-clip="${c.id}" style="left:${100*c.start/span}%;width:${100*c.length/span}%" title="${esc(c.name)} · ${seconds(c.length)} s">
            <i data-edge="left"></i>${c.type==='audio'?'<canvas></canvas>':''}<span>${esc(c.name)}</span><i data-edge="right"></i></div>`).join('')}</div></div>`).join('')+'<div class="ed-needle"></div>';
      for(const wave of tracks.querySelectorAll('canvas')) {
        wave.width=Math.min(4500,wave.clientWidth);
        wave.height=wave.clientHeight;
        const ctx=wave.getContext('2d');
        ctx.fillStyle='#32aec2';
        let seed=123;
        for(let x=0;x<wave.width;x+=2) {
          seed=seed*16807%2147483647;
          const h=wave.height*(.08+.7*seed/2147483647*(.25+.75*Math.abs(Math.sin(x*.028)*Math.sin(x*.004+.4))));
          ctx.fillRect(x,wave.height-h,1.5,h);
        }
      }
      $('.ed-zoom').textContent=Number(zoom.toFixed(2))+'×';
      updateButtons();
      draw();
    }
    function draw() {
      const needle=$('.ed-needle');
      if(needle) {
        const pos=labelWidth()+time*scaleTime();
        needle.style.left=pos+'px';
        needle.hidden=pos<scroll.scrollLeft+labelWidth()-1;
      }
      $('.ed-time').innerHTML=`<b>${fmt(time)}</b> / ${fmt(duration())}`;
      canvas.style.setProperty('--ratio',edit.ratio);
      canvas.style.transform=`scale(${scale})`;
      const displayTime=time>0&&time>=duration()?time-.001:time;
      const active=edit.clips.filter(c=>c.type!=='audio'&&displayTime>=c.start&&displayTime<end(c));
      for(const node of [...canvas.children]) {
        if(!active.some(c=>c.id===node.dataset.layer)) {
          node.querySelector('video')?.pause();
          node.remove();
        }
      }
      for(const c of active) {
        let node=canvas.querySelector(`[data-layer="${c.id}"]`);
        const media=mediaFor(c.media);
        if(!node) {
          node=document.createElement('div');
          node.dataset.layer=c.id;
          node.dataset.type=c.type;
          if(media) {
            const picture=document.createElement(media.video?'video':'img');
            picture.src=media.video||media.src;
            if(media.video)picture.playsInline=true;
            node.append(picture);
          } else node.append(document.createElement('span'));
          canvas.append(node);
        }
        node.className='ed-layer'+(selected.has(c.id)&&c.type!=='video'?' chosen':'');
        node.style.cssText=`left:${c.x}%;top:${c.y}%;--turn:${c.rotation}deg;opacity:${c.opacity/100};z-index:${c.type==='subtitle'?1000:Number(c.lane.slice(1))}`;
        if(media) {
          node.style.width=c.size+'%';
          node.style.height=c.size+'%';
          const video=node.firstChild;
          if(video.tagName==='VIDEO') {
            const audio=edit.clips.find(a=>a.type==='audio'&&a.media===c.media&&a.start<=time&&time<end(a));
            video.muted=muted||!audio;
            video.volume=Math.min(1,(audio?.volume??0)*volume/10000);
            video.playbackRate=rate;
            const target=displayTime-c.start+c.offset;
            if(Math.abs(video.currentTime-target)>(playing ? .18 : .025))video.currentTime=target;
            if(playing&&video.paused)video.play().catch(()=>{});
            if(!playing&&!video.paused)video.pause();
          }
        } else {
          node.style.setProperty('--size',c.size/10+'cqw');
          node.style.color=c.color||'#fff';
          if(c.type==='subtitle')node.dataset.style=c.captionStyle||captionStyles[0];
          if(node.firstChild.textContent!==c.name)node.firstChild.textContent=c.name;
          node.firstChild.classList.toggle('ed-motion',Boolean(c.animated));
        }
      }
    }
    function seek(value) {
      time=clamp(value,0,duration());
      project.playhead=time;
      draw();
    }
    function play(value) {
      playing=Boolean(value&&duration());
      el('play').innerHTML=icon(playing?'pause':'play',18);
      cancelAnimationFrame(frame);
      if(playing) {
        if(time>=duration())seek(0);
        lastTime=performance.now();
        frame=requestAnimationFrame(tick);
      }
      draw();
    }
    function tick(now) {
      if(!playing)return;
      seek(time+(now-lastTime)*rate/1000);
      lastTime=now;
      if(time>=duration())return play(false);
      if(time*scaleTime()+labelWidth()>scroll.scrollLeft+scroll.clientWidth)scroll.scrollLeft=time*scaleTime()-30;
      frame=requestAnimationFrame(tick);
    }
    function setZoom(value,x=labelWidth()+time*scaleTime()-scroll.scrollLeft) {
      const anchor=(scroll.scrollLeft+x-labelWidth())/scaleTime();
      zoom=clamp(value,.5,16);
      timeline();
      scroll.scrollLeft=anchor*scaleTime()+labelWidth()-x;
      draw();
    }
    function snapshot() { return structuredClone(edit); }
    function commit(before) {
      undo.push(before);
      if(undo.length>80)undo.shift();
      redo.length=0;
      refresh();
    }
    function refresh() {
      selected=new Set([...selected].filter(id=>edit.clips.some(c=>c.id===id)));
      time=Math.min(time,duration());
      project.duration=duration();
      timeline();
      inspect();
      assets();
    }
    function history(from,to) {
      if(!from.length)return;
      to.push(snapshot());
      edit=project.edit=from.pop();
      refresh();
    }
    function addGraphic(type,index,x=50,y=50) {
      const before=snapshot();
      const isCaption=type==='subtitle';
      const [name,color]=textStyles[index]||['输入文字','#ffffff'];
      const c={id:clipId(),type,lane:isCaption?'s1':'v2',start:time,length:3,x,y:isCaption?88:y,
        size:type==='sticker'?125:38,rotation:0,opacity:100,color,animated:type==='sticker'&&motion,
        name:type==='sticker'?stickerChoices[index]:isCaption?'请输入字幕':name};
      if(isCaption) {
        c.captionStyle=edit.captionStyle||captionStyles[0];
        const cues=edit.clips.filter(a=>a.type==='subtitle').sort((a,b)=>a.start-b.start);
        for(const cue of cues) {
          if(cue.start<end(c)&&end(cue)>c.start)c.start=end(cue);
        }
        time=c.start;
      }
      if(!isCaption) {
        let n=2;
        while(edit.clips.some(a=>a.lane==='v'+n&&a.start<end(c)&&end(a)>c.start))n++;
        edit.videoCount=Math.max(edit.videoCount,n);
        c.lane='v'+n;
      }
      edit.clips.push(c);
      selected=new Set([c.id]);
      inspector=isCaption?1:0;
      commit(before);
      scroll.scrollTop=0;
      if(type!=='sticker')$('.ed-subtitle')?.select();
    }
    function append(id) {
      const m=mediaFor(id);
      if(!m)return;
      const before=snapshot();
      const start=duration();
      if(!edit.media.includes(id))edit.media.push(id);
      addPair(edit.clips,m,start,0,m.duration);
      selected=new Set([edit.clips.at(-2).id]);
      inspector=0;
      time=start;
      commit(before);
    }
    function split(c,t) {
      if(!c||t<=c.start+.04||t>=end(c)-.04)return toast('请将播放头移到片段内部');
      const before=snapshot();
      const copy={...c,id:clipId(),offset:(c.offset||0)+t-c.start,start:t,length:end(c)-t};
      c.length=t-c.start;
      edit.clips.push(copy);
      selected=new Set([copy.id]);
      commit(before);
    }
    function remove() {
      if(!selected.size)return;
      const before=snapshot();
      edit.clips=edit.clips.filter(c=>!selected.has(c.id));
      selected.clear();
      commit(before);
    }
    function duplicate() {
      const c=single();
      if(!c)return;
      const before=snapshot();
      const copy={...c,id:clipId(),start:Math.max(...edit.clips.filter(a=>a.lane===c.lane).map(end))};
      edit.clips.push(copy);
      selected=new Set([copy.id]);
      time=copy.start;
      commit(before);
    }
    function save() {
      project.title=$('.ed-title').value.trim()||project.title;
      project.playhead=time;
      project.duration=duration();
      if(!state.projects.some(p=>p.id===project.id)) state.projects.unshift(project);
      DD.save();
      toast(edit.media.some(id=>mediaFor(id)?.video) ? '含本地视频的工程仅保留到本次页面关闭或刷新' : '已保存工程');
    }
    function saveAs() {
      modal('另存为',`<div class="ed-dialog"><label>工程名称<input value="${esc(project.title)} 副本"></label></div>`,'另存为',dialog=>{
        const title=dialog.querySelector('input').value.trim();
        if(!title)return false;
        state.project={...structuredClone(project),title,id:Date.now()};
        state.projects.unshift(state.project);
        DD.save();
        go('projects');
      });
    }
    function exportVideo() {
      play(false);
      modal('导出视频',`<div class="ed-dialog">
        <label>文件名<input value="${esc(project.title)}.mp4"></label>
        <label>分辨率<select>${resolutions[edit.ratio].map(r=>`<option ${r===edit.resolution?'selected':''}>${r}</option>`).join('')}</select></label>
        <label>视频编码<select>${['H.264','H.265','AV1'].map(c=>`<option ${c===edit.codec?'selected':''}>${c}</option>`).join('')}</select></label>
        <label>时长<span>${fmt(duration())} · ${edit.fps} fps</span></label>
        <label>压制来源弹幕<input type="checkbox" ${edit.burn?'checked':''}></label>
        <small class="muted">演示导出流程，进度可在后台任务中查看。</small></div>`,'加入任务',dialog=>{
          const file=dialog.querySelector('input').value.trim();
          if(!file)return false;
          const [resolution,codec]=dialog.querySelectorAll('select');
          Object.assign(edit,{resolution:resolution.value,codec:codec.value,burn:dialog.querySelector('[type=checkbox]').checked});
          inspect();
          queue(file,'视频导出',project.mediaId);
        });
    }
    function trackMenu() {
      modal('添加轨道','<div class="ed-dialog"><label>轨道类型<select><option value="videoCount">视频轨道</option><option value="audioCount">音频轨道</option></select></label></div>','添加',dialog=>{
        const key=dialog.querySelector('select').value;
        const before=snapshot();
        edit[key]++;
        commit(before);
        scroll.scrollTop=key==='audioCount'?tracks.scrollHeight:0;
      });
    }
    function captionsFromDemo() {
      modal('自动识别字幕',`<div class="ed-dialog">
        <label>本机模型<select><option>Qwen3-ASR · 示例模型</option></select></label>
        <label>识别来源<span>工程音轨</span></label>
        <small class="muted">原型将插入可编辑的示例字幕，不读取本机模型。</small></div>`,'生成示例字幕',()=>{
        const before=snapshot();
        const lines=['大家晚上好，听得见吗？','今天准备了一首新歌。','准备好了吗？','那我们开始吧。'];
        edit.clips=edit.clips.filter(c=>!c.auto);
        for(let i=0;i<lines.length&&i*3<duration();i++) {
          const cue=caption(lines[i],i*3,Math.min(2.8,duration()-i*3));
          if(!edit.clips.some(c=>c.type==='subtitle'&&c.start<end(cue)&&cue.start<end(c))) {
            edit.clips.push({...cue,auto:true});
          }
        }
        commit(before);
        seek(.1);
      });
    }
    const caption=(name,start,length)=>({id:clipId(),type:'subtitle',lane:'s1',start,length,name,x:50,y:88,size:38,opacity:100,rotation:0,
      captionStyle:edit.captionStyle||captionStyles[0]});
    function exportSrt() {
      const cues=edit.clips.filter(c=>c.type==='subtitle').sort((a,b)=>a.start-b.start);
      if(!cues.length)return toast('请先添加字幕');
      const stamp=n=>fmt(n)+','+String(Math.floor(n%1*1000)).padStart(3,'0');
      const data=cues.map((c,i)=>`${i+1}\n${stamp(c.start)} --> ${stamp(end(c))}\n${c.name}\n`).join('\n');
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([data],{type:'text/plain;charset=utf-8'}));
      link.download=project.title+'.srt';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),5000);
    }
    on($('.ed-srt-file'),'change',async e=>{
      const file=e.target.files[0];
      if(!file)return;
      const text=await file.text();
      const cues=[];
      const parse=t=>t.replace(',','.').split(':').reduce((v,d)=>v*60+Number(d),0);
      for(const block of text.replaceAll('\r','').split(/\n\s*\n/)) {
        const line=block.match(/(\d+:\d\d:\d\d[.,]\d+)\s+-->\s+(\d+:\d\d:\d\d[.,]\d+)[^\n]*\n([\s\S]+)/);
        if(line&&parse(line[2])>parse(line[1]))cues.push(caption(line[3].trim(),parse(line[1]),parse(line[2])-parse(line[1])));
      }
      e.target.value='';
      if(!cues.length)return toast('未找到有效的 SRT 字幕');
      const before=snapshot();
      edit.clips.push(...cues);
      commit(before);
      toast(`已导入 ${cues.length} 条字幕`);
    });
    function importMedia() {
      DD.importFiles(items=>{
        if(!items.length||events.signal.aborted)return;
        for(const item of items)if(!edit.media.includes(item.id))edit.media.push(item.id);
        assetId=items[0].id;
        assetPage=0;
        assets();
      });
    }
    function transform(reset) {
      const c=single();
      if(!c)return;
      const before=snapshot();
      c.x=c.y=50;
      if(reset)Object.assign(c,{rotation:0,opacity:100,size:c.type==='video'?100:c.type==='sticker'?125:38});
      commit(before);
    }
    function sound() {
      $('.ed-volume-value').textContent=(muted?0:volume)+'%';
      el('mute').innerHTML=icon(muted||!volume?'volume-x':'volume-2',16);
      draw();
    }
    function setRate(index) {
      rate=rates[index];
      $('.ed-rate input').value=index;
      for(const b of root.querySelectorAll('[data-rate]'))b.classList.toggle('active',Number(b.dataset.rate)===Number(index));
      draw();
    }
    function toggleSide(side) {
      const hidden=page.classList.toggle('no-'+side);
      if(!compact)wideSides[side]=!hidden;
      else if(!hidden)page.classList.add(side==='left'?'no-right':'no-left');
      alignPlayback();
    }
    const actions={
      left:()=>toggleSide('left'),right:()=>toggleSide('right'),
      projects:()=>go('projects'),import:importMedia,append:()=>append(assetId),
      fullscreen:()=>document.fullscreenElement?document.exitFullscreen():$('.ed-view').requestFullscreen?.().catch(()=>toast('当前窗口无法进入全屏')),
      play:()=>play(!playing),mute:()=>{muted=!muted;sound();},back:()=>seek(time-5),forward:()=>seek(time+5),
      zoom_out:()=>setZoom(zoom/1.25),zoom_in:()=>setZoom(zoom*1.25),zoom_fit:()=>setZoom(1),
      select:()=>{knife=false;updateButtons();},knife:()=>{knife=!knife;updateButtons();},snap:()=>{edit.snap=!edit.snap;updateButtons();},
      track:trackMenu,undo:()=>history(undo,redo),redo:()=>history(redo,undo),duplicate,remove,
      split:()=>split(single()||edit.clips.find(c=>c.type==='video'&&time>c.start&&time<end(c)),time),
      center:()=>transform(false),resetTransform:()=>transform(true),clear:()=>choose([]),deleteSelection:remove,
      newText:()=>addGraphic('text'),newCaption:()=>addGraphic('subtitle'),importSrt:()=>$('.ed-srt-file').click(),
      exportSrt,recognition:captionsFromDemo,save,saveAs,export:exportVideo
    };
    on(page,'click',e=>{
      const card=e.target.closest('[data-media]');
      const b=e.target.closest('button');
      if(card) {
        assetId=Number(card.dataset.media);
        if(b)append(assetId);
        else for(const item of page.querySelectorAll('.ed-card'))item.classList.toggle('active',card===item);
        return;
      }
      if(!b)return;
      const d=b.dataset;
      if(d.ed) {
        if(['forward','back'].includes(d.ed)&&e.detail>0)return;
        actions[d.ed]?.();
      } else if('asset' in d){assetPage=Number(d.asset);assets();}
      else if('inspect' in d){inspector=Number(d.inspect);inspect();}
      else if('rate' in d)setRate(d.rate);
      else if('sticker' in d)addGraphic('sticker',d.sticker);
      else if('text' in d)addGraphic('text',d.text);
      else if(d.caption) {choose([d.caption]);seek(single().start);}
    });
    on(page,'dblclick',e=>{
      const card=e.target.closest('[data-media]');
      if(card&&!e.target.closest('button'))append(Number(card.dataset.media));
      if(e.target.closest('.ed-layer')&&$('.ed-subtitle'))$('.ed-subtitle').select();
    });
    on($('.ed-title'),'change',e=>{project.title=e.target.value.trim()||project.title;e.target.value=project.title;});
    on($('.ed-scale'),'change',e=>{scale=Number(e.target.value);draw();});
    on($('.ed-rate input'),'input',e=>setRate(e.target.value));
    on($('.ed-volume'),'input',e=>{volume=Number(e.target.value);muted=false;sound();});
    on(page,'change',e=>{
      if(e.target.id==='ed-motion')motion=e.target.checked;
      const key=e.target.dataset.field;
      if(!key)return;
      const target=inspector===2?edit:single();
      if(!target)return;
      const before=snapshot();
      const input=e.target;
      let value=input.value;
      if(input.type==='number')value=clamp(Number(value),Number(input.min),input.max?Number(input.max):86400);
      else if(input.type==='checkbox')value=input.checked;
      else if(key==='name')value=value.trim()||target.name;
      target[key]=value;
      if(key==='captionStyle')edit.captionStyle=value;
      if(key==='ratio')edit.resolution=resolutions[value][1];
      commit(before);
    });
    for(const key of ['back','forward'])on(el(key),'pointerdown',e=>{
      if(e.button!==0)return;
      actions[key]();
      holdTimeout=setTimeout(()=>{holdRepeat=setInterval(actions[key],120);},400);
    });
    on(page,'dragstart',e=>{
      const item=e.target.closest('[data-media],[data-sticker],[data-text]');
      if(item)e.dataTransfer.setData('application/ddcut',JSON.stringify(item.dataset));
    });
    on(page,'dragover',e=>{
      if(e.dataTransfer.types.includes('application/ddcut')&&e.target.closest('.ed-canvas,.ed-tracks'))e.preventDefault();
    });
    on(page,'drop',e=>{
      const data=e.dataTransfer.getData('application/ddcut');
      if(!data||!e.target.closest('.ed-canvas,.ed-tracks'))return;
      e.preventDefault();
      const d=JSON.parse(data);
      if(d.media)return append(Number(d.media));
      const box=canvas.getBoundingClientRect();
      const point=e.target.closest('.ed-canvas')?[(e.clientX-box.left)*100/box.width,(e.clientY-box.top)*100/box.height]:[50,50];
      if(e.target.closest('.ed-tracks'))seek(positionAt(e));
      addGraphic(d.sticker!=null?'sticker':'text',d.sticker??d.text,...point);
    });
    function positionAt(e) {return Math.max(0,(e.clientX-tracks.getBoundingClientRect().left-labelWidth())/scaleTime());}
    on(scroll,'wheel',e=>{
      const modified=key=>e[({Alt:'altKey',Shift:'shiftKey',Ctrl:'ctrlKey'})[key]];
      if(modified(state.settings?.keys?.zoom||'Alt')) {
        e.preventDefault();
        setZoom(zoom*((e.deltaY||e.deltaX)<0?1.25:.8),e.clientX-scroll.getBoundingClientRect().left);
      } else if(modified(state.settings?.keys?.pan||'Shift')) {
        e.preventDefault();
        scroll.scrollLeft+=e.deltaY||e.deltaX;
      }
    },{passive:false});
    on(scroll,'scroll',draw);
    function begin(e,mode,extra={}) {
      e.preventDefault();
      play(false);
      gesture={mode,x:e.clientX,y:e.clientY,selection:new Set(selected),...extra};
    }
    on(canvas,'pointerdown',e=>{
      if(e.button!==0)return;
      canvas.focus({preventScroll:true});
      const layer=e.target.closest('[data-layer]');
      if(!layer)return;
      const id=layer.dataset.layer;
      choose([id]);
      const c=single();
      begin(e,'canvas',{c,start:{...c},before:snapshot()});
    });
    on(tracks,'pointerdown',e=>{
      if(e.button!==0||!e.target.closest('.ed-lane'))return;
      tracks.focus({preventScroll:true});
      if(e.target.closest('.ed-ruler')) {
        begin(e,'seek');
        seek(positionAt(e));
        return;
      }
      const tile=e.target.closest('[data-clip]');
      if(!tile) {
        if(knife)return;
        begin(e,'box',{add:e.ctrlKey||e.metaKey});
        return;
      }
      const c=edit.clips.find(a=>a.id===tile.dataset.clip);
      if(knife)return split(c,positionAt(e));
      if(e.ctrlKey||e.metaKey) {
        if(selected.has(c.id))selected.delete(c.id);else selected.add(c.id);
        choose(selected);
        return;
      }
      choose([c.id]);
      begin(e,'clip',{c,start:{...c},before:snapshot(),tile,edge:e.target.dataset.edge,span:widthSeconds()});
    });
    function move(e) {
      const g=gesture;
      if(!g)return;
      const dx=e.clientX-g.x,dy=e.clientY-g.y;
      if(g.mode==='seek')return seek(positionAt(e));
      if(!g.moved&&Math.hypot(dx,dy)<4)return;
      g.moved=true;
      if(g.mode==='box') {
        const bounds=tracks.getBoundingClientRect();
        if(!g.box){g.box=document.createElement('div');g.box.className='ed-box';tracks.append(g.box);}
        const left=Math.min(g.x,e.clientX),top=Math.min(g.y,e.clientY);
        g.box.style.cssText=`left:${left-bounds.left}px;top:${top-bounds.top}px;width:${Math.abs(dx)}px;height:${Math.abs(dy)}px`;
        selected=new Set(g.add?g.selection:[]);
        for(const tile of tracks.querySelectorAll('.ed-clip')) {
          const r=tile.getBoundingClientRect();
          if(r.left<=left+Math.abs(dx)&&r.right>=left&&r.top<=top+Math.abs(dy)&&r.bottom>=top)selected.add(tile.dataset.clip);
        }
        updateButtons();
        return;
      }
      const {c,start}=g;
      if(g.mode==='canvas') {
        const r=canvas.getBoundingClientRect();
        const align=n=>edit.snap&&Math.abs(n-50)<1.5?50:clamp(n,0,100);
        c.x=align(start.x+dx*100/r.width);
        c.y=align(start.y+dy*100/r.height);
      } else {
        const px=(tracks.clientWidth-labelWidth())/g.span;
        const snap=n=>edit.snap&&Math.abs(n-time)*px<7?time:n;
        if(g.edge==='left') {
          c.start=clamp(snap(start.start+dx/px),Math.max(0,start.start-(start.offset??start.start)),end(start)-.1);
          c.length=end(start)-c.start;
          if(start.offset!=null)c.offset=start.offset+c.start-start.start;
        } else if(g.edge==='right') {
          c.length=clamp(snap(end(start)+dx/px)-start.start,.1,(mediaFor(c.media)?.duration??86400)-(c.offset||0));
        } else {
          c.start=Math.max(0,snap(start.start+dx/px));
          const lane=document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-lane]');
          if(lane&&lane.dataset.lane[0]===start.lane[0]){c.lane=lane.dataset.lane;lane.append(g.tile);}
        }
        g.tile.style.left=c.start*px+'px';
        g.tile.style.width=c.length*px+'px';
      }
      draw();
    }
    function finish(e,cancel=false) {
      clearTimeout(holdTimeout);
      clearInterval(holdRepeat);
      if(!gesture)return;
      if(!cancel&&e)move(e);
      const g=gesture;
      gesture=null;
      g.box?.remove();
      if(cancel) {
        if(g.before)edit=project.edit=g.before;
        selected=g.selection;
        refresh();
      } else if(g.mode==='box') {
        if(!g.moved&&!g.add){selected.clear();seek(positionAt(e));}
        choose(selected);
      } else if(g.moved&&g.before) {
        if(g.mode==='clip'&&edit.clips.some(c=>c!==g.c&&c.lane===g.c.lane&&c.start<end(g.c)-.001&&end(c)>g.c.start+.001)) {
          edit=project.edit=g.before;
          toast('目标位置已有片段，请更换轨道或时间');
          refresh();
        } else commit(g.before);
      }
    }
    on(window,'pointermove',move);
    on(window,'pointerup',e=>finish(e));
    on(window,'pointercancel',()=>finish(null,true));
    on(window,'blur',()=>finish(null,true));
    on(window,'keydown',e=>{
      if(e.target.closest('input,textarea,select,[contenteditable],dialog,[role="dialog"]')||document.querySelector('dialog[open]'))return;
      if(e.key==='Escape'){if(gesture)finish(null,true);else actions.select();return;}
      if(gesture)return;
      const key=Object.keys(defaultKeys).find(k=>DD.matchKey(e,'project_'+k));
      if(key){e.preventDefault();if(!e.repeat)actions[key]();}
    });
    function alignPlayback() {
      const view=$('.ed-view').getBoundingClientRect();
      const bar=$('.ed-bar').getBoundingClientRect();
      const center=view.left+view.width/2-bar.left;
      $('.ed-playgroup').style.left=center+'px';
      $('.ed-bar').classList.toggle('ed-compact-bar',Math.min(center,bar.width-center)<345);
    }
    const observer=new ResizeObserver(()=>{
      const narrow=root.clientWidth<975;
      if(narrow!==compact) {
        compact=narrow;
        page.classList.toggle('no-left',!wideSides.left||compact&&wideSides.right);
        page.classList.toggle('no-right',!wideSides.right);
      }
      timeline();
      alignPlayback();
    });
    observer.observe(root);
    observer.observe(scroll);
    observer.observe($('.ed-view'));
    refresh();
    scroll.scrollLeft=session.scrollLeft || 0;
    return ()=>{
      project.playhead=time;
      lastSession={project,selected,assetPage,inspector,assetId,zoom,undo,redo,scrollLeft:scroll.scrollLeft};
      events.abort();
      observer.disconnect();
      cancelAnimationFrame(frame);
      clearInterval(holdRepeat);
      clearTimeout(holdTimeout);
      for(const video of canvas.querySelectorAll('video'))video.pause();
    };
  };
})();
