"""Private blackboard view. User-supplied values only enter DOM text nodes."""

PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ProofMesh · 协作黑板</title>
<style>
:root{color-scheme:light;--ink:#182f30;--muted:#526b65;--sea:#106352;--edge:#cad8d1}
*{box-sizing:border-box}body{margin:0;background:#f2f5f1;color:var(--ink);font:16px/1.5 Inter,system-ui,sans-serif}
main{max-width:1080px;margin:auto;padding:24px 18px 48px}header,form,.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header,.heading{justify-content:space-between}h1,h2,p{margin:0}h1{font-size:1.9rem;letter-spacing:-.04em}h2{font-size:1.08rem}
header{padding-bottom:18px;border-bottom:2px solid var(--sea)}.toolbar{margin:16px 0}
section{margin:12px 0;padding:16px 20px;background:white;border:1px solid var(--edge);border-radius:8px}
button,input,select{font:inherit;padding:5px 10px;border:1px solid var(--edge);border-radius:4px;max-width:100%}
button{background:white;color:var(--sea);cursor:pointer}button:hover{border-color:var(--sea)}
button:disabled{opacity:.55;cursor:default}form button{background:var(--sea);color:white}
pre,code,td{overflow-wrap:anywhere}pre{white-space:pre-wrap;font:14px/1.55 ui-monospace,monospace;margin:8px 0}
article{margin-top:10px;padding:10px 14px;border:1px solid var(--edge);border-inline-start:3px solid #9cb7ac;border-radius:4px}
.badge{font:12px/1.7 ui-monospace,monospace;color:#35564e;background:#edf3ef;padding:1px 7px;border-radius:4px}
.alert{color:#7c3405;background:#ffebbd}.verified{color:#075239;background:#d9f3e4}
#counts,.progress{margin-top:12px}.progress{color:var(--muted)}progress{accent-color:var(--sea);width:min(260px,100%)}
.table-wrap{overflow:auto}table{border-collapse:collapse;width:100%;font:14px/1.5 ui-monospace,monospace}
td,th{text-align:left;padding:8px;border-bottom:1px solid var(--edge)}th{color:var(--muted)}summary{cursor:pointer}
output{display:block;color:#873a20}.note{color:var(--muted)}[hidden]{display:none!important}
</style></head><body><main>
<header><h1>ProofMesh</h1><form id="auth"><label>访问令牌 <input type="password" id="token" autocomplete="off"></label><button>连接</button></form></header>
<div class="row toolbar"><label>任务 <select id="tasks"></select></label><button id="refresh">刷新</button><span id="identity"></span></div>
<output id="message" aria-live="polite"></output>
<section id="pool" hidden><h2>验证节点池 · Verifier Pool</h2><p id="pool-summary"></p>
<div class="table-wrap"><table><thead><tr><th>验证节点</th><th>状态</th><th>后端</th><th>运行 / 并发槽</th>
<th>通过</th><th>失败</th><th>平均 ms</th><th>模式</th></tr></thead><tbody id="workers"></tbody></table></div></section>
<div id="workspace" hidden>
<section><div class="row heading"><h2 id="name"></h2><span id="state"></span></div><div class="row" id="counts"></div>
<div class="row toolbar" id="policy"></div>
<div class="row progress"><label for="progress">已验证叶子</label><progress id="progress"></progress><span id="fraction"></span></div></section>
<section><h2>集群调度队列 · Auto-Dispatch Queue</h2>
<div class="table-wrap"><table><thead><tr><th>顺位</th><th>任务</th><th>负责人</th><th>节点</th><th>优先级</th><th>依赖</th><th>租约 / 权重</th></tr></thead>
<tbody id="queue"></tbody></table></div></section>
<section id="shared" hidden><details><summary>共享前置声明 · shared_prelude</summary><pre id="prelude"></pre></details></section>
<section><h2>证明节点与租约</h2><div id="nodes"></div></section>
<section><h2>最近验证</h2><div class="table-wrap"><table><thead><tr><th>节点</th><th>层级</th><th>后端</th><th>结果</th><th>耗时 ms</th><th>峰值 RSS MB</th></tr></thead><tbody id="runs"></tbody></table></div></section>
<section><h2>失败记录</h2><div id="cache"></div></section>
<section><div class="row heading"><h2>合并证明</h2><div class="row"><button id="copy-proof">复制源码</button><button id="download">下载 .lean</button></div></div><pre id="proof"></pre></section>
<section><h2>本任务成员贡献</h2><div id="task-members" class="table-wrap"></div>
<div class="row heading"><h2>贡献记录</h2><button id="copy-credits">复制鸣谢 Markdown</button></div><pre id="credits"></pre></section>
<section><h2>全黑板成员贡献榜</h2>
<p class="note">[SERVER-MEASURED] 活跃时间从认领计至最后一次活动。[SELF-REPORTED] Token 用量由成员自报。</p>
<div id="leaderboard" class="table-wrap"></div><details><summary>计分公式</summary><pre id="formula"></pre></details></section>
</div></main><script>
const el = id => document.getElementById(id);
const states = ['OPEN','LEASED','DECOMPOSED','VERIFIED','NEEDS_REPLAN','PRUNED'];
let token = '', serial = 0, lastView = '', loading = false;
function element(tag, text, className) {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (className) e.className = className;
  return e;
}
function badge(text) { return element('span', text, 'badge'); }
async function api(path, data) {
  const headers = token ? {Authorization:'Bearer ' + token} : {};
  const options = {headers, redirect:'error'};
  if (data !== undefined) {
    headers['Content-Type'] = 'application/json';
    options.method = 'POST';
    options.body = JSON.stringify(data);
  }
  const r = await fetch(path, options);
  const result = await r.json();
  if (!r.ok) throw Error(result.error || 'HTTP ' + r.status);
  return result;
}
function plannerButton(title, path, getData) {
  const b = element('button', title);
  b.onclick = async () => {
    const data = getData();
    if (data === null) return;
    b.disabled = true;
    try { await api(path, data); await update(); }
    catch (e) { el('message').textContent = e.message; }
    finally { b.disabled = false; }
  };
  return b;
}
function tick() {
  for (const timer of document.querySelectorAll('time[data-expiry]')) {
    timer.textContent = Math.max(0, Math.ceil(Number(timer.dataset.expiry) - Date.now()/1000)) + ' s';
  }
}
function renderNodes(nodes, base, canManage) {
  const children = new Map();
  for (const n of nodes) {
    if (!children.has(n.parent_node_id)) children.set(n.parent_node_id, []);
    children.get(n.parent_node_id).push(n);
  }
  el('nodes').replaceChildren();
  el('cache').replaceChildren();
  function draw(n, depth) {
    const card = element('article');
    card.style.marginInlineStart = Math.min(depth * 1.25, 8) + 'rem';
    const head = element('div', null, 'row');
    const pill = badge(n.status);
    if (n.status === 'NEEDS_REPLAN') pill.classList.add('alert');
    if (n.status === 'VERIFIED') pill.classList.add('verified');
    head.append(element('strong', n.node_id), pill);
    if (n.status === 'VERIFIED' && n.contributor) head.append(badge('贡献者 · ' + n.contributor));
    card.append(head, element('pre', n.statement));
    if (n.depends_on.length) {
      const deps = element('div', '依赖节点', 'row');
      deps.append(...n.depends_on.map(badge));
      card.append(deps);
    }
    if (n.planner_guidance) card.append(element('pre', 'Planner 指导意见：' + n.planner_guidance));
    if (n.status === 'LEASED') {
      const lease = element('p', n.claimed_by, 'row');
      const timer = element('time');
      timer.dataset.expiry = n.lease_expires_at;
      lease.append(timer, badge((n.model_id === 'unknown' ? n.model_family : n.model_id) + ' · ' + n.harness));
      card.append(lease);
    }
    if (canManage && !['VERIFIED','PRUNED'].includes(n.status)) {
      const path = base + '/nodes/' + encodeURIComponent(n.node_id);
      const controls = element('div', null, 'row');
      controls.append(plannerButton('设置指导', path + '/guidance', () => {
        const guidance = prompt('设置 ' + n.node_id + ' 的指导意见', n.planner_guidance || '');
        return guidance === null ? null : {guidance};
      }));
      if (n.status === 'LEASED') controls.append(plannerButton('强制释放', path + '/release',
        () => confirm('释放 ' + n.node_id + ' 的当前租约？') ? {} : null));
      card.append(controls);
    }
    el('nodes').append(card);
    for (const f of n.negative_cache) {
      const d = element('details');
      d.append(element('summary', n.node_id + ' · ' + f.failure_class), element('pre', JSON.stringify(f, null, 2)));
      el('cache').append(d);
    }
    for (const child of children.get(n.node_id) || []) draw(child, depth + 1);
  }
  for (const root of children.get(null) || []) draw(root, 0);
  if (!el('cache').childElementCount) el('cache').textContent = '暂无记录';
  tick();
}
function renderMembers(id, members) {
  const container = el(id);
  if (!members.length) {
    container.textContent = '暂无成员贡献';
    return;
  }
  const table = element('table');
  const heading = table.createTHead().insertRow();
  for (const label of ['成员', '得分', '占比', '验证叶子', '已采纳拆分', '协助交接', '活跃分钟', '核验次数', '自报 Token'])
    heading.append(element('th', label));
  const body = table.createTBody();
  for (const m of members) {
    const row = body.insertRow();
    for (const value of [m.member, m.total_score, m.share_pct + '%', m.verified_leaves, m.accepted_decompositions,
                         m.assisted_handoffs, m.active_minutes, m.verify_calls, m.self_reported_tokens])
      row.append(element('td', value));
  }
  container.replaceChildren(table);
}
function render(task, health, merged, credits, runs, board, dispatch, base) {
  renderMembers('task-members', credits.members);
  renderMembers('leaderboard', board.members);
  el('formula').textContent = board.scoring_formula;
  el('name').textContent = task.module_name;
  el('state').textContent = task.status + ' · ' + task.backend;
  const active = task.nodes.filter(n => n.status !== 'PRUNED');
  const parents = new Set(active.map(n => n.parent_node_id));
  const leaves = active.filter(n => !parents.has(n.node_id));
  const done = leaves.filter(n => n.status === 'VERIFIED').length;
  el('counts').replaceChildren(...states.map(s => badge(s + ' ' + task.nodes.filter(n => n.status === s).length)));
  el('progress').max = leaves.length || 1;
  el('progress').value = done;
  el('fraction').textContent = done + ' / ' + leaves.length;
  el('prelude').textContent = task.shared_prelude;
  el('shared').hidden = !task.shared_prelude;
  const canManage = health.role === 'admin' || (health.role === 'planner' &&
    (health.member_id === null || task.owner_planner === null ||
     health.member_id === task.owner_planner || task.co_planners.includes(health.member_id)));
  const policy = el('policy');
  policy.replaceChildren(badge('负责人 · ' + (task.owner_planner ?? '未指定')), badge('优先级 ' + task.priority),
                         badge(task.dispatch_enabled ? '派发中' : '派发已暂停'), ...task.tags.map(badge));
  if (canManage) {
    policy.append(plannerButton('调整优先级', base + '/policy', () => {
      const value = prompt('任务优先级（1–100）', String(task.priority));
      if (value === null) return null;
      const priority = Number(value);
      if (!Number.isInteger(priority) || priority < 1 || priority > 100) {
        el('message').textContent = '请输入 1–100 之间的整数';
        return null;
      }
      return {priority};
    }), plannerButton(task.dispatch_enabled ? '暂停派发' : '恢复派发', base + '/policy',
                      () => ({dispatch_enabled: !task.dispatch_enabled})));
  }
  el('queue').replaceChildren(...dispatch.queue.map((n, i) => {
    const row = element('tr');
    for (const value of [i + 1, n.task_id, n.owner_planner ?? '—', n.node_id, n.priority,
                         n.deps_ready ? '就绪' : '等待', n.active_leased_in_task + ' / ' + n.priority])
      row.append(element('td', value));
    return row;
  }));
  if (!dispatch.queue.length) {
    const row = element('tr');
    const cell = element('td', '暂无可派发节点');
    cell.colSpan = 7;
    row.append(cell);
    el('queue').append(row);
  }
  renderNodes(task.nodes, base, canManage);
  el('runs').replaceChildren(...runs.map(r => {
    const row = element('tr');
    for (const v of [r.node_id, r.tier, r.backend, r.ok ? '通过' : '失败', r.duration_ms, r.peak_rss_mb ?? '—'])
      row.append(element('td', v));
    return row;
  }));
  el('proof').textContent = merged.merged_source || merged.merge_error || '等待所有叶子完成';
  el('copy-proof').disabled = el('download').disabled = !merged.merged_source;
  el('credits').textContent = credits.attribution_markdown;
  el('download').onclick = () => {
    const url = URL.createObjectURL(new Blob([merged.merged_source], {type:'text/plain;charset=utf-8'}));
    const link = element('a');
    link.href = url;
    link.download = task.module_name + '.lean';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
}
function renderPool(pool) {
  const mode = pool.verifier_mode === 'local' ? 'local 本机内嵌' : 'remote 独立验证节点池';
  el('pool-summary').replaceChildren(element('span', mode + ' · ' +
    Object.entries(pool.jobs).map(([status, count]) => status + ' ' + count).join(' / ')));
  el('workers').replaceChildren(...pool.workers.map(w => {
    const row = element('tr');
    const runs = w.jobs_completed + w.jobs_failed;
    for (const v of [w.worker_id, w.status, w.backend, w.active_jobs + ' / ' + w.max_concurrency,
                     w.jobs_completed, w.jobs_failed, runs ? Math.round(w.total_compile_ms / runs) : '—'])
      row.append(element('td', v));
    const modeCell = element('td');
    modeCell.append(badge(w.capabilities.only_own ? '仅本人' : '共享'));
    row.append(modeCell);
    return row;
  }));
  el('pool').hidden = false;
}
async function update() {
  const seq = ++serial;
  loading = true;
  try {
    const [health, pool] = await Promise.all([api('/api/health'), api('/api/verifiers')]);
    if (seq !== serial) return;
    renderPool(pool);
    const tasks = health.role === 'verifier' ? [] : await api('/api/tasks');
    if (seq !== serial) return;
    const old = el('tasks').value;
    el('tasks').replaceChildren(...tasks.map(t => {
      const opt = element('option', t.module_name);
      opt.value = t.task_id;
      return opt;
    }));
    if (tasks.some(t => t.task_id === old)) el('tasks').value = old;
    el('identity').replaceChildren(badge([(health.roles || [health.role]).join('+'), health.member_id, health.backend].filter(Boolean).join(' · ')));
    const id = el('tasks').value;
    if (!id) {
      el('message').textContent = health.role === 'verifier' ? '' : '暂无任务';
      el('workspace').hidden = true;
      lastView = '';
      return;
    }
    const base = '/api/tasks/' + encodeURIComponent(id);
    const data = await Promise.all([api(base), api(base+'/merged'), api(base+'/credits'), api(base+'/verifications'), api('/api/leaderboard'), api('/api/dispatch/queue')]);
    if (seq !== serial) return;
    const view = JSON.stringify([health, ...data]);
    if (view !== lastView) {
      render(data[0], health, data[1], data[2], data[3], data[4], data[5], base);
      lastView = view;
    }
    el('workspace').hidden = false;
    el('message').textContent = '';
  } catch (e) {
    if (seq !== serial) return;
    el('workspace').hidden = true;
    el('pool').hidden = true;
    el('identity').replaceChildren();
    el('tasks').replaceChildren();
    el('nodes').replaceChildren();
    lastView = '';
    el('message').textContent = e.message;
  } finally { if (seq === serial) loading = false; }
}
async function copy(id) {
  try {
    await navigator.clipboard.writeText(el(id).textContent);
    el('message').textContent = '已复制';
  } catch { el('message').textContent = '剪贴板不可用，请手动复制'; }
}
el('copy-proof').onclick = () => copy('proof');
el('copy-credits').onclick = () => copy('credits');
el('auth').onsubmit = e => {
  e.preventDefault();
  token = el('token').value;
  el('workspace').hidden = true;
  update();
};
el('tasks').onchange = () => { el('workspace').hidden = true; update(); };
el('refresh').onclick = update;
update();
setInterval(tick, 1000);
setInterval(() => { if (!document.hidden && !loading) update(); }, 5000);
</script></body></html>"""
