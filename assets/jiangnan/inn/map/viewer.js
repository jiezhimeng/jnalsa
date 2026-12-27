/* Full-resolution panorama coordinates; this viewer never sends device input. */
(() => {
  'use strict';
  const root = typeof mapRoot === 'undefined' ? document : mapRoot;
  const $ = id => root.getElementById(id);
  const canvas = $('map'), ctx = canvas.getContext('2d');
  const picture = new Image(), pixels = document.createElement('canvas');
  const pixelCtx = pixels.getContext('2d', {willReadFrequently: true});
  const instance = (root === document ? new URLSearchParams(location.search).get('instance') : seed.instance) || '';
  const assetBase = root === document ? '' : seed.assetBase;
  const storageKey = 'yingtian-inn-point-v1:' + instance;
  const layoutKey = 'yingtian-inn-table-layout-v1:' + instance;
  // The two isometric tile axes meet at the center of the first 4×4 table.
  const gridOrigin = [1318, 1594], tileX = 38.55, tileY = 19.22;
  const rooms = [
    {name: '下屋', u: [-9.5, 19.25], v: [-9.25, 4.25]},
    {name: '上屋', u: [-9.45, 1.1], v: [-20.4, -9.65]},
  ];
  // All points use the 3380 × 2515 registration coordinates.
  // Lower tables: 160733-218; upper table: 160727-094; people: 160724-608 and 160730-892.
  const targets = [
    {group: '下屋', label: '1', detail: '下屋 1 号桌 · 左侧', point: [1318, 1594]},
    {group: '下屋', label: '2', detail: '下屋 2 号桌 · 靠上屋门', point: [1665, 1536]},
    {group: '下屋', label: '3', detail: '下屋 3 号桌 · 右侧靠隔墙', point: [1935, 1671]},
    {group: '下屋', label: '4', detail: '下屋 4 号桌 · 中间靠前', point: [1627, 1748]},
    {group: '下屋', label: '5', detail: '下屋 5 号桌 · 最前方', point: [1935, 1901]},
    {group: '上屋', label: '6', detail: '上屋 6 号桌 · 中央', point: [1743, 1229]},
    {group: '人物', label: '老板娘', detail: '老板娘 · 左侧柜台', point: [1095, 1389],
      outline: [[1044, 1337], [1140, 1337], [1150, 1367], [1187, 1380], [1187, 1431],
        [1088, 1476], [1014, 1442], [1014, 1395], [1044, 1376]]},
    {group: '人物', label: '厨师', detail: '厨师 · 右上角厨房', point: [2632, 1531],
      outline: [[2610, 1486], [2660, 1486], [2660, 1575], [2610, 1575]]},
  ];
  const targetButtons = new Map(), targetGroups = new Map();
  const placements = new Map();
  const removed = new Set(), past = [], future = [];
  const addPreview = {label: '+'};
  const targetFont = '600 12px system-ui, sans-serif';
  let width = 0, height = 0, zoom = 1, panX = 0, panY = 0, ready = false;
  let selection = null, observation = null, pointer = null, fitted = true;
  let selectedTarget = null, showObservation = false;
  let showGrid = true, editing = false;
  let adding = false, addCell = null, nextTableNumber = 7;
  const minZoom = () => Math.min(width / picture.width, height / picture.height) * 0.75;
  const toMap = (x, y) => [(x - panX) / zoom, (y - panY) / zoom];
  const toScreen = p => [p[0] * zoom + panX, p[1] * zoom + panY];
  const pointText = p => `${Math.round(p[0])}, ${Math.round(p[1])}`;
  function gridToMap([u, v]) {
    return [gridOrigin[0]+(u-v)*tileX, gridOrigin[1]+(u+v)*tileY];
  }
  function snapToGrid([x, y]) {
    const across = (x-gridOrigin[0])/tileX, down = (y-gridOrigin[1])/tileY;
    return [Math.round((down+across)/2), Math.round((down-across)/2)];
  }
  function roomFor([u, v]) {
    return rooms.find(room => u-2 >= room.u[0] && u+2 <= room.u[1] &&
      v-2 >= room.v[0] && v+2 <= room.v[1]);
  }
  function targetPoint(target) {
    return placements.has(target) ? gridToMap(placements.get(target)) : target.point;
  }
  function targetPolygon(target, [x, y]) {
    return target.outline || [[x, y-4*tileY], [x+4*tileX, y], [x, y+4*tileY], [x-4*tileX, y]];
  }
  function targetName(target) {
    const cell = placements.get(target);
    return cell ? `${roomFor(cell).name} ${target.label} 号桌` : target.detail;
  }
  function covered(p) {
    const x = Math.floor(p[0]), y = Math.floor(p[1]);
    if (x < 0 || y < 0 || x >= picture.width || y >= picture.height) return false;
    // Chromium blocks pixel reads from a local file. The WebUI has full coverage checks.
    if (location.protocol === 'file:') return true;
    return pixelCtx.getImageData(x, y, 1, 1).data[3] >= 128;
  }
  function path(points, append = false) {
    if (!append) ctx.beginPath();
    points.forEach((p, i) => {
      const [x, y] = toScreen(p);
      if (i) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    });
    ctx.closePath();
  }
  function drawGrid() {
    function line(from, to) {
      ctx.moveTo(...toScreen(gridToMap(from)));
      ctx.lineTo(...toScreen(gridToMap(to)));
    }
    for (const {name, u: [left, right], v: [top, bottom]} of rooms) {
      ctx.save();
      path([[left, top], [right, top], [right, bottom], [left, bottom]].map(gridToMap));
      if (name === '下屋') path(targets.find(target => target.label === '老板娘').outline, true);
      ctx.clip('evenodd');
      ctx.beginPath();
      for (let u = Math.ceil(left); u <= right; u++) line([u, top], [u, bottom]);
      for (let v = Math.ceil(top); v <= bottom; v++) line([left, v], [right, v]);
      ctx.strokeStyle = 'rgba(24, 32, 30, .52)';
      ctx.lineWidth = 1.65;
      ctx.stroke();
      ctx.strokeStyle = 'rgba(249, 238, 208, .63)';
      ctx.lineWidth = 0.75;
      ctx.stroke();
      ctx.restore();
    }
  }
  function targetLabel(target, point) {
    const [x, y] = toScreen(point);
    const labelY = target.outline ? toScreen(target.outline[0])[1] - 10 : y - 14;
    ctx.font = targetFont;
    const labelWidth = Math.max(20, ctx.measureText(target.label).width + 12);
    return {x, y: labelY, width: labelWidth};
  }
  function drawTarget(target, preview = null) {
    const point = preview ? gridToMap(preview) : targetPoint(target);
    const picked = target === selectedTarget || Boolean(preview);
    const color = target.outline ? '#eead64' : preview && !canPlace(preview,target) ? '#ffa19b' : '#92dfca';
    path(targetPolygon(target, point));
    ctx.fillStyle = color + (picked ? '65' : '27');
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.lineWidth = picked ? 2.5 : 1.5;
    ctx.stroke();

    const label = targetLabel(target, point);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#192b2b';
    ctx.fillRect(label.x-label.width/2, label.y-9, label.width, 18);
    ctx.fillStyle = color;
    ctx.fillText(target.label, label.x, label.y);
    ctx.textAlign = 'start';
    ctx.textBaseline = 'alphabetic';
  }
  function targetAt([x, y]) {
    const [screenX, screenY] = toScreen([x, y]);
    const visible = targets.filter(target => !removed.has(target)).reverse();
    const labelTarget = visible.find(target => {
      const label = targetLabel(target, targetPoint(target));
      return Math.abs(screenX-label.x) <= label.width/2 && Math.abs(screenY-label.y) <= 9;
    });
    return labelTarget || visible.find(target => {
      // A ray crossing an odd number of edges starts inside the footprint.
      const points = targetPolygon(target, targetPoint(target));
      let inside = false;
      for (const [i, [ax, ay]] of points.entries()) {
        const [bx, by] = points[(i+1) % points.length];
        if ((ay > y) !== (by > y) && x < ax + (bx-ax)*(y-ay)/(by-ay)) inside = !inside;
      }
      return inside;
    }) || null;
  }
  function draw() {
    if (!ready) return;
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(picture, panX, panY, picture.width * zoom, picture.height * zoom);
    const loc = showObservation && observation && observation.matched && observation.location;
    if (loc) {
      path(loc.viewport);
      ctx.fillStyle = '#69d8df20';ctx.fill();ctx.strokeStyle = '#69d8df';ctx.lineWidth = 2;ctx.stroke();
      marker(loc.center, '#ffb958', false);
    }
    if (showGrid) drawGrid();
    for (const target of targets) {
      if (!removed.has(target) && (!pointer?.cell || target !== pointer.table)) drawTarget(target);
    }
    if (pointer?.cell) drawTarget(pointer.table, pointer.cell);
    if (addCell) drawTarget(addPreview, addCell);
    if (selection && !pointer?.cell) marker(selection, '#ff8b92', true);
    $('location-key').hidden = !loc;
    $('selection-key').hidden = !selection;
    $('legend').hidden = !loc && !selection;
  }
  function marker(p, color, label) {
    const [x, y] = toScreen(p);
    ctx.strokeStyle = color;ctx.fillStyle = color;ctx.lineWidth = 2;
    ctx.beginPath();ctx.arc(x, y, 6, 0, Math.PI * 2);ctx.stroke();
    ctx.beginPath();ctx.moveTo(x-13,y);ctx.lineTo(x+13,y);ctx.moveTo(x,y-13);ctx.lineTo(x,y+13);ctx.stroke();
    if (label) {
      const text = '(' + pointText(p) + ')';ctx.font = '13px monospace';
      ctx.fillStyle = '#162029e8';ctx.fillRect(x+12,y-20,ctx.measureText(text).width+12,23);
      ctx.fillStyle = color;ctx.fillText(text,x+18,y-4);
    }
  }
  function fit() {
    if (!ready) return;
    const [left, top, right, bottom] = [980, 1080, 2725, 1990];
    zoom = Math.min(width / (right-left), height / (bottom-top)) * 0.95;
    panX = width/2-(left+right)/2*zoom;
    panY = height/2-(top+bottom)/2*zoom;
    fitted = true;
    draw();
  }
  function zoomAt(value, x, y) {
    if (!ready) return;
    const p = toMap(x,y);zoom = Math.max(minZoom(),Math.min(4,value));
    panX = x-p[0]*zoom;panY = y-p[1]*zoom;fitted = false;draw();
  }
  function setSelectedTarget(target) {
    selectedTarget = target;
    $('target-detail').hidden = !target;
    $('target-detail').textContent = target ? targetName(target) + (target.outline ? '' : ' · 4×4') : '';
    $('delete-table').hidden = !target || Boolean(target.outline);
    targetButtons.forEach((button, item) => button.setAttribute('aria-pressed', String(target === item)));
  }
  function select(p, target = targetAt(p)) {
    if (!covered(p)) return;
    setSelectedTarget(target);
    selection = (target ? targetPoint(target) : p).map(Math.round);
    try { localStorage.setItem(storageKey,JSON.stringify(selection)); } catch (_) { /* Private browsing is supported. */ }
    draw();
  }
  function editMessage(message) {
    $('edit-status').textContent = message;
    $('edit-status').hidden = !message;
  }
  function setAdding(enabled) {
    adding = enabled;
    addCell = null;
    $('add-table').setAttribute('aria-pressed', String(adding));
    $('edit-help').textContent = adding
      ? '点击两间用餐区内的格子，放置一张 4×4 桌子。按 Esc 取消。'
      : '拖动桌子标记或选中后用方向键逐格移动。拖动空白处平移地图。';
    canvas.classList.toggle('adding-table', adding);
    editMessage('');
  }
  function setEditing(enabled) {
    editing = enabled;
    if (enabled) showGrid = true;
    $('edit-tables').setAttribute('aria-pressed', String(editing));
    $('edit-tables').textContent = editing ? '完成编辑' : '编辑布局';
    $('grid').setAttribute('aria-pressed', String(showGrid));
    $('layout-tools').hidden = !editing;
    canvas.classList.remove('over-table', 'dragging-table');
    if (pointer?.table) pointer = null;
    setAdding(false);
    draw();
  }
  function updateTableButton(target) {
    const button = targetButtons.get(target), cell = placements.get(target);
    const group = targetGroups.get(cell ? roomFor(cell).name : target.group);
    button.setAttribute('aria-label', targetName(target));
    if (button.parentElement !== group) {
      const previous = button.parentElement;
      const next = [...group.querySelectorAll('button')].find(item => Number(item.textContent) > Number(target.label));
      group.insertBefore(button, next || null);
      if (previous) previous.hidden = !previous.querySelector('button');
      group.hidden = false;
    }
  }
  function savePlacement(target, message) {
    const key = layoutKey + ':' + target.label;
    const cell = placements.get(target);
    try {
      if (removed.has(target)) localStorage.setItem(key, JSON.stringify({deleted: true, cell}));
      else if (cell) localStorage.setItem(key, JSON.stringify(cell));
      else localStorage.removeItem(key);
      editMessage(message);
    } catch (_) {
      editMessage('浏览器存储不可用，本次改动仅在当前页面生效。');
    }
  }
  function tableState(target) {
    return {cell: placements.get(target), deleted: removed.has(target)};
  }
  function updateHistory() {
    $('undo').disabled = !past.length;
    $('redo').disabled = !future.length;
  }
  function remember(target, before) {
    past.push({target, state:before});
    if (past.length > 80) past.shift();
    future.length = 0;
    updateHistory();
  }
  function setTableState(target, state, message) {
    if (state.cell) placements.set(target, state.cell);
    else placements.delete(target);
    if (state.deleted) {
      removed.add(target);
      const button = targetButtons.get(target), group = button.parentElement;
      button.remove();
      if (group) group.hidden = !group.querySelector('button');
      if (target === selectedTarget) clearSelection();
    } else {
      removed.delete(target);
      updateTableButton(target);
      select(targetPoint(target), target);
    }
    savePlacement(target, message);
  }
  function restore(from, to, message) {
    if (pointer || adding || !from.length) return;
    const {target, state} = from.pop();
    to.push({target, state:tableState(target)});
    setTableState(target, state, message);
    updateHistory();
  }
  function canPlace(cell, except) {
    return Boolean(roomFor(cell)) && !targets.some(target => {
      if (target === except || target.outline || removed.has(target)) return false;
      const [u,v] = placements.get(target) || snapToGrid(target.point);
      return Math.abs(u-cell[0]) < 4 && Math.abs(v-cell[1]) < 4;
    });
  }
  function commitPlacement(target, cell) {
    const previous = snapToGrid(targetPoint(target));
    if (previous[0] === cell[0] && previous[1] === cell[1]) return;
    if (!canPlace(cell,target)) {
      editMessage(roomFor(cell) ? '桌位与其他桌子重叠。' : '请把整张桌位放在屋内。');
      select(targetPoint(target), target);
      return;
    }
    const original = snapToGrid(target.point);
    const reset = !target.custom && original[0] === cell[0] && original[1] === cell[1];
    remember(target, tableState(target));
    setTableState(target, {cell:reset ? undefined : cell,deleted:false}, '桌位已保存到当前浏览器。');
  }
  function newTable(label, cell) {
    const target = {label, custom: true, point: gridToMap(cell), group: roomFor(cell).name};
    targets.push(target);
    placements.set(target, cell);
    return target;
  }
  function addTable(point) {
    const cell = snapToGrid(point);
    if (!canPlace(cell)) {
      editMessage(roomFor(cell) ? '桌位与其他桌子重叠。' : '请把整张桌位放在屋内。');
      return;
    }
    const target = newTable(String(nextTableNumber++), cell);
    attachTargetButton(target);
    setAdding(false);
    remember(target, {cell, deleted:true});
    savePlacement(target, `已添加 ${target.label} 号桌。`);
    select(targetPoint(target), target);
  }
  function deleteTable() {
    const target = selectedTarget;
    if (!target || target.outline) return;
    setAdding(false);
    const before = tableState(target);
    remember(target, before);
    setTableState(target, {...before, deleted:true}, `已删除 ${target.label} 号桌。`);
  }
  function resize() {
    const rect = $('map-wrap').getBoundingClientRect();
    const previous = ready ? toMap(width/2,height/2) : null;
    width = rect.width;height = rect.height;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width*ratio);canvas.height = Math.round(height*ratio);ctx.setTransform(ratio,0,0,ratio,0,0);
    if (fitted) fit();else if (previous) { panX=width/2-previous[0]*zoom;panY=height/2-previous[1]*zoom;draw(); }
  }
  function eventPoint(e) { const r=canvas.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top]; }
  function draggedCell(gesture, x, y) {
    return snapToGrid([gesture.start[0]+(x-gesture.x)/zoom, gesture.start[1]+(y-gesture.y)/zoom]);
  }
  function panFrom(gesture, x, y) {
    fitted = false;
    panX = gesture.panX + x-gesture.x;
    panY = gesture.panY + y-gesture.y;
  }
  canvas.addEventListener('wheel',e=>{
    if (root !== document && !e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    if (!pointer?.table) zoomAt(zoom*Math.exp(-e.deltaY*0.0015),...eventPoint(e));
  },{passive:false});
  canvas.addEventListener('pointerdown',e=>{
    if (!ready || pointer || e.button !== 0) return;
    const [x,y]=eventPoint(e), target = targetAt(toMap(x,y));
    pointer={id:e.pointerId,x,y,panX,panY,moved:false};
    if (editing && !adding && target && !target.outline) {
      pointer.table = target;
      pointer.start = targetPoint(target);
      canvas.focus({preventScroll:true});
    }
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove',e=>{
    if (!ready) return;
    const [x,y]=eventPoint(e), p=toMap(x,y);
    const target = targetAt(p);
    canvas.classList.toggle('over-target', !adding && Boolean(target));
    canvas.classList.toggle('over-table', !adding && Boolean(editing && target && !target.outline));
    if (pointer && pointer.id===e.pointerId) {
      const dx=x-pointer.x,dy=y-pointer.y;
      if (pointer.moved || Math.hypot(dx,dy)>5) {
        pointer.moved=true;
        if (pointer.table) {
          pointer.cell = draggedCell(pointer, x, y);
          canvas.classList.add('dragging-table');
        } else {
          panFrom(pointer, x, y);
        }
        draw();
      }
    } else if (adding) {
      addCell = snapToGrid(p);
      draw();
    }
  });
  canvas.addEventListener('pointerleave',()=>{
    if (!addCell) return;
    addCell = null;
    draw();
  });
  canvas.addEventListener('pointerup',e=>{
    if (!pointer || pointer.id!==e.pointerId) return;
    const gesture = pointer;
    const [x, y] = eventPoint(e);
    const moved = gesture.moved || Math.hypot(x-gesture.x, y-gesture.y) > 5;
    pointer = null;
    canvas.classList.remove('dragging-table');
    if (!moved) {
      if (adding) addTable(toMap(x, y));
      else select(toMap(x, y));
    }
    else if (gesture.table) commitPlacement(gesture.table, draggedCell(gesture, x, y));
    else {
      panFrom(gesture, x, y);
      draw();
    }
  });
  function cancelGesture(e) {
    if (pointer?.id !== e.pointerId) return;
    pointer = null;
    canvas.classList.remove('dragging-table');
    draw();
  }
  canvas.addEventListener('pointercancel',cancelGesture);
  canvas.addEventListener('lostpointercapture',cancelGesture);
  canvas.addEventListener('keydown',e=>{
    if (!ready || pointer?.table) return;
    if (editing && (e.ctrlKey || e.metaKey) && ['z','y'].includes(e.key.toLowerCase())) {
      e.preventDefault();
      if (e.shiftKey || e.key.toLowerCase() === 'y') restore(future,past,'已重做。');
      else restore(past,future,'已撤销。');
      return;
    }
    if (adding && e.key === 'Escape') {
      setAdding(false);
      draw();
      return;
    }
    const keys={ArrowLeft:[50,0],ArrowRight:[-50,0],ArrowUp:[0,50],ArrowDown:[0,-50]};
    if (keys[e.key]) {
      e.preventDefault();
      if (editing && !adding && selectedTarget && !selectedTarget.outline) {
        const moves = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
        const [u, v] = snapToGrid(targetPoint(selectedTarget)), [du, dv] = moves[e.key];
        commitPlacement(selectedTarget, [u+du, v+dv]);
      } else {
        const [dx, dy] = keys[e.key];panX+=dx;panY+=dy;fitted=false;draw();
      }
    }
    else if(e.key==='Enter'){
      e.preventDefault();
      const point = toMap(width/2,height/2);
      if (adding) addTable(point);
      else select(point);
    }
  });
  $('fit').onclick=()=>{showObservation=false;fit();};
  $('grid').onclick=()=>{
    showGrid = !showGrid;
    $('grid').setAttribute('aria-pressed', String(showGrid));
    draw();
  };
  $('edit-tables').onclick=()=>setEditing(!editing);
  $('add-table').onclick=()=>{
    if (!editing) setEditing(true);
    setAdding(!adding);
    if (adding) canvas.focus({preventScroll:true});
    draw();
  };
  $('delete-table').onclick=deleteTable;
  $('undo').onclick=()=>restore(past,future,'已撤销。');
  $('redo').onclick=()=>restore(future,past,'已重做。');
  $('zoom-in').onclick=()=>zoomAt(zoom*1.25,width/2,height/2);
  $('zoom-out').onclick=()=>zoomAt(zoom/1.25,width/2,height/2);
  function clearSelection() {
    selection=null;setSelectedTarget(null);
    try{localStorage.removeItem(storageKey);}catch(_){}
    draw();
  }
  $('locate').onclick=()=>{
    if(!ready || !observation || !observation.matched)return;
    showObservation = true;
    const loc=observation.location;
    const xs=loc.viewport.map(p=>p[0]),ys=loc.viewport.map(p=>p[1]);
    zoom=Math.min(width/(Math.max(...xs)-Math.min(...xs)),height/(Math.max(...ys)-Math.min(...ys)))*0.85;
    panX=width/2-loc.center[0]*zoom;panY=height/2-loc.center[1]*zoom;fitted=false;draw();
  };
  async function refreshObservation(){
    if(!/^[0-9a-f]{16}$/.test(instance) || document.hidden)return;
    try{
      const signal = root === document ? undefined : mapSignal;
      const response=await fetch(assetBase+'state-'+instance+'.json',{cache:'no-store',signal});
      if(response.status===404)return;
      if(!response.ok)throw new Error('读取失败');
      const value=await response.json(),loc=value.location;
      if(value.matched && (!loc || !Array.isArray(loc.viewport) || loc.viewport.length!==4 ||
          !Array.isArray(loc.center) || loc.center.length!==2 ||
          ![...loc.viewport.flat(),...loc.center].every(Number.isFinite)))throw new Error('定位记录格式错误');
      observation=value;$('locate').disabled=!value.matched;
      $('observation').textContent=value.matched
        ? `最近识别：${value.observed_at} · 截图中心 (${pointText(loc.center)}) · ${loc.inliers} 个匹配特征 · 误差 ${loc.error_px} px`
        : `最近识别：${value.observed_at} · ${value.reason || '未确认位置'}。`;
      draw();
    }catch(error){
      if(error.name==='AbortError')return;
      $('observation').textContent='定位记录暂时不可读，稍后重试。';
      observation=null;$('locate').disabled=true;draw();
    }
  }
  function attachTargetButton(target) {
    const button = document.createElement('button');
    button.textContent = target.label;
    button.setAttribute('aria-pressed', 'false');
    if (target.outline) button.dataset.npc = '';
    button.onclick = () => {
      if (!ready) return;
      const point = targetPoint(target);
      zoom = Math.max(zoom, Math.min(0.85, width/550));
      panX = width/2-point[0]*zoom;
      panY = height/2-point[1]*zoom;
      fitted = false;
      select(point, target);
      if (editing && !target.outline) canvas.focus({preventScroll:true});
    };
    targetButtons.set(target, button);
    if (!removed.has(target)) updateTableButton(target);
  }
  for (const name of ['下屋', '上屋', '人物']) {
    const group = document.createElement('div');
    group.className = 'target-group';
    group.hidden = true;
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', name);
    const label = document.createElement('span');
    label.textContent = name;
    label.setAttribute('aria-hidden', 'true');
    group.append(label);
    targetGroups.set(name, group);
    $('targets').append(group);
  }
  function loadSavedTables() {
    const prefix = layoutKey + ':';
    let keys;
    try {
      keys = Array.from({length: localStorage.length}, (_, index) => localStorage.key(index));
    } catch (_) { return; }
    for (const key of keys.filter(item => item?.startsWith(prefix))) {
      const label = key.slice(prefix.length), number = Number(label);
      if (!Number.isSafeInteger(number) || number <= 0 || String(number) !== label) continue;
      try {
        const record = JSON.parse(localStorage.getItem(key));
        const isDeleted = record?.deleted === true;
        const cell = isDeleted ? record.cell : record;
        const valid = Array.isArray(cell) && cell.length === 2 && cell.every(Number.isInteger) && roomFor(cell);
        const original = targets.find(item => item.label === label);
        const target = original || (valid && newTable(label, cell));
        if (!target) continue;
        if (valid) placements.set(target, cell);
        if (isDeleted) removed.add(target);
        nextTableNumber = Math.max(nextTableNumber, number+1);
      } catch (_) { /* Keep the other saved desks if one record is malformed. */ }
    }
  }
  loadSavedTables();
  for (const target of targets) attachTargetButton(target);
  try {
    const p = JSON.parse(localStorage.getItem(storageKey));
    if (Array.isArray(p) && p.length === 2 && p.every(Number.isFinite)) selection = p;
  } catch (_) { /* Private browsing is supported. */ }
  picture.onload=()=>{
    ready=true;pixels.width=picture.width;pixels.height=picture.height;pixelCtx.drawImage(picture,0,0);
    $('loading').hidden=true;
    if (selection && !covered(selection)) selection = null;
    if (selection) setSelectedTarget(targets.find(target =>
      !removed.has(target) && pointText(targetPoint(target)) === pointText(selection)) || null);
    resize();refreshObservation();
  };
  picture.onerror=()=>{$('loading').textContent='客栈地图加载失败。';};
  picture.src = assetBase+'foundation.webp';
  const observer = new ResizeObserver(resize);
  observer.observe($('map-wrap'));
  const signal = root === document ? undefined : mapSignal;
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshObservation();},{signal});
  const poll = setInterval(refreshObservation,5000);
  signal?.addEventListener('abort',()=>{
    clearInterval(poll);
    observer.disconnect();
    picture.onload = picture.onerror = null;
  },{once:true});
})();
