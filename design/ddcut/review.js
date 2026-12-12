(() => {
  const { state, icon, go, toast, modal, fmt, esc, queue, newProject } = window.DD;
  const rates = [.5, 1, 1.5, 2, 5];
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const clock = t => fmt(Math.floor(Math.max(0, t))) + '.' + String(Math.floor(t * 1000) % 1000).padStart(3, '0');
  const short = t => t < 3600 ? fmt(t).slice(3) : fmt(t);
  const parseTime = text => text.trim().split(/[:：]/).reduce((v, part) => v * 60 + Number(part), 0);
  const btn = (action, name, label, cls = '') => `<button type="button" class="icon-btn ${cls}" data-rv="${action}" title="${label}" aria-label="${label}">${icon(name, 16)}</button>`;
  const tab = (name, active, items) => `<div class="rv-switch">${items.map((v,i) => `<button data-rv="${name}:${i}" class="${active === i ? 'active' : ''}">${v}</button>`).join('')}</div>`;
  const empty = message => `<div class="rv-empty">${message}</div>`;
  const labels = ['画面太美了', '这段一定要剪下来', '来了来了！', '哈哈哈哈', '这是什么神仙操作', '好喜欢这一段', '前方高能', '再来一次！', '终于等到你', '晚安～', '这也太可爱了', '好好听', '这个可以有', '精彩！', '今天也辛苦啦'];
  const authors = ['冬青', '咕咕', '星野', '猫猫', '木木', '白桃汽水', '阿眠', '晚风'];
  const settings = state.settings;
  const reviews = new Map();

  function demoData(media) {
    const len = media.duration;
    const ranges = [];
    const marks = [];
    const messages = [];
    const peaks = [];
    if (!media.video && len > 0) {
      const baseline = Math.max(20, Math.min(720, Math.floor(len / 3)));
      for (let i = 0; i < baseline; i++) {
        const index = i + media.id;
        const phase = (i+.3)/baseline;
        const shift = .76*Math.sin(phase*17*Math.PI)/(17*Math.PI);
        messages.push({ time: (phase+shift) * len, author: authors[index % authors.length],
          text: labels[(index * 7 + Math.floor(i / 9)) % labels.length], amount: 0, lane: i % 6 });
      }
      [.13, .32, .51, .69, .87].forEach((ratio, i) => {
        const start = Math.floor(len * ratio), end = start + Math.min(len * .09, 30);
        const text = labels[(i + media.id) % labels.length];
        const count = [141,156,147,122,98][i];
        for (let j = 0; j < count; j++) {
          const f = (j + .5)/count;
          const amount = j===1 ? [100,0,300,30,0][i] : 0;
          messages.push({time:start + (end-start)*f, author:authors[(j+i)%authors.length], lane:j%6,
            text: j%3 ? labels[(j*7+i)%labels.length] : text, amount});
        }
        const rows = messages.filter(m => m.time >= start && m.time < end);
        const sc = rows.filter(m => m.amount);
        peaks.push({ start, end, count:rows.length-sc.length, text, amount:sc.reduce((s, m) => s + m.amount, 0), sc:sc.length });
      });
      messages.sort((a,b) => a.time-b.time);
      if (len > 30) {
        ranges.push({ start: peaks[0].start, end: peaks[0].end, enabled: true });
        marks.push(len * .23, len * .69);
      }
    }
    const heat = Array(Math.min(280, Math.max(40, Math.round(len/5)))).fill(0);
    messages.forEach(m => heat[Math.floor(m.time/len * heat.length)]++);
    const peak = Math.max(1, ...heat);
    return { ranges, marks, messages, peaks, heat:heat.map(n => Math.sqrt(n/peak)), draft: { start: null, end: null }, current: -1, marker: -1, zoom: 1, offset: 0 };
  }

  DD.pages.review = root => {
    const available = state.media.filter(m => !m.hidden);
    let media = available.find(m => m.id === state.active) || available[0];
    if (!media) {
      root.innerHTML = '<div class="rv-empty">暂无可预览的素材<br><button class="btn" style="margin-top:12px">前往素材库</button></div>';
      root.querySelector('button').onclick = () => go('library');
      return;
    }
    const abort = new AbortController();
    const on = (el, evt, fun, opts = {}) => el.addEventListener(evt, fun, { ...opts, signal: abort.signal });
    let compact = root.clientWidth < 975;
    let left = !compact, right = true;
    let wideSides = {left:true,right:true};
    let filter = media.live ? 1 : 0, section = 0, search = '', kind = '', chatSearch = '', chatType = 'all';
    let d, video, playing = false, rate = 1, volume = 50, mute = false;
    let frameId, lastTick = 0, lastMessage = -1, stopAt = null, repeat;
    const $ = selector => root.querySelector(selector);
    const $action = key => $(`[data-rv="${key}"]`);
    const valid = () => d.draft.start != null && d.draft.end != null && d.draft.end > d.draft.start;
    const enabled = () => d.ranges.filter(r => r.enabled);
    const dur = () => media.duration;
    const span = () => dur() / d.zoom;
    const pos = () => state.time;
    const rangesTotal = rows => rows.reduce((sum, r) => sum + r.end - r.start, 0);
    const same = (a,b) => a.start === b.start && a.end === b.end;
    const setX = n => { d.offset = clamp(n, 0, Math.max(0, dur() - span())); };
    const canvasLeft = 78;
    root.innerHTML = `<div class="rv">
      <section class="panel rv-list">
        <div class="rv-head"><strong>素材列表</strong><small class="rv-count"></small><span class="spacer"></span>${btn('library','folder-open','打开素材库')}${btn('left','panel-left-close','收起素材列表')}</div>
        <label class="rv-filter">${icon('search',15)}<input type="search" placeholder="搜索标题或主播" aria-label="搜索素材"></label>
        <div class="rv-row-filter"><div class="rv-filter-tabs"></div><select aria-label="素材类型" name="material-kind"><option value="">全部类型</option>${[...new Set(available.map(m => m.kind).filter(Boolean))].map(k=>`<option>${esc(k)}</option>`).join('')}</select></div><div class="rv-scroll rv-items"></div>
      </section>
      <section class="panel rv-screen">
        <div class="rv-head">${btn('left','panel-left-open','展开素材列表')}<strong class="rv-ellipsis"></strong><small class="rv-ellipsis"></small>${btn('full','maximize','全屏预览')}${btn('right','panel-right-open','展开检查器')}</div>
        <div class="rv-stage" data-rv="play"></div>
      </section>
      <section class="panel rv-insp">
        <div class="rv-head"><strong>片段检查器</strong><span class="spacer"></span>${btn('right','panel-right-close','收起检查器')}</div>
        <div class="rv-tabs"></div><div class="rv-ins-body"></div>
        <div class="rv-foot"><button class="btn" data-rv="cut">${icon('scissors',15)}生成切片</button><button class="btn primary" data-rv="project">${icon('clapperboard',16)}新建工程</button></div>
      </section>
      <section class="panel rv-tl">
        <div class="rv-transport">
          <div class="rv-clock"><b></b><span></span></div>
          <div class="rv-jog">
            ${btn('mute','volume-2','静音')}<input class="rv-vol" aria-label="音量" type="range" min="0" max="100" value="50"><small class="rv-volume-pct">50%</small>
            <button class="icon-btn rv-step" data-rv="back" title="后退 5 秒，长按连续后退">−5</button>
            ${btn('play','play','播放 / 暂停 · '+esc(settings.keys.play),'rv-play')}
            <button class="icon-btn rv-step" data-rv="next" title="前进 5 秒，长按连续前进">+5</button>
            <div class="rv-rate"><input type="range" aria-label="播放速度" min="0" max="4" step="1" value="1"><div>${rates.map((r,i) => `<button data-rv="rate:${i}" style="left:${i*25}%" class="${r===1?'rv-current':''}">${r}×</button>`).join('')}</div></div>
          </div>
          <div class="rv-edits">
            <i class="rv-sep"></i>${btn('mark','bookmark-plus','添加标记 · '+esc(settings.keys.mark))}${btn('in','arrow-right-to-line','设为入点 · '+esc(settings.keys.in))}${btn('out','arrow-left-to-line','设为出点 · '+esc(settings.keys.out))}${btn('clear','trash-2','清除所选标记或当前区间')}${btn('erase','eraser','清除所有标记和当前区间')}
          </div>
          <span class="spacer"></span>
          <div class="rv-toolset rv-zoom">${btn('less','zoom-out','缩小时间轴')}<span>1×</span>${btn('more','zoom-in','放大时间轴')}${btn('fit','unfold-horizontal','完整范围')}<i class="rv-sep"></i>${btn('chat','message-square-text','画面弹幕')}${btn('quick','sliders-horizontal','弹幕快捷设置')}</div>
        </div>
        <div class="rv-tracks"><canvas aria-label="素材时间轴：拖动定位，Alt 加滚轮缩放，Shift 加滚轮平移"></canvas></div>
        <div class="rv-navigator"><i></i></div>
      </section><aside class="rv-quick" hidden></aside>
    </div>`;

    function layout() {
      if(!compact)wideSides={left,right};
      $('.rv').classList.toggle('rv-left-hidden', !left);
      $('.rv').classList.toggle('rv-right-hidden', !right);
      $('.rv-screen [data-rv="left"]').hidden = left;
      $('.rv-screen [data-rv="right"]').hidden = right;
      const bar = $('.rv-transport').getBoundingClientRect();
      const screen = $('.rv-screen').getBoundingClientRect();
      const playButton = $('.rv-play');
      const center = screen.left + screen.width / 2 - bar.left - playButton.offsetLeft - playButton.offsetWidth / 2;
      const jog=$('.rv-jog'), edits=$('.rv-edits');
      const editStart=center+jog.offsetWidth+2;
      const room=bar.width-$('.rv-zoom').offsetWidth;
      const stack=center<$('.rv-clock').offsetWidth+5 || editStart+edits.offsetWidth+20>room;
      $('.rv-transport').classList.toggle('rv-stacked',stack);
      jog.style.left=center+'px';
      edits.style.left=stack?'':editStart+'px';
      const stage = $('.rv-stage'), overlay = $('.rv-comments');
      if (overlay) {
        const source = $('.rv-stage img, .rv-stage video');
        const ratio = source.videoWidth / source.videoHeight || source.naturalWidth / source.naturalHeight || 16/9;
        const w = Math.min(stage.clientHeight * ratio, stage.clientWidth);
        overlay.style.width = w + 'px';
        overlay.style.height = w / ratio + 'px';
        overlay.style.fontSize = Math.round((settings.size || 22) * clamp(w / 655, .68, 1)) + 'px';
        lastMessage = -1;
      }
    }

    function list() {
      $('.rv-filter-tabs').innerHTML = tab('filter', filter, ['历史记录','正在录制']);
      const items = available.filter(m => Number(!!m.live) === filter && (!kind || m.kind === kind) && (m.title + m.author).toLowerCase().includes(search.toLowerCase()));
      $('.rv-count').textContent = items.length + ' 项';
      $('.rv-items').innerHTML = items.map(m => `
        <button class="rv-item ${m === media ? 'current' : ''}" data-rv="media:${m.id}" title="${esc(m.title)}">
          <div class="rv-thumb"><img src="${esc(m.src || '')}" alt=""><time>${short(m.duration)}</time></div>
          <div class="rv-info"><b class="rv-ellipsis">${esc(m.title)}</b><small class="rv-ellipsis">${esc(m.author || m.kind)}</small><small class="rv-ellipsis">${esc(m.live?'录制中':m.date || m.kind)}</small></div>
        </button>`).join('') || empty('没有匹配的素材');
    }

    function loadMedia(m, time = 0) {
      pause();
      media = m;
      state.active = m.id;
      state.time = clamp(time, 0, dur());
      if (!reviews.has(m.id)) reviews.set(m.id, demoData(m));
      d = reviews.get(m.id);
      section = d.section || 0; lastMessage = -1; chatSearch = ''; chatType = 'all';
      $('.rv-screen strong').textContent = m.title;
      $('.rv-screen small').textContent = [m.author, m.kind, m.date].filter(Boolean).join('  ·  ');
      $('.rv-stage').innerHTML = (m.video ? `<video playsinline preload="metadata" src="${esc(m.video)}"></video>` :
        `<img src="${esc(m.src || '')}" alt="${esc(m.title)}">`) +
        `<div class="rv-comments"></div><div class="rv-sc" hidden></div><button class="rv-play-cover" aria-label="播放">${icon('play',22)}</button>`;
      video = $('.rv-stage video');
      if (video) {
        video.volume = volume / 100;
        video.muted = mute;
        video.playbackRate = rate;
        video.onloadedmetadata = () => { if (video) { video.currentTime = pos(); layout(); } };
        video.onended = pause;
      }
      list(); inspector(); refreshOverlay(); updateTime(); layout(); drawTracks();
    }

    function pause() {
      playing = false;
      cancelAnimationFrame(frameId);
      if (video) video.pause();
      stopAt = null;
      if ($('.rv-play-cover')) $('.rv-play-cover').hidden = false;
      $('.rv-play').innerHTML = icon('play', 17);
    }
    function play(end = null) {
      if (pos() >= dur()) seek(0);
      stopAt = end;
      playing = true;
      if (video) video.play().catch(() => { pause(); toast('浏览器无法播放此素材'); });
      $('.rv-play-cover').hidden = true;
      $('.rv-play').innerHTML = icon('pause', 17);
      lastTick = performance.now();
      cancelAnimationFrame(frameId);
      frameId = requestAnimationFrame(tick);
    }
    function tick(now) {
      if (!playing) return;
      const limit = stopAt ?? dur();
      state.time = Math.min(limit, video ? video.currentTime : pos() + (now - lastTick) * rate / 1000);
      lastTick = now;
      if (pos() > d.offset + span()) { setX(pos()); drawTracks(); }
      updateTime();
      if (pos() >= limit) {
        if (video) video.currentTime = limit;
        pause();
      } else frameId = requestAnimationFrame(tick);
    }
    function seek(t) {
      state.time = clamp(t,0,dur());
      if (video && video.readyState) video.currentTime = pos();
      stopAt = null;
      if (pos() < d.offset || pos() > d.offset + span()) { setX(pos() - span() / 2); drawTracks(); }
      updateTime();
    }
    function refreshOverlay() {
      $action('chat').classList.toggle('active', !!settings.chat && !!d.messages.length);
      $('.rv-comments').hidden = !settings.chat;
      $('.rv-comments').style.opacity = (settings.opacity ?? 80) / 100;
      layout();
      lastMessage = -1;
      comments();
    }
    function comments() {
      const t = pos() - (settings.offset || 0);
      const speed = settings.speed || 1;
      const index = d.messages.findLastIndex(m => m.time <= t);
      const comment = $('.rv-comments');
      if (index !== lastMessage) {
        lastMessage = index;
        if (settings.chat) {
          const visible = d.messages.slice(Math.max(0, index - 70), index + 1).filter(m => !m.amount && t-m.time < 9/speed);
          const lines = clamp(Math.floor(comment.clientHeight * settings.area / 100 / (parseFloat(comment.style.fontSize) * 1.35)), 1, 6);
          const ready = Array(lines).fill(-Infinity);
          const onscreen = visible.filter(m => {
            const lane = m.lane % lines;
            if (m.time < ready[lane]) return false;
            ready[lane] = m.time + 3/speed;
            return true;
          });
          comment.innerHTML = onscreen.map(m => `<span data-start="${m.time}" style="top:${4 + (m.lane % lines) * (settings.area || 65) / lines}%">${esc(m.text)}</span>`).join('');
        }
        if (section === 1) {
          $('.rv-chat-line.active')?.classList.remove('active');
          const line = $action('msg:' + index);
          line?.classList.add('active');
          if (line && settings.follow !== false && playing) line.scrollIntoView({block:'nearest'});
        }
      }
      if (settings.chat) {
        for (const el of comment.children) {
          const progress = (t - Number(el.dataset.start)) * speed / 9;
          el.style.transform = `translateX(${(1-progress)*comment.clientWidth - progress*el.offsetWidth}px)`;
        }
      }
      const card = $('.rv-sc');
      const m = settings.chat && settings.sc && d.messages.findLast(m => m.amount && m.time <= t && t - m.time < 12);
      card.hidden = !m;
      if (m && card.dataset.time !== String(m.time)) {
        card.dataset.time = m.time;
        card.innerHTML = `<b>${esc(m.author)}　¥${m.amount}</b>${esc(m.text)}`;
      }
    }
    function updateTime() {
      $('.rv-clock b').textContent = clock(pos());
      $('.rv-clock span').textContent = ' / ' + fmt(dur());
      comments();
      const head = $('.rv-cursor');
      if (head) {
        const f = (pos() - d.offset) / span();
        head.hidden = f < 0 || f > 1;
        head.style.left = `${canvasLeft + f * ($('.rv-tracks').clientWidth - canvasLeft)}px`;
      }
    }
    function select(range, index = -1) {
      d.current = index;
      d.marker = -1;
      d.draft = { start: range.start, end: range.end };
      if (valid()) seek(range.start);
      inspector(); drawTracks();
    }
    function save(asNew) {
      if (!valid()) return toast('请先设置有效的入点和出点');
      const dup = d.ranges.findIndex(r => same(r,d.draft));
      if (dup !== -1) return select(d.ranges[dup],dup);
      if (!asNew && d.current >= 0) Object.assign(d.ranges[d.current], d.draft);
      else d.current = d.ranges.push({...d.draft, enabled: true}) - 1;
      toast(asNew ? '已添加选区' : '选区已更新');
      inspector(); drawTracks();
    }
    function setPoint(key, t) {
      d.marker = -1;
      d.draft[key] = clamp(t,0,dur());
      section = 0;
      if (!right) { right = true; if(root.clientWidth < 975) left = false; layout(); }
      inspector(); drawTracks();
    }
    function inspector() {
      d.section = section;
      $('.rv-tabs').innerHTML = tab('section', section, ['选区','弹幕','亮点']);
      const body = $('.rv-ins-body');
      const rows = enabled();
      $action('project').disabled = !rows.length && !valid();
      $action('project').title = rows.length ? '用所有启用的选区新建工程' : '用当前区间新建工程';
      if (section === 0) {
        const cur = d.current;
        body.innerHTML = `
          <div class="rv-label">编辑选区 <div class="rv-toolset">${btn('add','plus','创建新选区')}${btn('save','save','保存修改')}</div></div>
          <div class="rv-form">${['start','end'].map((k,i) => `
            <span class="muted">${i?'出点':'入点'}</span>
            <input name="${k}" aria-label="${i?'出点':'入点'}" value="${d.draft[k] == null ? '' : clock(d.draft[k])}" placeholder="00:00:00.000" spellcheck="false">
            <button data-rv="${i?'out':'in'}" title="设为播放头位置"><kbd>${esc(i?settings.keys.out:settings.keys.in)}</kbd></button>`).join('')}</div>
          <div class="rv-label"><span>已保存选区 · ${d.ranges.length}</span><div class="rv-toolset">${btn('preview','play','预览当前选区')}${btn('remove','trash-2','删除选区')}${btn('up','arrow-up','上移')}${btn('down','arrow-down','下移')}</div></div>
          <div class="rv-scroll">${d.ranges.map((r,i) => `
            <div class="rv-range ${cur===i?'active':''}"><input type="checkbox" aria-label="启用选区 ${i+1}" data-enable="${i}" ${r.enabled?'checked':''}>
            <button data-rv="select:${i}"><span>${short(r.start)} – ${short(r.end)}</span><small>选区 ${i+1}　·　${(r.end-r.start).toFixed(1)} 秒</small></button>
            ${icon('chevron-right',14)}</div>`).join('') || empty('按 '+esc(settings.keys.in)+' 设入点、'+esc(settings.keys.out)+' 设出点，再点 ＋ 保存')}</div>
          <div class="rv-label"><label class="row"><input type="checkbox" data-enable="all" ${rows.length && rows.length===d.ranges.length?'checked':''}>全部启用</label><span>${rows.length} 段 · ${fmt(rangesTotal(rows))}</span></div>`;
        $action('save').disabled = cur < 0 || !valid() || same(d.ranges[cur],d.draft);
        $action('add').disabled = !valid() || d.ranges.some(r => same(r,d.draft));
        $action('preview').disabled = !valid();
        $action('remove').disabled = cur < 0;
        $action('up').disabled = cur <= 0;
        $action('down').disabled = cur < 0 || cur >= d.ranges.length - 1;
      } else if (section === 1) {
        body.innerHTML = `<div class="rv-filter">${icon('search',15)}<input aria-label="搜索弹幕" type="search" placeholder="搜索弹幕 / SC / 发送者" value="${esc(chatSearch)}"></div>
          <div class="rv-label"><span class="rv-chat-count"></span><select style="width:114px" aria-label="弹幕类型" name="chat-kind"><option value="all">全部弹幕</option><option value="msg">普通弹幕</option><option value="sc">SC 醒目留言</option></select></div>
          <div class="rv-scroll rv-msgs"></div><select name="chat-scope" aria-label="弹幕导出范围"><option>导出整份录像弹幕</option><option ${valid()?'':'disabled'}>导出当前选区弹幕</option></select>
          <div class="rv-chat-export"><button data-rv="json" class="btn">导出 JSON</button><button data-rv="ass" class="btn">导出 ASS</button></div>`;
        $('select[name=chat-kind]').value = chatType;
        listChat();
      } else {
        const score = r => r.count + (settings.weight ? r.sc*(settings.count??3) + r.amount*(settings.amount??1)/10 : 0);
        const keywords = String(settings.keywords || '').split(/[,，\s]+/).filter(Boolean);
        const minimum = Math.max(0,...d.peaks.map(score)) * (settings.threshold ?? 80) / 100;
        const peaks = d.peaks.filter(p => score(p) >= minimum && (!keywords.length || keywords.some(k => p.text.includes(k)))).sort((a,b) => score(b)-score(a));
        body.innerHTML = `<div class="rv-label">${peaks.length} 个亮点 · 按${settings.weight?'弹幕和 SC 综合得分':'弹幕数量'}排序${btn('config','settings-2','亮点评分设置')}</div>
          <div class="rv-scroll">${peaks.map(p => {
            const saved = d.ranges.some(r => same(p,r));
            const index = d.peaks.indexOf(p);
            return `<div class="rv-range rv-highlight ${same(d.draft,p)?'active':''}">
              <button data-rv="peak:${index}" title="选中并定位"><span class="rv-ellipsis">${esc(p.text)}</span>
              <span class="rv-route">${short(p.start)} – ${short(p.end)}</span>
              <small>${p.count} 条弹幕${p.sc ? ' · SC '+p.sc+' 条 ¥'+p.amount : ''}</small></button>
              ${btn('peak-add:'+index,saved?'check':'plus',saved?'已保存，查看选区':'创建选区',saved?'active':'')}</div>`;
          }).join('') || empty('暂无匹配亮点')}</div>`;
      }
    }
    function listChat() {
      let count = 0;
      $('.rv-msgs').innerHTML = d.messages.map((m,i) => {
        if (!(m.text+m.author).includes(chatSearch) || (chatType === 'sc' && !m.amount) || (chatType ==='msg' && m.amount)) return '';
        count++;
        return `<button class="rv-chat-line ${i===lastMessage?'active':''}" data-rv="msg:${i}"><time>${short(m.time)}</time><span>${m.amount?`<b>¥${m.amount} </b>`:''}<em>${esc(m.author)}：</em>${esc(m.text)}</span></button>`;
      }).join('') || empty('没有匹配的弹幕');
      $('.rv-chat-count').textContent = '共 ' + count + ' 条';
      $action('json').disabled = $action('ass').disabled = !d.messages.length;
    }

    const canvas = $('canvas');
    const context = canvas.getContext('2d');
    const width = () => Math.max(1, canvas.clientWidth - canvasLeft);
    const x = t => canvasLeft + (t - d.offset) / span() * width();
    const lane = () => (canvas.clientHeight - 22) / 3;
    const atX = v => clamp(d.offset + (v - canvasLeft) / width() * span(), 0, dur());
    const pointerX = e => e.clientX - canvas.getBoundingClientRect().left;
    const pointerTime = e => atX(pointerX(e));
    $('.rv-tracks').insertAdjacentHTML('beforeend','<i class="rv-cursor"></i>');
    function drawTracks() {
      const c = context, w = canvas.clientWidth, h = canvas.clientHeight;
      const ratio = devicePixelRatio || 1;
      if (!w || h <= 26) return;
      if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
        canvas.width = Math.round(w * ratio);
        canvas.height = Math.round(h * ratio);
      }
      c.setTransform(ratio, 0, 0, ratio, 0, 0);
      c.clearRect(0,0,w,h);
      const H = lane(), middle = 22 + H;
      function fill(color, a, b, cw, ch) {
        c.fillStyle = color; c.fillRect(a, b, cw, ch);
      }
      function label(text, a, b, color = '#a3adbc') {
        c.fillStyle = color;
        c.fillText(text, a, b);
      }
      c.font = '12px "Microsoft YaHei", sans-serif';
      c.textBaseline = 'middle';
      ['弹幕热度','视频','音频'].forEach((text,i) => {
        const y = 22 + H * i;
        fill('#1b1f25',canvasLeft,y,width(),H-2);
        label(text, 7, y+H/2);
      });
      c.save();
      c.beginPath(); c.rect(canvasLeft,0,width(),h); c.clip();
      const step = [.1,.25,.5,1,2,5,10,15,30,60,120,300,600,900,1800,3600,7200,14400].find(n => width()*n/span() > 95) || 28800;
      c.font = '11px system-ui, sans-serif';
      for (let i = Math.floor(d.offset / step); i*step <= Math.min(dur(), d.offset+span()); i++) {
        const time = step*i;
        label(step < 1 ? clock(time).slice(3,-1) : short(time),x(time)+3,7);
        for (let j = 0; j < 5; j++) {
          const t = time + step*j/5;
          if (t > dur()) break;
          fill('#5c6674',Math.round(x(t)),j?17:13,1,j?4:8);
        }
      }
      const end = Math.min(x(dur()),w);
      fill('#193c4a',canvasLeft,middle,end-canvasLeft,H-2);
      fill('#138aab',canvasLeft,middle,end-canvasLeft,1);
      if (d.messages.length) {
        const bars = d.heat.length;
        const barWidth = width()*d.zoom / bars;
        for(let i = Math.max(0,Math.floor(d.offset*bars/dur())); i < bars; i++) {
          const t = i * dur() / bars;
          if (x(t) > w) break;
          const peak = d.heat[i];
          const amp = (H-4)*peak;
          fill(peak > .38 ? '#19afd6' : '#1a708b',x(t),middle-2-amp,Math.max(1,barWidth-1),amp);
        }
        for (let i = canvasLeft; i < end; i++) {
          const t = atX(i);
          const amp = (H-3) * (.1 + .83*Math.abs(Math.sin(t*2.3)*Math.cos(t*7.2)))*(.3+.68*Math.abs(Math.sin(t*.7)));
          fill('#13acd6',i,h-2-amp,1,amp);
        }
      } else {
        label('本地素材无弹幕记录', canvasLeft+9, 22+H/2);
        label('本地视频',canvasLeft+9,h-H/2);
      }
      label(media.title,canvasLeft+8,middle+H*.52,'#bed6df');
      d.ranges.forEach((r,i) => {
        const start = x(r.start), length = x(r.end)-start;
        fill(r.enabled?'#1e788e':'#505c68', start,middle+H*.60,length,H*.4-2);
        if (length > 40) label('选区 '+(i+1),start+4,middle+H*.79,'white');
      });
      const {start, end:out} = d.draft;
      if(valid()) fill('#38bce52a', x(start),22,x(out)-x(start),h-22);
      [start,out].forEach((t,i) => {
        if (t == null) return;
        fill('#51dafc',x(t)-1,22,2,h-22);
        fill('#51dafc',x(t)-(i?8:1),22,9,6);
      });
      d.marks.forEach((t,i) => {
        const a = x(t);
        fill('#fcd17966',a,middle+4,1,H-6);
        c.fillStyle = d.marker === i ? 'white' : '#f5bf63';
        c.beginPath(); c.moveTo(a-5,middle+2); c.lineTo(a+5,middle+2);
        c.lineTo(a+5,middle+10); c.lineTo(a,middle+14); c.lineTo(a-5,middle+10); c.fill();
      });
      c.restore();
      $('.rv-navigator i').style.width = Math.min(100, 100/d.zoom)+'%';
      $('.rv-navigator i').style.left = 100*d.offset/dur()+'%';
      $('.rv-zoom span').textContent = +d.zoom.toFixed(2) + '×';
      updateTime();
    }
    function zoom(value, anchor = pos()) {
      if (anchor < d.offset || anchor > d.offset + span()) anchor = d.offset + span()/2;
      const f = (anchor - d.offset)/span();
      d.zoom = clamp(value,.5,64);
      setX(anchor - f*span());
      drawTracks();
    }
    let drag = '';
    const endpoint = e => ['start','end'].find(k => d.draft[k]!=null && Math.abs(x(d.draft[k])-pointerX(e))<6);
    on(canvas, 'pointerdown', e => {
      if (e.button || pointerX(e)<canvasLeft || pointerX(e)>x(dur())) return;
      const y = e.clientY - canvas.getBoundingClientRect().top;
      const time = pointerTime(e);
      const middle = 22 + lane();
      const marker = d.marks.findIndex(t => Math.abs(x(t)-pointerX(e))<7);
      if (marker >= 0 && y >= middle && y <= middle+17) {
        d.marker = marker; seek(d.marks[marker]); drawTracks(); return;
      }
      d.marker = -1;
      drag = (y >= 22 && endpoint(e)) || 'seek';
      if (drag === 'seek' && y>=middle+lane()*.6 && y<=middle+lane()) {
        const idx = d.ranges.findLastIndex(r => time >= r.start && time <= r.end);
        if (idx !== -1) { drag = ''; section = 0; select(d.ranges[idx],idx); return; }
      }
      canvas.setPointerCapture(e.pointerId);
      if (drag === 'seek') seek(time);
      drawTracks();
    });
    on(canvas, 'pointermove', e => {
      canvas.style.cursor = endpoint(e) ? 'ew-resize' : 'crosshair';
      if (!drag) return;
      const t = pointerTime(e);
      if (drag === 'seek') seek(t);
      else {
        d.draft[drag] = t;
        const input = $(`.rv-form input[name=${drag}]`);
        if (input) input.value = clock(t);
        drawTracks();
      }
    });
    on(canvas,'lostpointercapture',() => {
      if (drag && drag !== 'seek') inspector();
      drag = '';
    });
    on(canvas,'wheel', e => {
      const modifier = e.altKey ? 'Alt' : e.shiftKey ? 'Shift' : e.ctrlKey ? 'Ctrl' : '';
      const steps = Math.sign(e.deltaY || e.deltaX);
      if (modifier === (settings.keys?.zoom || 'Alt')) zoom(d.zoom * 1.25**-steps, pointerTime(e));
      else if (modifier === (settings.keys?.pan || 'Shift')) { setX(d.offset + span()*.12*steps); drawTracks(); }
      else return;
      e.preventDefault();
    }, {passive:false});
    const rail = $('.rv-navigator');
    on(rail,'pointerdown',e => {
      const bounds = rail.getBoundingClientRect();
      const scroll = move => {
        setX((move.clientX - bounds.left) / bounds.width * dur() - span()/2);
        drawTracks();
      };
      rail.setPointerCapture(e.pointerId);
      rail.onpointermove = scroll;
      rail.onlostpointercapture = () => rail.onpointermove = null;
      scroll(e);
    });

    function quick() {
      const box = $('.rv-quick');
      box.hidden = !box.hidden;
      $action('quick').classList.toggle('active',!box.hidden);
      if (box.hidden) return;
      box.innerHTML = `<div class="rv-head"><strong>弹幕快捷设置</strong><span class="spacer"></span>${btn('quick','x','关闭')}</div>
        ${[['area','显示区域',10,100,'%'],['opacity','不透明度',10,100,'%'],['size','弹幕字号',14,48,'px'],['speed','滚动速度',.5,2,'×']].map(([key,label,min,max,unit]) => {
          const val = settings[key] ?? 80;
          return `<label>${label}<input type="range" min="${min}" max="${max}" step="${key==='speed'?.1:1}" value="${val}" data-opt="${key}" data-unit="${unit}"><output>${val}${unit}</output></label>`;
        }).join('')}
        <div class="row">显示醒目留言（SC）<span class="spacer"></span><input type="checkbox" data-opt="sc" aria-label="显示醒目留言" ${settings.sc?'checked':''}></div>
        <button class="rv-more" data-rv="config">更多弹幕设置 ${icon('chevron-right',16)}</button>`;
    }
    function cut() {
      const enabledRows = enabled();
      modal('生成切片', `<div class="rv-export-dialog">
        <label>导出范围<select name="scope">
          <option value="current" ${!valid()?'disabled':''}>当前选区</option>
          <option value="separate" ${enabledRows.length?'':'disabled'}>启用选区 · 分别导出</option>
          <option value="merge" ${enabledRows.length?'':'disabled'}>启用选区 · 按顺序拼接</option>
          <option value="full">整段素材</option></select></label>
        <label>封装与编码<select name="mode"><option>精确切片 · MP4</option><option>快速复制 · 原编码</option></select></label>
        <label>文件名<input name="title" type="text" value="${esc(media.title)} · 切片"></label>
        <label class="rv-burn"><input type="checkbox" name="burn" ${d.messages.length?'':'disabled'}>将弹幕压入视频</label>
        <small class="muted">演示切片流程，可在后台任务查看进度，不会写入视频文件。</small></div>`, '加入任务', el => {
          const title = el.querySelector('[name=title]').value.trim();
          if (!title) { toast('请输入文件名'); return false; }
          if (el.querySelector('[name=burn]').checked && el.querySelector('[name=mode]').selectedIndex) {
            toast('压制弹幕需要使用精确切片'); return false;
          }
          const scope = el.querySelector('[name=scope]').value;
          if (scope === 'separate') enabledRows.forEach((_,i) => queue(title + ' ' + (i+1), '生成切片'));
          else queue(title, '生成切片');
        });
    }
    function exportChat(kind) {
      const selected = $('select[name=chat-scope]').selectedIndex;
      const rows = d.messages.filter(m => !selected || (m.time >= d.draft.start && m.time < d.draft.end));
      const ts = t => clock(t-(selected?d.draft.start:0)).slice(0,-1);
      const header = '[Script Info]\nScriptType: v4.00+\nPlayResX: 1280\nPlayResY: 720\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n';
      const content = kind === 'json' ? JSON.stringify(rows,null,2) :
        header + rows.map((m,i) => `Dialogue: 0,${ts(m.time)},${ts(m.time+7)},Default,${m.author},0,0,0,,{\\move(1280,${i%6*44+40},-220,${i%6*44+40})}${m.text}`).join('\n');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([content],{type:'text/plain;charset=utf-8'}));
      a.download = media.title + '.' + kind;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href),2000);
    }

    function updateVolume() {
      if (video) {
        video.muted = mute;
        video.volume = volume/100;
      }
      $action('mute').innerHTML = icon(mute || !volume ? 'volume-x' : 'volume-2',16);
      $('.rv-volume-pct').textContent = (mute ? 0 : volume) + '%';
      $('.rv-vol').value = mute ? 0 : volume;
    }
    function setSpeed(i) {
      rate = rates[i];
      if (video) video.playbackRate = rate;
      $('.rv-rate input').value = i;
      root.querySelectorAll('.rv-rate button').forEach((b,j) => b.classList.toggle('rv-current',i===j));
    }
    function action(name, i) {
      switch (name) {
        case 'library': go('library'); break;
        case 'left':
          left = !left;
          if (left && root.clientWidth < 975) right = false;
          layout(); break;
        case 'right':
          right = !right;
          if (right && root.clientWidth < 975) left = false;
          layout(); break;
        case 'filter': filter = i; list(); break;
        case 'media': loadMedia(state.media.find(m => m.id === i)); break;
        case 'full':
          if (document.fullscreenElement) document.exitFullscreen();
          else $('.rv-screen').requestFullscreen().catch(() => toast('当前浏览器无法全屏，请在独立标签页打开'));
          break;
        case 'play': playing ? pause() : play(); break;
        case 'mute': mute = !mute; updateVolume(); break;
        case 'back': seek(pos()-5); break;
        case 'next': seek(pos()+5); break;
        case 'rate': setSpeed(i); break;
        case 'mark':
          d.marker = d.marks.findIndex(t => Math.abs(t-pos()) < .04);
          if (d.marker === -1) d.marker = d.marks.push(pos())-1;
          drawTracks(); toast('已标记 ' + clock(pos())); break;
        case 'in': setPoint('start',pos()); break;
        case 'out': setPoint('end',pos()); break;
        case 'clear':
          if (d.marker >= 0) { d.marks.splice(d.marker, 1); d.marker = -1; drawTracks(); }
          else select({start:null,end:null});
          break;
        case 'erase': d.marks = []; select({start:null,end:null}); break;
        case 'more': zoom(d.zoom*2); break;
        case 'less': zoom(d.zoom/2); break;
        case 'fit': zoom(1); break;
        case 'chat':
          if (!d.messages.length) return toast('当前素材没有弹幕记录');
          settings.chat = !settings.chat;
          refreshOverlay(); break;
        case 'quick': quick(); break;
        case 'config': go('settings','弹幕'); break;
        case 'section': section = i; inspector(); break;
        case 'add': save(true); break;
        case 'save': save(false); break;
        case 'preview': seek(d.draft.start); play(d.draft.end); break;
        case 'select': select(d.ranges[i], i); break;
        case 'remove':
          d.ranges.splice(d.current,1);
          select({start:null,end:null});
          break;
        case 'up':
        case 'down': {
          const target = d.current + (name === 'up' ? -1 : 1);
          const [row] = d.ranges.splice(d.current,1);
          d.ranges.splice(target,0,row);
          d.current = target;
          inspector(); drawTracks(); break;
        }
        case 'msg': seek(d.messages[i].time + (settings.offset||0)); break;
        case 'peak':
        case 'peak-add': {
          const peak = d.peaks[i];
          const idx = d.ranges.findIndex(r => same(r,peak));
          select(peak,idx);
          if (name === 'peak-add') {
            if (idx < 0) save(true);
            else { section = 0; inspector(); }
          }
          break;
        }
        case 'json':
        case 'ass': exportChat(name); break;
        case 'project':
          newProject((enabled().length ? enabled() : [d.draft]).map(({ start, end }) => ({ start, end })));
          break;
        case 'cut': cut(); break;
      }
    }

    on(root,'click',e => {
      const el = e.target.closest('[data-rv]');
      if (!el || el.disabled) return;
      if (el.classList.contains('rv-step') && e.detail) return;
      const [name, value] = el.dataset.rv.split(':');
      action(name, Number(value));
    });
    on(root,'input',e => {
      const el = e.target;
      if (el.dataset.opt) {
        settings[el.dataset.opt] = el.type === 'checkbox' ? el.checked : +el.value;
        if (el.type === 'range') el.nextElementSibling.textContent = el.value + el.dataset.unit;
        refreshOverlay();
      } else if (el.matches('.rv-list input')) { search = el.value; list(); }
      else if (el.matches('.rv-insp input[type=search]')) { chatSearch = el.value; listChat(); }
      else if (el.matches('.rv-rate input')) setSpeed(+el.value);
      else if (el.matches('.rv-vol')) { volume = +el.value; mute = false; updateVolume(); }
    });
    on(root,'change',e => {
      const el = e.target;
      if (el.name === 'chat-kind') { chatType = el.value; listChat(); }
      if (el.name === 'material-kind') { kind = el.value; list(); }
      if (el.dataset.enable) {
        if (el.dataset.enable === 'all') d.ranges.forEach(r => r.enabled = el.checked);
        else d.ranges[+el.dataset.enable].enabled = el.checked;
        inspector(); drawTracks();
      }
      if (el.closest('.rv-form')) {
        const time = parseTime(el.value);
        if (!Number.isFinite(time) || time < 0 || time > dur()) {
          toast('请填写素材范围内的时间');
          el.value = d.draft[el.name] == null ? '' : clock(d.draft[el.name]);
          return;
        }
        d.draft[el.name] = time;
        el.value = clock(time);
        $action('save').disabled = d.current < 0 || !valid();
        $action('add').disabled = !valid();
        $action('preview').disabled = !valid();
        $action('project').disabled = !valid() && !enabled().length;
        drawTracks();
      }
    });
    const stopRepeat = () => clearTimeout(repeat);
    on(root,'pointerdown',e => {
      const el = e.target.closest('.rv-step');
      if (!el || e.button !== 0) return;
      e.preventDefault();
      el.setPointerCapture(e.pointerId);
      const step = () => action(el.dataset.rv);
      step();
      repeat = setTimeout(() => { step(); repeat = setInterval(step,130); },380);
    });
    on(root,'lostpointercapture',stopRepeat);
    on(root,'settingschanged',()=>{
      refreshOverlay();
      if (section===2) inspector();
    });
    on(window,'blur',stopRepeat);
    on(document,'pointerdown', e => {
      if (!$('.rv-quick').hidden && !e.target.closest('.rv-quick,[data-rv="quick"]')) quick();
    });
    on(document,'keydown',e => {
      if (e.defaultPrevented || document.querySelector('dialog[open], .modal-backdrop')) return;
      if (e.key === 'Escape' && !$('.rv-quick').hidden) return quick();
      if (e.target.closest('input,select,textarea,[contenteditable]')) return;
      const key = ['play','mark','in','out','back','forward','back_long','forward_long'].find(k => DD.matchKey(e,k));
      if (!key) return;
      e.preventDefault();
      if (key.startsWith('back') || key.startsWith('forward')) seek(pos() + (key.endsWith('_long')?10:1) * (key.startsWith('back')?-1:1));
      else if (!e.repeat) action(key);
    });
    loadMedia(media,media.id===state.active ? state.time || 0 : 0);
    const observer = new ResizeObserver(() => {
      if ((root.clientWidth < 975) !== compact) {
        compact = root.clientWidth < 975;
        left = wideSides.left && !(compact && wideSides.right);
        right = wideSides.right;
      }
      layout(); drawTracks();
    });
    observer.observe($('.rv-screen'));
    observer.observe(root);
    observer.observe(canvas);
    return () => {
      abort.abort();
      observer.disconnect();
      cancelAnimationFrame(frameId);
      stopRepeat();
      if (video) { video.onended = video.onloadedmetadata = null; video.pause(); }
    };
  };
})();
