(() => {
  'use strict';
  const {state, icon, go, toast, modal, esc, fmt} = window.DD;
  const prefs = state.settings;
  const defaults = {
    takeover: true, mode: '仅切片', format: 'MP4', codec: '原始流直存', highest: true,
    diskLimit: 1024, replay: true, replayMinutes: 3, segment: 6, collectChat: true, liveMarks: true,
    showQuick: true, quickLeft: true, homeSC: true, volume: 50, follow: true, opacity: 100,
    offset: 0, count: 3, threshold: 80, keywords: '', background: '跟随本体', glass: 85,
    solo: false, collapse: true, links: false
  };
  for (const [key, value] of Object.entries(defaults)) prefs[key] ??= value;
  const keyGroups = {
    '素材预览': [
      ['play', '播放 / 暂停', 'Space'], ['mark', '添加标记', 'M'], ['in', '设置入点', 'I'],
      ['out', '设置出点', 'O'], ['back', '后退 1 秒', 'Left'], ['forward', '前进 1 秒', 'Right'],
      ['back_long', '后退 10 秒', 'Shift+Left'], ['forward_long', '前进 10 秒', 'Shift+Right']
    ],
    '剪辑工程': [
      ['project_play', '播放 / 暂停', 'Space'], ['project_back', '后退 5 秒', 'J'], ['project_forward', '前进 5 秒', 'L'],
      ['project_split', '在播放头处分割', 'S'], ['project_knife', '剃刀工具', 'C'], ['project_select', '选择工具', 'V'],
      ['project_track', '添加轨道', 'T'], ['project_snap', '切换吸附', 'N'], ['project_zoom_in', '放大时间轴', '='],
      ['project_zoom_out', '缩小时间轴', '-'], ['project_zoom_fit', '显示完整工程', '0'],
      ['project_remove', '移除片段', 'Delete'], ['project_duplicate', '复制片段', 'Ctrl+D'],
      ['project_undo', '撤销', 'Ctrl+Z'], ['project_redo', '重做', 'Ctrl+Shift+Z'], ['project_save', '保存工程', 'Ctrl+S']
    ],
    '封面制作': [
      ['cover_remove', '删除元素', 'Delete'], ['cover_remove_alt', '删除元素（备用）', 'Backspace'],
      ['cover_undo', '撤销', 'Ctrl+Z'], ['cover_redo', '重做', 'Ctrl+Shift+Z']
    ]
  };
  const keyDefaults = {zoom:'Alt', pan:'Shift'};
  for (const [, bindings] of Object.entries(keyGroups)) {
    for (const [key, , value] of bindings) keyDefaults[key] = value;
  }
  const keys = prefs.keys ||= {};
  for (const [key, value] of Object.entries(keyDefaults)) keys[key] ??= value;
  function keyName(event) {
    if (['Control', 'Shift', 'Alt', 'Meta'].includes(event.key)) return '';
    const key = event.key === ' ' ? 'Space' : event.key.replace(/^Arrow/, '');
    return [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift',
      event.metaKey && 'Meta', key.length === 1 ? key.toUpperCase() : key].filter(Boolean).join('+');
  }
  DD.matchKey = (event, key) => !!keys[key] && keyName(event).toLowerCase() === keys[key].toLowerCase();
  const action = (key, mark, text, cls = 'btn') =>
    '<button class="' + cls + '" data-util="' + key + '" title="' + esc(text) + '" aria-label="' + esc(text) + '">' +
    (mark ? icon(mark, 16) : '') + (cls.includes('icon-btn') ? '' : esc(text)) + '</button>';
  const tool = (key, mark, text, pressed = false) => action(key, mark, text, 'icon-btn' + (pressed ? ' active' : ''));
  const switcher = (key, title) => '<input type="checkbox" class="ut-switch" aria-label="' + title +
    '" data-pref="' + key + '" ' + (prefs[key] ? 'checked' : '') + '>';
  const activeMedia = () => state.media.find(item => item.id === state.active) || state.media[0];
  const clamp = (number, min, max) => Math.min(max, Math.max(min, number));
  const options = (items, current) => items.map(name => '<option' + (current == name ? ' selected' : '') +
    '>' + esc(String(name)) + '</option>').join('');

  DD.pages.settings = (root, section) => {
    const categories = [
      ['录制', '本体录制', 'circle-dot'], ['', '切片录制', 'clapperboard'],
      ['总览', '快捷回看', 'history'], ['创作', '素材预览', 'monitor-play'],
      ['', '剪辑工程', 'scissors'], ['', '封面制作', 'image'],
      ['通用', '独立窗口', 'panels-top-left'], ['', '外观', 'palette'], ['', '快捷键', 'keyboard']
    ];
    const labels = {录制:'本体录制', 弹幕:'素材预览', 总览:'快捷回看', 亮点:'素材预览'};
    let tab = labels[section] || section;
    if (!categories.some(([, id]) => id === tab)) tab = '本体录制';
    root.innerHTML = `<div class="ut-page"><div class="ut-settings">
      <aside class="panel ut-nav"><h2>插件设置</h2>${categories.map(([group, id, glyph]) =>
        `${group ? '<h5>' + group + '</h5>' : ''}<button data-tab="${id}">${icon(glyph,17)}${id}</button>`).join('')}</aside>
      <section class="ut-pref-main"></section></div></div>`;
    const main = root.querySelector('.ut-pref-main');
    const group = (title, content, aux = '') =>
      `<section class="panel ut-section"><h3>${title}<span class="spacer"></span>${aux}</h3>${content}</section>`;
    const row = (title, control, hint = '', disabled = false) =>
      `<div class="ut-field"><div>${title}${hint ? '<small>' + hint + '</small>' : ''}</div>
       <fieldset ${disabled ? 'disabled' : ''}>${control}</fieldset></div>`;
    const toggle = (key, title, hint, disabled) => row(title, switcher(key, title), hint, disabled);
    const select = (key, title, choices, hint, disabled) => row(title,
      `<select data-pref="${key}" aria-label="${title}">${options(choices, prefs[key])}</select>`, hint, disabled);
    const number = (key, title, min, max, unit, step = 1, disabled = false) => row(title,
      `<input data-pref="${key}" type="number" min="${min}" max="${max}" step="${step}" aria-label="${title}" value="${prefs[key]}"> ${unit}`, '', disabled);
    const slider = (key, title, min, max, unit, step = 1) => row(title,
      `<input type="range" min="${min}" max="${max}" step="${step}" value="${prefs[key]}" data-pref="${key}" aria-label="${title}">
        <output>${prefs[key]}${unit}</output>`);
    const launch = (page, title, hint, glyph) => group(title, row(hint, action(page, glyph, '前往' + title, 'btn primary')));
    const screens = {
      本体录制: () => group('录制方式',
        toggle('takeover', '接管本体录制设置', '关闭后，新录制使用本体的保存格式和目录。') +
        select('mode', '格子录制方式', ['仅本体', '仅切片', '同时录制'], prefs.takeover ? '' : '当前使用本体录制', !prefs.takeover)) +
        group('本体录像', select('format', '输出格式', ['MP4', 'MKV', 'FLV', 'TS']) +
          select('codec', '编码方式', ['原始流直存', 'H.264 重编码']) +
          toggle('highest', '锁定可用最高画质') + number('diskLimit', '磁盘空间警戒线', 0, 999999, 'MB')) +
        group('即时回放', toggle('replay', '启用即时回放') + number('replayMinutes', '保留最近', 1, 60, '分钟', 1, !prefs.replay)),
      切片录制: () => group('HLS 归档', row('保存目录', `<input data-pref="directory" aria-label="切片保存目录" placeholder="沿用本体录像目录" value="${esc(prefs.directory || '')}">`) +
        number('segment', '目标分段时长', 1, 60, '秒') + toggle('collectChat', '采集弹幕', '用于弹幕回放和亮点推荐。') +
        toggle('liveMarks', '直播控制栏标记', '标记会同步到素材预览时间轴。')),
      快捷回看: () => group('显示与布局', toggle('showQuick', '显示快捷回看') + toggle('quickLeft', '快捷回看放在左侧', '', !prefs.showQuick) +
        `<div class="ut-layout ${prefs.quickLeft ? 'ut-flip' : ''}"><div>${icon('library',20)}最近素材</div>
        ${prefs.showQuick ? '<div>' + icon('play',20) + '快捷回看</div>' : ''}</div>`) +
        group('弹幕与音量', toggle('homeSC', '显示醒目留言（SC）') + slider('volume', '默认音量', 0, 100, '%')),
      素材预览: () => group('预览弹幕',
        toggle('chat', '显示弹幕') + toggle('sc', '显示醒目留言（SC）', '', !prefs.chat) +
        slider('size', '字号', 14, 48, ' px') + slider('speed', '速度', .5, 2, '×', .1) +
        slider('area', '显示区域', 10, 100, '%', 5) + slider('opacity', '不透明度', 10, 100, '%') +
        number('offset', '时间偏移', -120, 120, '秒', .1) + toggle('follow', '列表跟随播放'),
        action('resetChat', 'rotate-ccw', '恢复默认')) +
        group('亮点推荐', toggle('weight', 'SC 参与排序', '按 30 秒窗口统计，每条普通弹幕计 1 分。') +
        number('count', '每条 SC', 0, 50, '分', .1, !prefs.weight) + number('amount', '每 ¥10', 0, 30, '分', .1, !prefs.weight) +
        slider('threshold', '峰值阈值', 50, 100, '%') +
        row('筛选关键词', `<input data-pref="keywords" aria-label="筛选关键词" placeholder="多个词用逗号分隔" value="${esc(prefs.keywords)}">`)),
      剪辑工程: () => launch('editor', '剪辑工程', '在工程检查器中调整画幅、帧率与导出编码。', 'scissors'),
      封面制作: () => launch('cover', '封面制作', '在封面制作中调整画幅、图层与导出格式。', 'image'),
      独立窗口: () => group('窗口行为', toggle('solo', '启用独立窗口', '在本页预览独立窗口布局，隐藏本体功能栏和关注列表。') +
        toggle('collapse', '打开插件时收起关注栏', '在主窗口中将关注列表收起为头像栏。', prefs.solo)),
      外观: () => group('插件背景', select('background', '背景材质', ['跟随本体','毛玻璃','纯色']) +
        (prefs.background === '毛玻璃' ? slider('glass', '毛玻璃不透明度', 20, 100, '%') : '')),
      快捷键: () => group('轨道操作', [['zoom','时间轴缩放'], ['pan','时间轴横移']].map(([id, title]) =>
        row(title, `<select data-wheel="${id}" aria-label="${title}">${options(['Alt','Shift','Ctrl'], keys[id])}</select> + 滚轮`)).join(''),
        action('resetKeys', 'rotate-ccw', '恢复默认')) + Object.entries(keyGroups).map(([name, bindings]) =>
        group(name, bindings.map(([id, title]) => row(title,
          `<button class="ut-key" data-key="${id}" title="点击后按下新的快捷键">${esc(keys[id])}</button>`)).join(''))).join('')
    };
    function draw(keepScroll = false) {
      const scroll = main.scrollTop;
      for (const item of root.querySelectorAll('[data-tab]')) item.classList.toggle('active', item.dataset.tab === tab);
      main.innerHTML = `<header class="row"><h2>${tab}</h2><span class="spacer"></span>
        <span class="muted">${icon('check', 14)} 本次预览内生效</span>
        ${root.matches('.page-root') && DD.pageActions ? DD.pageActions() : ''}</header>${screens[tab]()}`;
      main.scrollTop = keepScroll ? scroll : 0;
    }
    draw();
    if (section === '亮点') main.scrollTop = main.scrollHeight;
    root.querySelector('.ut-settings').onclick = event => {
      const item = event.target.closest('button');
      if (!item) return;
      const {tab: next, util, key} = item.dataset;
      if (next) { tab = next; draw(); }
      if (util === 'editor' || util === 'cover') go(util);
      if (util === 'resetChat') {
        Object.assign(prefs, {size:22, speed:1, area:65, opacity:100, offset:0});
        DD.save();
        draw(true);
      }
      if (util === 'resetKeys') { Object.assign(keys, keyDefaults); DD.save(); draw(true); toast('快捷键已恢复'); }
      if (!key) return;
      item.textContent = '请按键…';
      item.classList.add('active');
      item.onblur = () => {
        item.textContent = keys[key];
        item.classList.remove('active');
        item.onkeydown = null;
      };
      item.onkeydown = e => {
        e.preventDefault();
        e.stopPropagation();
        if (e.key === 'Escape') return item.blur();
        const value = keyName(e);
        if (!value) return;
        const group = Object.values(keyGroups).find(rows => rows.some(([id]) => id === key));
        const clash = group.find(([id]) => id !== key && keys[id] === value);
        if (clash) return toast('已用于「' + clash[1] + '」');
        keys[key] = value;
        DD.save();
        item.blur();
      };
    };
    main.oninput = ({target}) => {
      if (target.type !== 'range') return;
      const key = target.dataset.pref;
      prefs[key] = Number(target.value);
      target.nextElementSibling.textContent = target.value + ({speed:'×',size:' px'}[key] || '%');
    };
    main.onchange = ({target}) => {
      const {pref, wheel} = target.dataset;
      if (wheel) {
        const other = wheel === 'zoom' ? 'pan' : 'zoom';
        if (keys[other] === target.value) keys[other] = keys[wheel];
        keys[wheel] = target.value;
        DD.save();
        return draw(true);
      }
      if (!pref) return;
      if (target.type === 'range') return DD.save();
      if (target.type === 'number') {
        prefs[pref] = clamp(Number(target.value), Number(target.min), Number(target.max));
        target.value = prefs[pref];
      } else {
        prefs[pref] = target.type === 'checkbox' ? target.checked : target.value;
      }
      DD.save();
      if (['takeover','chat','weight','showQuick','quickLeft','replay','background','solo'].includes(pref)) draw(true);
    };
  };
  DD.pages.inputs = root => {
    const rooms = state.rtmpRooms ||= [
      {id:1, name:'OBS 主画面', port:1935, lan:false, mode:'正在录制', media:activeMedia().id, started: Date.now() - 527000},
      {id:2, name:'备用机位', port:1936, lan:true, mode:'等待推流'}
    ];
    let current = rooms[0];
    let reveal = false;
    const duration = item => item.mode === '正在录制' ? fmt(Math.floor((Date.now() - item.started) / 1000)) : '—';
    const service = item => 'rtmp://' + (item.lan ? '192.168.1.10' : '127.0.0.1') + ':' + item.port + '/live';
    const secret = item => 'demo-ddcut-' + item.port + '-' + item.id;
    function draw() {
      root.innerHTML = `<div class="ut-page"><div class="ut-inputs">
        <header class="row"><h2>外部输入</h2><span class="muted">RTMP</span><span class="spacer"></span>
          ${action('add', 'plus', '添加输入', 'btn primary')}</header>
        <div class="ut-form-columns"><div>
          <section class="panel ut-rooms">
            <div class="ut-room-row muted"><span>输入名称</span><span>状态</span><span>端口</span><span>已录时长</span></div>
            ${rooms.map(item => `<button class="ut-room-row ${item === current ? 'active' : ''}" data-room="${item.id}">
              <span>${icon(item.lan ? 'network' : 'monitor',18)}${esc(item.name)}</span>
              <span><i class="ut-dot" data-mode="${item.mode}"></i>${item.mode}</span>
              <span>${item.port}</span><span data-timer="${item.id}">${duration(item)}</span></button>`).join('') ||
              '<p class="muted">还没有输入。添加一个接收 OBS 画面。</p>'}
          </section>
          <section class="panel ut-section"><h3>${icon('link',17)} 浏览器快捷添加<span class="spacer"></span>
            ${switcher('links', '浏览器快捷添加')}</h3>
            <div class="ut-url row"><input type="text" placeholder="ddcut://live.bilibili.com/123" aria-label="直播间链接" ${prefs.links ? '' : 'disabled'}>
             ${action('link','square-arrow-out-up-right','打开添加窗口')}</div>
          </section>
        </div>
        ${current ? `<aside class="panel ut-section ut-obs">
          <h3>${esc(current.name)}<span class="spacer"></span>${tool('remove','trash-2','移除输入')}</h3>
          <small>在 OBS 的「推流」中选择自定义服务。以下地址与密钥仅供演示。</small>
          <label>服务器地址</label><div class="row"><input aria-label="OBS 服务器" readonly value="${service(current)}">${tool('server','copy','复制地址')}</div>
          <label>推流密钥</label><div class="row"><input aria-label="推流密钥" type="${reveal ? 'text' : 'password'}" readonly value="${secret(current)}">
          ${tool('show',reveal ? 'eye-off' : 'eye',reveal ? '隐藏密钥' : '显示密钥')}${tool('secret','copy','复制密钥')}</div>
          <small>推荐 H.264 / AAC，关键帧间隔 2 秒。</small>
          <div class="row ut-obs-actions">
            ${action('toggle','power',current.mode === '已停用' ? '启用' : '停用')}
            ${current.mode === '正在录制' ? action('review','play','回看本次推流','btn primary') :
              (current.mode === '等待推流' ? action('start','radio','模拟推流','btn primary') : '')}
          </div></aside>` : ''}
        </div></div></div>`;
      const panel = root.querySelector('.ut-inputs');
      panel.querySelector('[data-util=link]').disabled = !prefs.links;
      panel.onchange = e => {
        if (e.target.dataset.pref === 'links') { prefs.links = e.target.checked; DD.save(); draw(); }
      };
      panel.onclick = async event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.dataset.room) {
          current = rooms.find(item => item.id == button.dataset.room);
          reveal = false;
          return draw();
        }
        const command = button.dataset.util;
        if (!command) return;
        if (command === 'add') return modal('添加 RTMP 输入', `<div class="ut-modal">
          <label>输入名称<input maxlength="80" name="room" placeholder="例如 直播主机"></label>
          <label>监听端口<input name="port" type="number" min="0" max="65535" placeholder="自动分配"></label>
          <label class="row"><input name="lan" type="checkbox">接收局域网推流</label></div>`, '添加输入', box => {
          const name = box.querySelector('[name=room]').value.trim();
          let port = Number(box.querySelector('[name=port]').value);
          const used = num => rooms.some(room => room.port === num);
          if (!name || !Number.isInteger(port) || port < 0 || port > 65535 || used(port)) {
            toast(!name ? '请输入名称' : '请填写可用的端口号');
            return false;
          }
          if (!port) { port = 1935; while (used(port)) port++; }
          current = {id:Date.now(), name, port, lan:box.querySelector('[name=lan]').checked, mode:'等待推流'};
          rooms.push(current);
          reveal = false;
          draw();
        });
        if (command === 'link') {
          const link = panel.querySelector('.ut-url input').value.trim();
          if (!/^ddcut:\/\/live\.bilibili\.com\/\d+\/?$/i.test(link)) return toast('请填写完整的 ddcut:// 直播间链接');
          return modal('添加直播间', '<p>' + esc(link) + '</p>', '模拟添加', () => toast('已模拟添加直播间'));
        }
        if (command === 'remove') return modal('移除输入', '停止并移除「' + esc(current.name) + '」？已录制的文件会保留。', '移除', () => {
          rooms.splice(rooms.indexOf(current), 1);
          current = rooms[0];
          reveal = false;
          draw();
        });
        if (command === 'server' || command === 'secret') {
          const value = command === 'server' ? service(current) : secret(current);
          try { await navigator.clipboard.writeText(value); toast('已复制'); }
          catch {
            const field = button.parentElement.querySelector('input');
            field.focus();
            field.select();
            toast('已选中内容，请按 Ctrl+C 复制');
          }
          return;
        }
        if (command === 'show') reveal = !reveal;
        if (command === 'toggle') current.mode = current.mode === '已停用' ? '等待推流' : '已停用';
        if (command === 'start') Object.assign(current, {mode:'正在录制', media:activeMedia().id, started:Date.now()});
        if (command === 'review') {
          if (state.active !== current.media) state.time = 0;
          state.active = current.media;
          return go('review');
        }
        draw();
      };
    }
    draw();
    const update = setInterval(() => {
      for (const node of root.querySelectorAll('[data-timer]')) {
        const item = rooms.find(item => item.id == node.dataset.timer);
        if (item) node.textContent = duration(item);
      }
    }, 1000);
    return () => clearInterval(update);
  };
  const coverSessions = new Map();
  DD.pages.cover = root => {
    const source = activeMedia();
    const widths = {wide:1920, home:1440};
    const names = {wide:'16:9',home:'4:3'};
    const clone = obj => JSON.parse(JSON.stringify(obj));
    const makeText = (text, id, x=50, y=50, size=108) => ({
      id, text, x, y, size, opacity:100, angle:0, color:'#ffffff', stroke:'#181c43',
      outline:5, bold:true, italic:false, shadow:true, font:'Microsoft YaHei', align:'center'
    });
    const fresh = () => {
      const [title, subtitle] = source.title.split(/[·｜|]/).map(part => part.trim());
      const first = makeText(title.slice(0,12), 1, 8, 65, 148);
      Object.assign(first, {align:'left', outline:11});
      const second = makeText(subtitle || source.author || '直播回看', 2, 8, 81, 76);
      Object.assign(second, {align:'left',color:'#a5efff'});
      const view = {layers:[first,second], zoom:100, x:50, y:50};
      return {bg:source.src, sync:true, wide:view, home:clone(view), selected:1};
    };
    if (!coverSessions.has(source.id)) coverSessions.set(source.id, {doc:fresh(), undo:[], redo:[], saved:[]});
    const session = coverSessions.get(source.id);
    let doc = session.doc;
    let ratio = 'wide';
    let drag = null;
    let stopped = false;
    let editing;
    const bitmaps = new Map();
    const other = () => ratio === 'wide' ? 'home' : 'wide';
    const view = () => doc[ratio];
    const current = () => view().layers.find(item => item.id === doc.selected);
    const affected = () => doc.sync ? [view(), doc[other()]] : [view()];
    root.innerHTML = `<div class="ut-cover">
      <aside class="panel ut-left">
        <h3>封面素材</h3>
        <div class="row">${action('text','type','文字')}${action('sticker','sticker','贴纸')}</div>
        ${action('image','image-plus','导入背景')}
        <input hidden type="file" accept="image/*">
        <h3>图层 <span class="spacer"></span>${tool('copy','copy','复制图层')}${tool('delete','trash-2','删除图层')}</h3>
        <div class="ut-layers"></div>
        <div class="row ut-layer-tools">${tool('up','arrow-up','上移图层')}${tool('down','arrow-down','下移图层')}
          <span class="spacer"></span>${tool('undo','undo-2','撤销')}${tool('redo','redo-2','重做')}</div>
        <div class="ut-ratios"></div><button data-util="other" title="切换画幅"><canvas class="ut-alt-frame"></canvas></button>
      </aside>
      <section class="panel ut-stage-wrap">
        <header><select aria-label="封面画幅"><option value="wide">16:9 · 1920×1080</option><option value="home">4:3 · 1440×1080</option></select>
          <label><input type="checkbox" data-sync>同步图层</label><span class="spacer"></span>
          ${tool('new','file-plus-2','新建封面')}${tool('open','folder-open','打开草稿')}${tool('save','save','另存草稿')}</header>
        <div class="ut-stage"><canvas tabindex="0" aria-label="封面画布，拖动可调整图层位置"></canvas></div>
        <div class="ut-frame-picker" hidden>
          <span>取帧</span><input aria-label="取帧时间" type="range" min="0" step=".05" value="0">
          <time>00:00:00</time>
        </div>
        <footer><span class="muted">背景缩放</span>
          <input type="range" data-prop="zoom" aria-label="背景缩放" min="100" max="400">
          <output></output>${tool('reset','rotate-ccw','重置裁切')}</footer>
      </section>
      <aside class="panel ut-props"><div class="ut-inspect"></div>
        <footer><select aria-label="导出格式"><option>PNG</option><option>JPEG</option></select>
          ${action('export','download','导出封面','btn primary')}</footer></aside>
      </div>`;
    const box = root.querySelector('.ut-cover');
    const find = query => box.querySelector(query);
    const canvas = find('.ut-stage canvas');
    const tiny = find('.ut-alt-frame');
    const properties = find('.ut-inspect');
    const ratioSelect = find('header select');
    const file = find('input[type=file]');
    const video = document.createElement('video');
    if (source.video) {
      video.muted = true;
      video.preload = 'metadata';
      video.onloadedmetadata = () => {
        if (!Number.isFinite(video.duration)) return;
        const picker = find('.ut-frame-picker');
        picker.hidden = false;
        const slider = picker.querySelector('input');
        slider.max = Math.max(0, video.duration-.04);
        slider.oninput = () => { picker.querySelector('time').textContent = fmt(Number(slider.value)); };
        slider.onchange = () => { video.currentTime = Number(slider.value); };
      };
      video.onseeked = () => {
        if (!video.videoWidth || stopped) return;
        const frame = document.createElement('canvas');
        frame.width = Math.min(1920, video.videoWidth);
        frame.height = Math.round(frame.width * video.videoHeight / video.videoWidth);
        frame.getContext('2d').drawImage(video, 0, 0, frame.width, frame.height);
        frame.toBlob(blob => {
          if (blob && !stopped) commit(() => { doc.bg = URL.createObjectURL(blob); });
        }, 'image/jpeg', .95);
      };
      video.src = source.video;
    }
    const bitmap = url => {
      if (!url) return null;
      if (!bitmaps.has(url)) {
        const image = new Image();
        image.onload = () => { if (!stopped) paint(); };
        image.onerror = () => { if (!stopped) toast('无法读取图片，请重新导入'); };
        bitmaps.set(url, image);
        image.src = url;
      }
      const image = bitmaps.get(url);
      return image.naturalWidth ? image : null;
    };
    function fit() {
      const stage = canvas.parentElement;
      const width = Math.max(1, Math.min(stage.clientWidth-36, (stage.clientHeight-36)*widths[ratio]/1080));
      canvas.style.width = width + 'px';
      canvas.style.height = width*1080/widths[ratio] + 'px';
    }
    const observer = new ResizeObserver(fit);
    observer.observe(canvas.parentElement);
    const bounds = new Map();
    function draw(target, name, selected = false) {
      const data = doc[name];
      const width = widths[name];
      if (target.width !== width || target.height !== 1080) {
        target.width = width;
        target.height = 1080;
      }
      const ctx = target.getContext('2d');
      const bg = bitmap(doc.bg);
      ctx.fillStyle = '#181b21';
      ctx.fillRect(0,0,width,1080);
      if (bg) {
        const scale = Math.max(width/bg.width,1080/bg.height) * data.zoom/100;
        const w = bg.width*scale, h = bg.height*scale;
        ctx.drawImage(bg,(width-w)*data.x/100,(1080-h)*data.y/100,w,h);
      }
      for (const item of data.layers) {
        ctx.save();
        ctx.translate(item.x*width/100,item.y*10.8);
        ctx.rotate(item.angle*Math.PI/180);
        ctx.globalAlpha = item.opacity/100;
        let w, h, left;
        if (item.src) {
          const art = bitmap(item.src);
          if (!art) { ctx.restore(); continue; }
          w = item.size;
          h = w * art.height/art.width;
          left = -w/2;
          ctx.save();
          if (item.flip) ctx.scale(-1,1);
          ctx.drawImage(art,left,-h/2,w,h);
          ctx.restore();
        } else {
          const lines = item.text.split('\n');
          const size = item.size * Math.min(1, width/1650);
          ctx.font = `${item.italic ? 'italic ' : ''}${item.bold ? 900 : 400} ${size}px "${item.font}", sans-serif`;
          const maxW = width * .92;
          w = Math.min(maxW, Math.max(size*.28, ...lines.map(line => ctx.measureText(line).width)));
          h = size*1.16*lines.length;
          left = item.align === 'left' ? 0 : item.align === 'center' ? -w/2 : -w;
          ctx.lineJoin = 'round';
          ctx.lineWidth = 2*item.outline;
          ctx.fillStyle = item.color;
          ctx.strokeStyle = item.stroke;
          ctx.textAlign = item.align;
          ctx.textBaseline = 'middle';
          lines.forEach((line, i) => {
            const y = (i-(lines.length-1)/2)*size*1.16;
            ctx.shadowColor = item.shadow ? '#000b' : 'transparent';
            ctx.shadowOffsetY = 8;
            ctx.shadowBlur = 14;
            if (item.outline) {
              ctx.strokeText(line,0,y,maxW);
              ctx.shadowColor = 'transparent';
            }
            ctx.fillText(line,0,y,maxW);
          });
        }
        ctx.restore();
        if (!selected) continue;
        const angle = item.angle*Math.PI/180;
        const x = item.x*width/100, y = item.y*10.8;
        bounds.set(item.id, {x,y,w,h,left,angle});
        if (doc.selected !== item.id) continue;
        ctx.save();
        ctx.translate(x,y);
        ctx.rotate(angle);
        ctx.strokeStyle = '#19d1ff';
        ctx.lineWidth = 3;
        ctx.strokeRect(left-14, -h/2-14, w+28,h+28);
        ctx.fillStyle = '#fff';
        for (const px of [left-14,left+w+14]) for (const py of [-h/2-14,h/2+14]) {
          ctx.fillRect(px-7,py-7,14,14);
          ctx.strokeRect(px-7,py-7,14,14);
        }
        ctx.restore();
      }
    }
    function paint() {
      bounds.clear();
      draw(canvas,ratio,true);
      draw(tiny,other());
    }
    function record(previous) {
      if (!previous || JSON.stringify(previous) === JSON.stringify(doc)) return;
      session.undo.push(previous);
      if (session.undo.length > 60) session.undo.shift();
      session.redo.length = 0;
      controls();
    }
    function commit(change) {
      const previous = clone(doc);
      change();
      record(previous);
      refresh();
    }
    function updateLayer(change) {
      const layer = current();
      if (!layer) return;
      for (const side of affected()) {
        let entry = side.layers.find(row => row.id === layer.id);
        if (!entry) { entry = clone(layer); side.layers.push(entry); }
        Object.assign(entry, change);
      }
    }
    function add(layer) {
      commit(() => {
        for (const side of affected()) side.layers.push(clone(layer));
        doc.selected = layer.id;
      });
    }
    function controls() {
      for (const [id, disabled] of Object.entries({copy:!current(),delete:!current(),up:!current() || current() === view().layers.at(-1),
        down:!current() || current() === view().layers[0],undo:!session.undo.length,redo:!session.redo.length,open:!session.saved.length})) {
        find('[data-util="' + id + '"]').disabled = disabled;
      }
    }
    const numberControl = (item,key,label,min,max) => `<label class="ut-control">${label}
      <input data-prop="${key}" type="number" min="${min}" max="${max}" step="${['x','y'].includes(key) ? '.1' : '1'}" value="${item[key]}"></label>`;
    function list() {
      find('.ut-layers').innerHTML = [...view().layers].reverse().map(item =>
        `<button data-layer="${item.id}" class="${doc.selected === item.id ? 'active' : ''}">${icon(item.src ? 'sticker' : 'type', 16)}
          <span>${esc(item.text || '文字')}</span></button>`).join('') +
        `<button data-layer="0" class="${current() ? '' : 'active'}">${icon('image',16)}背景</button>`;
    }
    function refresh() {
      ratioSelect.value = ratio;
      find('[data-sync]').checked = doc.sync;
      find('[data-prop=zoom]').value = view().zoom;
      find('output').textContent = view().zoom + '%';
      find('.ut-ratios').innerHTML = icon('crop',14) + names[other()] + ' · ' + widths[other()] + '×1080';
      const item = current();
      const label = !item ? '背景' : item.src ? '贴纸' : '文字';
      properties.innerHTML = `<h3>${label}属性<span class="spacer"></span>${DD.pageActions?.() || ''}</h3>`;
      if (item) {
        properties.innerHTML += (item.src ? action('flip','flip-horizontal','水平翻转', 'btn' + (item.flip ? ' active' : '')) :
          `<textarea rows="2" aria-label="封面文字" data-prop="text">${esc(item.text)}</textarea>
          <select data-prop="font" aria-label="字体">${['Microsoft YaHei','SimSun','KaiTi','Arial'].map((font,i) =>
            `<option value="${font}" ${item.font === font ? 'selected' : ''}>${['微软雅黑','宋体','楷体','Arial'][i]}</option>`).join('')}</select>
          <div class="row">${tool('bold','bold','加粗',item.bold)}${tool('italic','italic','斜体',item.italic)}
          ${['left','center','right'].map((a,i) => tool('align-'+a,'align-'+a,['左对齐','居中对齐','右对齐'][i],item.align === a)).join('')}
          ${tool('shadow','blend','投影',item.shadow)}</div>
          <label class="ut-control">文字颜色<input type="color" data-prop="color" value="${item.color}"></label>
          <label class="ut-control">描边颜色<input type="color" data-prop="stroke" value="${item.stroke}"></label>
          ${numberControl(item,'outline','描边宽度',0,30)}`) +
          numberControl(item,'size',item.src ? '宽度 px' : '字号',8,item.src ? 2000 : 240) +
          numberControl(item,'opacity','不透明度 %',0,100) + numberControl(item,'angle','旋转 °',-180,180) +
          numberControl(item,'x','水平位置 %',-100,200) + numberControl(item,'y','垂直位置 %',-100,200) +
          action('center','crosshair','元素居中');
      } else {
        properties.innerHTML += `<p class="muted">选择画面或导入本地图片。放大后拖动画布可调整裁切。</p>
          <div class="ut-backgrounds">${state.media.filter(media => media.src && !media.hidden).map(media =>
            `<button data-bg="${media.id}" title="${esc(media.title)}"><img src="${esc(media.src)}" alt="${esc(media.title)}"></button>`).join('')}</div>`;
      }
      list();
      controls();
      fit();
      paint();
    }
    function exportImages() {
      const ext = find('.ut-props footer select').value.toLowerCase();
      const results = [ratio,other()].map(name => {
        const output = document.createElement('canvas');
        draw(output,name);
        const mime = 'image/'+ext;
        const uri = output.toDataURL(mime, .95);
        const filename = source.title.replace(/[\\/:*?"<>|]/g, '_')+'_'+widths[name]+'x1080.'+ext;
        return `<a download="${esc(filename)}" href="${uri}"><img src="${uri}" alt="封面预览">
          <span class="btn">${icon('download',16)} ${names[name]} · ${widths[name]}×1080</span></a>`;
      });
      modal('下载封面 · '+ext.toUpperCase(), '<div class="ut-preview-save">'+results.join('')+'</div>', '完成', () => {}, 610);
    }
    function act(command) {
      const item = current();
      if (command === 'new') return modal('新建封面', '当前设计将存入本次会话的草稿。', '新建', () => {
        session.saved.push({title:'自动保存 '+(session.saved.length+1), doc:clone(doc)});
        session.doc = doc = fresh();
        session.undo.length = session.redo.length = 0;
        refresh();
      });
      if (command === 'save') return modal('另存草稿', `<div class="ut-modal"><label>草稿名称<input value="${esc(source.title)} · ${session.saved.length+1}"></label></div>`,
        '保存', el => {
          const title = el.querySelector('input').value.trim();
          if (!title) { toast('请输入草稿名称'); return false; }
          session.saved.push({title, doc:clone(doc)});
          controls();
          toast('草稿已保存在本次会话');
        });
      if (command === 'open') return modal('打开草稿', `<select aria-label="草稿">${session.saved.map(({title},i) =>
        `<option value="${i}">${esc(title)}</option>`).join('')}</select>`, '打开', el => {
        commit(() => { session.doc = doc = clone(session.saved[el.querySelector('select').value].doc); });
      });
      if (command === 'undo' || command === 'redo') {
        const stack = session[command];
        if (!stack.length) return;
        session[command === 'undo' ? 'redo' : 'undo'].push(doc);
        session.doc = doc = stack.pop();
        return refresh();
      }
      if (command === 'export') {
        if (!bitmap(doc.bg) || ['wide','home'].some(name => doc[name].layers.some(row => row.src && !bitmap(row.src)))) {
          return toast('正在读取图片，稍后重试');
        }
        try { exportImages(); } catch { toast('浏览器限制了本地图片下载，请从预览链接打开。'); }
        return;
      }
      if (command === 'other') { ratio = other(); return refresh(); }
      if (command === 'reset') return commit(() => Object.assign(view(), {x:50, y:50, zoom:100}));
      if (command === 'text') {
        add(makeText('封面文字', Date.now()));
        return find('textarea').select();
      }
      if (command === 'sticker' || command === 'image') {
        file.dataset.kind = command;
        file.value = '';
        return file.click();
      }
      if (!item) return;
      if (command === 'copy') return add({...item, id:Date.now(), x:item.x+3, y:item.y+4});
      commit(() => {
        if (command === 'delete' || command === 'up' || command === 'down') {
          for (const {layers} of affected()) {
            const pos = layers.findIndex(row => row.id === item.id);
            if (pos < 0) continue;
            const [entry] = layers.splice(pos,1);
            if (command !== 'delete') layers.splice(Math.max(0,pos+(command === 'up' ? 1 : -1)),0,entry);
          }
          if (command === 'delete') doc.selected = 0;
        }
        if (['bold','italic','shadow','flip'].includes(command)) updateLayer({[command]:!item[command]});
        if (command === 'center') updateLayer({x:50,y:50,align:'center'});
        if (command.startsWith('align-')) updateLayer({align:command.slice(6)});
      });
    }
    box.onclick = event => {
      const button = event.target.closest('button');
      if (!button) return;
      const {layer, util, bg} = button.dataset;
      if (layer) { doc.selected = Number(layer); return refresh(); }
      if (bg) return commit(() => { doc.bg = state.media.find(item => item.id == bg).src; });
      if (util) act(util);
    };
    file.onchange = () => {
      const image = file.files[0];
      if (!image) return;
      const url = URL.createObjectURL(image);
      const kind = file.dataset.kind;
      const probe = new Image();
      probe.onerror = () => { URL.revokeObjectURL(url); toast('图片格式不受支持'); };
      probe.onload = () => {
        if (stopped) return URL.revokeObjectURL(url);
        bitmaps.set(url,probe);
        if (kind === 'image') commit(() => { doc.bg = url; doc.selected = 0; });
        else add({id:Date.now(),src:url,text:image.name,x:50,y:50,size:350,angle:0,opacity:100,flip:false});
      };
      probe.src = url;
    };
    box.oninput = event => {
      const node = event.target;
      const prop = node.dataset.prop;
      if (!prop) return;
      editing ??= clone(doc);
      if (prop === 'zoom') {
        view().zoom = Number(node.value);
        find('output').textContent = node.value + '%';
      } else {
        const value = node.type === 'number' ? clamp(Number(node.value), Number(node.min), Number(node.max)) : node.value;
        updateLayer({[prop]:value});
        if (prop === 'text') list();
      }
      paint();
    };
    box.onchange = event => {
      const node = event.target;
      if (node === ratioSelect) { ratio = node.value; return refresh(); }
      if (node.matches('[data-sync]')) return commit(() => { doc.sync = node.checked; });
      if (node.dataset.prop) {
        if (node.type === 'number') node.value = current()[node.dataset.prop];
        record(editing);
        editing = null;
      }
    };
    function point(event) {
      const rect = canvas.getBoundingClientRect();
      return [(event.clientX-rect.left)*canvas.width/rect.width,(event.clientY-rect.top)*1080/rect.height];
    }
    canvas.onpointerdown = event => {
      if (event.button !== 0 || drag) return;
      const [x,y] = point(event);
      let picked;
      let scale = false;
      for (const item of [...view().layers].reverse()) {
        const b = bounds.get(item.id);
        if (!b) continue;
        const px = (x-b.x)*Math.cos(b.angle)+(y-b.y)*Math.sin(b.angle)-b.left-b.w/2;
        const py = (y-b.y)*Math.cos(b.angle)-(x-b.x)*Math.sin(b.angle);
        if (Math.abs(px) > b.w/2+28 || Math.abs(py) > b.h/2+28) continue;
        scale = item.id === doc.selected && Math.abs(px) >= b.w/2-12 && Math.abs(py) >= b.h/2-12;
        picked = item;
        break;
      }
      doc.selected = picked?.id || 0;
      canvas.setPointerCapture(event.pointerId);
      canvas.focus();
      drag = {x, y, scale, item:clone(picked || view()), before:clone(doc)};
      refresh();
    };
    canvas.onpointermove = event => {
      if (!drag) return;
      const [x,y] = point(event);
      const dx = x-drag.x, dy = y-drag.y;
      const item = drag.item;
      if (!current()) {
        const bg = bitmap(doc.bg);
        if (!bg) return;
        const scale = Math.max(canvas.width/bg.width,1080/bg.height) * view().zoom/100;
        view().x = clamp(item.x-dx*100/Math.max(1,bg.width*scale-canvas.width),0,100);
        view().y = clamp(item.y-dy*100/Math.max(1,bg.height*scale-1080),0,100);
      } else if (drag.scale) {
        const cx = item.x*canvas.width/100, cy = item.y*10.8;
        const factor = Math.hypot(x-cx, y-cy)/Math.max(1,Math.hypot(drag.x-cx, drag.y-cy));
        updateLayer({size:clamp(Math.round(item.size*factor),8,item.src ? 2000 : 240)});
      } else {
        updateLayer({x:Math.round(clamp(item.x+dx*100/canvas.width,-100,200)*10)/10,
          y:Math.round(clamp(item.y+dy/10.8,-100,200)*10)/10});
      }
      if (current()) for (const key of ['x','y','size']) find('[data-prop="'+key+'"]').value = current()[key];
      paint();
    };
    canvas.onpointerup = () => { if (drag) record(drag.before); drag = null; };
    canvas.onpointercancel = () => {
      if (drag) { session.doc = doc = drag.before; drag = null; refresh(); }
    };
    canvas.ondblclick = () => find('textarea')?.select();
    function onKey(event) {
      if (event.target.closest('input,textarea,select,[contenteditable],dialog') || document.querySelector('[role=dialog]')) return;
      if (event.key === 'Escape' && drag) { canvas.onpointercancel(); return; }
      if (drag) return;
      const command = keyGroups['封面制作'].find(([id]) => DD.matchKey(event,id));
      if (!command) return;
      event.preventDefault();
      act(command[0].startsWith('cover_remove') ? 'delete' : command[0].slice(6));
    }
    document.addEventListener('keydown', onKey);
    refresh();
    return () => {
      stopped = true;
      video.removeAttribute('src');
      video.load();
      document.removeEventListener('keydown', onKey);
      observer.disconnect();
    };
  };
})();
