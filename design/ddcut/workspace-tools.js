// Work from the current page without replacing its preview, selection or undo stack.
(() => {
  const {icon, state} = DD;
  const panel=document.querySelector('#task-panel');
  const workspace=document.querySelector('#workspace');
  const sections={
    review:'素材预览',editor:'快捷键',cover:'快捷键',
    library:'本体录制',projects:'快捷键',inputs:'本体录制'
  };
  DD.pageActions=()=>{
    const page=state.page;
    const button=(props,title,glyph,text='')=>
      `<button class="icon-btn" ${props} title="${title}" aria-label="${title}">${icon(glyph,17)}${text}</button>`;
    const settings=page==='home'? 'data-page="settings"':'data-quick-settings';
    const label=sections[page]?'插件设置 · '+sections[page]:'插件设置';
    return `<span class="route-actions">
      ${page==='editor' && state.media.length?button('data-page="cover" data-section="editor"','用工程源素材制作封面','image','<span>封面</span>')+'<i class="sep"></i>':''}
      ${button('data-task-toggle popovertarget="task-panel"','后台任务','list-checks',page==='home'?'<span>后台任务</span>':'')}
      ${page==='settings'?'':button(settings,label,'settings')}
    </span>`;
  };

  // Native light dismissal handles outside clicks, the invoker and Escape.
  let unmount;
  const trigger=()=>[...workspace.querySelectorAll('[data-task-toggle]')].find(el=>el.checkVisibility({visibilityProperty:true}));
  DD.showTasks=()=>{
    const button=trigger();
    if(button && !panel.matches(':popover-open'))panel.showPopover({source:button});
  };
  panel.addEventListener('beforetoggle',event=>{
    if(event.newState==='closed') {
      unmount?.();
      unmount=null;
      return;
    }
    unmount=DD.mountTaskPanel(panel);
    const button=trigger();
    const rect=button.getBoundingClientRect();
    const edge=button.closest('.ed-head,.rv-head,.ut-inspect')?.getBoundingClientRect().right ?? rect.right;
    const inset=workspace.getBoundingClientRect().left+12;
    panel.style.right=`clamp(12px, ${innerWidth-edge}px, 100vw - ${inset}px - var(--task-width))`;
    panel.style.top=Math.min(94,Math.max(10,rect.bottom+7))+'px';
  });
  panel.addEventListener('toggle',()=>{
    if(panel.matches(':popover-open')) {
      document.querySelector('#notice').classList.remove('show');
      panel.focus({preventScroll:true});
    }
  });
  panel.addEventListener('click',event=>{
    if(event.target.closest('[data-dismiss-tasks]'))panel.hidePopover();
  });
  panel.addEventListener('keydown',event=>event.stopPropagation());
  window.addEventListener('keydown',event=>{
    // Cancel/retry replaces a row. The editor must not receive Delete after focus falls back to the body.
    if(panel.matches(':popover-open') && !panel.contains(event.target))event.stopPropagation();
  },true);
  window.addEventListener('resize',()=>panel.hidePopover());

  DD.openSettings=section=>{
    const page=workspace.firstElementChild;
    const dialog=DD.modal('插件设置','<div class="quick-settings"></div>',null,null,960);
    DD.pages.settings(dialog.querySelector('.quick-settings'),section);
    if(section==='快捷键') {
      const firstKey=state.page==='cover'?'cover_remove':'project_play';
      dialog.querySelector(`[data-key="${firstKey}"]`).closest('.ut-section').scrollIntoView({block:'start'});
    }
    dialog.addEventListener('close',()=>page.dispatchEvent(new Event('settingschanged')),{once:true});
  };
  workspace.addEventListener('click',event=>{
    if(event.target.closest('[data-quick-settings]'))DD.openSettings(sections[state.page]);
  });
})();
