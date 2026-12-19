(() => {
  const {icon, state} = DD;
  const workspace=document.querySelector('#workspace');
  const list=document.querySelector('#page-list');
  const variants={A:'总览返回',B:'标题下拉',C:'剪刀菜单'};
  const query=new URLSearchParams(location.search);
  if(!query.has('variant')) {
    document.body.classList.add('focused');
    document.title='录制与切片 · DD监控室CE';
  }
  const pages={
    home:['总览','layout-dashboard'],library:['素材库','library'],review:['素材预览','monitor-play'],
    editor:['剪辑工程','scissors'],projects:['工程列表','folder-open'],cover:['封面制作','image'],
    inputs:['外部输入','radio-tower'],tasks:['后台任务','list-checks'],settings:['插件设置','settings']
  };
  const compare=document.createElement('section');
  compare.id='compare';
  compare.innerHTML='方案 '+Object.entries(variants).map(([id,label])=>
    `<button data-variant="${id}" title="${label}" aria-label="${id} · ${label}">${id}</button>`
  ).join('')+'<output></output>';
  let anchor;
  function close() {
    list.hidePopover();
  }
  function variant(key) {
    close();
    document.body.dataset.mode=key;
    compare.querySelector('output').textContent=variants[key];
    for(const el of compare.querySelectorAll('button')) el.setAttribute('aria-pressed',String(el.dataset.variant===key));
    const scissors=document.querySelector('#host-rail [data-host=home]');
    scissors.title=key==='C'?'切换录制与切片页面':'录制与切片';
    scissors.setAttribute('aria-label',scissors.title);
  }
  compare.onclick=e=>{
    const key=e.target.dataset.variant;
    if(!key)return;
    variant(key);
    const url=new URL(location.href);
    url.searchParams.set('variant',key);
    url.searchParams.delete('open');
    history.replaceState(null,'',url);
  };

  function open(button) {
    if(list.matches(':popover-open'))return close();
    anchor=button;
    const side=button.hasAttribute('data-host');
    const rect=button.getBoundingClientRect();
    list.innerHTML='<header>录制与切片</header>'+Object.entries(pages).map(([page,[title,glyph]])=>{
      const current=state.page===page;
      return (page==='inputs'||page==='library'?'<hr>':'')+
        `<button data-page="${page}" ${current?'aria-current="page"':''}>${icon(glyph,17)}${title}${current?icon('check',16):''}</button>`;
    }).join('');
    // Register the invoker so light dismissal doesn't reopen it on the same click.
    button.popoverTargetElement=list;
    list.showPopover({source:button});
    list.style.left=Math.min(innerWidth-list.offsetWidth-10,side?rect.right+10:rect.left)+'px';
    list.style.top=Math.max(8,Math.min(innerHeight-list.offsetHeight-8,side?rect.top:rect.bottom+6))+'px';
    button.setAttribute('aria-expanded','true');
    list.querySelector('[aria-current]').focus();
  }
  list.addEventListener('beforetoggle',e=>{
    if(e.newState==='closed' && anchor) {
      anchor.setAttribute('aria-expanded','false');
      anchor.popoverTargetElement=null;
    }
  });
  list.addEventListener('keydown',e=>{
    e.stopPropagation();
    if(!['ArrowUp','ArrowDown'].includes(e.key))return;
    e.preventDefault();
    const buttons=[...list.querySelectorAll('button')];
    const current=buttons.indexOf(document.activeElement);
    buttons[(current+(e.key==='ArrowUp'?-1:1)+buttons.length)%buttons.length].focus();
  });
  list.onclick=e=>{
    const item=e.target.closest('button');
    if(!item)return;
    close();
    if(item.dataset.page===state.page)e.stopPropagation();
  };
  document.addEventListener('click',e=>{
    const button=e.target.closest('[data-switch-page], #host-rail [data-host=home]');
    if(!button || (button.hasAttribute('data-host')&&document.body.dataset.mode!=='C'))return;
    e.preventDefault();
    e.stopPropagation();
    open(button);
  },true);
  window.addEventListener('resize',close);

  function decorate(root) {
    let heading=root.querySelector('.dd-top h1,.ut-left h3,.ut-nav h2,.ut-inputs header h2,.rv-list .rv-head strong,.ed-left .ed-head h3');
    const home=state.page==='home';
    const title=home?'录制与切片':pages[state.page][0];
    if(!heading) {
      const empty=root.querySelector('.page-root > :is(.rv-empty,.ed-empty)');
      if(!empty)return;
      heading=document.createElement('h2');
      heading.textContent=title;
      empty.before(heading);
    }
    const back=home?'':`<button data-route-home data-page="home" aria-label="返回总览" title="返回总览">${icon('arrow-left',17)}</button>`;
    const switcher='<button data-switch-page aria-haspopup="true" aria-expanded="false" title="切换页面" aria-label="切换页面">';
    const normal=home?title:heading.textContent;
    heading.classList.add('route-title');
    heading.innerHTML=back+`<span class="route-name">${normal}</span>`+switcher+title+icon('chevron-down',16)+'</button>';
    const screen=root.querySelector('.ed-screen .ed-head,.rv-screen .rv-head');
    if(screen)screen.insertAdjacentHTML('afterbegin',`<span class="route-title route-extra">${back}${switcher}${icon('layout-grid',16)}</button></span>`);
    const actions=DD.pageActions();
    const bar=root.querySelector('.dd-top .spacer,.ut-inputs header .spacer,.ed-right .ed-head .spacer,.rv-insp .rv-head .spacer');
    if(bar)bar.insertAdjacentHTML('afterend',actions);
    if(screen)screen.lastElementChild.insertAdjacentHTML('beforebegin',actions);
    if(heading.parentElement.matches('.page-root'))heading.insertAdjacentHTML('beforeend','<span class="spacer"></span>'+actions);
    if(state.page==='cover' && location.hash==='#cover/editor'){
      heading.insertAdjacentHTML('afterend',`<button class="btn return-editor" data-page="editor">${icon('scissors',16)}返回剪辑工程</button>`);
    }
  }
  const inputs=new MutationObserver(()=>decorate(workspace));
  new MutationObserver(()=>{
    close();
    document.querySelector('#task-panel').hidePopover();
    inputs.disconnect();
    if(!compare.isConnected) {
      document.querySelector('#window-title .spacer').before(compare);
      variant(Object.hasOwn(variants,query.get('variant'))?query.get('variant'):'A');
      if(query.get('open')==='tasks')requestAnimationFrame(DD.showTasks);
      if(query.get('open')==='1')requestAnimationFrame(()=>{
        const buttons=[...document.querySelectorAll('[data-switch-page], #host-rail [data-host=home]')];
        const target=buttons.find(b=>b.offsetWidth&&getComputedStyle(b).visibility==='visible'&&b.hasAttribute('data-switch-page')) ||
          buttons.find(b=>b.offsetWidth&&document.body.dataset.mode==='C');
        if(target)open(target);
      });
    }
    decorate(workspace);
    if(state.page==='inputs')inputs.observe(workspace.firstElementChild,{childList:true});
  }).observe(workspace,{childList:true});
})();
