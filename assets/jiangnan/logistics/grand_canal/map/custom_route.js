/* Display the route and current position from the existing configuration UI. */
(() => {
  'use strict';
  const root = typeof mapRoot === 'undefined' ? document : mapRoot;
  const svg = root.getElementById('map');
  if (!svg) return;
  const ns = 'http://www.w3.org/2000/svg', points = new Map(), edges = new Set(), positions = new Map();
  const key = (x, y) => `${Number(x).toFixed(1)},${Number(y).toFixed(1)}`;
  svg.querySelectorAll('#points .label').forEach(label => {
    const id = label.textContent.match(/P\d+/)?.[0];
    const node = label.parentElement.querySelector('circle.node');
    if (!id || !node) return;
    const p = {x:Number(node.getAttribute('cx')), y:Number(node.getAttribute('cy'))};
    points.set(id, p); positions.set(key(p.x, p.y), id);
  });
  svg.querySelectorAll('#routes line').forEach(line => {
    const a = positions.get(key(line.getAttribute('x1'), line.getAttribute('y1')));
    const b = positions.get(key(line.getAttribute('x2'), line.getAttribute('y2')));
    if (a && b) { edges.add(`${a}:${b}`); edges.add(`${b}:${a}`); }
  });
  function element(name, attrs, parent) {
    const e = document.createElementNS(ns, name);
    Object.entries(attrs).forEach(([k,v]) => e.setAttribute(k,v)); parent.append(e); return e;
  }
  const layer = element('g', {id:'custom-route-overlay', 'pointer-events':'none'}, svg);
  const pointLayer = svg.querySelector('#points');
  if (pointLayer) pointLayer.before(layer);
  const path = element('path', {id:'custom-route-path', fill:'none', stroke:'#d886ff', 'stroke-width':5, opacity:.9, 'vector-effect':'non-scaling-stroke'}, layer);
  const current = element('g', {id:'canal-current-point', display:'none', 'pointer-events':'none'}, svg);
  const halo = element('circle', {fill:'#ff9f1a', 'fill-opacity':.25, stroke:'#ffb347', 'stroke-width':3, 'vector-effect':'non-scaling-stroke'}, current);
  const label = element('text', {fill:'#fff', stroke:'#101419', 'stroke-width':3, 'paint-order':'stroke', 'font-weight':'bold', 'vector-effect':'non-scaling-stroke'}, current);
  const locate = root.getElementById('zlocate');
  const routeInput = root.getElementById('canal-route-input');
  const routeTools = root.getElementById('canal-route-tools');
  const routeStatus = root.getElementById('canal-route-status');
  const routeIds = text => text.trim().toUpperCase().split(/\s*[-－—]\s*/);
  const linked = (from,to) => edges.has(`${from}:${to}`);
  let state = {route:'', point:''}, lastRoute = null;
  function resizeMarker() {
    const p = points.get(state.point.trim().toUpperCase());
    if (!p) return;
    const scale = svg.viewBox.baseVal.width / (svg.getBoundingClientRect().width || 1000);
    halo.setAttribute('cx',p.x); halo.setAttribute('cy',p.y); halo.setAttribute('r',11*scale);
    label.setAttribute('x',p.x+16*scale); label.setAttribute('y',p.y-14*scale);
    label.setAttribute('font-size',14*scale);
  }
  function update(next) {
    state = {route:String(next.route || ''), point:String(next.point || '')};
    if (state.route !== lastRoute) {
      lastRoute = state.route;
      const route = routeIds(state.route);
      const valid = route.length >= 2 && route.every((id,i) => points.has(id) && (!i || linked(route[i-1],id)));
      path.setAttribute('d',valid ? route.map((id,i) => {const p=points.get(id); return `${i?'L':'M'}${p.x},${p.y}`;}).join('') : '');
      if (routeTools.hidden) routeInput.value = state.route;
    }
    const id = state.point.trim().toUpperCase();
    current.setAttribute('display',points.has(id) ? '' : 'none');
    locate.disabled = !points.has(id);
    label.textContent = `当前位置 ${id}`;
    resizeMarker();
  }
  locate.onclick = () => {
    const point = points.get(state.point.trim().toUpperCase());
    if (point) svg.dispatchEvent(new CustomEvent('canal-focus',{detail:point}));
  };
  const viewObserver = new MutationObserver(resizeMarker);
  viewObserver.observe(svg, {attributes:true, attributeFilter:['viewBox']});
  const sizeObserver = new ResizeObserver(resizeMarker);
  sizeObserver.observe(svg);
  if (root !== document) {
    const prefix = 'JiangnanYangzhouGrandCanal_yangzhou_grand_canal_';
    const editorScope = document.getElementById('pywebio-scope-arg_contianer-textarea-'+prefix+'CustomRoute');
    const editor = editorScope?.querySelector('.CodeMirror')?.CodeMirror;
    const field = editorScope?.querySelector('textarea');
    const edit = root.getElementById('canal-edit-route');
    const save = mapHost.saveCanalRoute || (editor || field ? text => {
      if (editor) editor.setValue(text);
      else {
        field.value = text;
        field.dispatchEvent(new Event('input',{bubbles:true}));
        field.dispatchEvent(new Event('change',{bubbles:true}));
      }
      return true;
    } : null);
    if (save) {
      let inputTimer;
      function flushRoute() {
        clearTimeout(inputTimer);
        const raw = routeInput.value.trim();
        const route = raw ? routeIds(raw) : [];
        let error = '';
        if (route.length) {
          if (new Set(route).size < 3 || route.some(id => !points.has(id))) error = '请输入至少三个有效点位。';
          else if (route[0] !== route[route.length - 1]) error = '路线首尾须是同一个点位。';
          else {
            const gap = route.findIndex((id,i) => i > 0 && !linked(route[i-1],id));
            if (gap > 0) error = `${route[gap-1]} 与 ${route[gap]} 不相邻。`;
          }
        }
        routeInput.setAttribute('aria-invalid',String(Boolean(error)));
        if (error) {
          routeStatus.textContent = error + ' 已保留上次路线。';
          return false;
        }
        const next = route.join('-');
        if (next === state.route || (!next && !state.route.trim())) {
          routeStatus.textContent = '';
          return true;
        }
        if (!save(next)) {
          routeStatus.textContent = '无法保存，请重试。';
          return false;
        }
        update({...state,route:next});
        routeStatus.textContent = next ? '路线已更新' : '已清除自定义路线';
        return true;
      }
      edit.hidden = false;
      edit.onclick = () => {
        if (!routeTools.hidden && !flushRoute()) return;
        routeTools.hidden = !routeTools.hidden;
        edit.setAttribute('aria-pressed',String(!routeTools.hidden));
        edit.textContent = routeTools.hidden ? '编辑路线' : '完成编辑';
        if (!routeTools.hidden) routeInput.focus();
      };
      routeInput.addEventListener('input',() => {
        clearTimeout(inputTimer);
        if (routeInput.value.trim()) inputTimer = setTimeout(flushRoute,420);
      });
      routeInput.addEventListener('change',flushRoute);
      routeInput.addEventListener('keydown',event => {
        if (event.key === 'Enter') edit.click();
        if (event.key === 'Escape') {
          routeInput.value = state.route;
          edit.click();
        }
      });
      mapHost.flushCanalRoute = () => routeTools.hidden || flushRoute();
      mapSignal.addEventListener('abort',() => clearTimeout(inputTimer),{once:true});
    }
    const onRoute = () => update({...state,route:editor.getValue()});
    editor?.on('change',onRoute);
    const onEdit = event => {
      if (event.target.name === prefix+'CustomRoute') update({...state,route:event.target.value});
      if (event.target.name === prefix+'LastPoint') update({...state,point:event.target.value});
    };
    document.addEventListener('input',onEdit,{signal:mapSignal});
    document.addEventListener('change',onEdit,{signal:mapSignal});
    mapHost.updateCanalMap = update;
    mapSignal.addEventListener('abort', () => {
      editor?.off('change',onRoute);
      viewObserver.disconnect();
      sizeObserver.disconnect();
    },{once:true});
    update(seed);
    return;
  }
  window.addEventListener('message',event => {
    if (event.source === window.parent && event.origin === location.origin && event.data?.type === 'canal-map-state') update(event.data);
  });
  const params = new URLSearchParams(location.search);
  update({route:params.get('route'), point:params.get('point')});
  // Read the existing fields directly so edits are reflected without reopening the page.
  if (window.parent !== window) {
    try {
      const doc = window.parent.document;
      const prefix = 'JiangnanYangzhouGrandCanal_yangzhou_grand_canal_';
      const readFields = () => {
        const route = doc.querySelector(`[name="${prefix}CustomRoute"]`);
        const point = doc.querySelector(`[name="${prefix}LastPoint"]`);
        update({route:route ? route.value : state.route, point:point ? point.value : state.point});
      };
      const onEdit = event => {
        if ([prefix+'CustomRoute',prefix+'LastPoint'].includes(event.target.name)) readFields();
      };
      doc.addEventListener('input',onEdit); doc.addEventListener('change',onEdit);
      window.addEventListener('pagehide',() => {doc.removeEventListener('input',onEdit); doc.removeEventListener('change',onEdit);}, {once:true});
      readFields();
    } catch (_) { /* URL state remains available when opened outside the same-origin UI. */ }
  }
})();
