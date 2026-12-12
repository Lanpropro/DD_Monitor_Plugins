(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const pages = {};
  const storageKey = document.body.dataset.storage || 'ddcut.preview.v1';
  const cache = new Map();
  function icon(name, size = 18) {
    const key = name + ':' + size;
    if (!cache.has(key)) {
      const symbol = name.split('-').map(part => part[0].toUpperCase() + part.slice(1)).join('');
      const data = lucide.icons[symbol];
      if (!data) console.warn('Missing icon', name);
      const svg = lucide.createElement(data || lucide.icons.Circle);
      svg.setAttribute('width',size);
      svg.setAttribute('height',size);
      svg.setAttribute('stroke-width','1.8');
      svg.setAttribute('aria-hidden','true');
      cache.set(key, svg.outerHTML);
    }
    return cache.get(key);
  }
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[char]);
  const fmt = t => [Math.floor(t/3600),Math.floor(t/60)%60,Math.floor(t)%60]
    .map(value => String(Math.max(0,value)).padStart(2,'0')).join(':');
  const records = [
    ['月光电台 · 和你聊到晚安','星野澪 Mio',3728,'切片素材','12-12 21:05'],
    ['云海之上，解锁新地图！','阿屿今天玩什么',2588,'原版录像','12-12 19:32'],
    ['冬夜歌回｜点一首你喜欢的歌','桃音 Momo',4291,'切片素材','12-12 18:40'],
    ['霓虹夜赛 · 最后一圈逆转','零速漂移',185,'即时重放','12-12 17:16'],
    ['午后咖啡馆，今天读棉花糖','小栗拿铁',2960,'切片素材','12-12 14:30'],
    ['冬季邀请赛 · 总决赛现场','赛事观察室',7208,'原版录像','12-11 20:00'],
    ['慢慢种田的第十七天','一罐青梅',3120,'原版录像','12-11 15:26'],
    ['深夜放送｜电子音乐现场','夜行频率 Rin',1459,'切片素材','12-10 22:15'],
    ['沿着海岸线等一场日落','白川旅行记',613,'本地视频','12-10 17:34']
  ];
  const state = {
    media: [], active:1, time: 1168, projects:[], project:null,
    tasks:[{id:0,name:'晚安电台 · 开场片段.mp4',status:'已完成',kind:'生成切片',progress:100,mediaId:1}],
    settings:{chat:true,sc:true,size:22,speed:1,area:65,weight:true,amount:1,quickLeft:true,keys:{}},
    page:'home', recent:'grid'
  };
  const workspace = $('#workspace');
  const prompt = $('#prompt');
  const defaultPages = [
    ['home','layout-dashboard','总览'],['library','library','素材库'],
    ['review','monitor-play','素材预览'],['editor','scissors','剪辑工程'],['cover','image','封面制作']
  ];
  let cleanup;
  let dismiss;

  function updateBackdrop() {
    const glass = state.settings.background!=='纯色';
    const opacity = state.settings.background==='跟随本体' ? 90 : state.settings.glass;
    document.body.classList.toggle('glass',glass);
    if (glass) document.body.style.setProperty('--veil','rgb(19 22 29 / '+opacity+'%)');
  }

  function save() {
    updateBackdrop();
    DD.host.sync();
    const allDemo = id => id > 0 && id <= records.length;
    const projects = state.projects.filter(p => allDemo(p.mediaId) &&
      !p.edit?.media?.some(id=>!allDemo(id)) &&
      !p.edit?.clips?.some(c => c.media && !allDemo(c.media)));
    try {
      localStorage.setItem(storageKey,JSON.stringify({
        settings:state.settings, projects, project:state.project?.id, recent:state.recent
      }));
    } catch {
      toast('浏览器存储空间不足，修改仅在当前页面生效');
    }
  }
  function toast(message, action, fn) {
    clearTimeout(dismiss);
    const box = $('#notice');
    (prompt.open && !action ? prompt : document.body).append(box);
    box.innerHTML = icon('circle-check',17) + '<span>'+esc(message)+'</span>' +
      (action ? '<button class="text-link">'+esc(action)+'</button>' : '');
    if (action) box.querySelector('button').onclick = () => { box.classList.remove('show'); fn(); };
    box.classList.add('show');
    dismiss = setTimeout(() => box.classList.remove('show'),3400);
  }
  function closeModal() {
    if (prompt.contains($('#notice'))) document.body.append($('#notice'));
    if (prompt.open) prompt.close();
    prompt.replaceChildren();
  }
  function modal(title,body,label,confirm,width=440) {
    closeModal();
    prompt.style.width = width+'px';
    prompt.innerHTML = '<div class="row dlg-head"><h2>'+esc(title)+'</h2><span class="spacer"></span>'+
      '<button class="icon-btn" aria-label="关闭" data-close>'+icon('x')+'</button></div>'+
      '<div class="dlg-body">'+body+'</div>'+
      (label ? '<div class="row dlg-foot"><button class="btn" data-close>取消</button>'+
      '<button class="btn primary" data-yes>'+esc(label)+'</button></div>':'');
    prompt.querySelectorAll('[data-close]').forEach(x=>x.onclick=closeModal);
    const accept = prompt.querySelector('[data-yes]');
    if (accept) accept.onclick = () => {
      if (confirm?.(prompt) !== false && accept.isConnected) closeModal();
    };
    prompt.showModal();
    return prompt;
  }
  prompt.addEventListener('click',event=>{
    const r = prompt.getBoundingClientRect();
    if (event.target === prompt && (event.clientX<r.left || event.clientX>r.right ||
      event.clientY<r.top || event.clientY>r.bottom)) closeModal();
  });
  function nav() {
    const current = state.page === 'projects' ? 'editor' : state.page;
    const link = ([key,glyph,title],compact=false) =>
      '<button class="nav-item'+(current===key?' current':'')+'" data-page="'+key+'"'+
      (current===key?' aria-current="page"':'')+' title="'+title+'" aria-label="'+title+'">'+icon(glyph,18)+
      (compact?'':'<span>'+title+'</span>')+'</button>';
    $('#bar').innerHTML = '<button id="brand" data-page="home" aria-label="DDCut 总览">'+
      '<span class="logomark"><i></i><i></i></span><b>DD<span>Cut</span></b><strong>录制与切片</strong></button>'+
      '<nav>'+defaultPages.map(item=>link(item)).join('')+'</nav><div class="spacer"></div>'+
      '<div class="row nav-tools">'+link(['inputs','radio-tower','外部输入'])+
      link(['tasks','list-checks','后台任务'])+'<i class="sep"></i>'+link(['settings','settings','插件设置'],true)+'</div>';
    updateTasks();
  }
  function updateTasks() {
    $('#bar [data-page="tasks"]')?.classList.toggle('pending',state.tasks.some(t=>t.status==='进行中'));
  }
  function go(page,section) {
    if(page==='tasks' && DD.showTasks)return DD.showTasks();
    if(page==='settings' && section && DD.openSettings)return DD.openSettings(section);
    if (!pages[page]) page = 'home';
    if (state.page === 'editor' && page === 'cover' && state.project && state.active!==state.project.mediaId) {
      state.active=state.project.mediaId;
      state.time=0;
    }
    const hash = '#'+page+(section?'/'+encodeURIComponent(section):'');
    if (location.hash!==hash) history.pushState(null,'',hash);
    render();
  }
  function render() {
    const [route,section] = location.hash.slice(1).split('/');
    if(route==='tasks' && DD.showTasks) {
      history.replaceState(null,'','#'+state.page);
      if (!workspace.firstElementChild) render();
      requestAnimationFrame(DD.showTasks);
      return;
    }
    if (typeof cleanup === 'function') cleanup();
    cleanup = null;
    closeModal();
    state.page = Object.hasOwn(pages,route) ? route : 'home';
    nav();
    const root = document.createElement('div');
    root.className='page-root';
    root.dataset.view = state.page;
    workspace.replaceChildren(root);
    cleanup = pages[state.page](root,section ? decodeURIComponent(section) : '');
    save();
  }
  document.addEventListener('click', event=>{
    const link = event.target.closest('[data-page]');
    if (link) go(link.dataset.page, link.dataset.section);
  });
  window.addEventListener('popstate',render);
  window.addEventListener('pagehide',save);

  let taskId=0;
  function queue(name,kind='视频导出',mediaId=state.active) {
    const task = {id:++taskId,name,kind,start:Date.now(),status:'进行中',progress:0,mediaId};
    state.tasks.unshift(task);
    if(!document.querySelector('#task-panel:popover-open'))toast('已加入演示任务', '查看任务',()=>go('tasks'));
    updateTasks();
    const timer = setInterval(()=>{
      if (task.status!=='进行中') return clearInterval(timer);
      task.progress=Math.min(100,Math.floor((Date.now()-task.start)/100));
      if (task.progress===100) {
        task.status='已完成';
        clearInterval(timer);
        updateTasks();
        if(!document.querySelector('#task-panel:popover-open'))toast('演示任务已完成', '后台任务',()=>go('tasks'));
      }
      window.dispatchEvent(new Event('taskprogress'));
    },200);
  }
  function newProject(ranges=[],title='',resolution='1920 × 1080') {
    const media = state.media.find(m=>m.id===state.active);
    const project = {id:Date.now(),title:title || media.title+' · 剪辑工程',mediaId:media.id,ranges,resolution};
    state.projects.unshift(project);
    state.project=project;
    go('editor');
  }
  function importFiles(callback) {
    const input=document.createElement('input');
    input.type='file';
    input.accept='video/*,.mkv,.m4v,.webm';
    input.multiple=true;
    input.onchange=async()=>{
      const imported=[];
      for (const file of input.files) {
        const url=URL.createObjectURL(file);
        const v=document.createElement('video');
        v.muted=true;
        v.preload='auto';
        const metadata=await new Promise(resolve=>{
          const timer=setTimeout(()=>resolve(false),8000);
          v.onloadeddata=()=>{clearTimeout(timer);resolve(true)};
          v.onerror=()=>{clearTimeout(timer);resolve(false)};
          v.src=url;
        });
        if (!metadata || !isFinite(v.duration) || !v.duration) {
          URL.revokeObjectURL(url);
          continue;
        }
        const canvas=document.createElement('canvas');
        canvas.width=480; canvas.height=270;
        canvas.getContext('2d').drawImage(v,0,0,480,270);
        imported.push({id:Date.now()+imported.length,title:file.name,src:canvas.toDataURL('image/jpeg',.84),
          author:'本地导入',date:'刚刚',video:url,duration:v.duration,kind:'本地视频',size:file.size});
      }
      if (!imported.length) return toast('浏览器无法读取该视频，请尝试 H.264 MP4 或 WebM');
      state.media.unshift(...imported);
      state.active=imported[0].id;
      state.time=0;
      if (callback) callback(imported);
      else render();
      toast('已在此页面载入 '+imported.length+' 个本地视频');
    };
    input.click();
  }
  function start() {
    let saved = {};
    try {saved=JSON.parse(localStorage.getItem(storageKey)) || {};} catch {}
    const prefs=state.settings;
    const mergedKeys=Object.assign(prefs.keys,saved.settings?.keys);
    Object.assign(prefs,saved.settings,{keys:mergedKeys});
    state.recent=saved.recent || 'grid';
    state.projects=saved.projects || [
      {id:1,title:'月光电台 · 晚安片段',mediaId:1,ranges:[{start:1120,end:1170},{start:2020,end:2060}]},
      {id:2,title:'周末歌回精选',mediaId:3,ranges:[{start:325,end:421}]}
    ];
    state.project=state.projects.find(p=>p.id===saved.project) || state.projects[0];
    if(window.radioImage) {
      const bytes=Uint8Array.from(atob(window.radioImage.split(',')[1]), c=>c.charCodeAt(0));
      window.radioImage=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
    }
    document.body.style.setProperty('--backdrop','url("'+(window.radioImage || 'assets/radio.png')+'")');
    const atlas=new Image();
    atlas.onload=()=>{
      const images=records.map((record,i)=>{
        const canvas=document.createElement('canvas');
        canvas.width=552; canvas.height=310;
        const [x,y]=[Math.round(i%3*atlas.width/3)+2,Math.round(Math.floor(i/3)*atlas.height/3)+2];
        canvas.getContext('2d').drawImage(atlas,x,y,552,310,0,0,552,310);
        return canvas.toDataURL('image/jpeg',.95);
      });
      state.media=records.map(([title,author,duration,kind,date],i)=>({
        id:i+1,title,author,duration,kind,date,src:i?images[i]:(window.radioImage || 'assets/radio.png'),
        avatar:images[i],live:i===2||i===7, size:Math.floor(duration*1189783)
      }));
      DD.host.mount();
      render();
    };
    atlas.onerror=()=>{ workspace.textContent='素材加载失败，请重新打开本地预览。'; };
    atlas.src=window.clipSheet || 'assets/clips.png';
  }
  window.DD={pages,state,start,icon,esc,fmt,save,render,modal,closeModal,go,queue,toast,importFiles,newProject,updateTasks};
})();
