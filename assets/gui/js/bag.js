(() => {
  const root = document.getElementById(uid);
  root.className = 'jn-bag';
  root.innerHTML = `
    <style>
      .jn-bag {margin:12px 0;padding:16px;border:1px solid #89939e44;border-radius:12px;--accent:#16877b}
      .jn-bag header,.jn-bag section,.jn-bag .line {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
      .jn-bag header,.jn-bag section {margin-bottom:12px}
      .jn-bag header strong {font-size:17px;margin-right:auto}
      .jn-bag small {opacity:.8;font-size:13px}
      .jn-bag :is(input,select,button) {border-radius:7px;border:1px solid #89939e66;background:transparent;color:inherit;padding:6px 10px;font:inherit}
      .jn-bag option {color:#222;background:white}
      .jn-bag button {cursor:pointer}
      .jn-bag button:hover {background:#318e8514;border-color:var(--accent)}
      .jn-bag section button[aria-pressed=true] {background:#147669;color:white;border-color:#147669}
      .jn-bag input {flex:1;min-width:120px;width:150px}
      .jn-bag article,.jn-bag .charts {display:grid;grid-template-columns:repeat(auto-fill,minmax(min(248px,100%),1fr));gap:9px}
      .jn-bag .tile,.jn-bag .panel {border:1px solid #89939e55;border-radius:10px;padding:9px;min-width:0}
      .jn-bag .tile:hover,.jn-bag .panel:hover {border-color:var(--accent)}
      .jn-bag .tile.pinned {background:#edae2710;border-color:#d99a295e}
      .jn-bag .line {flex-wrap:nowrap;gap:4px}
      .jn-bag .line button {padding:3px;border:none}
      .jn-bag .line .detail {flex:1;display:flex;align-items:center;gap:7px;min-width:0;text-align:left}
      .jn-bag .line .pin {font-size:21px;line-height:1}
      .jn-bag .pinned .pin {color:#c6830b}
      .jn-bag .tile img {width:34px;height:34px;object-fit:cover;object-position:center 62%;border-radius:5px}
      .jn-bag b {margin-left:auto;font-variant-numeric:tabular-nums}
      .jn-bag .spark {color:var(--accent);width:95px;height:28px}
      .jn-bag .trend {display:flex;align-items:center;justify-content:space-between;width:100%;padding:2px 3px;border:0;font-size:13px}
      .jn-bag .drop {border:1px dashed #16877b88;background:#16877b08;border-radius:10px;padding:12px;margin-bottom:14px}
      .jn-bag .charts:not(:empty) {margin-top:10px}
      .jn-bag .panel {cursor:grab}
      .jn-bag .balances {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr));gap:10px;margin-bottom:14px}
      .jn-bag .balances button {text-align:left;padding:12px;min-width:0}
      .jn-bag .balances button:first-child {--accent:#b57913;background:#edae270a}
      .jn-bag .balances b {font-size:19px}
      .jn-bag .balances small {display:block;margin:4px 0}
      .jn-bag .quickdrop {position:fixed;top:68px;left:50%;transform:translateX(-50%);z-index:5000;padding:15px 30px;border-radius:10px;background:#147669;color:white;box-shadow:0 5px 16px #0003}
      .jn-bag .drop.over {background:#16877b20}
      .jn-bag .panel.before {box-shadow:-4px 0 var(--accent)}
      .jn-bag .plot {width:100%;display:block;color:var(--accent)}
      .jn-bag .wide {width:100%;padding:0;border:0;text-align:left}
      .jn-bag .dates {display:flex;justify-content:space-between;font-size:12px;opacity:.8}
      .jn-bag dialog {padding:18px;border:none;border-radius:12px;box-shadow:0 8px 40px #0003;width:min(600px,92vw);max-height:85vh;overflow:auto}
      .jn-bag dialog::backdrop {background:#10182066}
      .jn-bag dialog img {width:112px;display:block;margin:12px auto}
      .jn-bag dialog .records {display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:6px;max-height:170px;overflow:auto;margin:10px 0}
      .jn-bag dialog .records span {display:flex;gap:6px;background:#89939e12;border-radius:5px;padding:6px}
      .jn-bag [role=status] {color:#ba542c}
      .jn-bag .grab {cursor:grab;color:var(--accent);font-size:18px}
    </style>
    <header><strong>行囊记录</strong><small></small><select aria-label="记录日期"></select></header>
    <div role="status"></div>
    <div class="balances"></div>
    <div class="drop"><strong>长期趋势 · 120 天</strong>　<small>拖入物品或点 ＋ 添加，拖动图表可排序</small><div class="charts"></div></div>
    <section><button type="button"></button><button type="button"></button><button type="button"></button>
      <input type="search" placeholder="搜索物品名称" aria-label="搜索物品名称"></section>
    <div class="quickdrop" hidden>松开加入长期趋势</div>
    <article></article>
    <dialog><header><strong></strong><button type="button">关闭</button></header><div class="content"></div></dialog>`;
  const find = sel => root.querySelector(sel);
  const select = find('select'), search = find('input'), grid = find('article');
  const drop = find('.drop'), charts = find('.charts'), dialog = find('dialog');
  const tabs = root.querySelectorAll('section button');
  const keys = ['tasks', 'items'];
  const labels = ['任务', '道具', '置顶'];
  const dayMs = 86400000;
  let data, series = {}, prefs = {pins: [], tracked: {}}, active = 0, week = [];
  let dragging = null, saving = false;
  const el = (tag, cls, text = '') => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  const button = (cls, text, title, action) => {
    const btn = el('button', cls, text);
    btn.type = 'button';
    btn.title = title;
    btn.setAttribute('aria-label', title);
    btn.onclick = action;
    return btn;
  };
  let balances = {};
  const label = key => key.startsWith('balance:') ? key.slice(8) :
    labels[keys.indexOf(key.split(':')[0])] + ' · ' + key.slice(key.indexOf(':') + 1);
  function edit(action, key, before = null) {
    if (saving || key === before) return;
    saving = true;
    find('[role=status]').textContent = '';
    WebIO.pushData({action, key, before}, edit_id);
  }
  function firstDay(points, days) {
    // Expand short histories as they grow, keeping a minimum of one week.
    const end = Date.parse(week[6]);
    return days === 7 ? Date.parse(week[0]) :
      Math.max(end - 119 * dayMs, Math.min(Date.parse(points[0][0]), Date.parse(week[0])));
  }
  function plot(points, days, mini = false) {
    const width = mini ? 100 : 460, height = mini ? 28 : 146;
    const end = Date.parse(week[6]), start = firstDay(points,days);
    const values = points.map(p => p[1]);
    const lo = Math.min(...values), hi = Math.max(...values);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    svg.setAttribute('class', mini ? 'spark' : 'plot');
    const left = mini ? 5 : Math.max(76, String(hi).length * 12 + 10), right = width - 8, pad = mini ? 5 : 14;
    const x = d => left + (Date.parse(d) - start) / (end - start) * (right-left);
    const y = v => hi === lo ? height/2 : pad + (hi-v)/(hi-lo)*(height-2*pad);
    function shape(tag, attrs, text) {
      const item = document.createElementNS(svg.namespaceURI, tag);
      for (const [k,v] of Object.entries(attrs)) item.setAttribute(k, v);
      if (text != null) item.textContent = text;
      svg.append(item);
      return item;
    }
    if (days === 7 && select.value && select.value !== week[6]) {
      const marker = x(select.value);
      shape('line',{x1:marker,x2:marker,y1:0,y2:height,stroke:'#c6830b',opacity:.7});
    }
    if (mini) {
      for (const day of week) shape('circle',{cx:x(day),cy:height/2,r:1.6,fill:'currentColor',opacity:.25});
    } else {
      for (const v of new Set([lo, hi])) {
        shape('line',{x1:left,x2:right,y1:y(v),y2:y(v),stroke:'currentColor',opacity:.2});
        shape('text',{x:left-6,y:y(v)+5,'font-size':19,'text-anchor':'end',fill:'currentColor'},v);
      }
    }
    let prev;
    for (const [day,v] of points) {
      if (prev && Date.parse(day)-Date.parse(prev[0]) === dayMs) {
        shape('line',{x1:x(prev[0]),x2:x(day),y1:y(prev[1]),y2:y(v),stroke:'currentColor','stroke-width':mini ? 2 : 2.5});
      }
      const dot = shape('circle',{cx:x(day),cy:y(v),r:days===7 ? 3 : points.length < 45 ? 4 : 2.1,fill:'currentColor'});
      const tip = document.createElementNS(svg.namespaceURI,'title');
      tip.textContent = day + ' · ' + v;
      dot.append(tip);
      prev = [day,v];
    }
    return svg;
  }
  function chart(target, points, days) {
    if (!points.length) {
      target.append(el('small','','暂无记录'));
      return;
    }
    const start = new Date(firstDay(points,days)).toISOString().slice(0,10);
    const axis = el('div','dates');
    axis.append(el('span','',start.slice(5)),el('span','',points.length+' 天有记录'),el('span','',week[6].slice(5)));
    target.append(plot(points,days),axis);
  }
  function show(key, points, days, src) {
    find('dialog strong').textContent = label(key) + ' · 近 ' + days + ' 天';
    const content = find('.content');
    content.replaceChildren();
    chart(content, points, days);
    const list = el('div','records');
    for (const [day,value] of [...points].reverse()) {
      const entry = el('span','',day.slice(5));
      entry.append(el('b','',key.startsWith('balance:') ? value.toLocaleString('zh-CN') : value));
      list.append(entry);
    }
    content.append(list);
    if (src) {
      const img = new Image();
      img.src = src;
      img.alt = '扫描原图';
      content.append(el('small','',select.value + ' 扫描原图'),img);
    }
    dialog.showModal();
  }
  find('dialog button').onclick = () => dialog.close();
  function draggable(node,key) {
    node.draggable = true;
    node.ondragstart = e => {
      dragging = key;
      if (grid.contains(node) && drop.getBoundingClientRect().bottom < 130) {
        find('.quickdrop').hidden = false;
      }
      e.dataTransfer.setData('text/plain',key);
      e.dataTransfer.effectAllowed = 'move';
    };
    node.ondragend = clearDrag;
  }
  function clearDrag() {
    dragging = null;
    find('.quickdrop').hidden = true;
    drop.classList.remove('over');
    charts.querySelectorAll('.before').forEach(n => n.classList.remove('before'));
  }
  function insertion(e) {
    const node = e.target.closest('.panel');
    if (!node) return null;
    const rect = node.getBoundingClientRect();
    return e.clientX < rect.left + rect.width/2 ? node : node.nextElementSibling;
  }
  drop.ondragover = e => {
    if (!dragging) return;
    e.preventDefault();
    drop.classList.add('over');
    const target = insertion(e);
    for (const node of charts.children) node.classList.toggle('before',node===target);
  };
  drop.ondrop = e => {
    if (!dragging) return;
    e.preventDefault();
    edit('place',dragging,insertion(e)?.dataset.key || null);
    clearDrag();
  };
  find('.quickdrop').ondragover = e => e.preventDefault();
  find('.quickdrop').ondrop = drop.ondrop;
  function drawBalances() {
    const container = find('.balances');
    container.replaceChildren();
    const day = select.value || week[6];
    for (const name of ['铜钱','补天石']) {
      const points = Object.keys(balances).sort().filter(d => balances[d][name])
        .map(d => [d, balances[d][name].count]);
      const row = balances[day]?.[name];
      const card = button('', '', name + ' · 近 120 天', () => show('balance:'+name,points,120));
      const line = el('div','line');
      line.append(el('strong','',name), el('b','',row ? row.count.toLocaleString('zh-CN') : '—'));
      const previous = new Date(Date.parse(day)-dayMs).toISOString().slice(0,10);
      const prior = balances[previous]?.[name];
      const delta = row && prior ? ' · 较昨日 ' +
        (row.count > prior.count ? '+' : '') + (row.count-prior.count).toLocaleString('zh-CN') : '';
      card.append(line, el('small','', (row ? day.slice(5)+' '+row.time : '当日暂无记录') + delta + ' · 近 120 天'));
      chart(card,points,120);
      container.append(card);
    }
  }
  function drawTracked() {
    charts.replaceChildren();
    for (const [key,points] of Object.entries(prefs.tracked)) {
      const panel = el('div','panel');
      panel.dataset.key = key;
      draggable(panel,key);
      const line = el('div','line');
      const latest = points[points.length-1];
      const remove = button('','×','移除长期趋势 ' + label(key),() => {
        if (confirm('移除「' + label(key) + '」的长期趋势？超过 7 天的专属数量记录也会删除。')) edit('remove',key);
      });
      line.append(el('span','grab','⠿'),el('span','',label(key)),el('b','',latest?.[1] ?? '—'),remove);
      const graph = button('wide','','展开长期趋势 ' + label(key),() => show(key,points,120));
      chart(graph,points,120);
      panel.append(line,graph);
      if (latest && latest[0] !== week[6]) panel.append(el('small','','最近记录 ' + latest[0]));
      charts.append(panel);
    }
  }
  function tile(row,key) {
    const pinned = prefs.pins.includes(key), tracked = !!prefs.tracked[key];
    const card = el('div','tile' + (pinned ? ' pinned' : ''));
    const points = series[key] || [];
    const line = el('div','line');
    const src = 'data:image/jpeg;base64,' + row.card;
    const details = () => show(key,points,7,src);
    const open = button('detail','',label(key) + ' 查看原图和趋势',details);
    const img = new Image();
    img.loading = 'lazy';
    img.draggable = false;
    img.src = src;
    open.append(img,el('span','',row.name + (row.uncertain ? '（待核对）' : '')),
                el('b','',row.count + (row.limit == null ? '' : '/' + row.limit)));
    const pin = button('pin',pinned ? '★' : '☆',(pinned ? '取消置顶 ' : '置顶 ') + row.name,
                       () => edit(pinned ? 'unpin' : 'pin',key));
    const add = button('grab',tracked ? '↗' : '＋',(tracked ? '查看长期趋势 ' : '加入长期趋势 ') + row.name,
                       () => tracked ? show(key,prefs.tracked[key],120) : edit('place',key));
    const i = points.findIndex(p => p[0] === select.value);
    if (i < 0) {
      pin.disabled = add.disabled = true;
    } else draggable(card,key);
    line.append(open,pin,add);
    const delta = i > 0 ? row.count - points[i-1][1] : null;
    const caption = delta == null ? (i < 0 ? '名称待核对' : '暂无上次记录') :
      (delta > 0 ? '+' + delta : delta === 0 ? '持平' : String(delta)) + ' 较 ' + points[i-1][0].slice(5);
    const trend = button('trend','','近 7 天 ' + row.name,details);
    trend.append(plot(points,7,true), el('span','',caption));
    card.append(line,trend);
    return card;
  }
  function render() {
    grid.replaceChildren();
    const term = search.value.trim();
    const lists = keys.map(k => (data?.[k] || []).filter(r => r.name.includes(term)).map(r => [r,k+':'+r.name]));
    const rank = key => prefs.pins.includes(key) ? prefs.pins.indexOf(key) : Infinity;
    lists.push(lists.flat().filter(([,k]) => prefs.pins.includes(k)));
    tabs.forEach((tab,i) => {
      tab.textContent = labels[i] + ' · ' + lists[i].length;
      tab.setAttribute('aria-pressed', i===active);
    });
    if (!data) {
      grid.textContent = select.value ? '读取记录失败' : '等待首次扫描';
      return;
    }
    if (!lists[active].length) grid.textContent = active===2 && !term ? '点击物品旁的 ☆ 置顶' : '当前分类没有匹配项';
    for (const [row,key] of lists[active].sort((a,b) => rank(a[1])-rank(b[1]))) grid.append(tile(row,key));
  }
  tabs.forEach((tab,i) => tab.onclick = () => { active=i; render(); });
  search.oninput = render;
  select.onchange = () => {
    data = null;
    drawBalances();
    grid.textContent = '读取中…';
    WebIO.pushData(select.value,callback_id);
  };
  root.setDates = (days,history,preferences,dates,records = {}) => {
    balances = records;
    series = history;
    prefs = preferences;
    week = dates;
    select.replaceChildren(...days.map(day => new Option(day,day)));
    select.hidden = !days.length;
    drawBalances();
    drawTracked();
  };
  root.saved = updated => {
    saving = false;
    if (!updated) {
      find('[role=status]').textContent = '保存失败，请重试';
      return;
    }
    prefs = updated;
    drawTracked();
    render();
  };
  root.showDay = (day,snapshot) => {
    if (day && day !== select.value) return;
    data = snapshot;
    find('header small').textContent = data ? '扫描于 ' + data.scanned.slice(11) : '';
    render();
  };
})();
