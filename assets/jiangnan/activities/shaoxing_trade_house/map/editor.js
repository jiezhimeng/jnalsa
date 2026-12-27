(() => {
  "use strict";
  const root = document.getElementById(mapId);
  if (!root) return;
  const el = selector => root.querySelector(selector);
  const all = selector => [...root.querySelectorAll(selector)];
  const action = name => el('[data-action="' + name + '"]');
  const directions = {
    xp:{dx:1,dy:0,plan:"右",iso:"右下",axis:"+X"},
    xn:{dx:-1,dy:0,plan:"左",iso:"左上",axis:"−X"},
    yp:{dx:0,dy:1,plan:"下",iso:"左下",axis:"+Y"},
    yn:{dx:0,dy:-1,plan:"上",iso:"右上",axis:"−Y"}
  };
  const kinds = {door:"门口",scenery:"造景",shelf:"货架"};
  const materials = {floor:"f",fixed:"b",locked:"l"};
  const board = seed.original.map;
  el("h2").textContent = seed.title + "地图";
  const canvas = el("canvas"), ctx = canvas.getContext("2d");
  const form = el("[data-form]"), fields = form.elements;
  const isBench = p => seed.upstairs && p.kind === "scenery" && p.scenery_type === "试履长凳";
  const singleCell = kind => kind === "scenery" || (seed.upstairs && kind === "door");
  if (seed.upstairs) {
    el('[data-tool="door"]').textContent = "＋路线端点";
  }
  const products = new Set(seed.products || []);
  const sceneryTypes = seed.sceneryTypes || {};
  const defaultLevel = seed.defaultLevel || 5;
  const levelOf = point => point.level ?? defaultLevel;
  for (const [name,rule] of Object.entries(sceneryTypes)) {
    const effect = rule.category ? rule.label + " +" + rule.amount : rule.effect;
    fields.scenery_type.add(new Option(name + " · " + effect,name));
  }
  const shelfCategory = point => seed.productCategories?.[point.product] || point.shelf_category || "";
  const categories = new Set(Object.values(seed.productCategories || {}));
  fields.product.replaceChildren(new Option("未标注",""));
  for (const category of categories) {
    const group = document.createElement("optgroup");
    group.label = category + "货架";
    for (const name of products) {
      if (seed.productCategories[name] === category) group.append(new Option(name,name));
    }
    fields.product.append(group);
    fields.shelf_category.add(new Option(group.label + " · " + group.children.length + " 种",category));
  }
  if (!categories.size) for (const name of products) fields.product.add(new Option(name,name));
  const list = el("[data-point-list]");
  const past = [], future = [];
  const view = {mode:"plan",scale:14,x:0,y:0,w:0,h:0,dpr:1,autoFit:true};
  let layout = seed.layout, active = "", tool = "pan", gesture = null;
  let editing = false;
  let brushDirection = "xp";
  let routeDraft = null;
  let hover = null, frame = 0, nextId = 1;
  const own = (object,key) => Object.prototype.hasOwnProperty.call(object,key);
  const keyAt = (x,y) => x + "," + y;
  const validCoord = n => Number.isInteger(n) && Math.abs(n) <= 160;
  const title = (point,id) => point.product ? point.product + " · " + id
    : point.name || (point.scenery_type || shelfCategory(point) + kinds[point.kind]) + " " + id;
  const dataString = value => JSON.stringify(value);
  function footprint(p) {
    if (singleCell(p.kind) && !isBench(p)) return [[p.x,p.y]];
    const d = directions[isBench(p) ? p.bonus_axis+"p" : p.dir];
    return [[p.x,p.y],[p.x+d.dx,p.y+d.dy]];
  }
  function objectKeys(p) { return footprint(p).map(([x,y]) => keyAt(x,y)); }

  const sameCell = (a,b) => Boolean(a && b && a[0] === b[0] && a[1] === b[1]);
  const adjacent = (a,b) => Math.abs(a[0]-b[0]) + Math.abs(a[1]-b[1]) === 1;
  function routeContext(value) {
    const points = Object.values(value.points);
    const occupied = new Set(points.filter(p => p.kind !== "door").flatMap(objectKeys));
    const walkable = cell => value.tiles[keyAt(...cell)] === "f" && !occupied.has(keyAt(...cell));
    const doors = points.filter(p => p.kind === "door");
    const entrance = doors.find(p => p.name.trim() === "入口");
    const exit = doors.find(p => p.name.trim() === "出口");
    const selected = entrance && exit ? [entrance,exit] : doors;
    const directionSteps = Object.values(directions);
    const outerEnd = p => {
      const cells = footprint(p);
      if (cells.length === 1) return cells[0];
      const count = ([x,y]) => directionSteps
        .map(({dx,dy}) => [x+dx,y+dy])
        .filter(n => walkable(n) && !cells.some(c => sameCell(c,n))).length;
      return count(cells[0]) <= count(cells[1]) ? cells[0] : cells[1];
    };
    return {walkable, ends:selected.length === 2 ? selected.map(outerEnd) : []};
  }
  function routeError(path, context) {
    if (!path.length) return "";
    if (context.ends.length !== 2 || !sameCell(path[0],context.ends[0]) ||
        !sameCell(path[path.length-1],context.ends[1])) return "路线必须从入口连到出口。";
    if (!path.every(context.walkable)) return "路线只能经过可通行地板。";
    return "";
  }
  function editRouteCell(cell) {
    if (routeDraft === null) return;
    const previous = routeDraft.findIndex(p => sameCell(p,cell));
    if (previous >= 0) routeDraft = routeDraft.slice(0,previous+1);
    else {
      const {walkable,ends} = routeContext(layout);
      if (ends.length !== 2) return status("请先在地图上设置入口和出口。",true);
      if (!walkable(cell)) return status("只能点可通行的地板。",true);
      if (!routeDraft.length && !sameCell(cell,ends[0])) return status("请先点击入口起始格。",true);
      const last = routeDraft[routeDraft.length-1];
      if (last && !adjacent(last,cell)) return status("请点击尾端旁边的一格。",true);
      if (sameCell(last,ends[1])) return status("路线已连到出口。");
      routeDraft = [...routeDraft,cell];
    }
    persistRoute();
  }

  const draftKey = "jn-route:"+board;
  function rememberRoute(path) {
    try {
      if (path === null) localStorage.removeItem(draftKey);
      else localStorage.setItem(draftKey,JSON.stringify({base:layout.route||[],path}));
      return true;
    } catch (_) { return false; }
  }
  function persistRoute() {
    const local = rememberRoute(routeDraft);
    if (!routeDraft.length || routeError(routeDraft,routeContext(layout))) {
      status(local ? "草稿已保存到本机，连到出口后自动生效" : "本机草稿保存失败",!local);
      return;
    }
    // Never mutate a committed route when undoing a draft step.
    if (!commit({...layout,route:routeDraft.slice()},"路线已连通") && !pendingRoute) {
      rememberRoute(null);
      status("路线没有变化");
    }
  }
  function restoreDraft() {
    try {
      const draft=JSON.parse(localStorage.getItem(draftKey));
      if (!draft || !Array.isArray(draft.path)) return;
      if (dataString(draft.path)===dataString(layout.route||[])) return rememberRoute(null);
      const context=routeContext(layout);
      if (dataString(draft.base)!==dataString(layout.route||[]) ||
          draft.path.some((p,i)=>!Array.isArray(p) || p.length!==2 || !p.every(Number.isInteger) ||
            !context.walkable(p) || (i ? !adjacent(p,draft.path[i-1]) : !sameCell(p,context.ends[0])))) {
        status("地图已更新，未应用旧草稿",true);
        return;
      }
      routeDraft=draft.path;
      tool="route";
      el("[data-show-route]").checked=true;
      status("已恢复本机草稿，连到出口后自动保存");
    } catch (_) { status("无法读取本机路线草稿",true); }
  }

  function serialized() { return {...layout,map:board,version:3}; }
  function status(message, error = false) {
    const node = el("[data-status]");
    node.textContent = message;
    node.classList.toggle("text-destructive",error);
  }

  let pendingRoute = false;
  let saveRevision = 0;
  let saveMessage = "";
  let saveTimer;
  function saveFailed(message, retry = true) {
    status(message, true);
    action("retry").hidden = !retry;
  }
  function sendLayout() {
    clearTimeout(saveTimer);
    action("retry").hidden = true;
    status(saveMessage + " · 正在保存");
    try {
      window.WebIO.pushData({revision:saveRevision,layout:serialized()},seed.callbackId);
      saveTimer = setTimeout(() => saveFailed("未收到保存确认"),10000);
    } catch (_) {
      saveFailed("保存失败");
    }
  }
  function save(message) {
    saveMessage = message;
    saveRevision++;
    sendLayout();
  }
  root.layoutSaved = (revision,result) => {
    if (revision !== saveRevision) return;
    clearTimeout(saveTimer);
    if (result === "saved") {
      action("retry").hidden = true;
      if (pendingRoute) {
        pendingRoute=false;
        if (routeDraft===null || dataString(routeDraft)===dataString(layout.route)) rememberRoute(null);
        else return;
      }
      status(saveMessage + " · 已保存到脚本");
    } else if (result === "conflict") {
      saveFailed("布局已在别处更改，请重新打开地图",false);
    } else saveFailed("保存失败");
  };
  function commit(next,message,selection = active) {
    if (dataString(next) === dataString(layout)) return false;
    past.push({layout,active});
    if (past.length > 80) past.shift();
    future.length = 0;
    if (dataString(layout.route)!==dataString(next.route)) pendingRoute=true;
    layout = next;
    active = own(layout.points,selection) ? selection : "";

    update();
    save(message);
    return true;
  }

  function restore(from,to,message) {
    if (!from.length) return;
    const previousRoute = layout.route;
    to.push({layout,active});
    ({layout,active} = from.pop());
    if (dataString(previousRoute) !== dataString(layout.route)) {
      pendingRoute = true;
      routeDraft = null;
      tool = "select";
    }

    update();
    save(message);
  }

  function reaches(decor,shelf) {
    const {dx,dy} = directions[decor.bonus_axis+"p"];
    const cells = footprint(decor);
    const [x,y] = cells[cells.length-1];
    return footprint(shelf).some(([u,v]) =>
      (u === decor.x-dx && v === decor.y-dy) || (u === x+dx && v === y+dy));
  }
  function saleBonus(decor,shelf) {
    if (!decor.bonus_axis || !reaches(decor,shelf)) return 0;
    if (!decor.scenery_type) return 10;
    const rule = sceneryTypes[decor.scenery_type];
    return rule?.category && shelfCategory(shelf) === rule.category ? rule.amount : 0;
  }
  let bonuses = new Map();
  const shelfBonus = shelf => bonuses.get(shelf) || 0;

  const stats = el("[data-stats]"), floorFilter = el("[data-stats-floor]");
  const categoryFilter = el("[data-stats-category]");
  const floor = seed.upstairs ? "2" : "1";
  floorFilter.value = floor;
  const emptyTotals = () => ({count:0,capacity:0,base:0,bonus:0});
  function addTotals(sum,value) {
    for (const key of Object.keys(sum)) sum[key] += value[key];
    return sum;
  }
  // Compute bonuses within each floor before combining products. Shelf IDs can repeat upstairs.
  function floorStats(shelves,decorations) {
    const rows = [];
    for (const shelf of shelves) {
      if (footprint(shelf).some(cell => layout.tiles[keyAt(...cell)] === "l")) continue;
      const [capacity,base] = seed.shelfLevels[levelOf(shelf)];
      const row = {product:shelf.product,category:shelfCategory(shelf),
        count:1,capacity,base,bonus:shelfBonus(shelf),
        legacy:decorations.some(p => !p.scenery_type && reaches(p,shelf))};
      rows.push(row);
    }
    return {floor,rows,productCategories:seed.productCategories};
  }
  function statsRow(name,sum,subtotal=false) {
    const tr = document.createElement("tr");
    if (subtotal) tr.className = "yz-subtotal";
    const th = document.createElement("th");
    th.scope = "row";
    th.textContent = name;
    tr.append(th);
    for (const value of [sum.count,sum.capacity,sum.base,sum.bonus ? "+"+sum.bonus : "0",sum.base+sum.bonus])
      tr.insertCell().textContent = value;
    return tr;
  }
  function renderStats() {
    const floors = new Map(allMaps().map(node => [node.tradeStats.floor,node.tradeStats]));
    for (const option of floorFilter.options)
      option.disabled = option.value === "all" ? floors.size !== 2 : !floors.has(option.value);
    if (floorFilter.selectedOptions[0]?.disabled) floorFilter.value = floor;
    const selected = floorFilter.value === "all" ? [floors.get("1"),floors.get("2")] : [floors.get(floorFilter.value)];
    const catalog = Object.assign({},...selected.map(data => data.productCategories));
    const statsCategories = new Set(Object.values(catalog));
    if (categoryFilter.dataset.floor !== floorFilter.value) {
      const previous = categoryFilter.value;
      categoryFilter.replaceChildren(new Option("全部货架",""),
        ...[...statsCategories].map(category => new Option(category + "货架",category)));
      categoryFilter.value = statsCategories.has(previous) ? previous : "";
      categoryFilter.dataset.floor = floorFilter.value;
    }
    const grouped = new Map(), total = emptyTotals(), blank = emptyTotals();
    let legacy = false;
    for (const {rows} of selected) for (const row of rows) {
      if (categoryFilter.value && row.category !== categoryFilter.value) continue;
      if (!row.product) { addTotals(blank,row); continue; }
      if (row.legacy) legacy = true;
      if (!grouped.has(row.product)) grouped.set(row.product,emptyTotals());
      addTotals(grouped.get(row.product),row);
      addTotals(total,row);
    }
    const scope = floorFilter.selectedOptions[0].text + (categoryFilter.value ? " · "+categoryFilter.value : "");
    el("[data-stats-summary]").textContent = scope+" · 容量 "+total.capacity+" · 单次售卖 "+(total.base+total.bonus)+" 份";
    if (!stats.open) return;
    const body = el("[data-stats-items]");
    body.replaceChildren();
    for (const category of statsCategories) {
      const items = Object.keys(catalog).filter(p => catalog[p] === category && grouped.has(p));
      if (!items.length) continue;
      const subtotal = items.reduce((sum,p) => addTotals(sum,grouped.get(p)),emptyTotals());
      body.append(statsRow(category+"小计",subtotal,true));
      for (const product of items) body.append(statsRow(product,grouped.get(product)));
    }
    el("[data-stats-total]").replaceChildren(statsRow("合计",total));
    const notes = ["按满架计算，单次售卖已含造景加成，未解锁货架不计入。"];
    if (!total.count) notes.unshift("当前范围没有已标商品。");
    if (blank.count) notes.push(blank.count+" 架未标商品，容量 "+blank.capacity+"，未计入商品合计。");
    if (legacy) notes.push("旧版未分类造景按每个相邻受益货架 +10 计算。");
    el("[data-stats-note]").textContent = notes.join(" ");
  }
  // Both editors are mounted in the same task page. Read their current in-memory summaries.
  const allMaps = () => [...document.querySelectorAll(".yuezhou-map")].filter(node => node.tradeStats);
  root.renderTradeStats = renderStats;
  stats.addEventListener("toggle",renderStats);
  floorFilter.addEventListener("change",renderStats);
  categoryFilter.addEventListener("change",renderStats);

  function update() {
    const entries = Object.entries(layout.points);
    const count = kind => entries.filter(([,p]) => p.kind === kind).length;
    const untyped = entries.filter(([,p]) => p.bonus_axis && !p.scenery_type).length;
    el("[data-count]").textContent = count("shelf") + " 个货架 · " +
      entries.filter(([,p]) => p.product).length + " 个已标商品" +
      (untyped ? " · " + untyped + " 处造景待分类" : "");
    const shelves = entries.map(([,p]) => p).filter(p => p.kind === "shelf");
    const decorations = entries.map(([,p]) => p).filter(p => p.bonus_axis);
    bonuses = new Map(shelves.map(shelf => [shelf,
      decorations.reduce((sum,p) => sum + saleBonus(p,shelf),0)]));
    if (seed.shelfLevels) {
      root.tradeStats = floorStats(shelves,decorations);
      for (const node of allMaps()) node.renderTradeStats();
    } else stats.hidden = true;
    el("[data-shelf-counts]").textContent = [...categories,""].map(category => {
      const amount = shelves.filter(p => shelfCategory(p) === category).length;
      return amount ? (category || "未分类") + " " + amount : "";
    }).filter(Boolean).join(" · ");
    list.replaceChildren(new Option("选择建筑或门口",""));
    for (const [id,p] of entries) {
      const bonus = p.kind === "shelf" && shelfBonus(p);
      const rule = sceneryTypes[p.scenery_type];
      const axis = p.bonus_axis ? (rule ? rule.label+" +"+rule.amount : "未分类 +10")+" · "+p.bonus_axis.toUpperCase() :
        bonus ? "售卖 +"+bonus : directions[p.dir]?.axis;
      const level = p.kind === "shelf" ? " · " + levelOf(p) + "级" : "";
      list.append(new Option(title(p,id) + level + " · (" + p.x + ", " + p.y + ")" + (axis ? " " + axis : ""),id));
    }
    updateInspector();
    updateTools();
  }

  function updateInspector() {
    list.value = active;
    const p = layout.points[active];
    action("locate").disabled = !p;
    action("delete").hidden = !p;
    form.hidden = !p;
    if (!p) return;
    const value = p;
    fields.dir.value = value.dir || brushDirection;
    fields.dir.parentElement.hidden = singleCell(value.kind);
    fields.name.value = value.name;
    fields.product.value = value.product || "";
    fields.shelf_category.value = shelfCategory(value);
    fields.scenery_type.value = value.scenery_type || (value.bonus_axis ? "legacy" : "");
    fields.bonus_axis.value = value.bonus_axis || "x";
    updateProductField();
  }

  function updateBonus() {
    const decor = layout.points[active]?.kind === "scenery";
    fields.scenery_type.parentElement.hidden = !decor;
    const type = fields.scenery_type.value;
    const rule = sceneryTypes[type];
    fields.bonus_axis.parentElement.hidden = !decor || !(rule?.category || type === "legacy");
    const info = el("[data-bonus-targets]");
    info.textContent = decor ? rule?.effect || "" : "";
    if (fields.bonus_axis.parentElement.hidden) return;
    const draft = pointDraft();
    const adjacent = Object.entries(layout.points).filter(([id,p]) =>
      id !== active && p.kind === "shelf" && reaches(draft,p));
    const targets = adjacent.filter(([,p]) => saleBonus(draft,p));
    info.textContent = (isBench(draft) ? "从起点向右或向下占两格，仅两端加成。" : "") + (rule ? "相邻"+rule.label+"货架单次售出 +"+rule.amount+" 份。" : "沿用旧版不限品类 +10，请核对造景类型。") +
      (targets.length ? "受益货架 " + targets.map(([id,p]) => title(p,id)).join("、") :
        adjacent.length ? "两端没有匹配类型的货架。" : "两端尚无相邻货架。");
  }
  function updateProductField() {
    updateBonus();
    const shelf = layout.points[active]?.kind === "shelf";
    fields.shelf_category.parentElement.hidden = !shelf;
    fields.product.parentElement.hidden = !shelf;
    const quantity = seed.inventory?.[fields.product.value];
    el("[data-warehouse-stock]").textContent = !fields.product.value ? "" :
      (Number.isInteger(quantity) && quantity >= 0 ? "商行仓库上次记录 " + quantity : "商行仓库库存未记录");
  }

  function updateTools() {
    all("[data-tool]").forEach(b => {
      b.setAttribute("aria-pressed",String(b.dataset.tool === tool));
    });
    all("[data-view]").forEach(b => b.setAttribute("aria-pressed",String(b.dataset.view === view.mode)));
    action("undo").disabled = !past.length;
    action("redo").disabled = !future.length;
    if (editing && active) el("[data-editor]").open = true;
    const perspective = view.mode === "plan" ? "plan" : "iso";
    for (const option of fields.dir.options) {
      const direction = directions[option.value];
      option.textContent = direction[perspective] + "（" + direction.axis + "）";
    }
    const arrows = {xp:"→",yp:"↓",xn:"←",yn:"↑"};
    for (const button of all("[data-direction]")) {
      const id = button.dataset.direction;
      button.textContent = (view.mode === "plan" ? arrows[id] + " " : "") + directions[id][perspective];
      button.setAttribute("aria-pressed",String(id === brushDirection));
    }
    el("[data-direction-row]").hidden = tool !== "shelf" && (tool !== "door" || seed.upstairs);
    const hints = {
      select:"点对象编辑，拖对象移动，拖空白平移。",
      pan:"拖动平移，Ctrl／⌘ + 滚轮缩放。",
      shelf:"点击起始格放置 1 × 2 货架。",
      door:seed.upstairs ? "点击一格标注入口或出口。" : "点击起始格放置 1 × 2 门口。",
      scenery:seed.upstairs ? "点击起始格放置造景，试履长凳沿加成轴占 1×2 格。" : "点击一格放置造景。",
      floor:"点击或拖动铺地板。",
      fixed:"点击或拖动标记固定建筑格。",
      locked:"点击或拖动标记未解锁格。",
      "erase-floor":"拖动可擦掉空地块。",
      "erase-point":"拖动可删除建筑或门口。",
      route:"逐格点到出口自动保存。点击已有路线可退到该格。"
    };
    el("[data-route-tools]").hidden = routeDraft === null;
    action("edit-route").setAttribute("aria-pressed",String(tool === "route"));
    action("undo-route").disabled = !routeDraft?.length;
    el("[data-hint]").textContent = hints[tool];
    canvas.style.cursor = tool === "pan" ? "grab" : tool === "select" ? "" : "crosshair";
    schedule();
  }

  function select(id) {
    flushEdit();
    active = id;

    if (id) el("[data-editor]").open = true;
    updateInspector();
    schedule();
  }

  function addId() {
    let id;
    do { id = "M" + nextId++; } while (own(layout.points,id));
    return id;
  }

  function placementError(p, except = "") {
    const keys = objectKeys(p);
    if (keys.some(k => !own(layout.tiles,k)))
      return keys.length === 1 ? "请放在现有格子上。" : kinds[p.kind] + "必须占用两个相邻的现有格子。";
    if (isBench(p) && keys.some(k => layout.tiles[k] !== "f")) return "试履长凳需要两格已解锁地板。";
    if (Object.entries(layout.points).some(([id,point]) => id !== except && objectKeys(point).some(k => keys.includes(k))))
      return "目标格已被建筑或门口占用。";
    return "";
  }

  function atGrid(x,y,kind) {
    return {x:Math.round(x),y:Math.round(y),kind,...(kind === "shelf" ? {level:defaultLevel} : {}),
      dir:singleCell(kind) ? "" : brushDirection,name:"",note:""};
  }

  function put(id,p,message) {
    if (!validCoord(p.x) || !validCoord(p.y)) return status("起始格坐标需为 −160 到 160 之间的整数。",true);
    const error = placementError(p,id);
    if (error) return status(error,true);
    if (!id && Object.keys(layout.points).length >= 3000) return status("已达到 3000 个建筑和门口。",true);
    const key = id || addId();
    if (!commit({...layout,points:{...layout.points,[key]:p}},message,key)) status("已保存。");
  }

  function remove() {
    if (!active) return;
    const next = {...layout.points};
    const kind = next[active].kind;
    delete next[active];
    commit({...layout,points:next},"已删除" + kinds[kind],"");
  }

  function project(x,y) { return view.mode === "plan" ? [x,y] : [x-y,(x+y)*.4976]; }
  function screen(x,y) {
    const [u,v] = project(x,y);
    return [view.x + u*view.scale,view.y + v*view.scale];
  }
  function world(px,py) {
    const u = (px-view.x)/view.scale, v = (py-view.y)/view.scale;
    return view.mode === "plan" ? {x:u,y:v} : {x:(v/.4976+u)/2,y:(v/.4976-u)/2};
  }
  function center(x,y) {
    const [u,v] = project(x,y);
    view.autoFit = false;
    view.x = view.w/2-u*view.scale;
    view.y = view.h/2-v*view.scale;
    schedule();
  }
  function zoom(factor, px = view.w/2, py = view.h/2) {
    const old = view.scale;
    view.autoFit = false;
    view.scale = Math.max(2,Math.min(115,view.scale*factor));
    view.x = px-(px-view.x)*view.scale/old;
    view.y = py-(py-view.y)*view.scale/old;
    schedule();
  }
  function fit() {
    const coords = [...Object.keys(layout.tiles).map(k => k.split(",").map(Number)),
      ...Object.values(layout.points).map(p => [p.x,p.y])];
    const rows = (coords.length ? coords : [[0,0],[25,20]]).map(([x,y])=>project(x,y));
    const xs = rows.map(r=>r[0]), ys = rows.map(r=>r[1]);
    const left = Math.min(...xs)-1.25, right = Math.max(...xs)+1.25;
    const top = Math.min(...ys)-1, bottom = Math.max(...ys)+1;
    view.autoFit = true;
    view.scale = Math.min(view.w/(right-left),view.h/(bottom-top),52);
    view.x = view.w/2-(left+right)/2*view.scale;
    view.y = view.h/2-(top+bottom)/2*view.scale;
    schedule();
  }

  function polygon(coords) {
    ctx.beginPath();
    for (const [i,[x,y]] of coords.entries()) {
      const [px,py] = screen(x,y);
      if (i) ctx.lineTo(px,py);
      else ctx.moveTo(px,py);
    }
    ctx.closePath();
  }
  function tile(x,y) { polygon([[x-.5,y-.5],[x+.5,y-.5],[x+.5,y+.5],[x-.5,y+.5]]); }
  function drawObject(p, palette, routeCells, {selected = false, preview = false, invalid = false} = {}) {
    const cells = footprint(p);
    const [[x1,y1],[x2,y2] = [x1,y1]] = cells;
    const left = Math.min(x1,x2)-.43, right = Math.max(x1,x2)+.43;
    const top = Math.min(y1,y2)-.43, bottom = Math.max(y1,y2)+.43;
    const kind = p.kind === "shelf" && p.product ? "stocked" : p.kind;
    const edge = palette[kind+"-edge"];
    ctx.save();
    if (view.mode === "plan") {
      const [x,y] = screen(left,top);
      ctx.beginPath();
      ctx.roundRect(x,y,(right-left)*view.scale,(bottom-top)*view.scale,Math.min(5,view.scale*.16));
    } else {
      polygon([[left,top],[right,top],[right,bottom],[left,bottom]]);
    }
    ctx.fillStyle = p.bonus_axis ? "#ffcf66" : palette[kind];
    ctx.globalAlpha = preview ? .68 : 1;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = invalid ? palette.error : selected ? palette.primary : edge;
    ctx.lineWidth = (selected || invalid) ? 2.4 : 1.15;
    if (preview) ctx.setLineDash([4,3]);
    ctx.stroke();
    ctx.setLineDash([]);

    if (!preview && p.kind === "shelf" && routeCells.size) {
      const {dx,dy} = directions[p.dir];
      ctx.strokeStyle = edge;
      ctx.lineWidth = Math.max(1.2,Math.min(3,view.scale*.09));
      ctx.beginPath();
      for (const [x,y] of cells) {
        for (const sign of [-1,1]) {
          const u = sign*dy, v = -sign*dx;
          if (!routeCells.has(keyAt(x+u,y+v))) continue;
          const cx=x+.35*u, cy=y+.35*v;
          ctx.moveTo(...screen(cx-.13*dx,cy-.13*dy));
          ctx.lineTo(...screen(cx+.13*dx,cy+.13*dy));
        }
      }
      ctx.stroke();
    }
    const label = p.kind === "door" ? p.name || "门"
      : p.kind === "scenery" ? (sceneryTypes[p.scenery_type]?.icon || (p.bonus_axis ? "?" : "景")) +
          (p.bonus_axis === "x" ? (view.mode === "plan" ? "↔" : "⤡") :
           p.bonus_axis === "y" ? (view.mode === "plan" ? "↕" : "⤢") : "")
      : el("[data-show-products]").checked ? p.product || p.shelf_category || "" : "";
    if (label && (selected || p.bonus_axis || view.scale >= 12)) {
      const [cx,cy] = screen((x1+x2)/2,(y1+y2)/2);
      const chars = [...label];
      const vertical = view.mode === "plan" && x1 === x2 && y1 !== y2;
      const size = Math.max(8,Math.min(15,view.scale*.54));
      ctx.fillStyle = p.bonus_axis ? "#553000" : p.kind === "door" ? palette["door-edge"] : palette.foreground;
      ctx.font = "600 " + size + "px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      if (vertical) {
        const line = Math.min(size+1,(bottom-top)*view.scale/(chars.length+.25));
        chars.forEach((char,i) => ctx.fillText(char,cx,cy+(i-(chars.length-1)/2)*line,view.scale*.8));
      } else {
        const width = (singleCell(p.kind) ? .8 : view.mode === "plan" ? 1.75 : 1.45)*view.scale;
        ctx.fillText(label,cx,cy,width);
      }
    }
    ctx.restore();
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; draw(); });
  }

  function colors() {
    const style = getComputedStyle(root);
    const keys = ["foreground","muted","canvas","floor","building","locked","grid","route-floor",
      "route","door","door-edge","stocked","stocked-edge","shelf","shelf-edge","scenery",
      "scenery-edge","primary","error"];
    return Object.fromEntries(keys.map(key => [key,style.getPropertyValue("--"+key).trim()]));
  }

  function drawAxes(tiles, palette) {
    if (view.mode !== "plan" || !tiles.length || view.scale < 9) return;
    const [xs,ys] = [0,1].map(i => tiles.map(cell => cell[i]));
    const left = Math.min(...xs), right = Math.max(...xs);
    const top = Math.min(...ys), bottom = Math.max(...ys);
    const stride = view.scale < 18 ? 2 : 1;
    ctx.fillStyle = palette.muted;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let x = left; x <= right; x += stride)
      ctx.fillText(x,...screen(x,top-.8));
    for (let y = top; y <= bottom; y += stride)
      ctx.fillText(y,...screen(left-.82,y));
  }

  function drawRoute(path, palette) {
    ctx.save();
    ctx.fillStyle = palette["route-floor"];
    for (const [x,y] of path) {
      tile(x,y);
      ctx.fill();
    }
    ctx.strokeStyle = palette.route;
    ctx.lineWidth = Math.max(1.7,Math.min(4,view.scale*.14));
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(...screen(...path[0]));
    for (const cell of path.slice(1)) ctx.lineTo(...screen(...cell));
    ctx.stroke();
    ctx.fillStyle = palette.route;
    const size = Math.max(3,Math.min(7,view.scale*.24));
    for (let i = 2; i < path.length-2; i += 4) {
      const [ax,ay] = screen(...path[i]), [bx,by] = screen(...path[i+1]);
      const x=(ax+bx)/2,y=(ay+by)/2;
      const length=Math.hypot(bx-ax,by-ay), dx=(bx-ax)/length, dy=(by-ay)/length;
      ctx.beginPath();
      ctx.moveTo(x+size*dx,y+size*dy);
      ctx.lineTo(x-size*(dx+.65*dy),y-size*(dy-.65*dx));
      ctx.lineTo(x-size*(dx-.65*dy),y-size*(dy+.65*dx));
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  function draw() {
    if (!view.w) return;
    ctx.setTransform(view.dpr,0,0,view.dpr,0,0);
    const palette = colors();
    ctx.fillStyle = palette.canvas;
    ctx.fillRect(0,0,view.w,view.h);
    const current = gesture?.draft || layout;
    const coords = [];
    ctx.lineWidth = .65;
    ctx.strokeStyle = palette.grid;
    for (const [key,value] of Object.entries(current.tiles)) {
      const [x,y] = key.split(",").map(Number);
      coords.push([x,y]);
      const [sx,sy] = screen(x,y);
      if (sx < -view.scale || sx > view.w+view.scale || sy < -view.scale || sy > view.h+view.scale) continue;
      tile(x,y);
      ctx.fillStyle = {f:palette.floor,b:palette.building,l:palette.locked}[value];
      ctx.fill();
      ctx.stroke();
    }
    drawAxes(coords,palette);
    if (seed.upstairs && view.scale >= 12) {
      ctx.save();
      ctx.font = "600 " + Math.min(15,view.scale*.55) + "px system-ui,sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = palette.foreground;
      for (const [x,y,name] of [[1.5,2.5,"下楼"],[15.5,2.5,"下楼"],[12,1.5,"柜台"]]) {
        if (current.tiles[keyAt(Math.floor(x),Math.floor(y))] === "b")
          ctx.fillText(name,...screen(x,y),1.6*view.scale);
      }
      ctx.restore();
    }

    const routeInfo = el("[data-route-info]");
    const path = routeDraft || layout.route || [];
    const showing = routeDraft !== null || el("[data-show-route]").checked;
    const context = showing && (path.length || routeDraft !== null) ? routeContext(current) : null;
    const stale = routeDraft === null && context && routeError(path,context);
    routeInfo.textContent = !showing ? "" : stale ? "需重画" : path.length ? path.length + " 格" : "未设置";
    routeInfo.classList.toggle("text-destructive",Boolean(stale));
    const routeCells = new Set();
    if (showing && !stale && path.length) {
      for (const cell of path) routeCells.add(keyAt(...cell));
      drawRoute(path,palette);
    }
    if (routeDraft !== null && context?.ends.length === 2) {
      const [start,end] = context.ends;
      for (const [cell,color] of [[start,palette["stocked-edge"]],[end,palette.error]]) {
        ctx.beginPath();
        ctx.arc(...screen(...cell),5,0,2*Math.PI);
        ctx.fillStyle = color;
        ctx.fill();
      }
    }
    for (const [id,p] of Object.entries(current.points)) {
      const drag = gesture?.id === id && gesture.moved ? gesture.target : null;
      const shown = drag ? {...p,...drag} : p;
      const [x,y] = screen(shown.x,shown.y);
      const margin = view.scale*2;
      if (x < -margin || x > view.w+margin || y < -margin || y > view.h+margin) continue;
      drawObject(shown,palette,routeCells,{selected:id===active,invalid:Boolean(drag && placementError(shown,id))});
    }
    if (hover && own(kinds,tool) && !gesture) {
      const p = atGrid(hover.x,hover.y,tool);
      drawObject(p,palette,routeCells,{preview:true,invalid:Boolean(placementError(p))});
    } else if (hover && (own(materials,tool) || tool.startsWith("erase-"))) {
      tile(Math.round(hover.x),Math.round(hover.y));
      ctx.strokeStyle = palette.primary;
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }
  }

  function pointAt(x,y, source = layout) {
    const w = world(x,y), key = keyAt(Math.round(w.x),Math.round(w.y));
    return Object.entries(source.points).find(([,p]) => objectKeys(p).includes(key))?.[0] || "";
  }

  function local(event) {
    const r = canvas.getBoundingClientRect();
    return [event.clientX-r.left,event.clientY-r.top];
  }

  function paintSpan(from,to) {
    const stroke = gesture;
    const steps = Math.max(1,Math.ceil(Math.hypot(to[0]-from[0],to[1]-from[1])/Math.max(2,view.scale*.3)));
    for (let i=0;i<=steps;i++) {
      const t = i/steps, px = from[0]+(to[0]-from[0])*t, py = from[1]+(to[1]-from[1])*t;
      if (stroke.layer === "point") {
        const id = pointAt(px,py,layout);
        if (id) delete stroke.draft.points[id];
      } else {
        const coord = world(px,py), x = Math.round(coord.x), y = Math.round(coord.y);
        if (!validCoord(x) || !validCoord(y)) continue;
        const key = keyAt(x,y);
        if (stroke.material) {
          if (stroke.size >= 14000 && !own(stroke.draft.tiles,key)) continue;
          if (!own(stroke.draft.tiles,key)) stroke.size++;
          stroke.draft.tiles[key] = stroke.material;
        } else if (stroke.occupiedCells.has(key)) stroke.blocked = true;
        else delete stroke.draft.tiles[key];
      }
    }
    schedule();
  }

  canvas.addEventListener("pointerdown",event => {
    if (gesture || (event.button !== 0 && event.button !== 1 && event.button !== 2)) return;
    const [px,py] = local(event);
    const pan = event.button !== 0 || event.shiftKey || tool === "pan";
    canvas.focus({preventScroll:true});
    gesture = {pointer:event.pointerId,px,py,startX:view.x,startY:view.y,last:[px,py],mode:pan ? "pan" : tool};
    if (!pan && tool === "select") {
      gesture.id = pointAt(px,py);
      select(gesture.id);
      if (gesture.id) gesture.anchor = world(px,py);
    }
    if (!pan && (own(materials,tool) || tool.startsWith("erase-"))) {
      gesture.layer = tool === "erase-point" ? "point" : "floor";
      gesture.material = materials[tool] || "";
      gesture.draft = {...layout,tiles:{...layout.tiles},points:{...layout.points}};
      gesture.size = Object.keys(layout.tiles).length;
      gesture.occupiedCells = new Set(Object.values(layout.points).flatMap(objectKeys));
      paintSpan([px,py],[px,py]);
    }
    canvas.setPointerCapture(event.pointerId);
    event.preventDefault();
  });

  canvas.addEventListener("pointermove",event => {
    const [px,py] = local(event);
    hover = world(px,py);
    if (!gesture || event.pointerId !== gesture.pointer) return schedule();
    const dx = px-gesture.px, dy = py-gesture.py;
    if (Math.hypot(dx,dy) > 4) gesture.moved = true;
    if (gesture.draft) {
      paintSpan(gesture.last,[px,py]);
      gesture.last = [px,py];
    } else if (gesture.moved && (gesture.mode === "pan" || (gesture.mode === "select" && !gesture.id))) {
      view.autoFit = false;
      view.x = gesture.startX+dx;
      view.y = gesture.startY+dy;
      canvas.style.cursor = "grabbing";
    } else if (gesture.id && gesture.moved) {
      const p = layout.points[gesture.id];
      if (p) gesture.target = {x:Math.round(p.x+hover.x-gesture.anchor.x),y:Math.round(p.y+hover.y-gesture.anchor.y)};
    }
    schedule();
  });

  canvas.addEventListener("pointerup",event => {
    if (gesture?.pointer !== event.pointerId) return;
    const ended = gesture;
    gesture = null;
    if (ended.draft) {
      const message = {f:"已铺设正常地板",b:"已标注固定建筑",l:"已标注未解锁固定建筑"}[ended.material] || "已擦除";
      const changed = commit(ended.draft,ended.blocked ? message + "，保留了被占用的格子" : message);
      if (!changed && ended.blocked) status("请先删除建筑或门口，再擦除其占用的格子。",true);
    }
    else if (ended.id && ended.moved && ended.target && layout.points[ended.id])
      put(ended.id,{...layout.points[ended.id],...ended.target},"已移动" + kinds[layout.points[ended.id].kind]);
    else if (ended.mode === "route" && !ended.moved) {
      const {x,y} = world(...local(event));
      editRouteCell([Math.round(x),Math.round(y)]);
    }
    else if (own(kinds,ended.mode) && !ended.moved) {
      const {x,y} = world(...local(event));
      const p = atGrid(x,y,ended.mode);
      put("",p,"已添加" + kinds[p.kind]);
    }
    updateTools();
  });
  function cancelGesture(event) {
    if (gesture?.pointer !== event.pointerId) return;
    gesture = null;
    updateTools();
  }
  canvas.addEventListener("pointercancel",cancelGesture);
  canvas.addEventListener("lostpointercapture",cancelGesture);
  canvas.addEventListener("pointerleave",() => { hover = null; schedule(); });
  canvas.addEventListener("contextmenu",event=>event.preventDefault());
  canvas.addEventListener("wheel",event => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    if (!gesture) zoom(Math.exp(-Math.max(-180,Math.min(180,event.deltaY))*.0025),...local(event));
  },{passive:false});

  list.addEventListener("change",() => select(list.value));
  el("[data-show-products]").addEventListener("change",schedule);
  el("[data-show-route]").addEventListener("change",schedule);
  function pointDraft() {
    const {x,y,kind,note} = layout.points[active];
    const point = {x,y,kind,note,dir:singleCell(kind) ? "" : fields.dir.value,
      name:fields.name.value.trim()};
    if (kind === "scenery") {
      const type = fields.scenery_type.value;
      if (type && type !== "legacy") point.scenery_type = type;
      if (type === "legacy" || sceneryTypes[type]?.category) point.bonus_axis = fields.bonus_axis.value;
      if (isBench(point)) point.dir = point.bonus_axis+"p";
    }
    if (kind === "shelf" && fields.product.value) point.product = fields.product.value;
    else if (kind === "shelf" && fields.shelf_category.value) point.shelf_category = fields.shelf_category.value;
    if (kind === "shelf") point.level = levelOf(layout.points[active] || {});
    return point;
  }
  let editTimer;
  function savePoint() {
    clearTimeout(editTimer);
    editTimer = null;
    if (!editing || form.hidden || !active) return;
    const point = pointDraft();
    const current = layout.points[active];
    if (current && ["x","y","kind","dir","name","note","product","shelf_category","bonus_axis","scenery_type"]
        .every(key => point[key] === current[key])) return;
    put(active,point,"已更新" + kinds[point.kind]);
  }
  function queueEdit(event) {
    if (event.isComposing || event.target.tagName !== "INPUT") return;
    clearTimeout(editTimer);
    editTimer = setTimeout(savePoint,350);
  }
  form.addEventListener("compositionstart",() => {
    clearTimeout(editTimer);
    editTimer = null;
  });
  form.addEventListener("compositionend",queueEdit);
  form.addEventListener("input",queueEdit);
  form.addEventListener("change",event => {
    if (event.target === fields.shelf_category) fields.product.value = "";
    if (event.target === fields.product && fields.product.value)
      fields.shelf_category.value = shelfCategory({product:fields.product.value});
    updateProductField();
    savePoint();
  },true);
  form.addEventListener("focusout",event => {
    if (event.target.tagName === "INPUT") savePoint();
  });
  form.addEventListener("submit",event => {
    event.preventDefault();
    savePoint();
  });
  function flushEdit() {
    if (editTimer) savePoint();
  }
  window.addEventListener("pagehide",flushEdit);
  document.addEventListener("visibilitychange",flushEdit);

  function setEditing(enabled) {
    editing = enabled;
    action("edit-layout").setAttribute("aria-pressed",String(enabled));
    action("edit-layout").textContent = enabled ? "完成编辑" : "编辑布局";
    el(".yz-tools").hidden = !enabled;
    el("[data-editor]").hidden = !enabled;
    tool = enabled ? (routeDraft === null ? "select" : "route") : "pan";
    updateTools();
  }
  root.flushMapEdits = flushEdit;

  root.addEventListener("click",event => {
    const button = event.target.closest("button");
    if (!button || gesture) return;
    flushEdit();
    if (button === action("edit-layout")) { setEditing(!editing); return; }
    if (button.dataset.tool) { tool = button.dataset.tool; updateTools(); return; }
    if (button.dataset.direction) { brushDirection = button.dataset.direction; updateTools(); return; }
    if (button.dataset.view) {
      if (view.mode !== button.dataset.view) {
        view.mode = button.dataset.view;
        updateTools();
        fit();
      }
      return;
    }
    switch (button.dataset.action) {
      case "edit-route":
        if (routeDraft === null) {
          routeDraft = [...(layout.route || [])];
          const context = routeContext(layout);
          if (routeError(routeDraft,context)) {
            const blocked = routeDraft.findIndex(p => !context.walkable(p));
            const keep = context.ends.length===2 && sameCell(routeDraft[0],context.ends[0]) && blocked>0 ? blocked : 0;
            routeDraft = routeDraft.slice(0,keep);
            status(keep ? "原路线第 "+(keep+1)+" 格被占用，请从第 "+keep+" 格继续画到出口。" :
              "原路线与出入口不符，请从入口重画。",true);
          }
        }
        tool = "route";
        el("[data-show-route]").checked = true;
        updateTools();
        break;
      case "clear-route": routeDraft = []; tool = "route"; persistRoute(); updateTools(); break;
      case "undo-route": routeDraft?.pop(); persistRoute(); updateTools(); break;
      case "cancel-route": rememberRoute(null); routeDraft = null; tool = "select"; updateTools(); break;
      case "delete-route":
        rememberRoute(null);
        routeDraft = null;
        tool = "select";
        if (!commit({...layout,route:[]},"已清空路线")) updateTools();
        break;
      case "in": zoom(1.25); break;
      case "out": zoom(.8); break;
      case "fit": fit(); break;
      case "undo": restore(past,future,"已撤销"); break;
      case "redo": restore(future,past,"已重做"); break;
      case "locate": {
        const p=layout.points[active];
        if (p) {
          const d=directions[p.dir] || {dx:0,dy:0};
          view.scale=Math.max(view.scale,21);
          center(p.x+d.dx/2,p.y+d.dy/2);
        }
        break;
      }
      case "delete": remove();break;
      case "retry": sendLayout(); break;
    }
  });

  root.addEventListener("keydown",event => {
    if (!editing || event.target.closest("input,textarea,select") || gesture) return;
    if ((event.ctrlKey || event.metaKey) && ["z","y"].includes(event.key.toLowerCase())) {
      event.preventDefault();
      if (event.shiftKey || event.key.toLowerCase()==="y") restore(future,past,"已重做");
      else restore(past,future,"已撤销");
    } else if (event.key === "Delete") { event.preventDefault(); remove(); }
    else if (event.key.toLowerCase() === "r" && !event.ctrlKey && !event.metaKey && (tool === "shelf" || tool === "door")) {
      const order = ["xp","yp","xn","yn"];
      brushDirection = order[(order.indexOf(brushDirection)+1)%order.length];
      updateTools();
    } else if (event.key === "Escape") {
      setEditing(false);
    }
  });

  for (const id of Object.keys(directions)) fields.dir.append(new Option("",id));
  restoreDraft();
  action("edit-layout").disabled = !seed.callbackId;
  setEditing(false);
  update();
  if (routeDraft===null && layout.route?.length && routeError(layout.route,routeContext(layout))) {
    status("原路线已无法通行，脚本暂不使用。点击编辑路线可从断点续画。",true);
  }
  function resizeCanvas() {
    const r=canvas.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const oldW=view.w,oldH=view.h;
    view.w=r.width;view.h=r.height;view.dpr=Math.min(3,devicePixelRatio || 1);
    canvas.width=Math.round(view.w*view.dpr);canvas.height=Math.round(view.h*view.dpr);
    if (view.autoFit) fit();
    else {view.x+=(view.w-oldW)/2;view.y+=(view.h-oldH)/2;schedule();}
  }
  const observer = new ResizeObserver(resizeCanvas);
  observer.observe(canvas);
  const dark = matchMedia("(prefers-color-scheme: dark)");
  dark.addEventListener("change",schedule);
  const mounted = new MutationObserver(() => {
    if (root.isConnected) return;
    flushEdit();
    window.removeEventListener("pagehide",flushEdit);
    document.removeEventListener("visibilitychange",flushEdit);
    observer.disconnect();
    dark.removeEventListener("change",schedule);
    clearTimeout(saveTimer);
    cancelAnimationFrame(frame);
    mounted.disconnect();
  });
  mounted.observe(document.getElementById("pywebio-scope-content") || root.parentElement,
    {childList:true,subtree:true});
  resizeCanvas();
})();
