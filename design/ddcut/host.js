// The host stays mounted when the user changes pages inside DDCut.
(() => {
  const {state, icon, esc, go, modal} = DD;
  const host = document.querySelector('#host');
  const title = document.querySelector('#window-title');
  const compact = matchMedia('(max-width: 979px)');
  const groups = ['音乐现场', '游戏与赛事', '默认关注'];
  const folded = new Set([0,1]);
  let rooms, feed, search, toggle, collapsed, liveOnly=false, lastSolo, lastCollapse;
  const tool = (action, glyph, label) =>
    `<button data-host="${action}" aria-label="${label}" title="${label}">${icon(glyph,16)}</button>`;
  const rail = (glyph, label, action) => action ?
    `<button data-host="${action}" aria-label="${label}" title="${label}">${icon(glyph,18)}</button>` :
    `<span title="${label} · 本体功能">${icon(glyph,18)}</span>`;

  function avatar(item) {
    return `<span class="host-avatar"><img src="${item.avatar}" alt=""><i>${icon('tv',10)}</i></span>`;
  }
  function card(room) {
    const label=esc(room.author);
    return `<button class="host-room" data-room="${room.id}" title="${label} · ${esc(room.title)}">
      <img class="host-cover" src="${room.src}" alt="">${avatar(room)}
      <span class="host-info"><b>${label}</b><small>${esc(room.title)}</small></span>
      <span class="host-status${room.live?' live':''}">${room.live?'直播中':'未开播'}</span>
    </button>`;
  }
  function list() {
    const query=search.value.trim().toLowerCase();
    const folders=host.querySelector('[data-host=folders]');
    folders.disabled=liveOnly||!!query;
    folders.innerHTML=icon(folded.size?'chevrons-down':'chevrons-up',16);
    folders.title=folded.size?'展开所有分组':'收起所有分组';
    const visible=rooms.filter(m=>(!liveOnly||m.live) &&
      (collapsed || (m.author+' '+m.id+' '+m.title).toLowerCase().includes(query)));
    if(collapsed || query || liveOnly) {
      feed.innerHTML=visible.map(card).join('');
    } else {
      feed.innerHTML=groups.map((name,i)=>{
        const rows=visible.filter(r=>r.group===i);
        const open=!folded.has(i);
        return `<button class="host-folder" data-group="${i}" aria-expanded="${open}">
          ${icon('folder',15)}${icon(open?'chevron-down':'chevron-right',12)} ${name} · ${rows.length}
          </button>${open?rows.map(card).join(''):''}`;
      }).join('');
    }
    if(!feed.children.length) feed.innerHTML='<small class="muted">暂无匹配</small>';
  }
  function setCollapsed(value) {
    collapsed=value;
    host.classList.toggle('expanded',!value);
    toggle.innerHTML=icon(value?'panel-left-open':'panel-left-close',16);
    toggle.title=value?'展开关注栏':'收起关注栏';
    toggle.setAttribute('aria-label',toggle.title);
    toggle.setAttribute('aria-expanded',String(!value));
    list();
  }
  function sync() {
    const {solo,collapse}=state.settings;
    if(!toggle || (solo===lastSolo && collapse===lastCollapse)) return;
    document.body.classList.toggle('solo',solo);
    setCollapsed(collapse);
    lastSolo=solo;
    lastCollapse=collapse;
  }
  function mount() {
    const byId=id=>state.media.find(m=>m.id===id);
    rooms=[1,3,5,8,2,4,6,7,9].map(id=>({...byId(id),group:[5,8].includes(id)?0:[4,6].includes(id)?1:2}));
    title.innerHTML=`<i>DD</i> DD监控室CE<span class="spacer"></span>
      <div aria-hidden="true">${icon('minus',12)}${icon('copy',11)}${icon('x',13)}</div>`;
    host.innerHTML=`<nav id="host-rail" aria-label="本体功能">
      ${rail('heart','关注直播','search')}${rail('layout-grid','画面布局')}<hr>
      ${rail('radio','直播')}${rail('scissors','录制与切片','home')}
      ${rail('languages','翻译')}${rail('globe','平台')}${rail('circle-play','回放')}
      ${rail('flag-triangle-right','赛事')}${rail('audio-lines','音频')}
      <div class="spacer"></div><hr>
      ${rail('panels-right-bottom','窗口布局')}${rail('trash-2','回收站')}${rail('sliders-horizontal','控制栏')}
      ${rail('history','历史记录')}${rail('picture-in-picture','画中画')}<hr>
      ${rail('square-activity','主播监控','live')}${rail('bell','通知中心')}
      ${rail('contrast','外观')}${rail('settings','设置')}
    </nav>
    <section id="follow" aria-label="关注列表">
      <div class="host-head">
        <strong>关注 <small>${rooms.length}</small></strong>
        ${tool('add','plus','添加与导入')}${tool('manage','ellipsis','关注管理')}${tool('toggle','panel-left-open','展开关注栏')}
      </div>
      <input type="search" aria-label="搜索关注" placeholder="搜索主播 / 房间号 / 标题">
      <div class="host-filters">${tool('all','tv-minimal-play','全部直播间')}${tool('live','radio','仅直播中')}
        <span class="spacer"></span>${tool('folders','chevrons-down','展开或收起全部分组')}${tool('refresh','refresh-cw','刷新列表')}
      </div>
      <div class="host-list"></div>
      <div class="host-profile">${avatar(rooms[0])}<span>本地预览<small>演示账号</small></span>${icon('tv',14)}</div>
    </section>`;
    toggle=host.querySelector('#follow [data-host=toggle]');
    search=host.querySelector('input');
    feed=host.querySelector('.host-list');
    search.oninput=list;
    function filter(live) {
      liveOnly=live;
      host.querySelector('#follow [data-host=live]').classList.toggle('active',live);
      host.querySelector('[data-host=all]').classList.toggle('active',!live);
      list();
    }
    const initial=new URLSearchParams(location.search).get('follow');
    const requested=initial==='expanded'||initial==='compact';
    if(requested)state.settings.solo=false;
    sync();
    if(requested)setCollapsed(initial==='compact');
    filter(false);
    host.onclick=e=>{
      const button=e.target.closest('button');
      if(!button)return;
      const {host:action,room,group}=button.dataset;
      if(action==='toggle') {
        setCollapsed(!collapsed);
        if(!button.matches(':focus-visible'))button.blur();
      }
      if(action==='search') {
        if(collapsed)setCollapsed(false);
        search.focus();
      }
      if(action==='home')go('home');
      if(action==='live'||action==='all') {
        if(collapsed)setCollapsed(false);
        filter(action==='live');
      }
      if(action==='refresh') {
        search.value='';
        filter(false);
      }
      if(action==='folders') {
        if(folded.size)folded.clear();else groups.forEach((_,i)=>folded.add(i));
        list();
      }
      if(group!=null) {
        if(folded.has(+group))folded.delete(+group);else folded.add(+group);
        list();
      }
      if(room) {
        const media=byId(+room);
        modal(media.author,`<div class="host-detail"><img src="${media.src}" alt=""><b>${esc(media.title)}</b>
          <small class="muted">最近素材 · ${media.date} · ${DD.fmt(media.duration)}</small></div>`,'打开素材预览',()=>{
          if(state.active!==media.id)state.time=0;
          state.active=media.id;
          if(compact.matches)setCollapsed(true);
          go('review');
        });
      }
      if(action==='add'||action==='manage') {
        modal(button.title,'<p>关注列表使用示例主播。添加房间、导入和管理关注需要在 DD监控室CE 本体中操作。</p>');
      }
    };
    document.addEventListener('pointerdown',e=>{
      if(!collapsed && compact.matches && e.target.closest('#plugin-frame')) setCollapsed(true);
    });
    host.addEventListener('keydown',e=>{
      if(e.key==='Escape'&&!collapsed)setCollapsed(true);
      e.stopPropagation();
    });
  }
  DD.host={mount,sync};
})();
