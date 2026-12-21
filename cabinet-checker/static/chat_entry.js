/* Chat entry is independent of search, legacy sync fields and the unsaved board draft. */
const chatEntry = (() => {
  const input = $('chatText'), preview = $('chatPreview');
  let scope = '', draft = null, timer, requestId = 0;
  let rows = [], reviews = [], warnings = [], groups = [], receipt = null;
  const context = () => ({store: STORE, type: $('syncTarget').value});
  const key = () => JSON.stringify(context());
  const localOrder = id => D.orders.find(o => o.id === id);
  const eligible = r => r.checked && r.progress.trim() && r.progress.trim() !== r.before.progress;

  async function post(action, body) {
    const response = await api('/board/api/admin/chat/' + action, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({...context(), ...body})
    });
    if (!response.ok) throw new Error(response.error === 'NO_AUTH' ? '请重新登录管理端' : response.error);
    return response;
  }

  function showReceipt() {
    $('chatReceipt').hidden = !receipt || receipt.scope !== key();
    if (receipt) $('chatResult').textContent = `已保存 ${receipt.changed.length} 单 · 本页可撤销最近一次更新`;
  }

  function syncScope() {
    if (scope === key() && draft === D) return;
    scope = key();
    draft = D;
    const store = D.stores.find(s => s.code === STORE);
    $('chatScope').textContent = (store?.name || STORE) + ' · ' + (context().type === 'owner' ? '业主订单' : '补单清单');
    showReceipt();
    schedule();
  }

  function schedule() {
    const version = ++requestId;
    clearTimeout(timer);
    rows = []; reviews = []; warnings = []; groups = [];
    $('chatActions').hidden = true;
    $('chatApply').disabled = true;
    $('chatRetry').hidden = true;
    $('chatMessage').textContent = '';
    $('chatCount').textContent = '按地址预览';
    const text = input.value;
    input.style.height = 'auto';
    if (text && input.clientHeight) input.style.height = Math.min(390, input.scrollHeight + 3) + 'px';
    if (!text.trim()) {
      preview.innerHTML = '<div class="chat-empty">粘贴后自动按完整地址分组，可逐单修改状态</div>';
      return;
    }
    preview.innerHTML = '<div class="chat-empty">正在核对订单…</div>';
    timer = setTimeout(async () => {
      try {
        const result = await post('preview', {text});
        if (version !== requestId) return;
        warnings = result.warnings;
        for (const item of result.rows) {
          if (item.issue) reviews.push(item);
          else addOrder(item.options[0], item.progress);
        }
        draw();
      } catch (e) {
        if (version !== requestId) return;
        preview.textContent = '识别失败，原文已保留';
        $('chatMessage').textContent = e.message;
        $('chatRetry').hidden = false;
      }
    }, 280);
  }

  function addOrder(before, progress) {
    const previous = rows.find(r => r.before.id === before.id);
    if (!previous) {
      rows.push({before, progress, checked: !!progress && progress !== before.progress, conflict: []});
    } else if (progress && progress !== previous.progress) {
      if (previous.progress || previous.conflict.length) {
        previous.conflict = [...new Set([...previous.conflict, previous.progress, progress].filter(Boolean))];
        previous.progress = '';
        previous.checked = false;
      } else {
        previous.progress = progress;
        previous.checked = progress !== before.progress;
      }
    }
  }

  function draw() {
    const map = new Map(), issues = [];
    warnings.forEach(w => issues.push(`第 ${w.line} 行 · ${esc(w.issue)}<br>${esc(w.raw)}`));
    reviews.forEach((r, i) => {
      const choices = r.options.map((o, j) => {
        const label = [o.address || '未填地址', o.customer, o.cabinet, o.seq, o.progress].filter(Boolean).join(' · ');
        return `<option value="${j}">${esc(label)}（${esc(o.id)}）</option>`;
      }).join('');
      issues.push(`<strong>第 ${r.line} 行 · ${esc(r.issue)}</strong>　${esc(r.raw)}
        <select aria-label="选择已有订单" data-pick="${i}"><option value="">选择已有订单，仅改状态</option>${choices}</select>`);
    });
    rows.forEach((r,i) => {
      const o = r.before;
      if (r.conflict.length) {
        issues.push(`<strong>${esc(o.order_no)} · 同单状态冲突</strong>　${esc(o.address)} ${esc(o.customer)}
          <select aria-label="选择状态" data-conflict="${i}"><option value="">请选择保留的状态</option>
          ${r.conflict.map((s,k) => `<option value="${k}">${esc(s)}</option>`).join('')}</select>`);
        return;
      }
      const address = o.address.normalize('NFKC').replace(/\s/g,'').toLowerCase() || 'id:' + o.id;
      if (!map.has(address)) map.set(address, []);
      map.get(address).push(i);
    });
    groups = [...map.values()];
    const cards = groups.map((indices, g) => {
      const addr = rows[indices[0]].before.address || '未填地址';
      return `<section class="chat-group">
        <header><label><input type="checkbox" data-group="${g}">${esc(addr)}</label><span>${indices.length} 单</span></header>
        ${indices.map(i => {
          const r = rows[i], o = r.before;
          return `<div class="chat-row">
            <label><input type="checkbox" data-row="${i}">${esc(o.order_no)}
              <small>${esc(o.customer || '未填业主')} ${esc(o.cabinet)} ${esc(o.seq)}</small></label>
            <span class="chat-old">原 · ${esc(o.progress || '未填')}</span><span class="chat-arrow">→</span>
            <input type="text" aria-label="${esc(o.order_no)} 新状态" data-status="${i}" value="${esc(r.progress)}" placeholder="留空不改">
          </div>`;
        }).join('')}</section>`;
    }).join('');
    const review = issues.length ? `<section class="chat-review"><header>待核对 ${issues.length} 条 · 暂不更新</header>
      ${issues.map(s => `<div class="chat-warning">${s}</div>`).join('')}</section>` : '';
    preview.innerHTML = cards + review;
    $('chatRetry').hidden = !issues.length;
    $('chatCount').textContent = `${groups.flat().length} 单 · ${groups.length} 组` + (issues.length ? ` · ${issues.length} 条待核对` : '');
    $('chatActions').hidden = !groups.length;
    refresh();
  }

  function refresh() {
    function selection(box, indices) {
      const count = indices.filter(i => rows[i].checked).length;
      box.checked = count > 0 && count === indices.length;
      box.indeterminate = count > 0 && count < indices.length;
    }
    selection($('chatAll'), groups.flat());
    preview.querySelectorAll('[data-group]').forEach(el => selection(el, groups[el.dataset.group]));
    preview.querySelectorAll('[data-row]').forEach(el => el.checked = rows[el.dataset.row].checked);
    preview.querySelectorAll('[data-status]').forEach(el => el.dataset.tone = el.value ? toneOf(el.value) : '');
    const count = rows.filter(eligible).length;
    $('chatApply').disabled = !count;
    $('chatApply').textContent = `确认更新 ${count} 单`;
    $('chatFill').disabled = !rows.some(r => r.checked) || !$('chatBatch').value.trim();
  }

  preview.oninput = ({target: el}) => {
    if (!el.matches('[data-status]')) return;
    const r = rows[el.dataset.status];
    r.progress = el.value;
    r.checked = !!el.value.trim() && el.value.trim() !== r.before.progress;
    refresh();
  };
  preview.onchange = ({target: el}) => {
    if (el.matches('[data-row]')) rows[el.dataset.row].checked = el.checked;
    if (el.matches('[data-group]')) groups[el.dataset.group].forEach(i => rows[i].checked = el.checked);
    if (el.matches('[data-pick]') && el.value !== '') {
      const [item] = reviews.splice(+el.dataset.pick, 1);
      addOrder(item.options[el.value], item.progress);
      return draw();
    }
    if (el.matches('[data-conflict]') && el.value !== '') {
      const row = rows[el.dataset.conflict];
      row.progress = row.conflict[el.value];
      row.conflict = [];
      row.checked = row.progress !== row.before.progress;
      return draw();
    }
    refresh();
  };
  $('chatAll').onchange = e => {
    groups.flat().forEach(i => rows[i].checked = e.target.checked);
    refresh();
  };
  $('chatBatch').oninput = refresh;
  $('chatFill').onclick = () => {
    const status = $('chatBatch').value.trim();
    if (status) rows.filter(r => r.checked).forEach(r => r.progress = status);
    $('chatBatch').value = '';
    draw();
  };

  function clear() {
    input.value = $('chatBatch').value = '';
    schedule();
  }

  async function saveBatch(undo) {
    const changes = rows.filter(eligible).map(r => ({before:r.before, progress:r.progress.trim()}));
    if (undo ? !receipt || receipt.scope !== key() : !changes.length) return;
    const expected = undo ? receipt.changed : changes.map(c => c.before);
    for (const snapshot of expected) {
      const local = localOrder(snapshot.id);
      if (!local || local.store !== STORE || local.type !== context().type ||
          Object.keys(snapshot).some(k => (local[k] || '') !== snapshot[k])) {
        $('chatMessage').textContent = `订单 ${snapshot.order_no} 在表格中有未保存修改或版本不一致，请先核对。`;
        return;
      }
    }
    if (undo && !confirm(`撤销最近一次聊天录入，恢复 ${expected.length} 单的原状态？`)) return;
    $('main').inert = true;
    $('chatMessage').textContent = undo ? '撤销中…' : '正在保存…';
    try {
      const result = await post(undo ? 'undo' : 'apply', undo ? {receipt:receipt.token} : {changes});
      for (const o of result.changed) {
        const local = localOrder(o.id);
        local.progress = o.progress;
        local.updated_at = o.updated_at;
      }
      D.saved_at = result.saved_at;
      receipt = undo ? null : {scope:key(), token:result.receipt, changed:result.changed};
      showReceipt();
      $('chatMessage').textContent = '';
      if (undo) {
        schedule();
        toast(`已恢复 ${result.changed.length} 单的原状态`);
      } else {
        const ids = new Set(result.changed.map(o => o.id));
        rows = rows.filter(r => !ids.has(r.before.id));
        if (!rows.length && !reviews.length && !warnings.length) clear();
        else {
          draw();
          $('chatMessage').textContent = '已更新的订单已从预览移除。原文仍保留，修改原文会重新识别全部订单。';
        }
      }
      render();
      renderNC();
    } catch (e) {
      $('chatMessage').textContent = e.message + ' 请核对后重试。';
      $('chatRetry').hidden = false;
    } finally {
      $('main').inert = false;
    }
  }

  function mode(chat) {
    $('chatMode').setAttribute('aria-pressed', String(chat));
    $('syncMode').setAttribute('aria-pressed', String(!chat));
    $('legacySync').hidden = chat;
    $('chatPanel').hidden = !chat;
    $('chatScope').hidden = !chat;
  }
  $('chatMode').onclick = () => mode(true);
  $('syncMode').onclick = () => mode(false);
  $('syncTarget').addEventListener('change', syncScope);
  input.oninput = schedule;
  $('chatRetry').onclick = schedule;
  $('chatClear').onclick = () => { clear(); input.focus(); };
  $('chatApply').onclick = () => saveBatch(false);
  $('chatUndo').onclick = () => saveBatch(true);
  return {syncScope};
})();
