(() => {
  'use strict';
  const {pages,state,icon,esc,fmt,modal,closeModal,go,render,importFiles,toast,save,newProject,updateTasks} = DD;
  const find = id => state.media.find(m=>m.id===Number(id));
  const current = () => find(state.active) || state.media[0];
  const timeOf = t => t>=3600 ? fmt(t) : fmt(t).slice(3);
  const sizeOf = n => n<1073741824 ? (n/1048576).toFixed(1)+' MB' : (n/1073741824).toFixed(1)+' GB';
  const button = (key,glyph,title,cls='icon-btn') =>
    `<button data-act="${key}" class="${cls}" title="${title}" aria-label="${title}">${icon(glyph,17)}${cls.includes('icon-btn')?'':title}</button>`;
  const link = (page,title) => `<button class="link-btn" data-page="${page}">${title}${icon('chevron-right',15)}</button>`;
  const tab = (options,selected) => '<div class="dd-segment">'+ options.map(s=>
    `<button data-filter="${s}" class="${s===selected?'active':''}">${s}</button>`).join('')+'</div>';
  const inputSearch = help => `<label class="dd-find">${icon('search',16)}<input type="search" aria-label="${help}" placeholder="${help}"></label>`;
  const viewButtons = () => button('grid','layout-grid','网格视图','icon-btn'+(state.recent==='grid'?' active':'')) +
    button('list','list','列表视图','icon-btn'+(state.recent==='list'?' active':''));
  const since = Date.now();
  const elapsed = m=> m.duration + Math.floor((Date.now()-(m.since||since))/1000);
  let monitoring = [5,6,9];
  const indexed = () => state.media.filter(m=>!m.hidden);
  function setActive(id) {
    if (state.active !== +id) {
      state.active = +id;
      state.time = 0;
    }
  }
  function promptProject() {
    const m = current().hidden ? indexed()[0] : current();
    if (!m) return importFiles(promptProject);
    const dlg = modal('新建工程',`<div class="dd-form">
      <label>工程名称<input name="name" maxlength="80" value="${esc(m.title)} · 剪辑工程"></label>
      <label>起始素材<select name="media">${indexed().map(row=>`<option value="${row.id}" ${m===row?'selected':''}>${esc(row.title)}</option>`).join('')}</select></label>
      <label>画布尺寸<select name="size"><option>1920 × 1080</option><option>1280 × 720</option><option>1080 × 1920</option></select></label></div>`,
      '创建工程', dialog=>{
        const name=dialog.querySelector('[name=name]').value.trim();
        if (!name) return false;
        const size=dialog.querySelector('[name=size]').value;
        setActive(dialog.querySelector('[name=media]').value);
        newProject([], name, size);
      });
    dlg.querySelector('[name=media]').onchange=e=>{
      dlg.querySelector('[name=name]').value=find(e.target.value).title+' · 剪辑工程';
    };
  }
  function tile(m, mode, selected=false) {
    const project=mode==='projects';
    const item=project ? find(m.mediaId) : m;
    const length=project ? m.duration ?? (m.ranges.reduce((sum,r)=>sum+r.end-r.start,0) || item.duration) : item.duration;
    const uid = m.id;
    return `<article class="dd-tile${selected?' checked':''}" data-id="${uid}">
      <button class="dd-tile-thumb" data-act="open" aria-label="打开 ${esc(m.title)}">
        <img loading="lazy" src="${item.src}" alt=""><span class="dd-duration">${timeOf(length)}</span>
      </button>
      <div class="dd-tile-text"><button data-act="open" title="${esc(m.title)}" class="dd-tile-title">${esc(m.title)}</button>
        ${button('more','ellipsis','更多操作')}</div>
      <div class="dd-tile-sub"><span>${esc(item.author)}</span>
        ${mode==='library'?'<span class="dd-tag">'+esc(item.kind)+'</span>':''}
        <span class="dd-date">${project?(m.edit?.resolution||'1920 × 1080'):esc(item.date)}</span></div>
      ${mode==='select'?`<button class="dd-check ${selected?'active':''}" data-act="open" aria-label="选择 ${esc(m.title)}">${selected?icon('check',16):''}</button>`:''}
    </article>`;
  }
  function mediaMenu(m,project=false) {
    const actions = project ? [['edit','folder-open','打开工程'],['copy','copy','复制工程'],['remove','trash-2','移除工程']] :
      [['view','monitor-play','打开素材预览'],['edit','scissors','用这段素材新建工程'],['cover','image','用作封面背景'],
      ['details','info','素材详情'],['remove','list-minus','从列表移除']];
    const panel=modal(m.title,'<div class="dd-menu">'+actions.map(([key,g,t])=>
      `<button data-do="${key}">${icon(g,17)}${t}</button>`).join('')+'</div>',null,null,354);
    panel.querySelector('.dd-menu').onclick=e=>{
      const k=e.target.closest('[data-do]')?.dataset.do;
      if (!k) return;
      closeModal();
      if (k==='remove') {
        modal(project?'移除工程':'从列表移除',`<p>从演示列表中移除「${esc(m.title)}」？源文件将保留。</p>`,'移除',()=>{
          if (project) {
            state.projects=state.projects.filter(p=>p!==m);
            if (state.project===m) state.project=state.projects[0];
          } else m.hidden=true;
          render();
          toast('已移除','撤销',()=>{if(project) state.projects.unshift(m); else m.hidden=false;render()});
        });
      } else if (project) {
        if (k==='edit') {state.project=m;setActive(m.mediaId);go('editor')}
        else {state.projects.unshift({...structuredClone(m),id:Date.now(),title:m.title+' 副本'});render()}
      } else if (k==='details') {
        modal('素材详情',`<div class="dd-form"><img src="${m.src}" alt="" style="width:100%;border-radius:8px">
          <strong>${esc(m.title)}</strong><p class="muted">${esc(m.author)} · ${m.kind} · ${fmt(m.duration)} · ${sizeOf(m.size)}</p></div>`,null);
      } else {
        setActive(m.id);
        if(k==='edit')newProject();else go(k==='view'?'review':'cover');
      }
    };
  }
  function recRow(m,full=false) {
    return `<div class="dd-rec" data-id="${m.id}">
      <img src="${m.avatar||m.src}" alt=""><button class="dd-rec-main" data-act="rec-open" title="回看 ${esc(m.title)}">
        <strong>${esc(m.author)}</strong><small>${esc(m.title)}</small></button>
      ${m.live?`<time class="dd-rec-clock"><i class="dd-dot"></i><span data-tick="${m.id}">${fmt(elapsed(m))}</span></time>
        ${button('stop','square','停止录制')}`:
        button('start','circle-dot','开始录制','btn')}
      ${full&&!m.live?button('unwatch','x','移出监控'):''}</div>`;
  }
  function toggleRecord(m) {
    if (m.live) {
      modal('停止录制',`<p>结束「${esc(m.author)}」的演示录制？已录制的内容可以在素材库中回看。</p>`,'停止录制',()=>{
        m.duration=elapsed(m); m.live=false;
        if (!monitoring.includes(m.id)) monitoring.push(m.id);
        render(); toast('演示录制已结束','查看素材',()=>{setActive(m.id);go('review')});
      });
    } else {
      m.live=true; m.since=Date.now();
      render();toast('已开启演示录制');
    }
  }
  function tickRecording(root) {
    const timer=setInterval(()=>root.querySelectorAll('[data-tick]').forEach(node=>{
      const item=find(node.dataset.tick);
      if(item?.live)node.textContent=fmt(elapsed(item));
    }),1000);
    return ()=>clearInterval(timer);
  }
  function recordings() {
    const count=state.media.filter(m=>m.live).length;
    const matches=state.media.filter(m=>m.live||monitoring.includes(m.id));
    const dlg=modal('录制与监控',`<div class="row muted">正在录制 ${count} · 等待开播 ${matches.length-count}
      <span class="spacer"></span>${button('config','settings','录制设置','link-btn')}</div>
      <div class="dd-watch">${matches.map(m=>recRow(m,true)).join('')||'<p class="muted">暂无监控</p>'}</div>
      <small class="muted">录制和监控为演示数据，不会操作本体。</small>`,null,null,520);
    dlg.querySelectorAll('[data-act]').forEach(b=>b.onclick=()=>{
      const action=b.dataset.act;
      const id=b.closest('.dd-rec')?.dataset.id;
      closeModal();
      if(action==='config')return go('settings','录制');
      const m=find(id);
      if (action==='unwatch') {monitoring=monitoring.filter(n=>n!==m.id);recordings()}
      else if(action==='rec-open'){setActive(m.id);go('review')}
      else toggleRecord(m);
    });
    const box=dlg.querySelector('.dd-watch');
    const stop=tickRecording(box);
    function afterClose() {
      if (dlg.open && box.isConnected) return;
      stop();
      dlg.removeEventListener('close',afterClose);
    }
    dlg.addEventListener('close',afterClose);
  }
  function diskInfo() {
    const bytes=indexed().reduce((sum,m)=>sum+m.size,0);
    const seconds=indexed().reduce((sum,m)=>sum+m.duration,0);
    modal('录制磁盘',`<div class="dd-form"><div class="row">D: / Recordings <span class="spacer"></span>已使用 68%</div>
      <div class="dd-meter"><i style="width:68%"></i></div><div class="muted">可用 328 GB，共 1 TB</div>
      <div class="row">已索引素材<span class="spacer"></span>${indexed().length} 项 · ${sizeOf(bytes)}</div>
      <div class="row">录像总时长<span class="spacer"></span>${fmt(seconds)}</div>
      <small>以上为演示数据</small></div>`,'录制设置',()=>go('settings','录制'));
  }
  function quickPlayer(m) {
    return `<section class="dd-feature">
      ${m.video?`<video class="dd-picture local" playsinline preload="metadata" poster="${m.src}" src="${m.video}"></video>`:
        `<img class="dd-picture" src="${m.src}" alt="${esc(m.title)}" draggable="false">`}
      <div class="dd-comments"></div>
      <div class="dd-over"><span class="dd-chip">${icon('history',15)} 快捷回看</span>
        <span class="spacer"></span>${button('wide','maximize','全屏回看')}</div>
      <div class="dd-player-bottom">
        <h2>${esc(m.title)}</h2><div class="dd-byline"><img src="${m.avatar||m.src}" alt="">
        ${esc(m.author)}<i></i>${esc(m.date)}<i></i>${esc(m.kind)}</div>
        <label class="dd-seek"><input type="range" aria-label="回看进度" min="0" max="${m.duration}" step="0.1"></label>
        <div class="dd-foot"><time class="dd-clock"></time>
         <div class="row dd-buttons">${button('back','rotate-ccw','后退 5 秒')}${button('play','play','播放')}${button('next','rotate-cw','前进 5 秒')}</div>
         <div class="row dd-volume">${button('mute','volume-2','静音')}<input aria-label="音量" type="range" value="${state.settings.volume}" min="0" max="100">
           <i class="sep"></i><button class="dd-open" data-page="review" title="进入素材预览"><span>进入预览</span>${icon('arrow-up-right',16)}</button></div>
        </div>
      </div></section>`;
  }
  function setupPlayer(root,m) {
    const surface=root.querySelector('.dd-feature');
    if(!surface)return ()=>{};
    const video=surface.querySelector('video');
    const seek=surface.querySelector('.dd-seek input');
    const volume=surface.querySelector('.dd-volume input');
    const play=surface.querySelector('[data-act=play]');
    const audio=surface.querySelector('[data-act=mute]');
    const clock=surface.querySelector('.dd-clock');
    let playing=false, raf, last=0, muted=false, lastLine=-1;
    function update() {
      seek.value=state.time;
      seek.style.setProperty('--done',100*state.time/m.duration+'%');
      clock.textContent=fmt(state.time)+' / '+fmt(m.duration);
    }
    function jump(t) {
      state.time=Math.max(0,Math.min(t,m.duration));
      if(video && video.readyState) video.currentTime=state.time;
      update();
    }
    function move(now) {
      if (!playing) return;
      const delta=(now-last)/1000;
      last=now;
      state.time=video?video.currentTime:Math.min(m.duration,state.time+delta);
      const line=Math.floor(state.time/2.5);
      if(!video && line!==lastLine && state.settings.homeSC && line%16===4) {
        const sc=document.createElement('div');
        sc.className='dd-sc';
        sc.innerHTML='<span>白桃汽水　¥30</span><span>这段一定要剪下来！</span>';
        sc.onanimationend=()=>sc.remove();
        surface.querySelector('.dd-sc')?.remove();
        surface.querySelector('.dd-comments').append(sc);
      }
      if(!video && line!==lastLine) {
        lastLine=line;
        const b=document.createElement('b');
        b.textContent=['晚上好啊','刚刚那段太喜欢了','这段要剪出来！','好耶！','来了来了','好久不见'][line%6];
        b.style.top=15+line%3*10+'%';
        b.onanimationend=()=>b.remove();
        surface.querySelector('.dd-comments').append(b);
      }
      update();
      if(state.time>=m.duration || video?.ended) setPlay(false);
      else raf=requestAnimationFrame(move);
    }
    function setPlay(on) {
      playing=on;
      if (on && state.time>=m.duration) jump(0);
      play.innerHTML=icon(on?'pause':'play',22);
      play.title=on?'暂停':'播放';
      play.setAttribute('aria-label',play.title);
      surface.classList.toggle('playing',on);
      cancelAnimationFrame(raf);
      if (on) {
        last=performance.now();
        if(video)video.play().catch(()=>{if(playing){setPlay(false);toast('当前浏览器无法播放这段视频')}});
        raf=requestAnimationFrame(move);
      } else {
        video?.pause();
        surface.querySelector('.dd-comments').replaceChildren();
      }
    }
    function syncAudio() {
      state.settings.volume=+volume.value;
      audio.innerHTML=icon(muted||!+volume.value?'volume-x':'volume-2',17);
      audio.title=muted?'取消静音':'静音';
      audio.setAttribute('aria-label',audio.title);
      if(video){ video.volume=+volume.value/100;video.muted=muted }
    }
    volume.oninput=()=>{muted=false;syncAudio()};
    seek.oninput=()=>jump(+seek.value);
    let hold,repeat;
    function release(){
      clearTimeout(hold);
      clearInterval(repeat);
    }
    for(const key of ['back','next']){
      const btn=surface.querySelector('[data-act='+key+']');
      const step=()=>jump(state.time+(key==='back'?-5:5));
      btn.onpointerdown=e=>{
        if(e.button!==0)return;
        btn.setPointerCapture(e.pointerId);
        step();
        hold=setTimeout(()=>{repeat=setInterval(step,120)},400);
      };
      btn.onlostpointercapture=release;
      btn.onclick=e=>{if(!e.detail)step()};
    }
    surface.onclick=e=>{
      const act=e.target.closest('button')?.dataset.act;
      if(act==='play'||e.target===surface||e.target.classList.contains('dd-picture'))setPlay(!playing);
      if(act==='mute'){muted=!muted;syncAudio()}
      if(act==='wide') {
        if (document.fullscreenElement)document.exitFullscreen();
        else surface.requestFullscreen().catch(()=>toast('当前窗口不支持全屏'));
      }
    };
    function key(e) {
      if(e.code==='Space' && !e.repeat && !document.querySelector('dialog[open]') &&
        !e.target.closest('input,select,button,textarea')){e.preventDefault();setPlay(!playing)}
    }
    if(video)video.onloadedmetadata=()=>jump(state.time);
    window.addEventListener('blur',release);
    window.addEventListener('keydown',key);
    setPlay(false);syncAudio();update();
    return ()=>{
      release();
      setPlay(false);
      if(video)video.onloadedmetadata=null;
      window.removeEventListener('keydown',key);
      window.removeEventListener('blur',release);
    };
  }

  pages.home = root => {
    if (current().hidden && indexed().length) setActive(indexed()[0].id);
    const m=current();
    const showQuick=state.settings.showQuick&&!m.hidden;
    const live=state.media.filter(row=>row.live);
    const shortcuts=[
      ['review','monitor-play','素材预览','#37c6f2'],['editor','scissors','剪辑工程','#ae98ff'],
      ['cover','image','封面制作','#f3b962'],['inputs','radio-tower','外部输入','#5ddfbd']
    ];
    root.innerHTML=`<div class="dd-shell">
      <div class="dd-top"><h1>总览</h1><span class="spacer"></span>
        ${button('import','upload','导入素材','btn')}${button('create','plus','新建工程','btn primary')}</div>
      <div class="dd-dashboard ${state.settings.quickLeft?'':'right'} ${showQuick?'':'hidden-quick'}">
        ${showQuick?quickPlayer(m):''}
        <div class="dd-right">
          <section class="dd-card dd-recordings">
            <div class="dd-head"><h2>录制动态</h2>
            <span class="dd-count"><i class="dd-dot"></i>${live.length} 路录制中</span>
            <span class="spacer"></span><button class="link-btn" data-act="watch">全部${icon('chevron-right',15)}</button></div>
            <div class="dd-records">${live.slice(0,2).map(row=>recRow(row)).join('')||'<button class="dd-empty" data-act="watch">查看监控列表</button>'}</div>
            <button class="dd-disk" data-act="disk"><span class="dd-inline">${icon('hard-drive',15)} 录制磁盘</span>
              <span class="dd-meter"><i style="width:68%"></i></span><span>剩余 328 GB</span></button>
          </section>
          <section class="dd-card dd-short"><div class="dd-head"><h2>常用功能</h2><span class="spacer"></span>${link('projects','工程列表')}</div>
            <div class="dd-quick-grid">${shortcuts.map(([page,glyph,title,color])=>
              `<button class="dd-quick" data-page="${page}" style="--quick:${color}"><i>${icon(glyph,18)}</i>${title}${icon('chevron-right',15)}</button>`).join('')}</div>
          </section>
        </div>
      </div>
      <div class="dd-head dd-recent"><h2>最近素材</h2><span class="spacer"></span>
        ${button('search','search','搜索最近素材')}${viewButtons()}<i class="sep"></i>${link('library','全部素材')}</div>
      <div class="dd-recent-content"></div>
    </div>`;
    const list=root.querySelector('.dd-recent-content');
    function draw(q='') {
      const rows=indexed().filter(row=>row!==m || q || !showQuick)
        .filter(r=>(r.title+r.author).toLowerCase().includes(q.toLowerCase()));
      list.className='dd-recent-content '+(state.recent==='grid'?'dd-grid':'dd-table')+(q?'':' recent');
      list.innerHTML=rows.slice(0,q?rows.length:5).map(item=>tile(item,'home')).join('')||'<div class="dd-empty">没有找到素材</div>';
      for (const b of root.querySelectorAll('[data-act=grid],[data-act=list]')) b.classList.toggle('active',b.dataset.act===state.recent);
    }
    draw();
    const cleanup=setupPlayer(root,m);
    const stop=tickRecording(root);
    root.onclick=e=>{
      const a=e.target.closest('[data-act]')?.dataset.act;
      const row=find(e.target.closest('[data-id]')?.dataset.id);
      if (a==='create')promptProject();
      if (a==='import')importFiles();
      if (a==='watch')recordings();
      if (a==='disk')diskInfo();
      if (a==='rec-open'){setActive(row.id);go('review')}
      if (a==='stop')toggleRecord(row);
      if (a==='open') {
        setActive(row.id);
        if (state.settings.showQuick) render();else go('review');
      }
      if (a==='more')mediaMenu(row);
      if (a==='search') {
        const cur=root.querySelector('.dd-find');
        if(cur){cur.remove();draw();return}
        root.querySelector('[data-act=search]').insertAdjacentHTML('beforebegin',inputSearch('搜索标题或主播'));
        const input=root.querySelector('input[type=search]');
        input.focus();
        input.oninput=()=>draw(input.value);
        input.onkeydown=ev=>{if(ev.key==='Escape'){input.parentElement.remove();draw()}};
      }
      if(a==='grid'||a==='list'){state.recent=a;draw(root.querySelector('input[type=search]')?.value);save()}
    };
    return ()=>{stop();cleanup()};
  };
  pages.library = root => catalog(root,false);
  pages.projects = root => catalog(root,true);
  function catalog(root,projects) {
    let filter='全部', batch=false;
    const picked=new Set();
    root.innerHTML=`<div class="dd-shell"><div class="dd-top"><h1>${projects?'工程列表':'素材库'}</h1><span class="dd-cap" data-total></span><span class="spacer"></span>
      ${projects?'':button('multi','list-checks','批量选择','btn')+button('import','upload','导入素材','btn')}${button('create','plus','新建工程','btn primary')}</div>
      <div class="dd-switches">${projects?'':tab(['全部','切片素材','原版录像','即时重放','本地视频','录制中'],filter)}
      <span class="spacer"></span>${inputSearch(projects?'搜索工程':'搜索标题或主播')}
      ${projects?'':'<select aria-label="排序"><option>最新优先</option><option>最早优先</option><option>时长优先</option></select>'}
      ${viewButtons()}</div>
      <div class="dd-head" data-batch hidden><span></span><span class="spacer"></span>${button('unindex','list-minus','从列表移除','btn danger')}</div>
      <div data-catalog></div></div>`;
    const list=root.querySelector('[data-catalog]');
    const search=root.querySelector('[type=search]');
    const sort=root.querySelector('select');
    function draw() {
      const query=search.value.trim().toLowerCase();
      const rows=(projects?state.projects:indexed()).filter(m=>(filter==='全部'||filter===m.kind||filter==='录制中'&&m.live)
        &&(m.title+(m.author||'')).toLowerCase().includes(query));
      if (sort?.selectedIndex===1) rows.reverse();
      if (sort?.selectedIndex===2)rows.sort((a,b)=>b.duration-a.duration);
      root.querySelector('[data-total]').textContent=rows.length+' 项';
      list.className=state.recent==='grid'?'dd-grid':'dd-table';
      list.innerHTML=rows.map(row=>tile(row,projects?'projects':batch?'select':'library',picked.has(row.id))).join('')||
        '<div class="dd-empty">没有符合条件的内容</div>';
      root.querySelector('[data-batch]').hidden=!batch;
      root.querySelector('[data-batch] span').textContent='已选 '+picked.size+' 项';
      root.querySelector('[data-act=unindex]').disabled=!picked.size;
      for (const b of root.querySelectorAll('[data-filter]'))b.classList.toggle('active',b.dataset.filter===filter);
      for (const b of root.querySelectorAll('[data-act=grid],[data-act=list]'))b.classList.toggle('active',b.dataset.act===state.recent);
    }
    search.oninput=draw;
    if(sort)sort.onchange=draw;
    draw();
    root.onclick=e=>{
      const b=e.target.closest('button');
      if (!b)return;
      const a=b.dataset.act;
      if (b.dataset.filter){filter=b.dataset.filter;draw();return}
      const id=+b.closest('[data-id]')?.dataset.id;
      const item=projects?state.projects.find(p=>p.id===id):find(id);
      if (a==='create')promptProject();
      if (a==='import')importFiles();
      if (a==='more')mediaMenu(item,projects);
      if (a==='open') {
        if (batch){if(picked.has(id))picked.delete(id);else picked.add(id);draw()}
        else if(projects){state.project=item;setActive(item.mediaId);go('editor')}
        else {setActive(id);go('review')}
      }
      if(a==='grid'||a==='list'){state.recent=a;draw();save()}
      if(a==='multi'){batch=!batch;b.textContent=batch?'完成选择':'批量选择';picked.clear();draw()}
      if(a==='unindex')modal('从列表移除','移除选中的 '+picked.size+' 项演示素材？本地文件将保留。','移除',()=>{
        const removed=indexed().filter(item=>picked.has(item.id));
        for(const item of removed)item.hidden=true;
        picked.clear();draw();toast('已移除','撤销',()=>{
          for(const item of removed)item.hidden=false;
          if(root.isConnected)draw();else render();
        });
      });
    };
  }
  function mountTasks(root,compact=false) {
    let filter='全部', signature;
    const filters=tab(['全部','进行中','已完成','已取消'],filter);
    const clear=button('clear','list-minus','清除已完成','btn');
    const hint='<small class="muted">演示任务 · 仅模拟处理进度</small>';
    root.innerHTML=compact ? `<header class="row"><h3>后台任务</h3><span class="spacer"></span>
        <button class="icon-btn" data-dismiss-tasks title="关闭" aria-label="关闭后台任务">${icon('x',18)}</button></header>
      ${filters}<div class="dd-jobs"></div><footer class="row">${hint}<span class="spacer"></span>${clear}</footer>` :
      `<div class="dd-shell"><div class="dd-top"><h1>后台任务</h1><div class="spacer"></div>${clear}</div>
        <div class="dd-switches">${filters}<span class="spacer"></span>${hint}</div><div class="dd-jobs"></div></div>`;
    const jobs=root.querySelector('.dd-jobs');
    function draw(){
      const next=filter+state.tasks.map(t=>t.id+t.status).join(',');
      if(signature!==next){
        signature=next;
        root.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('active',b.dataset.filter===filter));
        root.querySelector('[data-act=clear]').disabled=!state.tasks.some(t=>t.status==='已完成');
        jobs.innerHTML=state.tasks.filter(t=>filter==='全部'||t.status===filter).map(t=>
          `<div class="panel dd-task" data-task="${t.id}">${icon(t.kind==='生成切片'?'scissors':'file-video',compact?19:22)}
            <div class="dd-rec-main"><strong title="${esc(t.name)}">${esc(t.name)}</strong><small>${esc(t.kind)}</small></div>
            <div class="dd-meter"><i style="width:${t.progress}%"></i></div>
            <span class="${t.status==='已完成'?'dd-success':'muted'}">${t.status==='进行中'?t.progress+'%':t.status}</span>
            ${t.status==='进行中'?button('cancel','x','取消任务'):t.status==='已取消'?button('retry','refresh-ccw','重试'):button('open','monitor-play','查看源素材')}</div>`
        ).join('')||'<div class="dd-empty">暂无任务</div>';
        return;
      }
      // Keep buttons and focus intact while the simulated jobs advance.
      for(const t of state.tasks){
        if(t.status!=='进行中')continue;
        const row=jobs.querySelector(`[data-task="${t.id}"]`);
        if(!row)continue;
        row.querySelector('.dd-meter i').style.width=t.progress+'%';
        row.querySelector('span').textContent=t.progress+'%';
      }
    }
    function handleClick(e){
      const b=e.target.closest('button[data-act],button[data-filter]');if(!b)return;
      if(b.dataset.filter)filter=b.dataset.filter;
      const t=state.tasks.find(t=>t.id===+b.closest('[data-task]')?.dataset.task);
      if(b.dataset.act==='clear')state.tasks=state.tasks.filter(t=>t.status!=='已完成');
      if(b.dataset.act==='cancel')t.status='已取消';
      if(b.dataset.act==='retry'){state.tasks=state.tasks.filter(row=>row!==t);DD.queue(t.name,t.kind,t.mediaId);filter='全部'}
      if(b.dataset.act==='open'){setActive(t.mediaId);go('review');return}
      updateTasks();draw();
    }
    draw();
    root.addEventListener('click',handleClick);
    window.addEventListener('taskprogress',draw);
    return ()=>{
      root.removeEventListener('click',handleClick);
      window.removeEventListener('taskprogress',draw);
    };
  }
  pages.tasks=root=>mountTasks(root);
  DD.mountTaskPanel=root=>mountTasks(root,true);
})();
