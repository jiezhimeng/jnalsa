(() => {
  const root = document.getElementById(uid);
  let entries = new Map(Object.entries(people));
  const banned = new Set(blocked);
  let active = entries.keys().next().value;
  let saving = false, pending = false;
  const make = (tag, cls, text = '') => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  };
  const button = (text, cls, action) => {
    const el = make('button', cls, text);
    el.type = 'button';
    el.onclick = action;
    return el;
  };
  const left = make('section', 're-left'), right = make('section', 're-right');
  const title = make('strong', ''), status = make('span', 're-note');
  status.setAttribute('role', 'status');
  const head = make('div', 're-row');
  const retry = button('重试', 're-link', save);
  retry.hidden = true;
  head.append(title, status, retry);
  const form = make('form', 're-row');
  const input = make('input', 'jn-field');
  input.placeholder = '输入人物姓名';
  input.maxLength = 32;
  const add = make('button', 're-add', '＋ 添加人物');
  form.append(input, add);
  const list = make('div', 're-list');
  left.append(head, form, list);
  const target = make('strong', '');
  const search = make('input', 'jn-field');
  search.type = 'search';
  search.placeholder = '搜索设施、产物或功能';
  const options = make('div', 're-row');
  options.append(search);
  const library = make('div', 're-library');
  right.append(target, options, library);
  root.append(left, right);

  function save() {
    retry.hidden = true;
    status.textContent = '保存中…';
    if (saving) { pending = true; return; }
    saving = true;
    WebIO.pushData({people: Object.fromEntries(entries), blocked: [...banned]}, callback_id);
  }
  root.finishSave = error => {
    saving = false;
    status.textContent = error || '已保存';
    retry.hidden = !error;
    if (pending) {
      pending = false;
      if (!error) save();
    }
  };
  function changed() {
    render();
    save();
  }
  form.onsubmit = e => {
    e.preventDefault();
    const name = input.value.trim().replaceAll('麥', '麦').replaceAll('滿', '满');
    if (!/^[\u4e00-\u9fffA-Za-z0-9]{2,32}$/.test(name)) {
      input.setCustomValidity('请输入 2 至 32 个汉字、字母或数字');
      input.reportValidity();
      return;
    }
    input.value = '';
    active = name;
    if (entries.has(name)) render();
    else {
      entries = new Map([[name, []], ...entries]);
      changed();
    }
    list.querySelector('.re-active')?.scrollIntoView({block: 'nearest'});
  };
  input.oninput = () => input.setCustomValidity('');
  function grant(name, id) {
    if (banned.has(name)) return;
    if (!entries.has(name) || !Object.prototype.hasOwnProperty.call(labels, id)) return;
    const items = entries.get(name);
    active = name;
    if (items.includes(id)) return render();
    items.push(id);
    changed();
  }
  function render() {
    title.textContent = '人物名单 · ' + entries.size;
    list.replaceChildren();
    if (!entries.size) list.append(make('p', 're-note', '添加第一位人物，再选择准许的设施或功能。'));
    for (const [name, items] of entries) {
      const card = make('article', 're-card' + (name === active ? ' re-active' : ''));
      const row = make('div', 're-row');
      const select = () => { active = name; render(); };
      row.append(button(name, 're-name', select));
      const disabled = banned.has(name);
      card.classList.toggle('re-banned', disabled);
      const veto = make('label', 're-veto');
      const check = make('input', '');
      check.type = 'checkbox';
      check.checked = disabled;
      check.onchange = () => {
        if (check.checked) banned.add(name);
        else banned.delete(name);
        active = name;
        changed();
      };
      veto.append(check, '禁止使用');
      row.append(veto);
      row.append(button('移除', 're-remove', () => {
        if (!confirm('移除' + name + '的全部限制，恢复正常派工？')) return;
        entries.delete(name);
        banned.delete(name);
        if (active === name) active = entries.keys().next().value;
        changed();
      }));
      card.append(row);
      card.onclick = e => { if (!e.target.closest('button,label')) select(); };
      if (disabled) card.append(make('div', 're-warning', '所有城市、所有任务均禁用。解除后恢复原规则。'));
      if (items.length) {
        const line = make('div', 're-tags');
        for (const item of items) {
          const chip = button(labels[item] + (products[item] ? ' · 全部产物' : '') + ' ×', 're-chip', () => {
            items.splice(items.indexOf(item), 1);
            changed();
          });
          chip.title = '取消准许 · ' + labels[item];
          chip.disabled = disabled;
          line.append(chip);
        }
        card.append(line);
      }
      if (!disabled && !items.length)
        card.append(make('div', 're-drop', '暂未准许任何项目 · 拖到这里添加'));
      card.ondragover = e => {
        if (disabled) return;
        if (!e.dataTransfer.types.includes('application/x-jn-resident')) return;
        e.preventDefault();
        card.classList.add('re-over');
      };
      card.ondragleave = e => { if (!card.contains(e.relatedTarget)) card.classList.remove('re-over'); };
      card.ondrop = e => {
        e.preventDefault();
        card.classList.remove('re-over');
        grant(name, e.dataTransfer.getData('application/x-jn-resident'));
      };
      list.append(card);
    }
    drawLibrary();
  }
  function drawLibrary() {
    target.textContent = active ? '优先使用 · ' + active + (banned.has(active) ? '（已禁用）' : '') : '设施与功能';
    library.replaceChildren();
    const match = id => labels[id].includes(search.value.trim());
    const selected = entries.get(active) || [];
    const group = (label, ids, facility) => {
      const visible = ids.filter(match);
      if (!visible.length) return;
      const row = make('div', 're-row');
      row.append(make('span', 're-note', label));
      const box = make('div', 're-items');
      for (const id of visible) {
        const on = selected.includes(id);
        const caption = !facility ? labels[id] : id === facility ? '全部产物' : id.split('/')[1];
        const tile = button((on ? '✓ ' : '') + caption, on ? 're-on' : '', () => grant(active, id));
        tile.title = labels[id];
        tile.draggable = true;
        tile.disabled = !active;
        if (banned.has(active)) tile.title = '该人物已禁止使用，可拖到其他人物卡';
        tile.ondragstart = e => {
          e.dataTransfer.effectAllowed = 'copy';
          e.dataTransfer.setData('application/x-jn-resident', id);
          e.dataTransfer.setData('text/plain', labels[id]);
        };
        box.append(tile);
      }
      if (facility) {
        const line = make('div', 're-products');
        line.append(make('span', 're-facility', label), box);
        library.append(line);
      } else library.append(row, box);
    };
    group('功能', catalog);
    group('批量设置', ['production']);
    if (Object.keys(products).some(id => products[id].some(match))) {
      library.append(make('span', 're-note', '多产物设施 · 指定产物优先于整座设施'));
      for (const [id, items] of Object.entries(products)) group(labels[id], [id, ...items], id);
    }
    group('单产物设施', facilities.filter(id => !products[id]));
    if (!library.children.length) library.append(make('span', 're-note', '无匹配项目'));
  }
  search.oninput = () => { drawLibrary(); library.scrollTop = 0; };
  render();
})();
