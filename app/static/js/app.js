/* 生产工具平台前端逻辑（原生 JS，无构建步骤）。 */

const $ = (sel, root = document) => root.querySelector(sel);

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 401 && location.pathname !== '/login') {
    location.href = '/login';
    throw new Error('登录已过期，正在跳转登录页');
  }
  if (!res.ok) {
    let msg = res.statusText;
    try { const d = await res.json(); if (d.detail) msg = typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail); } catch (e) {}
    const err = new Error(msg || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function toast(message, isError = false) {
  const el = $('#toast');
  el.textContent = message;
  el.className = 'toast show' + (isError ? ' error' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = 'toast'; }, 2600);
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d)) return '—';
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function statusBadge(status) {
  const map = {
    '现行': 'current', '作废': 'obsolete', '已修订': 'revised', '即将实施': 'upcoming',
    'available': 'available', 'developing': 'developing',
    'success': 'success', 'failed': 'failed', 'running': 'running',
  };
  const cls = map[status] || 'developing';
  const label = { 'available': '可用', 'developing': '开发中' }[status] || status;
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}

const PAGE_TITLES = { dashboard: '仪表盘', standards: '标准库', audit: '状态核查', dcs: 'DCS性能试验', frequency: '火电一次调频', sf6: 'SF6气体密度继电器校验', analog: '模拟量扰动试验', devices: '设备库', tools: '生产工具', tasks: '任务调度' };

function pageFromHash() {
  const page = location.hash.replace(/^#/, '') || 'dashboard';
  return Object.prototype.hasOwnProperty.call(PAGE_TITLES, page) ? page : 'dashboard';
}

function navigate(page, updateHash = true) {
  // 默认约定：新功能不设侧边栏入口，由「生产工具」卡片进入并高亮父级导航。
  // 例外（本次）：设备库应要求加入了侧边栏，进入后高亮自身导航项。
  const navPage = (page === 'dcs' || page === 'frequency' || page === 'sf6' || page === 'analog') ? 'tools' : page;
  document.querySelectorAll('.nav-item').forEach(a => a.classList.toggle('active', a.dataset.page === navPage));
  $('#page-title').textContent = PAGE_TITLES[page] || page;
  const content = $('#content');
  content.innerHTML = '<div class="empty"><div class="big">⏳</div>加载中…</div>';
  ({ dashboard: renderDashboard, standards: renderStandards, audit: renderAudit, dcs: renderDcs, frequency: renderFrequency, sf6: renderSf6, analog: renderAnalog, devices: renderDevices, tools: renderTools, tasks: renderTasks })[page]();

  // 同步地址栏：<a href="#dcs"> 会走 hashchange，侧边栏点击用 pushState 避免重复渲染。
  if (updateHash && location.hash !== `#${page}`) {
    history.pushState({ page }, '', `#${page}`);
  }
}

/* ============ 仪表盘 ============ */
async function renderDashboard() {
  const content = $('#content');
  try {
    const s = await api('/api/dashboard/stats');
    const runs = s.recent_runs.map(r => `
      <tr>
        <td>${escapeHtml(r.task_code)}</td>
        <td>${statusBadge(r.status)}</td>
        <td class="wrap">${escapeHtml(r.message || '')}</td>
        <td>${fmtTime(r.started_at)}</td>
      </tr>`).join('');
    content.innerHTML = `
      <div class="stat-grid">
        <div class="stat"><div class="stat-label">标准总数</div><div class="stat-value">${s.standards.total}</div></div>
        <div class="stat"><div class="stat-label">现行标准</div><div class="stat-value">${s.standards.current}</div></div>
        <div class="stat"><div class="stat-label">已作废</div><div class="stat-value">${s.standards.obsolete}</div></div>
        <div class="stat"><div class="stat-label">生产工具</div><div class="stat-value">${s.tools.total} <small>/ ${s.tools.available} 可用</small></div></div>
        <div class="stat"><div class="stat-label">定时任务</div><div class="stat-value">${s.tasks.total}</div></div>
      </div>
      <div class="card">
        <div class="card-title">最近任务执行</div>
        ${runs ? `<div class="table-wrap"><table>
          <thead><tr><th>任务</th><th>状态</th><th>说明</th><th>开始时间</th></tr></thead>
          <tbody>${runs}</tbody></table></div>`
        : '<div class="empty">暂无执行记录</div>'}
      </div>`;
  } catch (e) {
    content.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

/* ============ 标准库 ============ */
async function renderStandards() {
  const content = $('#content');
  content.innerHTML = `
    <div class="card">
      <div class="card-title">标准库
        <span style="display:flex; gap:8px;">
          <button class="btn primary" id="btn-import">📥 导入目录</button>
          <button class="btn" id="btn-scan">🔄 检测文件更新</button>
          <button class="btn" id="btn-check">立即检查</button>
        </span>
      </div>
      <div class="toolbar">
        <select id="f-category">
          <option value="">全部类别</option>
          <option value="DL/T">DL/T</option>
          <option value="GB">GB</option>
          <option value="GB/T">GB/T</option>
          <option value="JJG">JJG</option>
          <option value="JJF">JJF</option>
          <option value="DRZ/T">DRZ/T</option>
          <option value="政策文件">政策文件</option>
        </select>
        <select id="f-status">
          <option value="">全部状态</option>
          <option value="现行">现行</option>
          <option value="作废">作废</option>
          <option value="已修订">已修订</option>
          <option value="即将实施">即将实施</option>
        </select>
        <input id="f-keyword" placeholder="编号 / 名称关键字" style="width:220px">
        <button class="btn" id="btn-query">查询</button>
        <button class="btn" id="btn-reset">重置</button>
        <span class="spacer"></span>
        <button class="btn" id="btn-add">＋ 新增标准</button>
      </div>
      <div id="import-form" style="display:none; margin-bottom:16px; padding:16px; background:#fafbfc; border:1px dashed var(--border); border-radius:8px;"></div>
      <div id="std-form" style="display:none; margin-bottom:16px; padding:16px; background:#fafbfc; border:1px dashed var(--border); border-radius:8px;"></div>
      <div id="scan-result" style="display:none; margin-bottom:16px; padding:16px; background:#f2f8f5; border:1px solid #b7d9c6; border-radius:8px;"></div>
      <div id="std-table"></div>
    </div>`;

  $('#btn-import').onclick = () => {
    const form = $('#import-form');
    const open = form.style.display !== 'none';
    form.style.display = open ? 'none' : 'block';
    if (!open) renderImportForm();
  };

  $('#btn-check').onclick = async () => {
    const b = $('#btn-check'); b.disabled = true; b.textContent = '检查中…';
    try { const r = await api('/api/standards/check', { method: 'POST' }); toast(r.message || '已触发检查'); }
    catch (e) { toast('触发失败：' + e.message, true); }
    setTimeout(() => { b.disabled = false; b.textContent = '立即检查'; loadStandards(); }, 1200);
  };

  $('#btn-scan').onclick = async () => {
    const b = $('#btn-scan'); b.disabled = true; b.textContent = '检测中…';
    try {
      const r = await api('/api/standards/scan-files', { method: 'POST' });
      renderScanResult(r);
      toast(r.message);
      loadStandards();
    } catch (e) { toast('检测失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '🔄 检测文件更新'; }
  };

  $('#btn-query').onclick = loadStandards;
  $('#btn-reset').onclick = () => { $('#f-category').value = ''; $('#f-status').value = ''; $('#f-keyword').value = ''; loadStandards(); };
  $('#f-keyword').addEventListener('keydown', e => { if (e.key === 'Enter') loadStandards(); });

  $('#btn-add').onclick = () => {
    const form = $('#std-form');
    const open = form.style.display !== 'none';
    form.style.display = open ? 'none' : 'block';
    if (!open) renderStdForm();
  };

  loadStandards();
}

function renderScanResult(r) {
  const box = $('#scan-result');
  const rows = (arr, cols, render) => arr.length
    ? `<table><thead><tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${arr.map(render).join('')}</tbody></table>`
    : '<div style="font-size:12px;color:var(--muted);">无</div>';

  const upd = rows(r.updated || [], ['标准编号', '名称', '文件', '编号 / 校验和变化'], x =>
    `<tr><td><strong>${escapeHtml(x.code)}</strong></td><td>${escapeHtml(x.name || '')}</td><td>${escapeHtml(x.file)}</td><td>${x.code_changed ? `编号 ${escapeHtml(x.old_code)} → <b>${escapeHtml(x.code)}</b><br>` : ''}校验和 ${escapeHtml(x.old_checksum)} → ${escapeHtml(x.new_checksum)}</td></tr>`);
  const cand = rows(r.new_candidates || [], ['编号', '文件', '大小', '导入'], x =>
    `<tr><td><strong>${escapeHtml(x.code)}</strong></td><td>${escapeHtml(x.file)}</td><td>${Math.round(x.size / 1024)} KB</td><td><label style="display:flex;align-items:center;gap:4px;"><input type="checkbox" class="cand-check" value="${escapeHtml(x.code)}" checked style="width:auto;"> 导入</label></td></tr>`);
  const olds = rows(r.old_copies || [], ['编号', '文件'], x =>
    `<tr><td>${escapeHtml(x.code)}</td><td>${escapeHtml(x.file)}</td></tr>`);
  const miss = rows(r.missing || [], ['编号', '当前版本', '记录文件', '文件在否'], x =>
    `<tr><td>${escapeHtml(x.code)}</td><td>${escapeHtml(x.current_version || '—')}</td><td>${escapeHtml(x.file_path || '—')}</td><td>${x.file_exists ? '在' : '缺失'}</td></tr>`);

  box.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
      <div style="font-weight:700;">🔄 文件检测报告 <span style="font-size:12px;color:var(--muted);font-weight:400;">${escapeHtml(r.directory || '')} · 扫描 ${r.scanned} 个 PDF，未变 ${r.unchanged} 条</span></div>
      <button class="btn" id="scan-close">收起</button>
    </div>
    <div style="font-size:13px;margin-bottom:8px;">${escapeHtml(r.message || '')}</div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
      <div><div style="font-weight:600;font-size:13px;margin:6px 0 4px;">✅ 已同步更新（${(r.updated || []).length}）</div>${upd}</div>
      <div><div style="font-weight:600;font-size:13px;margin:6px 0 4px;">🆕 新增候选（${(r.new_candidates || []).length}）</div>${cand}
        ${(r.new_candidates || []).length ? '<button class="btn primary" id="scan-import" style="margin-top:8px;">导入勾选的新标准</button>' : ''}
      </div>
      <div><div style="font-weight:600;font-size:13px;margin:6px 0 4px;">📦 旧版副本（${(r.old_copies || []).length}）</div>${olds}</div>
      <div><div style="font-weight:600;font-size:13px;margin:6px 0 4px;">⚠️ 记录文件缺失（${(r.missing || []).length}）</div>${miss}</div>
    </div>
    ${(r.errors || []).length ? `<div style="margin-top:8px;font-size:12px;color:#b00;">错误：${r.errors.map(escapeHtml).join('；')}</div>` : ''}`;
  box.style.display = 'block';
  box.querySelectorAll('table').forEach(t => { t.style.cssText = 'width:100%;border-collapse:collapse;font-size:12px;'; });
  box.querySelectorAll('th,td').forEach(c => { c.style.cssText = 'border:1px solid var(--border);padding:4px 8px;text-align:left;'; });
  box.querySelectorAll('th').forEach(c => { c.style.background = '#e8f2ec'; });

  $('#scan-close').onclick = () => { box.style.display = 'none'; };
  if ($('#scan-import')) $('#scan-import').onclick = async () => {
    const codes = Array.from(box.querySelectorAll('.cand-check:checked')).map(el => el.value);
    if (!codes.length) { toast('请先勾选要导入的标准', true); return; }
    const b = $('#scan-import'); b.disabled = true; b.textContent = '导入中…';
    try {
      const res = await api('/api/standards/import-candidates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ codes }),
      });
      toast(res.message || '导入完成');
      box.style.display = 'none';
      loadStandards();
    } catch (e) { toast('导入失败：' + e.message, true); b.disabled = false; b.textContent = '导入勾选的新标准'; }
  };
}

function renderImportForm() {
  $('#import-form').innerHTML = `
    <div style="font-weight:700; margin-bottom:10px;">从目录导入标准文件</div>
    <div class="toolbar" style="margin-bottom:8px;">
      <input id="imp-dir" placeholder="源目录（留空则使用默认来源目录）" style="width:440px;" value="F:\\3 标准和规程\\2 热控专业受控标准规程\\1 热控专业受控标准规程（不全20221022更新）">
      <label style="display:flex; align-items:center; gap:6px;">
        <input type="checkbox" id="imp-copy" checked style="width:auto;"> 复制文件到平台（推荐）
      </label>
      <button class="btn primary" id="imp-run">开始导入</button>
      <button class="btn" id="imp-cancel">取消</button>
    </div>
    <div style="font-size:12px; color:var(--muted);">按标准编号自动去重，重复文件会记入该标准备注。勾选复制后 PDF 将保存到平台 data/standards/，导入完成即不再依赖源目录。</div>`;
  $('#imp-cancel').onclick = () => { $('#import-form').style.display = 'none'; };
  $('#imp-run').onclick = async () => {
    const b = $('#imp-run');
    b.disabled = true; b.textContent = '导入中…';
    try {
      const payload = {
        source_dir: $('#imp-dir').value.trim() || null,
        copy_files: $('#imp-copy').checked,
      };
      const r = await api('/api/standards/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      toast(r.message || '导入完成');
      $('#import-form').style.display = 'none';
      loadStandards();
    } catch (e) {
      toast('导入失败：' + e.message, true);
    } finally {
      b.disabled = false; b.textContent = '开始导入';
    }
  };
}

function renderStdForm() {
  $('#std-form').innerHTML = `
    <div style="font-weight:700; margin-bottom:10px;">新增标准</div>
    <div class="toolbar">
      <input id="a-code" placeholder="标准编号，如 DL/T 774-2015" style="width:200px">
      <input id="a-name" placeholder="标准名称" style="width:260px">
      <select id="a-category"><option value="DL/T">DL/T</option><option value="GB">GB</option><option value="GB/T">GB/T</option></select>
      <select id="a-status"><option value="现行">现行</option><option value="即将实施">即将实施</option><option value="已修订">已修订</option><option value="作废">作废</option></select>
      <button class="btn primary" id="a-save">保存</button>
      <button class="btn" id="a-cancel">取消</button>
    </div>`;
  $('#a-cancel').onclick = () => { $('#std-form').style.display = 'none'; };
  $('#a-save').onclick = async () => {
    const payload = {
      code: $('#a-code').value.trim(),
      name: $('#a-name').value.trim(),
      category: $('#a-category').value,
      status: $('#a-status').value,
    };
    if (!payload.code || !payload.name) { toast('请填写标准编号和名称', true); return; }
    try {
      await api('/api/standards', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      toast('已新增标准'); $('#std-form').style.display = 'none'; loadStandards();
    } catch (e) { toast('新增失败：' + e.message, true); }
  };
}

async function loadStandards() {
  const params = new URLSearchParams();
  if ($('#f-category').value) params.set('category', $('#f-category').value);
  if ($('#f-status').value) params.set('status', $('#f-status').value);
  if ($('#f-keyword').value.trim()) params.set('keyword', $('#f-keyword').value.trim());
  const box = $('#std-table');
  try {
    const d = await api('/api/standards?' + params.toString());
    if (!d.items.length) { box.innerHTML = '<div class="empty"><div class="big">📭</div>暂无标准，点击「导入目录」批量导入，或「新增标准」手动添加</div>'; return; }
    const rows = d.items.map(s => `
      <tr>
        <td><strong>${escapeHtml(s.code)}</strong></td>
        <td class="wrap">${escapeHtml(s.name)}</td>
        <td>${escapeHtml(s.category)}</td>
        <td>${statusBadge(s.status)}</td>
        <td>${escapeHtml(s.current_version || '—')}</td>
        <td>${escapeHtml(s.publish_date || '—')}</td>
        <td>${s.file_path
          ? `<a class="file-link" href="/api/standards/${s.id}/file" target="_blank" rel="noopener">预览</a> · <a class="file-link" href="/api/standards/${s.id}/file?download=1">下载</a>`
          : '—'}</td>
        <td style="font-size:11px;color:var(--muted);">${s.file_checksum ? escapeHtml(s.file_checksum.slice(0, 10)) : '—'}</td>
        <td>${fmtTime(s.last_checked_at)}</td>
      </tr>`).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>标准编号</th><th>标准名称</th><th>类别</th><th>状态</th><th>版本</th><th>发布日期</th><th>文件</th><th>校验和</th><th>上次检查</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <div style="margin-top:10px; font-size:12px; color:var(--muted);">共 ${d.total} 条</div>`;
  } catch (e) {
    box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

/* ============ 状态核查（独立页面） ============ */
let auditPollTimer = null;

async function renderAudit() {
  const content = $('#content');
  content.innerHTML = `
    <div class="card">
      <div class="card-title">官方标准状态核查
        <span style="display:flex; gap:8px;">
          <button class="btn" id="audit-refresh">刷新</button>
          <button class="btn primary" id="audit-check">立即检查官方来源</button>
        </span>
      </div>
      <div style="color:var(--muted); font-size:13px; margin-bottom:16px;">
        数据来源：全国标准信息公共服务平台 · 仅抓取公开元数据（状态/发布日期/代替关系），不下载受版权保护的全文。
      </div>
      <div id="audit-stats" class="stat-grid"></div>
    </div>
    <div class="card">
      <div class="card-title">状态检查结果 <span id="audit-progress" style="font-size:12px; color:var(--muted); font-weight:400;"></span></div>
      <div class="toolbar">
        <select id="a-status">
          <option value="">全部状态</option>
          <option value="现行">现行</option>
          <option value="作废">作废</option>
          <option value="已修订">已修订</option>
          <option value="即将实施">即将实施</option>
        </select>
        <button class="btn" id="a-query">查询</button>
      </div>
      <div id="audit-results"></div>
    </div>
    <div class="card">
      <div class="card-title">官方状态变更与差异
        <span style="display:flex; gap:8px;">
          <button class="btn" id="ch-dedupe">同步更新差异</button>
          <button class="btn" id="ch-clear">一键清除差异</button>
        </span>
      </div>
      <div id="audit-changes"></div>
    </div>
    <div class="card">
      <div class="card-title">全文下载任务 · 派单闭环
        <span style="display:flex; gap:8px;">
          <button class="btn" id="ft-sync">从变更生成任务</button>
          <button class="btn primary" id="ft-dispatch-all">一键全部派单</button>
          <button class="btn" id="ft-export">导出工单包</button>
          <button class="btn" id="ft-webhook-test">测试 Webhook</button>
          <button class="btn" id="ft-refresh">刷新</button>
          <button class="btn danger" id="ft-clear">一键清除工单</button>
        </span>
      </div>
      <div style="color:var(--muted); font-size:13px; margin-bottom:16px;">
        发现「修订」变更自动生成任务 → 一键/自动派单（webhook 推送工单给 WorkBuddy / Harness）→ 回填后自动更新标准库版本与文件。
        <span id="ft-hook-state"></span>
      </div>
      <div id="ft-stats" class="stat-grid"></div>
      <div id="ft-progress" style="display:none; margin:14px 0; padding:12px 14px; background:#f0f6ff; border:1px solid #cfe0ff; border-radius:8px;"></div>
      <div id="ft-tasks" style="margin-top:16px;"></div>
      <div style="margin-top:20px; border-top:1px solid var(--border); padding-top:16px;">
        <div class="card-title" style="font-size:15px;">Webhook 推送记录</div>
        <div id="ft-deliveries"></div>
      </div>
    </div>`;

  $('#audit-refresh').onclick = loadAudit;
  $('#a-query').onclick = loadAuditResults;
  $('#ft-refresh').onclick = loadAuditAll;

  // 差异同步更新：去重 + 编号同步（重查后也会自动执行）
  $('#ch-dedupe').onclick = async () => {
    const b = $('#ch-dedupe'); b.disabled = true; b.textContent = '同步中…';
    try {
      const r = await api('/api/audit/changes/dedupe', { method: 'POST' });
      toast(r.message || '差异已同步');
      await Promise.all([loadAuditChanges(), loadAuditStats()]);
    } catch (e) { toast('同步失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '同步更新差异'; }
  };
  // 差异一键清除（仅页面显示的修订/作废）
  $('#ch-clear').onclick = async () => {
    if (!window.confirm('确定清除所有「修订/作废」差异记录吗？此操作不可撤销（标准库本身不受影响）。')) return;
    const b = $('#ch-clear'); b.disabled = true; b.textContent = '清除中…';
    try {
      const r = await api('/api/audit/changes/clear', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      toast(r.message || '差异已清除');
      await Promise.all([loadAuditChanges(), loadAuditStats()]);
    } catch (e) { toast('清除失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '一键清除差异'; }
  };
  // 工单一键清除
  $('#ft-clear').onclick = async () => {
    if (!window.confirm('确定清除全部下载工单吗？此操作不可撤销（已回填的标准库文件与版本不受影响）。')) return;
    const b = $('#ft-clear'); b.disabled = true; b.textContent = '清除中…';
    try {
      const r = await api('/api/audit/fulltext-tasks/clear', { method: 'POST' });
      toast(r.message || '工单已清除');
      await Promise.all([loadFulltextTasks(), loadDeliveries()]);
    } catch (e) { toast('清除失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '一键清除工单'; }
  };
  $('#ft-dispatch-all').onclick = async () => {
    const b = $('#ft-dispatch-all'); b.disabled = true; b.textContent = '派单中…';
    try {
      const r = await api('/api/audit/fulltext-tasks/dispatch-all', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      if (!r.started) { toast(r.reason || '派单已在进行中'); }
      else { toast('后台派单已启动'); await pollDispatchProgress(); }
    } catch (e) { toast('派单失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '一键全部派单'; }
  };
  $('#ft-webhook-test').onclick = async () => {
    try {
      const cfg = await api('/api/audit/dispatch/config');
      const target = cfg.dispatch_webhook_url || cfg.webhook_mock_url;
      const r = await api('/api/audit/webhook/test', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ webhook_url: target }),
      });
      toast(r.status === 'success' ? `Webhook 连通 (HTTP ${r.http_status}) → ${target}` : `Webhook 失败：${r.error || r.status}`, r.status !== 'success');
      await loadDeliveries();
    } catch (e) { toast('测试失败：' + e.message, true); }
  };
  $('#ft-sync').onclick = async () => {
    const b = $('#ft-sync'); b.disabled = true; b.textContent = '生成中…';
    try {
      const r = await api('/api/audit/fulltext-tasks/sync', { method: 'POST' });
      toast(r.message || '任务已同步');
      await loadFulltextTasks();
    } catch (e) { toast('生成失败：' + e.message, true); }
    finally { b.disabled = false; b.textContent = '从变更生成任务'; }
  };
  $('#ft-export').onclick = async () => {
    try {
      const d = await api('/api/audit/fulltext-tasks/export');
      if (!d.count) { toast('没有待处理任务', true); return; }
      const blob = new Blob([d.content], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `标准全文下载工单_${new Date().toISOString().slice(0,10)}.md`;
      a.click(); URL.revokeObjectURL(a.href);
      toast(`已导出 ${d.count} 个任务的工单包`);
    } catch (e) { toast('导出失败：' + e.message, true); }
  };
  $('#audit-check').onclick = async () => {
    const b = $('#audit-check');
    b.disabled = true; b.textContent = '检查中…';
    try {
      const r = await api('/api/audit/check', { method: 'POST' });
      toast(r.message || '已触发官方检查');
      const start = Date.now();
      clearInterval(auditPollTimer);
      auditPollTimer = setInterval(async () => {
        await loadAudit();
        if (Date.now() - start > 180000) { clearInterval(auditPollTimer); b.disabled = false; b.textContent = '立即检查官方来源'; }
      }, 4000);
      setTimeout(() => { clearInterval(auditPollTimer); b.disabled = false; b.textContent = '立即检查官方来源'; loadAudit(); }, 140000);
    } catch (e) {
      toast('触发失败：' + e.message, true);
      b.disabled = false; b.textContent = '立即检查官方来源';
    }
  };
  loadAudit();
}

async function loadAudit() {
  await Promise.all([loadAuditStats(), loadAuditResults(), loadAuditChanges(), loadFulltextTasks(), loadDeliveries(), loadHookState()]);
}

async function loadAuditAll() { await loadAudit(); }

async function loadHookState() {
  const el = $('#ft-hook-state');
  if (!el) return;
  try {
    const c = await api('/api/audit/dispatch/config');
    if (c.dispatch_auto_enabled) {
      el.innerHTML = ` <span class="badge success">自动派单已开启</span> <span style="font-size:12px;color:var(--muted);">默认 → ${escapeHtml(c.dispatch_default_assignee)} · webhook ${c.webhook_configured ? '已配置' : '未配置(仅派单)'}</span>`;
    } else {
      el.innerHTML = ' <span class="badge">自动派单已关闭</span>';
    }
  } catch (e) {}
}

async function loadDeliveries() {
  const box = $('#ft-deliveries');
  if (!box) return;
  try {
    const d = await api('/api/audit/webhook/deliveries?limit=15');
    if (!d.items.length) { box.innerHTML = '<div style="font-size:13px;color:var(--muted);">暂无推送记录。派单或点击「测试 Webhook」后显示。</div>'; return; }
    const rows = d.items.map(r => `
      <tr>
        <td>#${r.task_id ?? '—'}</td>
        <td>${escapeHtml(r.event)}</td>
        <td>${r.status === 'success' ? '<span class="badge success">成功</span>' : r.status === 'failed' ? '<span class="badge failed">失败</span>' : '<span class="badge">跳过</span>'}</td>
        <td>${r.http_status ?? '—'}</td>
        <td class="wrap">${escapeHtml(r.error || r.target_url || '—')}</td>
        <td>${fmtTime(r.created_at)}</td>
      </tr>`).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>任务</th><th>事件</th><th>结果</th><th>HTTP</th><th>目标/错误</th><th>时间</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  } catch (e) { box.innerHTML = `<div style="color:var(--muted);font-size:13px;">记录加载失败：${escapeHtml(e.message)}</div>`; }
}

async function loadAuditStats() {
  const box = $('#audit-stats');
  if (!box) return;
  try {
    const s = await api('/api/audit/stats');
    const prog = $('#audit-progress');
    if (prog) prog.textContent = `已扫描 ${s.scanned} / ${s.total} 条 · 上次检查 ${fmtTime(s.last_check_at)}`;
    box.innerHTML = `
      <div class="stat"><div class="stat-label">标准总数</div><div class="stat-value">${s.total}</div></div>
      <div class="stat"><div class="stat-label">已核查</div><div class="stat-value">${s.scanned}</div></div>
      <div class="stat"><div class="stat-label">现行</div><div class="stat-value">${s.current}</div></div>
      <div class="stat"><div class="stat-label">作废</div><div class="stat-value">${s.obsolete}</div></div>
      <div class="stat"><div class="stat-label">状态变更</div><div class="stat-value">${s.changed}</div></div>`;
  } catch (e) { box.innerHTML = `<div class="empty">统计加载失败：${escapeHtml(e.message)}</div>`; }
}

async function loadAuditResults() {
  const box = $('#audit-results');
  if (!box) return;
  try {
    const status = $('#a-status') ? $('#a-status').value : '';
    const d = await api('/api/audit/results' + (status ? '?status=' + encodeURIComponent(status) : ''));
    if (!d.items.length) { box.innerHTML = '<div class="empty">暂无标准</div>'; return; }
    const rows = d.items.map(s => `
      <tr>
        <td><strong>${escapeHtml(s.code)}</strong></td>
        <td class="wrap">${escapeHtml(s.name)}</td>
        <td>${statusBadge(s.status)}</td>
        <td>${escapeHtml(s.current_version || '—')}</td>
        <td>${escapeHtml(s.publish_date || '—')}</td>
        <td>${s.source_url ? `<a class="file-link" href="${escapeHtml(s.source_url)}" target="_blank" rel="noopener">官方详情</a>` : '<span style="color:var(--muted);">未核查</span>'}</td>
        <td>${fmtTime(s.last_checked_at)}</td>
      </tr>`).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>标准编号</th><th>标准名称</th><th>状态</th><th>官方版本</th><th>发布日期</th><th>来源</th><th>核查时间</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  } catch (e) { box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`; }
}

async function loadAuditChanges() {
  const box = $('#audit-changes');
  if (!box) return;
  try {
    const d = await api('/api/audit/changes');
    if (!d.items.length) {
      box.innerHTML = '<div class="empty"><div class="big">✅</div>暂无官方状态变更记录。点击「立即检查官方来源」开始核查。</div>';
      return;
    }
    const rows = d.items.map(c => `
      <tr>
        <td><strong>${escapeHtml(c.standard_code)}</strong></td>
        <td>${statusBadge(c.change_type === '作废' ? '作废' : '已修订')}</td>
        <td>${escapeHtml(c.old_version || '—')}</td>
        <td>${escapeHtml(c.new_version || '—')}</td>
        <td class="wrap">${escapeHtml(c.summary || '')}</td>
        <td>${c.details && c.details.source_url ? `<a class="file-link" href="${escapeHtml(c.details.source_url)}" target="_blank" rel="noopener">查看</a>` : '—'}</td>
        <td>${fmtTime(c.created_at)}</td>
      </tr>`).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>标准编号</th><th>变更类型</th><th>原版本</th><th>官方新版</th><th>说明</th><th>官方来源</th><th>登记时间</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <div style="margin-top:10px; font-size:12px; color:var(--muted);">
        条款级比对需授权全文，当前仅登记元数据级变更；拿到授权文本后可生成逐条差异。
      </div>`;
  } catch (e) { box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`; }
}

const FT_STATUS_LABEL = {
  pending: '待派单', assigned: '已派单', downloading: '下载中',
  completed: '已完成', failed: '失败', cancelled: '已取消',
};
const FT_STATUS_CLS = {
  pending: 'developing', assigned: 'running', downloading: 'running',
  completed: 'success', failed: 'failed', cancelled: 'obsolete',
};
function ftBadge(status) {
  return `<span class="badge ${FT_STATUS_CLS[status] || 'developing'}">${FT_STATUS_LABEL[status] || escapeHtml(status)}</span>`;
}

async function loadFulltextTasks() {
  const statBox = $('#ft-stats');
  const box = $('#ft-tasks');
  if (!box) return;
  try {
    const [s, d] = await Promise.all([
      api('/api/audit/fulltext-tasks/stats'),
      api('/api/audit/fulltext-tasks'),
    ]);
    if (statBox) statBox.innerHTML = `
      <div class="stat"><div class="stat-label">任务总数</div><div class="stat-value">${s.total}</div></div>
      <div class="stat"><div class="stat-label">待处理</div><div class="stat-value">${s.pending_work}</div></div>
      <div class="stat"><div class="stat-label">已完成</div><div class="stat-value">${s.completed}</div></div>
      <div class="stat"><div class="stat-label">完成率</div><div class="stat-value">${s.completion_rate}%</div></div>`;

    if (!d.items.length) {
      box.innerHTML = '<div class="empty"><div class="big">📥</div>暂无下载任务。点击「从变更生成任务」或执行官方检查后自动生成。</div>';
      return;
    }
    const rows = d.items.map(t => {
      let ops = '';
      if (t.status === 'pending' || !t.assignee) {
        ops = `<button class="btn primary" onclick="ftAssign(${t.id},'workbuddy')">派给 WorkBuddy</button>
               <button class="btn" onclick="ftAssign(${t.id},'deepseek-harness')">派给 Harness</button>`;
      } else if (t.status === 'completed') {
        ops = '<span style="color:var(--muted); font-size:12px;">已回填标准库</span>';
      } else {
        ops = `<button class="btn" onclick="ftAssign(${t.id},'${escapeHtml(t.assignee)}')">重新派单</button>
               <button class="btn primary" onclick="ftOpenComplete(${t.id},'${escapeHtml(t.target_code)}')">回填文件</button>`;
      }
      return `<tr>
        <td><strong>${escapeHtml(t.target_code)}</strong><div style="font-size:11px;color:var(--muted);">原 ${escapeHtml(t.standard_code)}</div></td>
        <td class="wrap">${escapeHtml(t.standard_name || '—')}</td>
        <td>${ftStepper(t)}</td>
        <td>${t.assignee ? escapeHtml(t.assignee) : '<span style="color:var(--muted);">—</span>'}</td>
        <td>${t.source_url ? `<a class="file-link" href="${escapeHtml(t.source_url)}" target="_blank" rel="noopener">官方详情</a>` : '—'}</td>
        <td>${t.file_path ? `<span style="color:var(--muted); font-size:11px;">${escapeHtml(t.file_path.split('/').pop())}</span>` : '—'}</td>
        <td style="white-space:nowrap;">${ops}${t.has_prompt ? ` <button class="btn" onclick="ftPrompt(${t.id})">看工单</button>` : ''}</td>
      </tr>`;
    }).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>目标版本</th><th>标准名称</th><th>流程进度</th><th>接单方</th><th>来源</th><th>回填文件</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <div style="margin-top:10px; font-size:12px; color:var(--muted);">流程：派单中 → 获取标准中 → 回填数据库中 → 已完成 · 鼠标悬停各节点可查看进入时间</div>`;
  } catch (e) { box.innerHTML = `<div class="empty">任务加载失败：${escapeHtml(e.message)}</div>`; }
}

// 四阶段步骤条：当前步高亮、已过步打勾、失败标红；stage_log 提供每步进入时间
function ftStepper(t) {
  const FLOW = [
    { key: 'dispatching', label: '派单中' },
    { key: 'fetching', label: '获取标准中' },
    { key: 'backfilling', label: '回填数据库中' },
    { key: 'done', label: '已完成' },
  ];
  const idx = typeof t.stage_index === 'number' ? t.stage_index : -1;
  const log = t.stage_log || {};
  const failed = t.stage === 'failed' || t.stage === 'cancelled';
  const pending = t.stage === 'pending' || idx < 0;
  const nodes = FLOW.map((s, i) => {
    const time = log[s.key];
    let cls = 'step-node';
    if (failed) cls += (i <= idx && idx >= 0) ? ' step-done' : ' step-idle';
    else if (pending) cls += ' step-idle';
    else if (i < idx) cls += ' step-done';
    else if (i === idx) cls += ' step-active';
    else cls += ' step-idle';
    const mark = cls.includes('step-done') ? '✓' : (i + 1);
    const tip = time ? `${s.label}：${time}` : `${s.label}：未到达`;
    return `<div class="${cls}" title="${escapeHtml(tip)}"><span class="step-dot">${mark}</span><span class="step-label">${s.label}</span></div>`;
  }).join('<span class="step-line"></span>');
  let statusTag = '';
  if (failed) statusTag = `<div class="step-caption step-failed-text">${escapeHtml(t.stage_label || '失败')}${t.note ? ' · ' + escapeHtml(t.note.slice(0, 30)) : ''}</div>`;
  else if (pending) statusTag = '<div class="step-caption">待派单</div>';
  else statusTag = `<div class="step-caption step-current-text">当前：${escapeHtml(t.stage_label || '')}</div>`;
  return `<div class="stepper">${nodes}${statusTag}</div>`;
}

// 轮询后台派单进度，实时刷新任务表，直到完成
async function pollDispatchProgress() {
  const box = $('#ft-progress');
  if (!box) return;
  box.style.display = 'block';
  for (let i = 0; i < 120; i++) {  // 最多 ~2 分钟
    let p;
    try { p = await api('/api/audit/fulltext-tasks/dispatch-progress'); }
    catch (e) { break; }
    const pct = p.total ? Math.round(p.done / p.total * 100) : 0;
    const cur = p.current ? `${p.current.target_code} · ${p.current.stage === 'dispatching' ? '派单中' : '获取标准中'}` : '—';
    box.innerHTML = `<div style="display:flex; justify-content:space-between; font-size:13px; margin-bottom:8px;">
        <strong>后台派单进度</strong><span>${p.done}/${p.total} · ${pct}%</span></div>
      <div class="prog-track"><div class="prog-bar" style="width:${pct}%"></div></div>
      <div style="font-size:12px; color:var(--muted); margin-top:6px;">当前处理：${escapeHtml(cur)}</div>`;
    await loadFulltextTasks();  // 逐单刷新步骤条
    if (!p.running && p.finished_at) { toast(`派单完成：${p.done}/${p.total}`); break; }
    await new Promise(r => setTimeout(r, 700));
  }
}

async function ftAssign(id, assignee) {
  try {
    const r = await api(`/api/audit/fulltext-tasks/${id}/dispatch`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assignee }),
    });
    const hook = r.delivery === 'success' ? ' · webhook 已推送' : r.delivery === 'skipped' ? ' · webhook 未配置' : ` · webhook 失败(${r.delivery_error || ''})`;
    toast(`已派给 ${assignee}${hook}`);
    await loadAudit();
  } catch (e) { toast('派单失败：' + e.message, true); }
}

async function ftPrompt(id) {
  try {
    const d = await api(`/api/audit/fulltext-tasks/${id}/prompt`);
    window.prompt('下面工单可整体复制，喂给 workbuddy / deepseek harness：', d.prompt);
  } catch (e) { toast('读取工单失败：' + e.message, true); }
}

function ftOpenComplete(id, targetCode) {
  const inp = document.createElement('input');
  inp.type = 'file'; inp.accept = '.pdf,application/pdf';
  inp.onchange = async () => {
    if (!inp.files || !inp.files[0]) return;
    const fd = new FormData(); fd.append('file', inp.files[0]);
    try {
      const r = await api(`/api/audit/fulltext-tasks/${id}/complete`, { method: 'POST', body: fd });
      toast(`已回填 ${r.target_code}，标准库已更新`);
      await loadFulltextTasks(); await loadAuditResults(); await loadAuditStats();
    } catch (e) { toast('回填失败：' + e.message, true); }
  };
  inp.click();
}

/* ============ 云端文件夹上传（替代本机原生弹窗与服务器目录浏览） ============ */
function cloudFolderUpload(title, onPick, mode = 'tk2') {
  const picker = document.createElement('input');
  picker.type = 'file';
  picker.multiple = true;
  picker.webkitdirectory = true;
  picker.style.display = 'none';
  document.body.appendChild(picker);
  picker.addEventListener('change', async () => {
    const files = Array.from(picker.files || []);
    picker.remove();
    if (!files.length) return;
    toast(`正在上传 ${files.length} 个文件，请稍候…`);
    const fd = new FormData();
    const paths = [];
    for (const f of files) {
      const rel = (f.webkitRelativePath || f.name).replace(/\\/g, '/');
      const parts = rel.split('/');
      const normalized = parts.length > 1 ? parts.slice(1).join('/') : rel;
      paths.push(normalized);
      fd.append('files', f, normalized);
    }
    fd.append('paths', JSON.stringify(paths));
    try {
      const r = await api('/api/fs/upload-folder', { method: 'POST', body: fd });
      toast(`上传完成：${r.files} 个文件`);
      if (onPick) onPick(r.path);
    } catch (e) {
      toast('上传失败：' + e.message, true);
    }
  });
  toast(`云端模式：请选择本地${mode === 'pictures' ? '趋势图' : '工况数据'}文件夹（批量上传）`);
  picker.click();
}

/* ============ 本机文件夹选择（页面内浏览；原生弹窗不可用时的降级方案） ============ */
function openDirPickerModal({ initial = '', title = '选择文件夹', onPick, mode = 'tk2' } = {}) {
  if (window.PT_CLOUD_MODE) {
    cloudFolderUpload(title, onPick, mode);
    return;
  }
  const old = $('#dirpick-overlay');
  if (old) old.remove();
  const overlay = document.createElement('div');
  overlay.id = 'dirpick-overlay';
  overlay.className = 'dirpick-overlay';
  overlay.innerHTML = `
    <div class="dirpick-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="dirpick-head">
        <div class="dirpick-title">📁 ${escapeHtml(title)}</div>
        <button type="button" class="dirpick-close" id="dirpick-close" title="关闭">×</button>
      </div>
      <div class="dirpick-pathbar">
        <input type="text" id="dirpick-path" placeholder="输入或粘贴本机文件夹路径，回车跳转" autocomplete="off">
        <button type="button" class="btn" id="dirpick-go">转到</button>
      </div>
      <div class="dirpick-quick" id="dirpick-quick"></div>
      <div class="dirpick-hint" id="dirpick-hint" style="display:none;"></div>
      <div class="dirpick-list" id="dirpick-list"><div class="dirpick-empty">加载中…</div></div>
      <div class="dirpick-foot">
        <div class="dirpick-current" id="dirpick-current"></div>
        <div class="dirpick-actions">
          <button type="button" class="btn" id="dirpick-up">↑ 上一级</button>
          <button type="button" class="btn" id="dirpick-cancel">取消</button>
          <button type="button" class="btn primary" id="dirpick-choose">✓ 选择当前文件夹</button>
        </div>
      </div>
    </div>`;
  document.body.appendChild(overlay);

  const pathInput = $('#dirpick-path', overlay);
  const list = $('#dirpick-list', overlay);
  const hint = $('#dirpick-hint', overlay);
  const quick = $('#dirpick-quick', overlay);
  const currentLabel = $('#dirpick-current', overlay);
  const upBtn = $('#dirpick-up', overlay);
  const chooseBtn = $('#dirpick-choose', overlay);
  let state = { path: '', parent: null, hasTk2: false, tk2Cases: 0, imageCount: 0 };
  let seq = 0;

  const close = () => {
    document.removeEventListener('keydown', onKey);
    overlay.remove();
  };
  function onKey(ev) { if (ev.key === 'Escape') close(); }
  function pick(path) {
    if (!path) return;
    close();
    if (typeof onPick === 'function') onPick(path);
  }
  function goToInput() {
    const p = pathInput.value.trim();
    load(p || '');
  }

  async function load(path) {
    const mySeq = ++seq;
    list.innerHTML = '<div class="dirpick-empty">加载中…</div>';
    hint.style.display = 'none';
    try {
      const q = path ? '?path=' + encodeURIComponent(path) : '';
      const d = await api('/api/fs/browse' + q);
      if (mySeq !== seq || !document.body.contains(overlay)) return;
      state = { path: d.path || '', parent: d.parent || null, hasTk2: !!d.has_tk2, tk2Cases: d.tk2_cases || 0, imageCount: d.image_count || 0 };
      pathInput.value = state.path;
      currentLabel.textContent = state.path ? ('当前：' + state.path) : '当前：此电脑';
      upBtn.disabled = !state.parent;
      chooseBtn.disabled = !state.path;

      const chips = ['<button type="button" class="dirpick-chip" data-dir="">💻 此电脑</button>'];
      (d.quick || []).forEach(x => {
        chips.push(`<button type="button" class="dirpick-chip${state.path === x.path ? ' active' : ''}" data-dir="${escapeHtml(x.path)}">${escapeHtml(x.name)}</button>`);
      });
      (d.drives || []).forEach(x => {
        chips.push(`<button type="button" class="dirpick-chip${state.path === x.path ? ' active' : ''}" data-dir="${escapeHtml(x.path)}" title="${escapeHtml(x.name)}">${escapeHtml(x.short || x.name)}</button>`);
      });
      quick.innerHTML = chips.join('');

      if (state.path) {
        hint.style.display = '';
        if (mode === 'pictures') {
          if (state.imageCount > 0) {
            hint.className = 'dirpick-hint ok';
            hint.textContent = `✅ 当前文件夹有 ${state.imageCount} 张图片，可直接点「选择当前文件夹」。`;
          } else {
            hint.className = 'dirpick-hint';
            hint.textContent = '当前文件夹未发现图片（.png / .jpg / .bmp / .tif）：请进入存放趋势图的文件夹后再选择。';
          }
        } else if (state.tk2Cases > 0) {
          hint.className = 'dirpick-hint ok';
          hint.textContent = `✅ 当前文件夹下有 ${state.tk2Cases} 个含 .tk2 的工况子文件夹，可直接点「选择当前文件夹」。`;
        } else if (state.hasTk2) {
          hint.className = 'dirpick-hint ok';
          hint.textContent = '✅ 当前文件夹直接包含 .tk2 文件，可直接点「选择当前文件夹」。';
        } else {
          hint.className = 'dirpick-hint';
          hint.textContent = '当前文件夹未发现 .tk2 文件：请进入存放各工况子文件夹的主文件夹后再选择。';
        }
      }

      if (!state.path) {
        const drives = d.drives || [];
        list.innerHTML = drives.length
          ? drives.map(x => `
            <div class="dirpick-item" data-dir="${escapeHtml(x.path)}">
              <span class="dirpick-ico">💽</span>
              <span class="dirpick-name">${escapeHtml(x.name)}</span>
              <span class="dirpick-enter">打开 →</span>
            </div>`).join('')
          : '<div class="dirpick-empty">未发现可用磁盘</div>';
        return;
      }
      const dirs = d.dirs || [];
      list.innerHTML = dirs.length
        ? dirs.map(x => `
          <div class="dirpick-item" data-dir="${escapeHtml(x.path)}">
            <span class="dirpick-ico">📁</span>
            <span class="dirpick-name">${escapeHtml(x.name)}</span>
            ${mode === 'pictures' ? '' : (x.has_tk2 ? '<span class="dirpick-badge">含 tk2</span>' : '')}
            <button type="button" class="dirpick-enter" data-pick="${escapeHtml(x.path)}">选择</button>
          </div>`).join('')
        : '<div class="dirpick-empty">此文件夹下没有子文件夹</div>';
    } catch (e) {
      if (mySeq !== seq) return;
      if (path && !state.path) {
        toast('路径不可用，已返回此电脑', true);
        load('');
        return;
      }
      list.innerHTML = `<div class="dirpick-empty">无法打开：${escapeHtml(e.message)}</div>`;
      pathInput.value = state.path || '';
      toast(e.message, true);
    }
  }

  pathInput.addEventListener('keydown', ev => {
    if (ev.key === 'Enter') { ev.preventDefault(); goToInput(); }
  });
  $('#dirpick-go', overlay).onclick = goToInput;
  quick.onclick = ev => {
    const chip = ev.target.closest('[data-dir]');
    if (chip) load(chip.dataset.dir || '');
  };
  list.onclick = ev => {
    const pickBtn = ev.target.closest('[data-pick]');
    if (pickBtn) { ev.stopPropagation(); pick(pickBtn.dataset.pick); return; }
    const row = ev.target.closest('[data-dir]');
    if (row) load(row.dataset.dir || '');
  };
  upBtn.onclick = () => { if (state.parent) load(state.parent); };
  chooseBtn.onclick = () => pick(state.path);
  $('#dirpick-close', overlay).onclick = close;
  $('#dirpick-cancel', overlay).onclick = close;
  overlay.addEventListener('mousedown', ev => { if (ev.target === overlay) close(); });
  document.addEventListener('keydown', onKey);

  load(initial || '');
}

/* ============ 火电一次调频（全流程） ============ */
let freqDefaults = null;
let freqJobId = null;
let freqLastJob = null;
let freqPollTimer = null;

async function renderFrequency() {
  const content = $('#content');
  content.innerHTML = `
    <div class="dcs-backbar"><button class="btn" id="freq-back">← 返回生产工具</button></div>
    <div class="card">
      <div class="card-title">🔥 火电一次调频全流程</div>
      <p style="color:var(--muted);font-size:13px;margin:0 0 16px;">
        TK2 原生录波 → data 数据与曲线图 → 17 项指标计算判定 → 按转差重命名 → Word 模板填表（单工况报告 / 多工况汇总报告）。
        主文件夹下每个工况一个子文件夹；参数、控制方式与 7 类检索词均可调。
      </p>
      <div id="freq-body"><div class="empty"><div class="big">⏳</div>加载参数…</div></div>
    </div>`;
  $('#freq-back').onclick = () => navigate('tools');
  try {
    freqDefaults = await api('/api/frequency/defaults');
    renderFreqForm();
    loadFreqReports();
  } catch (e) {
    $('#freq-body').innerHTML = `<div class="empty" style="color:#c0392b;">参数加载失败：${escapeHtml(e.message)}</div>`;
  }
}

function freqGroupInputs() {
  const order = freqDefaults.group_order || Object.keys(freqDefaults.groups || {});
  return order.map(cat => {
    const words = (freqDefaults.groups && freqDefaults.groups[cat]) || [];
    return `<div class="freq-kw-row">
      <label>${escapeHtml(cat)}</label>
      <input type="text" data-kw="${escapeHtml(cat)}" value="${escapeHtml(words.join('、'))}" placeholder="多个词用逗号/顿号分隔">
    </div>`;
  }).join('');
}

function updateFreqTplTip() {
  const tip = $('#freq-tpl-tip');
  if (!tip) return;
  const mode = document.querySelector('input[name="freq-tpl-mode"]:checked')?.value || 'default';
  const file = $('#freq-template-file')?.files?.[0];
  const ready = !!(freqDefaults && freqDefaults.template_ready);
  const path = (freqDefaults && (freqDefaults.template_path || freqDefaults.template_name)) || '（未找到）';
  if (mode === 'custom') {
    tip.textContent = file
      ? `本次使用自定义模板：${file.name}；不选择文件时仍使用默认模板`
      : `请选择 .docx 模板文件；不选择文件时仍使用默认模板：${path}`;
  } else {
    tip.textContent = ready
      ? `默认模板：${path}（未选择其他模板时直接使用此文件）`
      : `默认模板缺失：${path}，请检查文件或选择其他模板`;
  }
}

function renderFreqForm() {
  const body = $('#freq-body');
  const d = freqDefaults.params;
  const modeOpts = (freqDefaults.modes || []).map(m =>
    `<option value="${escapeHtml(m)}" ${m === freqDefaults.default_mode ? 'selected' : ''}>${escapeHtml(m)}</option>`).join('');
  const pcts = (freqDefaults.deadzone_pcts || []).map(p => `<option value="${p}">${p}</option>`).join('');
  body.innerHTML = `
    <div class="freq-section">
      <div class="freq-sec-title">① 数据与运行设置</div>
      <div class="freq-row">
        <label>主文件夹（含各工况子文件夹）<span>*</span></label>
        <div class="freq-path-row">
          <input type="text" id="freq-root" placeholder="如 F:\\华能1024一次调频\\华能福州3号机组调频建模25.10.20" autocomplete="off">
          <button type="button" class="btn primary" id="freq-root-pick">📁 选择文件夹</button>
          <button type="button" class="btn" id="freq-root-browse" title="在页面内浏览本机文件夹">目录浏览</button>
        </div>
        <div class="freq-path-tip">点击「选择文件夹」弹出系统文件夹选择窗口；若窗口未出现，可点「目录浏览」在页面内选择。</div>
      </div>
      <div class="freq-grid">
        <div class="freq-field"><label>额定负荷 Pn (MW)</label><input type="number" step="any" id="freq-pn" value="${d.pn}"></div>
        <div class="freq-field"><label>额定转速 n0 (r/min)</label><input type="number" step="any" id="freq-n0" value="${d.n0}"></div>
        <div class="freq-field"><label>不等率 δ (%)</label><input type="number" step="any" id="freq-droop" value="${d.droop_pct}"></div>
        <div class="freq-field"><label>死区 (r/min)</label><input type="number" step="any" id="freq-deadband" value="${d.deadband}"></div>
        <div class="freq-field"><label>稳态取数起点 (s)</label><input type="number" step="any" id="freq-pss-start" value="${d.pss_start}"></div>
        <div class="freq-field"><label>稳态取数终点 (s)</label><input type="number" step="any" id="freq-pss-end" value="${d.pss_end}"></div>
        <div class="freq-field"><label>控制方式（图名/标题）</label><select id="freq-mode">${modeOpts}</select></div>
        <div class="freq-field"><label>试验名称</label><input type="text" id="freq-test-name" value="${escapeHtml(d.test_name)}"></div>
        <div class="freq-field"><label>输出后缀</label><input type="text" id="freq-suffix" value="${escapeHtml(d.suffix)}"></div>
        <div class="freq-field"><label>仅处理工况名（留空=全部）</label><input type="text" id="freq-case" placeholder="如 75"></div>
        <div class="freq-field"><label>工况百分比覆盖（留空=推断）</label><input type="text" id="freq-pct" placeholder="如 75、100"></div>
        <div class="freq-field"><label>死区工况百分比</label><select id="freq-dz-pct"><option value="">自动判定</option>${pcts}</select></div>
      </div>
      <div class="freq-checks">
        <label><input type="checkbox" id="freq-skip-tk2"> 跳过 TK2（直接处理已有 data 文件夹）</label>
        <label><input type="checkbox" id="freq-combined" checked> 生成多工况汇总报告（全部工况合并为一份 Word）</label>
        <label><input type="checkbox" id="freq-dz-enabled" checked> 分析主文件夹死区 tk2（只出图片，替换模板附图1）</label>
      </div>
      <div class="freq-grid">
        <div class="freq-field freq-span-2">
          <label>Word 模板（不选择时自动使用默认模板）</label>
          <div class="freq-tpl-opts">
            <label class="freq-tpl-opt"><input type="radio" name="freq-tpl-mode" value="default" checked> 使用默认模板</label>
            <label class="freq-tpl-opt"><input type="radio" name="freq-tpl-mode" value="custom"> 选择其他模板</label>
            <input type="file" id="freq-template-file" accept=".docx">
          </div>
          <div class="freq-path-tip freq-tpl-tip" id="freq-tpl-tip"></div>
        </div>
        <div class="freq-field freq-span-2"><label>死区验证附图（可选；指定后不运行死区分析程序）</label>
          <input type="file" id="freq-dz-file" accept=".bmp,.png,.jpg,.jpeg"></div>
      </div>
      ${freqDefaults.template_ready ? '' : '<div class="sf6-warn" style="margin-top:10px;">⚠ 默认模板缺失，请选择其他 Word 模板后再运行。</div>'}
    </div>

    <div class="freq-section">
      <div class="freq-sec-title">② TK2 通道检索词（7 类，模糊包含匹配）</div>
      <div class="freq-kw-grid">${freqGroupInputs()}</div>
      <div style="margin-top:8px;"><button class="btn" id="freq-kw-reset">恢复默认检索词</button></div>
    </div>

    <div style="display:flex;align-items:center;gap:10px;margin:16px 0;">
      <button class="btn primary" id="freq-run">▶️ 开始全流程运行</button>
      <span id="freq-status" style="color:var(--muted);font-size:13px;">就绪</span>
    </div>
    <div id="freq-job-result"></div>
    <div class="freq-section" id="freq-log-wrap" style="display:none;">
      <div class="freq-sec-title">运行日志</div>
      <pre id="freq-log" class="freq-log"></pre>
    </div>

    <div class="card" style="margin-top:20px;box-shadow:none;border-style:dashed;">
      <div class="card-title">已生成报告
        <button class="btn danger" id="freq-list-clear" style="margin-left:auto;">🗑️ 一键删除</button>
        <button class="btn" id="freq-list-refresh" style="margin-left:8px;">刷新</button>
      </div>
      <div id="freq-report-list"></div>
    </div>`;

  $('#freq-run').onclick = runFreqFlow;
  $('#freq-root-pick').onclick = pickFreqRootFolder;
  $('#freq-root-browse').onclick = openFreqRootBrowser;
  document.querySelectorAll('input[name="freq-tpl-mode"]').forEach(r => {
    r.onchange = () => {
      const fileInput = $('#freq-template-file');
      // 切回默认模板时清掉已选的自定义文件，确保「不选择即用默认模板」
      if (r.checked && r.value === 'default' && fileInput) fileInput.value = '';
      updateFreqTplTip();
    };
  });
  const tplFile = $('#freq-template-file');
  if (tplFile) {
    tplFile.onchange = () => {
      if (tplFile.files && tplFile.files.length) {
        const custom = document.querySelector('input[name="freq-tpl-mode"][value="custom"]');
        if (custom) custom.checked = true;
      }
      updateFreqTplTip();
    };
  }
  updateFreqTplTip();
  $('#freq-kw-reset').onclick = () => {
    const g = freqDefaults.groups || {};
    document.querySelectorAll('[data-kw]').forEach(inp => { inp.value = (g[inp.dataset.kw] || []).join('、'); });
    toast('已恢复默认检索词');
  };
  $('#freq-list-refresh').onclick = loadFreqReports;
  $('#freq-list-clear').onclick = clearAllFreqReports;

  if (freqJobId) pollFreqJob(freqJobId);
  else if (freqLastJob) showFreqJob(freqLastJob);
}

function collectFreqPayload() {
  const groups = {};
  document.querySelectorAll('[data-kw]').forEach(inp => {
    const words = inp.value.split(/[,，、;；\s]+/).map(s => s.trim()).filter(Boolean);
    if (words.length) groups[inp.dataset.kw] = words;
  });
  const val = id => { const el = $('#' + id); return el ? el.value.trim() : ''; };
  return {
    root: val('freq-root'),
    pn: val('freq-pn'),
    n0: val('freq-n0'),
    droop_pct: val('freq-droop'),
    deadband: val('freq-deadband'),
    pss_start: val('freq-pss-start'),
    pss_end: val('freq-pss-end'),
    mode: val('freq-mode'),
    test_name: val('freq-test-name'),
    suffix: val('freq-suffix'),
    case: val('freq-case'),
    pct: val('freq-pct'),
    skip_tk2: $('#freq-skip-tk2').checked,
    combined: $('#freq-combined').checked,
    deadzone_enabled: $('#freq-dz-enabled').checked,
    deadzone_pct: val('freq-dz-pct'),
    groups,
  };
}

/* ---------- 主文件夹选择：原生弹窗优先，失败降级为页面内目录浏览 ---------- */
function openFreqRootBrowser() {
  const input = $('#freq-root');
  openDirPickerModal({
    initial: input ? input.value.trim() : '',
    title: '选择主文件夹（含各工况子文件夹）',
    onPick: path => {
      const el = $('#freq-root');
      if (el) {
        el.value = path;
        el.dispatchEvent(new Event('input', { bubbles: true }));
      }
      toast('已选择主文件夹');
    },
  });
}

async function pickFreqRootFolder() {
  const input = $('#freq-root');
  const btn = $('#freq-root-pick');
  if (!input || !btn) return;
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = '等待选择…';
  toast(window.PT_CLOUD_MODE ? '云端模式：即将打开本地文件夹上传窗口…' : '请在弹出的系统窗口中选择主文件夹…');
  let fallback = false;
  try {
    const r = await api('/api/fs/pick-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ initial: input.value.trim() }),
    });
    if (r.path) {
      input.value = r.path;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      toast('已选择主文件夹');
      return;
    }
    if (r.cancelled) { toast('已取消选择'); return; }
    // 原生窗口不可用（如非桌面环境）：降级为页面内目录浏览
    fallback = true;
    toast('系统选择窗口不可用，已切换到页面内浏览', true);
  } catch (e) {
    if (e.status === 409) { toast(e.message, true); return; }
    fallback = true;
    toast('系统选择窗口打开失败，已切换到页面内浏览', true);
  } finally {
    const b = $('#freq-root-pick');
    if (b) { b.disabled = false; b.textContent = oldText; }
  }
  if (fallback) openFreqRootBrowser();
}

async function runFreqFlow() {
  const payload = collectFreqPayload();
  if (!payload.root) { toast('请填写主文件夹路径', true); return; }
  const btn = $('#freq-run');
  btn.disabled = true; btn.textContent = '提交中…';
  const status = $('#freq-status');
  const resultBox = $('#freq-job-result');
  const logWrap = $('#freq-log-wrap');
  const logBox = $('#freq-log');
  resultBox.innerHTML = '';
  logBox.textContent = '';
  logWrap.style.display = '';
  status.textContent = '正在启动…';
  try {
    const fd = new FormData();
    fd.append('payload', JSON.stringify(payload));
    const tplMode = document.querySelector('input[name="freq-tpl-mode"]:checked')?.value || 'default';
    const tplInput = $('#freq-template-file');
    const tpl = tplMode === 'custom' && tplInput ? tplInput.files[0] : null;
    if (tpl) fd.append('template', tpl, tpl.name);
    const dz = $('#freq-dz-file').files[0];
    if (dz) fd.append('deadzone_pic', dz, dz.name);
    const r = await api('/api/frequency/run', { method: 'POST', body: fd });
    freqJobId = r.job_id;
    freqLastJob = null;
    pollFreqJob(r.job_id);
  } catch (e) {
    status.textContent = '启动失败';
    resultBox.innerHTML = `<div class="sf6-warn">启动失败：${escapeHtml(e.message)}</div>`;
    btn.disabled = false; btn.textContent = '▶️ 开始全流程运行';
    toast('启动失败：' + e.message, true);
  }
}

function pollFreqJob(jobId) {
  if (freqPollTimer) clearTimeout(freqPollTimer);
  const tick = async () => {
    if (freqJobId !== jobId) return;
    try {
      const j = await api('/api/frequency/jobs/' + encodeURIComponent(jobId));
      const logBox = $('#freq-log');
      if (logBox) { logBox.textContent = (j.logs || []).join('\n'); logBox.scrollTop = logBox.scrollHeight; }
      const logWrap = $('#freq-log-wrap');
      if (logWrap && logWrap.style.display === 'none') logWrap.style.display = '';
      const status = $('#freq-status');
      if (status) status.textContent = j.status === 'running' ? '运行中…' : (j.status === 'done' ? '已完成' : '失败');
      if (j.status === 'running') {
        freqPollTimer = setTimeout(tick, 1000);
        return;
      }
      freqLastJob = j;
      const btn = $('#freq-run');
      if (btn) { btn.disabled = false; btn.textContent = '▶️ 开始全流程运行'; }
      showFreqJob(j);
      loadFreqReports();
      toast(j.status === 'done' ? '全流程完成' : '运行失败', j.status !== 'done');
    } catch (e) {
      if (freqPollTimer) clearTimeout(freqPollTimer);
      const btn = $('#freq-run');
      if (btn) { btn.disabled = false; btn.textContent = '▶️ 开始全流程运行'; }
      const status = $('#freq-status'); if (status) status.textContent = '查询失败';
      toast('查询任务失败：' + e.message, true);
    }
  };
  tick();
}

function showFreqJob(j) {
  const box = $('#freq-job-result');
  if (!box) return;
  if (j.status === 'running') {
    box.innerHTML = '<div class="freq-running">⏳ 正在处理，请查看下方实时日志…</div>';
    return;
  }
  if (j.status === 'failed') {
    box.innerHTML = `<div class="sf6-warn">运行失败：${escapeHtml(j.error || '未知错误')}</div>`;
    return;
  }
  const r = j.result || {};
  const files = (r.files || []).map(f =>
    `<a class="file-link" href="/api/frequency/reports/${encodeURIComponent(f)}/download">↓ ${escapeHtml(f)}</a>`).join('');
  const warns = (r.warnings || []).map(w => `<li>${escapeHtml(w)}</li>`).join('');
  box.innerHTML = `
    <div class="sf6-ok">
      ✅ 全流程完成：成功 <b>${r.done ?? 0}/${r.cases ?? 0}</b> 个工况
      （TK2 成功 ${r.tk2_ok ?? 0}，失败 ${r.tk2_fail ?? 0}）${r.combined ? ' · 已生成多工况汇总报告' : ''}
    </div>
    ${warns ? `<div class="sf6-warn" style="margin-top:10px;">提示：<ul style="margin:6px 0 0 18px;padding:0;">${warns}</ul></div>` : ''}
    ${files ? `<div class="sf6-dl-list" style="margin-top:10px;">${files}</div>` : ''}`;
}

async function loadFreqReports() {
  const box = $('#freq-report-list');
  if (!box) return;
  try {
    const d = await api('/api/frequency/reports');
    if (!d.items.length) { box.innerHTML = '<div class="empty">暂无已生成报告</div>'; return; }
    box.innerHTML = `<table><thead><tr><th>文件名</th><th>大小</th><th>生成时间</th><th>操作</th></tr></thead><tbody>
      ${d.items.map(x => `<tr>
        <td style="word-break:break-all;">${escapeHtml(x.name)}</td>
        <td>${(x.size / 1024).toFixed(0)} KB</td>
        <td>${fmtTime(x.modified * 1000)}</td>
        <td>
          <a class="file-link" href="/api/frequency/reports/${encodeURIComponent(x.name)}/download">下载</a>
          <button class="btn danger" data-fdel="${escapeHtml(x.name)}" style="margin-left:8px;padding:3px 10px;font-size:12px;">删除</button>
        </td>
      </tr>`).join('')}
    </tbody></table>`;
    box.querySelectorAll('[data-fdel]').forEach(btn => {
      btn.onclick = () => deleteFreqReport(btn.dataset.fdel);
    });
  } catch (e) { box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`; }
}

async function deleteFreqReport(name) {
  if (!window.confirm(`确定删除报告「${name}」吗？此操作不可撤销。`)) return;
  try {
    await api(`/api/frequency/reports/${encodeURIComponent(name)}`, { method: 'DELETE' });
    toast('报告已删除');
    await loadFreqReports();
  } catch (e) { toast('删除失败：' + e.message, true); }
}

async function clearAllFreqReports() {
  const btn = $('#freq-list-clear');
  try {
    const d = await api('/api/frequency/reports');
    if (!d.items.length) { toast('暂无已生成报告'); return; }
    if (!window.confirm(`确定删除全部 ${d.items.length} 份报告吗？此操作不可撤销。`)) return;
    if (btn) { btn.disabled = true; btn.textContent = '删除中…'; }
    let ok = 0;
    for (const x of d.items) {
      try { await api(`/api/frequency/reports/${encodeURIComponent(x.name)}`, { method: 'DELETE' }); ok += 1; }
      catch (e) { /* 单份失败继续 */ }
    }
    toast(ok === d.items.length ? `已删除 ${ok} 份报告` : `已删除 ${ok} 份，${d.items.length - ok} 份失败`, ok !== d.items.length);
    await loadFreqReports();
  } catch (e) { toast('读取报告列表失败：' + e.message, true); }
  finally { if (btn) { btn.disabled = false; btn.textContent = '🗑️ 一键删除'; } }
}

/* ============ 模拟量扰动试验 ============ */
let analogMeta = null;
let analogUpload = null;      // 步骤①解析结果：{upload_id, source_name, records, ...}
let analogConfirmed = null;   // 步骤②确认与判定结果
let analogNames = [];         // 每条记录的确认后名称（跨步骤保存）
let analogLookups = [];       // 每条记录当前的规则检索结果
let analogParams = { unit: '', heater_type: '卧式' };
let analogPic = { dir: '', preview: null, manual: {} };  // manual: {"系统||组索引": 文件名}
let analogGenJob = null;      // 生成任务状态快照
let analogLastRun = null;
let analogPollTimer = null;
let analogLookupTimers = {};

async function renderAnalog() {
  const content = $('#content');
  content.innerHTML = `
    <div class="dcs-backbar"><button class="btn" id="analog-back">← 返回生产工具</button></div>
    <div class="card">
      <div class="card-title">📈 模拟量定值扰动试验</div>
      <p style="color:var(--muted);font-size:13px;margin:0 0 16px;">
        上传原始记录（扫描 PDF / 结构化 Markdown）→ OCR 解析并核对系统名称（实时检索作业指导书规则）→
        匹配趋势图并补选缺图 → 按模板生成模拟量扰动试验报告与过程文件（明细表、判定表、Excel、汇总 Word、附图附录）。
      </p>
      <div class="sf6-steps" id="analog-steps">
        <button class="sf6-step active" data-astep="1">① 上传原始记录</button>
        <button class="sf6-step" data-astep="2">② 核对系统名称与判定</button>
        <button class="sf6-step" data-astep="3">③ 趋势图与生成</button>
        <button class="sf6-step" data-astep="4">④ 结果与下载</button>
      </div>
      <div id="analog-body"><div class="empty"><div class="big">⏳</div>加载配置…</div></div>
    </div>
    <div class="card" style="margin-top:20px;box-shadow:none;border-style:dashed;">
      <div class="card-title">已生成报告
        <button class="btn danger" id="analog-list-clear" style="margin-left:auto;">🗑️ 一键删除</button>
        <button class="btn" id="analog-list-refresh" style="margin-left:8px;">刷新</button>
      </div>
      <div id="analog-run-list"></div>
    </div>`;

  $('#analog-back').onclick = () => navigate('tools');
  content.querySelectorAll('[data-astep]').forEach(b => {
    b.onclick = () => analogGoStep(Number(b.dataset.astep));
  });
  $('#analog-list-refresh').onclick = loadAnalogRuns;
  $('#analog-list-clear').onclick = clearAnalogRuns;
  try {
    analogMeta = await api('/api/analog/meta');
    if (!analogParams.unit) analogParams.unit = analogMeta.default_unit || '7号机组';
    analogParams.heater_type = analogParams.heater_type || analogMeta.default_heater_type || '卧式';
    analogGoStep(1);
    loadAnalogRuns();
  } catch (e) {
    $('#analog-body').innerHTML = `<div class="empty" style="color:#c0392b;">配置加载失败：${escapeHtml(e.message)}</div>`;
  }
}

function analogGoStep(n) {
  document.querySelectorAll('[data-astep]').forEach(x => {
    x.classList.toggle('active', Number(x.dataset.astep) === n);
  });
  renderAnalogStep(n);
}

function renderAnalogStep(n) {
  const body = $('#analog-body');
  if (!body) return;
  // 离开步骤②前把当前输入同步进状态，避免切换步骤丢失
  if ($('#analog-rec-tbody')) syncAnalogFromDom();
  if (n === 1) return renderAnalogUpload(body);
  if (n === 2) return renderAnalogConfirm(body);
  if (n === 3) return renderAnalogPictures(body);
  return renderAnalogResult(body);
}

function syncAnalogFromDom() {
  if (!analogUpload) return;
  document.querySelectorAll('#analog-rec-tbody [data-arec]').forEach(inp => {
    const i = Number(inp.dataset.arec);
    if (analogNames[i] !== undefined) analogNames[i] = inp.value;
  });
  const unitEl = $('#analog-unit');
  if (unitEl) analogParams.unit = unitEl.value.trim();
  const htEl = $('#analog-heater');
  if (htEl) analogParams.heater_type = htEl.value;
}

/* ---------- 步骤①：上传原始记录并解析 ---------- */
function renderAnalogUpload(body) {
  const ready = analogMeta && analogMeta.template_ready;
  body.innerHTML = `
    ${ready ? '' : `<div class="sf6-warn">⚠ 报告模板缺失（${escapeHtml((analogMeta && analogMeta.template_name) || '')}），无法生成报告，请联系管理员。</div>`}
    <div class="sf6-upload" id="analog-drop">
      <div class="big">📄</div>
      <div>点击选择或拖拽原始记录到这里（扫描 PDF / 结构化 Markdown）</div>
      <div style="font-size:12px;margin-top:6px;">PDF 会调用扫描全能王 OCR 识别为结构化 Markdown；已有 OCR 结果可直接上传 .md</div>
      <input type="file" id="analog-file" accept=".pdf,.md,.markdown,.txt" style="display:none;">
    </div>
    <div id="analog-parse-status" style="margin-top:12px;color:var(--muted);font-size:13px;"></div>
    <div id="analog-parse-log-wrap" style="display:none;margin-top:8px;"><pre id="analog-parse-log" class="freq-log"></pre></div>
    <div id="analog-parse-preview"></div>`;

  const pick = $('#analog-file');
  const drop = $('#analog-drop');
  drop.onclick = () => pick.click();
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('drag'); };
  drop.ondragleave = () => drop.classList.remove('drag');
  drop.ondrop = e => {
    e.preventDefault(); drop.classList.remove('drag');
    if (e.dataTransfer.files[0]) doAnalogParse(e.dataTransfer.files[0]);
  };
  pick.onchange = () => { if (pick.files[0]) doAnalogParse(pick.files[0]); };

  if (analogUpload) {
    $('#analog-parse-status').innerHTML = `<span style="color:#1e7a3c;">✅ 已解析：${escapeHtml(analogUpload.source_name)}（可重新上传替换）</span>`;
    $('#analog-parse-preview').innerHTML = analogParseSummaryHtml(analogUpload);
    bindAnalogSummaryNext();
  }
}

function analogParseSummaryHtml(u) {
  const meta = u.meta || {};
  return `<div class="sf6-ok">
    ✅ 解析完成：<b>${escapeHtml(u.source_name)}</b> — <b>${u.count}</b> 组有效扰动 / <b>${u.system_count}</b> 个系统
    ${u.test_date ? ` · 测试日期 ${escapeHtml(u.test_date)}` : ''}
    ${meta.standard ? `<div style="margin-top:6px;font-size:12px;color:var(--muted);">试验依据：${escapeHtml(meta.standard)}</div>` : ''}
  </div>
  <div style="margin-top:12px;"><button class="btn primary" id="analog-parse-next">下一步：核对系统名称 →</button></div>`;
}

function bindAnalogSummaryNext() {
  const btn = $('#analog-parse-next');
  if (btn) btn.onclick = () => analogGoStep(2);
}

async function doAnalogParse(file) {
  const status = $('#analog-parse-status');
  const preview = $('#analog-parse-preview');
  const logWrap = $('#analog-parse-log-wrap');
  const logBox = $('#analog-parse-log');
  analogUpload = null; analogConfirmed = null; analogNames = []; analogLookups = [];
  analogPic = { dir: '', preview: null, manual: {} };
  analogGenJob = null; analogLastRun = null;
  preview.innerHTML = '';
  if (logBox) logBox.textContent = '';
  status.textContent = file.name.toLowerCase().endsWith('.pdf')
    ? `正在上传并识别（扫描全能王 OCR）：${file.name}，PDF 页数较多时约需 1–2 分钟…`
    : `正在上传并解析：${file.name}…`;
  try {
    const fd = new FormData();
    fd.append('file', file, file.name);
    const r = await api('/api/analog/parse', { method: 'POST', body: fd });
    pollAnalogParse(r.job_id);
  } catch (e) {
    status.innerHTML = `<span style="color:#c0392b;">上传失败：${escapeHtml(e.message)}</span>`;
    toast('上传失败：' + e.message, true);
  }
}

function pollAnalogParse(jobId) {
  if (analogPollTimer) clearTimeout(analogPollTimer);
  const tick = async () => {
    try {
      const j = await api('/api/analog/jobs/' + encodeURIComponent(jobId));
      const logBox = $('#analog-parse-log');
      const logWrap = $('#analog-parse-log-wrap');
      if (logBox) {
        if (logWrap) logWrap.style.display = '';
        logBox.textContent = (j.logs || []).join('\n');
        logBox.scrollTop = logBox.scrollHeight;
      }
      const status = $('#analog-parse-status');
      if (j.status === 'running') {
        if (status) status.textContent = '⏳ 正在识别与解析，请稍候…';
        analogPollTimer = setTimeout(tick, 1200);
        return;
      }
      if (j.status === 'failed') {
        if (status) status.innerHTML = `<span style="color:#c0392b;">解析失败：${escapeHtml(j.error || '未知错误')}</span>`;
        if ($('#analog-parse-preview')) $('#analog-parse-preview').innerHTML = '';
        toast('解析失败：' + (j.error || '未知错误'), true);
        return;
      }
      const res = j.result || {};
      analogUpload = res;
      analogNames = (res.records || []).map(r => r.system);
      analogLookups = (res.records || []).map(r => r.lookup || {});
      // 按文件名中的「N号机」推断机组名称，未识别时用平台默认
      const m = String(res.source_name || '').match(/(\d+\s*号机)/);
      analogParams.unit = m ? (m[1].replace(/\s+/g, '') + '组') : ((analogMeta && analogMeta.default_unit) || '7号机组');
      if (status) status.innerHTML = `<span style="color:#1e7a3c;">✅ 解析完成</span>`;
      if ($('#analog-parse-preview')) {
        $('#analog-parse-preview').innerHTML = analogParseSummaryHtml(res);
        bindAnalogSummaryNext();
      }
      toast('原始记录解析完成');
    } catch (e) {
      if (analogPollTimer) clearTimeout(analogPollTimer);
      const status = $('#analog-parse-status');
      if (status) status.innerHTML = `<span style="color:#c0392b;">查询解析任务失败：${escapeHtml(e.message)}</span>`;
      toast('查询解析任务失败：' + e.message, true);
    }
  };
  tick();
}

/* ---------- 步骤②：核对系统名称与指导书判定 ---------- */
function renderAnalogConfirm(body) {
  if (!analogUpload) {
    body.innerHTML = '<div class="empty"><div class="big">📄</div>尚未上传原始记录，请先完成「① 上传原始记录」。</div>';
    return;
  }
  const recs = analogUpload.records || [];
  if (analogNames.length !== recs.length) {
    analogNames = recs.map(r => r.system);
    analogLookups = recs.map(r => r.lookup || {});
  }
  const unitVal = escapeHtml(analogParams.unit || (analogMeta && analogMeta.default_unit) || '7号机组');
  const heater = analogParams.heater_type || '卧式';
  const htOpts = ((analogMeta && analogMeta.heater_types) || ['卧式', '立式']).map(x =>
    `<option value="${escapeHtml(x)}" ${x === heater ? 'selected' : ''}>${escapeHtml(x)}</option>`).join('');
  const rows = recs.map((r, i) => `
    <tr>
      <td>${escapeHtml(r.page)}-${escapeHtml(r.group_no)}</td>
      <td class="analog-orig">${escapeHtml(r.system || '（未识别）')}</td>
      <td><input type="text" class="analog-name-input" data-arec="${i}" value="${escapeHtml(analogNames[i] || '')}" placeholder="填写规范系统名称"></td>
      <td>${escapeHtml(r.start_time || '—')}</td>
      <td>${escapeHtml(r.disturbance || '—')}${r.after_setpoint ? `<div class="analog-sub">设定后 ${escapeHtml(r.after_setpoint)}</div>` : ''}</td>
      <td id="analog-lookup-${i}" class="analog-lookup">${analogLookupCellHtml(i)}</td>
    </tr>`).join('');

  body.innerHTML = `
    <div class="freq-section">
      <div class="freq-sec-title">核对识别出的系统名称（可直接修改，修改后实时检索指导书规则）</div>
      <div class="freq-grid" style="grid-template-columns:repeat(3,1fr);">
        <div class="freq-field"><label>机组名称（写入报告试验内容与结论）</label>
          <input type="text" id="analog-unit" value="${unitVal}"></div>
        <div class="freq-field"><label>加热器型式（水位系统判定口径）</label>
          <select id="analog-heater">${htOpts}</select></div>
        <div class="freq-field"><label>作业指导书规则</label>
          <input type="text" value="${escapeHtml((analogMeta && analogMeta.rule_source) || '')}" disabled title="${escapeHtml((analogMeta && analogMeta.rule_edition) || '')}"></div>
      </div>
      <div class="freq-path-tip" style="margin-top:8px;">
        来源：${escapeHtml(analogUpload.source_name)}${analogUpload.test_date ? ` · 测试日期：${escapeHtml(analogUpload.test_date)}` : ''}；
        同名系统会自动归为一组并重新编号，请确保同一系统的写法一致（如「3A 低加水位控制」与「3A低加水位控制」）。
      </div>
    </div>
    <div class="analog-table-wrap">
      <table class="analog-tbl">
        <thead><tr><th>页-组</th><th>识别名称</th><th style="min-width:200px;">确认后名称</th><th>开始时间</th><th>扰动变化</th><th style="min-width:260px;">规则与品质标准 / 判定</th></tr></thead>
        <tbody id="analog-rec-tbody">${rows}</tbody>
      </table>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;align-items:center;">
      <button class="btn" id="analog-back-step1">← 上一步</button>
      <button class="btn" id="analog-confirm-preview">🔍 预览判定结果</button>
      <button class="btn primary" id="analog-to-pictures">下一步：趋势图与生成 →</button>
      <span id="analog-confirm-status" class="freq-path-tip"></span>
    </div>
    <div id="analog-confirm-result" style="margin-top:12px;">${analogConfirmSummaryHtml(analogConfirmed)}</div>`;

  $('#analog-back-step1').onclick = () => analogGoStep(1);
  $('#analog-confirm-preview').onclick = () => analogRunConfirm(false);
  $('#analog-to-pictures').onclick = () => analogRunConfirm(true);
  const unitEl = $('#analog-unit');
  if (unitEl) unitEl.oninput = () => {
    analogParams.unit = unitEl.value.trim();
    markAnalogStale();
  };
  const htEl = $('#analog-heater');
  if (htEl) htEl.onchange = () => {
    analogParams.heater_type = htEl.value;
    markAnalogStale();
  };
  body.querySelectorAll('[data-arec]').forEach(inp => {
    inp.oninput = () => {
      const i = Number(inp.dataset.arec);
      analogNames[i] = inp.value;
      markAnalogStale();
      clearTimeout(analogLookupTimers[i]);
      analogLookupTimers[i] = setTimeout(() => analogLiveLookup(i, inp.value), 300);
    };
  });
}

function markAnalogStale() {
  if (analogConfirmed) {
    analogConfirmed = null;
    analogPic.preview = null;
    analogPic.manual = {};
  }
  const box = $('#analog-confirm-result');
  if (box) box.innerHTML = '';
  // 清除表格中旧的判定标签，仅保留规则标准
  if (analogUpload) {
    (analogUpload.records || []).forEach((_, i) => {
      const cell = document.getElementById('analog-lookup-' + i);
      if (cell) cell.innerHTML = analogLookupCellHtml(i);
    });
  }
}

function analogLookupCellHtml(i) {
  const rec = (analogUpload && analogUpload.records && analogUpload.records[i]) || {};
  const lu = (analogLookups && analogLookups[i]) || rec.lookup || {};
  const matched = !!lu['命中规则'] && lu['命中规则'] !== '未匹配';
  let html = matched
    ? `<div class="analog-lu-rule">${escapeHtml(lu['命中规则'])}</div><div class="analog-lu-std">${escapeHtml(lu['品质标准'] || '')}</div>`
    : '<div class="analog-lu-bad">未匹配指导书规则，请核对系统名称</div>';
  const confirmedRec = analogConfirmed && analogConfirmed.records && analogConfirmed.records[i];
  if (confirmedRec) {
    const verdict = confirmedRec.verdict || '';
    const cls = verdict === '符合' ? 'ok' : (verdict === '不符合' ? 'bad' : 'waits');
    html += `<div class="analog-verdict ${cls}">判定：${escapeHtml(verdict)}${confirmedRec.variant ? '·' + escapeHtml(confirmedRec.variant) : ''}</div>`;
    const note = confirmedRec.judgement && confirmedRec.judgement['说明'];
    if (note) html += `<div class="analog-judge-note">${escapeHtml(note)}</div>`;
  }
  if (rec.warnings && rec.warnings.length) {
    html += rec.warnings.map(w => `<div class="analog-rec-warn">⚠ ${escapeHtml(w)}</div>`).join('');
  }
  return html;
}

async function analogLiveLookup(i, name) {
  const cell = document.getElementById('analog-lookup-' + i);
  const rec = (analogUpload && analogUpload.records && analogUpload.records[i]) || {};
  if (!String(name || '').trim()) {
    analogLookups[i] = { '命中规则': '未匹配', '品质标准': '' };
    if (cell) cell.innerHTML = analogLookupCellHtml(i);
    return;
  }
  try {
    const lu = await api(`/api/analog/lookup?name=${encodeURIComponent(name)}&unit=${encodeURIComponent(rec.unit || '')}`);
    analogLookups[i] = lu;
    if (cell) cell.innerHTML = analogLookupCellHtml(i);
  } catch (e) { /* 检索失败保持原提示 */ }
}

function analogVerdictBadges(verdicts) {
  const keys = Object.keys(verdicts || {});
  if (!keys.length) return '—';
  return keys.map(k => {
    const cls = k === '符合' ? 'ok' : (k === '不符合' ? 'bad' : 'waits');
    return `<span class="analog-vbadge ${cls}">${escapeHtml(k)} ${verdicts[k]} 组</span>`;
  }).join(' ');
}

function analogConfirmSummaryHtml(c) {
  if (!c) return '';
  const s = c.summary || {};
  const poor = (c.qualities || []).filter(q => q['调节品质'] === '欠佳');
  const poorHtml = poor.length
    ? `<div class="sf6-warn" style="margin-top:10px;">⚠ 系统调节品质判定欠佳（报告正文与结论将按此描述）：
        <ul style="margin:6px 0 0 18px;padding:0;">${poor.map(q =>
          `<li>${escapeHtml(q['系统名称'])}：${escapeHtml(q['判定说明'] || '未达标准')}（${escapeHtml(q['描述'] || '')}）</li>`).join('')}</ul></div>`
    : '';
  const changed = (c.changed && c.changed.length)
    ? `<div class="freq-path-tip" style="margin-top:6px;">名称人工确认 ${c.changed.length} 处修改：${escapeHtml(c.changed.join('；'))}</div>`
    : '';
  return `<div class="sf6-ok">✅ 已确认：<b>${s.count ?? 0}</b> 组有效扰动 / <b>${s.system_count ?? 0}</b> 个系统
      · 加热器型式：${escapeHtml(c.heater_type || '')} · 机组：${escapeHtml(c.unit || '')}
      <div style="margin-top:6px;">判定汇总：${analogVerdictBadges(s.verdicts || {})}</div>
    </div>${changed}${poorHtml}`;
}

async function analogRunConfirm(goNext) {
  syncAnalogFromDom();
  const status = $('#analog-confirm-status');
  const btnP = $('#analog-confirm-preview');
  if (btnP) btnP.disabled = true;
  if (status) status.textContent = '正在按作业指导书判定…';
  try {
    const res = await api('/api/analog/confirm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        upload_id: analogUpload.upload_id,
        names: analogNames,
        heater_type: analogParams.heater_type,
        unit: analogParams.unit,
      }),
    });
    analogConfirmed = res;
    analogNames = (res.records || []).map(r => r.system);
    analogLookups = (res.records || []).map((r, i) => r.lookup || analogLookups[i] || {});
    analogParams.unit = res.unit || analogParams.unit;
    analogParams.heater_type = res.heater_type || analogParams.heater_type;
    analogPic.preview = null;
    analogPic.manual = {};
    if (goNext) { analogGoStep(3); return; }
    renderAnalogStep(2);
    toast(`判定完成：${res.summary.count} 组扰动 / ${res.summary.system_count} 个系统`);
  } catch (e) {
    if (status) status.textContent = '判定失败';
    toast('判定失败：' + e.message, true);
    const box = $('#analog-confirm-result');
    if (box) box.innerHTML = `<div class="sf6-warn">${escapeHtml(e.message)}</div>`;
  } finally {
    const b = $('#analog-confirm-preview');
    if (b) b.disabled = false;
  }
}

/* ---------- 步骤③：趋势图文件夹与匹配预览 ---------- */
function renderAnalogPictures(body) {
  if (!analogUpload) {
    body.innerHTML = '<div class="empty"><div class="big">📄</div>尚未上传原始记录，请先完成「① 上传原始记录」。</div>';
    return;
  }
  if (!analogConfirmed) {
    body.innerHTML = `<div class="empty"><div class="big">📝</div>请先在「② 核对系统名称与判定」确认系统名称并预览判定结果。
      <div style="margin-top:12px;"><button class="btn primary" id="analog-goto-confirm">前往②核对系统名称</button></div></div>`;
    const btn = $('#analog-goto-confirm');
    if (btn) btn.onclick = () => analogGoStep(2);
    return;
  }
  body.innerHTML = `
    <div class="freq-section">
      <div class="freq-sec-title">趋势图文件夹（可选）</div>
      <div class="freq-row">
        <label>存放各系统趋势图的本地文件夹；不选择则报告不含趋势图附录</label>
        <div class="freq-path-row">
          <input type="text" id="analog-pic-dir" value="${escapeHtml(analogPic.dir || '')}" placeholder="如 C:\\Users\\bin\\Desktop\\模拟量扰动\\picture" autocomplete="off">
          <button type="button" class="btn primary" id="analog-pic-pick">📁 选择文件夹</button>
          <button type="button" class="btn" id="analog-pic-browse">目录浏览</button>
        </div>
        <div class="freq-path-tip">图片按「系统简称 + 扰动量」自动匹配（支持单张 ± 合图与 +/- 分图）；点击「匹配预览」查看识别结果与缺图工况，缺图可逐条补选。</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <button class="btn" id="analog-match-btn">🔍 匹配预览</button>
        <span id="analog-pic-count" class="freq-path-tip"></span>
      </div>
    </div>
    <div id="analog-match-result"></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:16px 0 8px;align-items:center;">
      <button class="btn" id="analog-back-step2">← 上一步</button>
      <button class="btn primary" id="analog-gen-btn">🧾 生成试验报告</button>
      <button class="btn" id="analog-gen-nopics">不使用附图直接生成报告</button>
    </div>`;

  $('#analog-back-step2').onclick = () => analogGoStep(2);
  $('#analog-pic-pick').onclick = pickAnalogPicFolder;
  $('#analog-pic-browse').onclick = openAnalogPicBrowser;
  const dirEl = $('#analog-pic-dir');
  dirEl.oninput = () => {
    analogPic.dir = dirEl.value.trim();
    analogPic.preview = null; analogPic.manual = {};
    const box = $('#analog-match-result'); if (box) box.innerHTML = '';
    const cnt = $('#analog-pic-count'); if (cnt) cnt.textContent = '';
  };
  dirEl.onchange = () => { if (dirEl.value.trim()) checkAnalogPictureDir(dirEl.value.trim()); };
  $('#analog-match-btn').onclick = () => callAnalogMatch();
  $('#analog-gen-btn').onclick = () => analogGenerate(true);
  $('#analog-gen-nopics').onclick = () => analogGenerate(false);

  const preview = $('#analog-match-result');
  if (preview && analogPic.preview) {
    renderAnalogMatch();
    updateAnalogPicCount(analogPic.preview);
  } else if (analogPic.dir) {
    checkAnalogPictureDir(analogPic.dir);
  }
}

function updateAnalogPicCount(preview) {
  const cnt = $('#analog-pic-count');
  if (!cnt || !preview) return;
  const c = preview.counts || {};
  cnt.textContent = `共 ${c.images ?? 0} 张图片，已匹配附图 ${c.figures ?? 0} 张，仍缺图 ${c.missing ?? 0} 个工况`;
}

async function checkAnalogPictureDir(path) {
  try {
    const d = await api(`/api/analog/pictures?dir=${encodeURIComponent(path)}`);
    const cnt = $('#analog-pic-count');
    if (cnt && !analogPic.preview) cnt.textContent = `该文件夹共 ${d.count} 张图片`;
  } catch (e) {
    const cnt = $('#analog-pic-count');
    if (cnt) cnt.textContent = '';
    toast(e.message, true);
  }
}

async function pickAnalogPicFolder() {
  const input = $('#analog-pic-dir');
  const btn = $('#analog-pic-pick');
  if (!input || !btn) return;
  const oldText = btn.textContent;
  btn.disabled = true; btn.textContent = '等待选择…';
  toast(window.PT_CLOUD_MODE ? '云端模式：即将打开趋势图文件夹上传窗口…' : '请在弹出的系统窗口中选择趋势图文件夹…');
  let fallback = false;
  try {
    const r = await api('/api/fs/pick-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ initial: input.value.trim() }),
    });
    if (r.path) { setAnalogPicDir(r.path); toast('已选择趋势图文件夹'); return; }
    if (r.cancelled) { toast('已取消选择'); return; }
    fallback = true;
    toast('系统选择窗口不可用，已切换到页面内浏览', true);
  } catch (e) {
    if (e.status === 409) { toast(e.message, true); return; }
    fallback = true;
    toast('系统选择窗口打开失败，已切换到页面内浏览', true);
  } finally {
    const b = $('#analog-pic-pick');
    if (b) { b.disabled = false; b.textContent = oldText; }
  }
  if (fallback) openAnalogPicBrowser();
}

function openAnalogPicBrowser() {
  const input = $('#analog-pic-dir');
  openDirPickerModal({
    initial: input ? input.value.trim() : '',
    title: '选择趋势图文件夹',
    mode: 'pictures',
    onPick: path => { setAnalogPicDir(path); toast('已选择趋势图文件夹'); },
  });
}

function setAnalogPicDir(path) {
  analogPic.dir = path;
  analogPic.preview = null;
  analogPic.manual = {};
  const input = $('#analog-pic-dir');
  if (input) input.value = path;
  const box = $('#analog-match-result');
  if (box) box.innerHTML = '';
  checkAnalogPictureDir(path);
}

function analogKey(system, idx) { return `${system}||${idx}`; }

function analogManualList() {
  return Object.entries(analogPic.manual || {})
    .filter(([, file]) => !!file)
    .map(([key, file]) => {
      const pos = key.lastIndexOf('||');
      return { system: key.slice(0, pos), group_index: Number(key.slice(pos + 2)), file };
    });
}

async function callAnalogMatch(silent = false) {
  if (!analogUpload) { toast('请先上传原始记录', true); return; }
  const dirInput = $('#analog-pic-dir');
  const dir = (dirInput ? dirInput.value.trim() : analogPic.dir) || '';
  if (!dir) { toast('请先选择趋势图文件夹', true); return; }
  analogPic.dir = dir;
  const btn = $('#analog-match-btn');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '匹配中…'; }
  try {
    const res = await api('/api/analog/match', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        upload_id: analogUpload.upload_id,
        picture_dir: dir,
        names: analogNames,
        heater_type: analogParams.heater_type,
        unit: analogParams.unit,
        manual_figures: analogManualList(),
      }),
    });
    analogPic.preview = res;
    // 清理失效的补选：只保留仍存在的图片文件，已绑定成功的工况由服务端覆盖，不在此处删除
    const valid = new Set(res.missing.map(m => analogKey(m.system, m.group_index)));
    Object.keys(analogPic.manual).forEach(k => {
      if (!res.image_files.includes(analogPic.manual[k])) delete analogPic.manual[k];
      else if (valid.has(k)) delete analogPic.manual[k]; // 仍是缺图说明该补选未生效
    });
    if ($('#analog-match-result')) { renderAnalogMatch(); updateAnalogPicCount(res); }
    if (!silent) toast(`匹配完成：附图 ${res.counts.figures} 张，缺图 ${res.counts.missing} 个工况`);
  } catch (e) {
    if (!silent) {
      toast('匹配失败：' + e.message, true);
      const box = $('#analog-match-result');
      if (box) box.innerHTML = `<div class="sf6-warn">匹配失败：${escapeHtml(e.message)}</div>`;
    }
  } finally {
    const b = $('#analog-match-btn');
    if (b) { b.disabled = false; b.textContent = oldText || '🔍 匹配预览'; }
  }
}

function analogPicBadge(status) {
  const cls = status === '自动匹配' || status === '已确认' ? 'ok' : (status === '待确认' ? 'waits' : 'gray');
  return `<span class="analog-vbadge ${cls}">${escapeHtml(status)}</span>`;
}

function renderAnalogMatch() {
  const box = $('#analog-match-result');
  if (!box) return;
  const res = analogPic.preview;
  if (!res) { box.innerHTML = ''; return; }

  const pics = (res.pictures || []).map(p => `
    <tr>
      <td class="analog-file-cell">${escapeHtml(p.file)}</td>
      <td>${escapeHtml(p.dist || '—')}</td>
      <td>${escapeHtml(p.matched_system || '—')}</td>
      <td>${escapeHtml(p.method || '—')}${p.score ? `（${p.score}）` : ''}</td>
      <td>${analogPicBadge(p.status)}</td>
      <td class="analog-note-cell">${escapeHtml(p.note || '')}</td>
    </tr>`).join('');

  const figs = (res.figures || []).map(f =>
    `<li>${escapeHtml(f.caption)}　<span class="freq-path-tip">← ${escapeHtml(f.source_name)}</span></li>`).join('');

  const warns = (res.warnings || []).length
    ? `<div class="sf6-warn" style="margin-top:12px;">提示：
        <ul style="margin:6px 0 0 18px;padding:0;">${res.warnings.map(w => `<li>${escapeHtml(w)}</li>`).join('')}</ul></div>`
    : '';

  const manualEntries = Object.entries(analogPic.manual || {}).filter(([, f]) => !!f);
  const manualHtml = manualEntries.length ? `
    <div class="freq-section" style="margin-top:14px;">
      <div class="freq-sec-title">已人工补选附图（${manualEntries.length}）</div>
      <div class="analog-manual-picks">
        ${manualEntries.map(([key, file]) => {
          const pos = key.lastIndexOf('||');
          const sysName = key.slice(0, pos);
          return `<span class="analog-pick-chip">${escapeHtml(sysName)} ← ${escapeHtml(file)}
            <button type="button" class="analog-pick-x" data-unpick="${escapeHtml(key)}" title="清除该补选">×</button></span>`;
        }).join('')}
      </div>
    </div>` : '';

  const missing = res.missing || [];
  const missingHtml = missing.length ? `
    <div class="freq-section" style="margin-top:14px;">
      <div class="freq-sec-title">缺少附图的工况（${missing.length}）—— 可从图片文件夹逐条补选，也可不补</div>
      <div class="analog-table-wrap">
        <table class="analog-tbl">
          <thead><tr><th>系统名称</th><th>扰动量</th><th>开始时间</th><th style="min-width:260px;">补选图片</th></tr></thead>
          <tbody>
            ${missing.map(m => {
              const key = analogKey(m.system, m.group_index);
              const cur = analogPic.manual[key] || '';
              const opts = ['<option value="">不补选（按缺图处理）</option>'].concat(
                (res.image_files || []).map(f => `<option value="${escapeHtml(f)}" ${cur === f ? 'selected' : ''}>${escapeHtml(f)}</option>`)
              ).join('');
              return `<tr data-missing-row="${escapeHtml(key)}">
                <td>${escapeHtml(m.system)}</td>
                <td>${escapeHtml(m.disturbance || '—')}</td>
                <td>${escapeHtml(m.start_time || '—')}</td>
                <td><select class="analog-manual-sel" data-manual-key="${escapeHtml(key)}">${opts}</select></td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
    </div>` : '';

  box.innerHTML = `
    <div class="freq-section" style="margin-top:14px;">
      <div class="freq-sec-title">图片匹配清单（${(res.pictures || []).length} 张）</div>
      <div class="analog-table-wrap">
        <table class="analog-tbl">
          <thead><tr><th>图片文件</th><th>识别扰动量</th><th>匹配系统</th><th>匹配方式</th><th>状态</th><th style="min-width:200px;">备注</th></tr></thead>
          <tbody>${pics || '<tr><td colspan="6" class="analog-empty-cell">该文件夹内未找到图片（支持 png/jpg/jpeg/bmp/tif）</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    ${(res.figures || []).length ? `<div class="freq-section" style="margin-top:14px;">
      <div class="freq-sec-title">附图计划（${res.figures.length} 张）</div>
      <ol class="analog-fig-list">${figs}</ol>
    </div>` : ''}
    ${manualHtml}
    ${missingHtml}
    ${warns}`;

  box.querySelectorAll('[data-manual-key]').forEach(sel => {
    sel.onchange = () => {
      const key = sel.dataset.manualKey;
      if (sel.value) analogPic.manual[key] = sel.value;
      else delete analogPic.manual[key];
      callAnalogMatch(true);
    };
  });
  box.querySelectorAll('[data-unpick]').forEach(btn => {
    btn.onclick = () => {
      delete analogPic.manual[btn.dataset.unpick];
      callAnalogMatch(true);
    };
  });
}

/* ---------- 步骤④：生成与下载 ---------- */
async function analogGenerate(usePictures) {
  syncAnalogFromDom();
  if (!analogUpload) { toast('请先上传原始记录', true); analogGoStep(1); return; }
  if (!analogConfirmed) { toast('请先在步骤②确认系统名称并预览判定', true); analogGoStep(2); return; }
  const dirInput = $('#analog-pic-dir');
  const dir = (dirInput ? dirInput.value.trim() : analogPic.dir) || '';
  if (usePictures && !dir) { toast('请先选择趋势图文件夹，或点「不使用附图直接生成报告」', true); return; }
  analogPic.dir = dir;
  analogGenJob = {
    status: 'starting', logs: [], error: null, result: null,
    files: [], job_id: null, run_id: null,
  };
  analogGoStep(4);
  try {
    const r = await api('/api/analog/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        upload_id: analogUpload.upload_id,
        names: analogNames,
        heater_type: analogParams.heater_type,
        unit: analogParams.unit,
        use_pictures: !!usePictures,
        picture_dir: usePictures ? dir : '',
        manual_figures: usePictures ? analogManualList() : [],
      }),
    });
    analogGenJob.job_id = r.job_id;
    analogGenJob.run_id = r.run_id;
    analogGenJob.status = 'running';
    refreshAnalogGenView();
    pollAnalogGen(r.job_id, r.run_id);
  } catch (e) {
    analogGenJob.status = 'failed';
    analogGenJob.error = e.message;
    refreshAnalogGenView();
    const box = $('#analog-gen-result');
    if (box) box.innerHTML = `<div class="sf6-warn">生成失败：${escapeHtml(e.message)}</div>`;
    toast('生成失败：' + e.message, true);
  }
}

function renderAnalogResult(body) {
  body.innerHTML = `
    <div id="analog-gen-status-line" class="freq-running" style="margin-bottom:10px;"></div>
    <div id="analog-gen-log-wrap" style="display:none;margin-bottom:12px;"><pre id="analog-gen-log" class="freq-log"></pre></div>
    <div id="analog-gen-result"></div>
    <div style="margin-top:14px;"><button class="btn" id="analog-back-step3">← 返回趋势图与生成</button></div>`;
  $('#analog-back-step3').onclick = () => analogGoStep(3);
  refreshAnalogGenView();
}

function pollAnalogGen(jobId, runId) {
  if (analogPollTimer) clearTimeout(analogPollTimer);
  const tick = async () => {
    if (!analogGenJob || analogGenJob.job_id !== jobId) return;
    try {
      const j = await api('/api/analog/jobs/' + encodeURIComponent(jobId));
      analogGenJob.logs = j.logs || [];
      if (j.status === 'running') {
        analogGenJob.status = 'running';
        refreshAnalogGenView();
        analogPollTimer = setTimeout(tick, 1000);
        return;
      }
      if (j.status === 'failed') {
        analogGenJob.status = 'failed';
        analogGenJob.error = j.error || '生成失败';
        refreshAnalogGenView();
        toast('报告生成失败', true);
        return;
      }
      analogGenJob.status = 'done';
      analogGenJob.result = j.result || {};
      analogGenJob.run_id = (j.result && j.result.run_id) || runId;
      try {
        const f = await api(`/api/analog/runs/${encodeURIComponent(analogGenJob.run_id)}/files`);
        analogGenJob.files = f.files || [];
      } catch (e) { analogGenJob.files = []; }
      analogLastRun = Object.assign({}, analogGenJob.result, { run_id: analogGenJob.run_id, files: analogGenJob.files });
      refreshAnalogGenView();
      loadAnalogRuns();
      toast('模拟量扰动试验报告已生成');
    } catch (e) {
      if (analogPollTimer) clearTimeout(analogPollTimer);
      const line = $('#analog-gen-status-line');
      if (line) line.innerHTML = `<span style="color:#c0392b;">查询生成任务失败：${escapeHtml(e.message)}</span>`;
      toast('查询生成任务失败：' + e.message, true);
    }
  };
  tick();
}

function analogRunFileLink(runId, f) {
  return `<a class="file-link" href="/api/analog/runs/${encodeURIComponent(runId)}/download?path=${encodeURIComponent(f.path)}">↓ ${escapeHtml(f.label)}（${(f.size / 1024).toFixed(0)} KB）</a>`;
}

function analogRunFilesHtml(runId, files) {
  const list = files || [];
  const main = list.filter(f => !f.process);
  const proc = list.filter(f => f.process);
  if (!list.length) return '<div class="freq-path-tip">未查询到产物文件</div>';
  return `
    <div class="sf6-dl-list">${main.map(f => `<div>${analogRunFileLink(runId, f)}</div>`).join('')}</div>
    ${proc.length ? `<details style="margin-top:8px;">
      <summary style="cursor:pointer;color:var(--muted);font-size:13px;">过程文件（${proc.length} 个：明细、指导书判定、Excel、汇总 Word、OCR 文本等）</summary>
      <div class="sf6-dl-list" style="margin-top:8px;">${proc.map(f => `<div>${analogRunFileLink(runId, f)}</div>`).join('')}</div>
    </details>` : ''}
    <div style="margin-top:10px;"><a class="btn" href="/api/analog/runs/${encodeURIComponent(runId)}/zip">⬇ 打包下载全部（ZIP）</a></div>`;
}

function refreshAnalogGenView() {
  const line = $('#analog-gen-status-line');
  if (!line) return;
  const job = analogGenJob;
  const logWrap = $('#analog-gen-log-wrap');
  const logBox = $('#analog-gen-log');
  const resBox = $('#analog-gen-result');
  if (!job) {
    line.textContent = '尚未生成报告：请先在「③ 趋势图与生成」选择趋势图（可选）后点击「生成试验报告」。';
    if (logWrap) logWrap.style.display = 'none';
    if (resBox) resBox.innerHTML = '';
    return;
  }
  const logs = job.logs || [];
  if (logBox && logs.length) {
    if (logWrap) logWrap.style.display = '';
    logBox.textContent = logs.join('\n');
    logBox.scrollTop = logBox.scrollHeight;
  } else if (logWrap) {
    logWrap.style.display = 'none';
  }
  if (job.status === 'failed') {
    line.innerHTML = '<span style="color:#c0392b;font-weight:600;">❌ 生成失败</span>';
    if (resBox) resBox.innerHTML = `<div class="sf6-warn">生成失败：${escapeHtml(job.error || '未知错误')}</div>`;
    return;
  }
  if (job.status !== 'done') {
    line.textContent = '⏳ 正在生成报告（模板填写正文/表格、插入趋势图附录、导出过程文件），请稍候…';
    if (resBox) resBox.innerHTML = '<div class="freq-running">生成中，完成后将自动显示下载链接…</div>';
    return;
  }
  const r = job.result || {};
  const runId = job.run_id || r.run_id;
  line.innerHTML = '<span style="color:#1e7a3c;font-weight:600;">✅ 报告生成完成</span>';
  const poor = r.poor_systems || [];
  const warns = r.warnings || [];
  if (resBox) {
    resBox.innerHTML = `
      <div class="sf6-ok">已生成：<b>${r.system_count ?? '—'}</b> 个系统 / <b>${r.record_count ?? '—'}</b> 组有效扰动
        · 附图 <b>${r.figure_count ?? 0}</b> 张${r.has_doc ? ' · 含 .doc 副本' : ''}
        <div style="margin-top:6px;">判定汇总：${analogVerdictBadges(r.verdicts || {})}</div>
      </div>
      ${poor.length ? `<div class="sf6-warn" style="margin-top:10px;">调节品质欠佳系统（报告正文与结论已按此描述）：${escapeHtml(poor.join('、'))}</div>` : ''}
      ${warns.length ? `<div class="sf6-warn" style="margin-top:10px;">提示：<ul style="margin:6px 0 0 18px;padding:0;">${warns.map(w => `<li>${escapeHtml(w)}</li>`).join('')}</ul></div>` : ''}
      <div style="margin-top:12px;">${analogRunFilesHtml(runId, job.files)}</div>`;
  }
}

/* ---------- 已生成报告列表 ---------- */
async function loadAnalogRuns() {
  const box = $('#analog-run-list');
  if (!box) return;
  try {
    const d = await api('/api/analog/runs');
    if (!d.items.length) { box.innerHTML = '<div class="empty">暂无已生成报告</div>'; return; }
    box.innerHTML = `<div class="analog-table-wrap"><table class="analog-tbl">
      <thead><tr><th>生成时间</th><th>来源记录</th><th>机组</th><th>系统 / 组数</th><th>判定汇总</th><th>附图</th><th style="min-width:210px;">操作</th></tr></thead>
      <tbody>${d.items.map(x => {
        const mainUrl = `/api/analog/runs/${encodeURIComponent(x.id)}/download?path=${encodeURIComponent('模拟量扰动试验报告.docx')}`;
        const zipUrl = `/api/analog/runs/${encodeURIComponent(x.id)}/zip`;
        return `<tr>
          <td>${escapeHtml(x.created_text || fmtTime((x.created_at || 0) * 1000))}</td>
          <td class="analog-file-cell">${escapeHtml(x.source_name || '—')}</td>
          <td>${escapeHtml(x.unit || '—')}<div class="analog-sub">${escapeHtml(x.heater_type || '')}加热器</div></td>
          <td>${x.system_count ?? '—'} / ${x.record_count ?? '—'}</td>
          <td>${analogVerdictBadges(x.verdicts || {})}</td>
          <td>${x.figure_count ?? 0} 张</td>
          <td>
            <a class="file-link" href="${mainUrl}">下载报告</a>
            <a class="file-link" href="${zipUrl}" style="margin-left:8px;">ZIP</a>
            <button class="btn danger" data-adel="${escapeHtml(x.id)}" style="margin-left:8px;padding:3px 10px;font-size:12px;">删除</button>
          </td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>`;
    box.querySelectorAll('[data-adel]').forEach(btn => {
      btn.onclick = () => deleteAnalogRun(btn.dataset.adel);
    });
  } catch (e) {
    box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

async function deleteAnalogRun(runId) {
  if (!window.confirm(`确定删除该次模拟量扰动报告（${runId}）的全部文件吗？此操作不可撤销。`)) return;
  try {
    await api(`/api/analog/runs/${encodeURIComponent(runId)}`, { method: 'DELETE' });
    if (analogLastRun && analogLastRun.run_id === runId) {
      analogLastRun = null;
      if (analogGenJob && analogGenJob.run_id === runId) analogGenJob = null;
      if ($('#analog-gen-status-line')) refreshAnalogGenView();
    }
    toast('报告已删除');
    await loadAnalogRuns();
  } catch (e) { toast('删除失败：' + e.message, true); }
}

async function clearAnalogRuns() {
  const btn = $('#analog-list-clear');
  try {
    const d = await api('/api/analog/runs');
    if (!d.items.length) { toast('暂无已生成报告'); return; }
    if (!window.confirm(`确定删除全部 ${d.items.length} 份模拟量扰动报告吗？此操作不可撤销。`)) return;
    if (btn) { btn.disabled = true; btn.textContent = '删除中…'; }
    let ok = 0;
    for (const x of d.items) {
      try { await api(`/api/analog/runs/${encodeURIComponent(x.id)}`, { method: 'DELETE' }); ok += 1; }
      catch (e) { /* 单份失败继续 */ }
    }
    analogLastRun = null;
    if (analogGenJob && analogGenJob.status === 'done') analogGenJob = null;
    if ($('#analog-gen-status-line')) refreshAnalogGenView();
    toast(ok === d.items.length ? `已删除 ${ok} 份报告` : `已删除 ${ok} 份，${d.items.length - ok} 份失败`, ok !== d.items.length);
    await loadAnalogRuns();
  } catch (e) { toast('读取报告列表失败：' + e.message, true); }
  finally { if (btn) { btn.disabled = false; btn.textContent = '🗑️ 一键删除'; } }
}

/* ============ SF6 气体密度继电器校验 ============ */
let sf6Meta = null;
let sf6Records = [];
// 步骤②的表单值快照：切到步骤③时 DOM 会被整体替换，必须把值存在这里，
// 否则生成时读不到年份/日期/签名，导致「年份需为 4 位数字」等误报。
let sf6Params = null;

function sf6Defaults() {
  const d = (sf6Meta && sf6Meta.defaults) || {};
  return {
    cal_date: d.cal_date || '',
    approve_date: d.approve_date || '',
    cert_year: d.cert_year || '',
    cert_start: d.cert_start || '',
    commission: '',
    signatures: {},
    register_cloud: false,
  };
}

// 只要步骤②的表单仍在 DOM 中，就把当前输入同步进快照。
function syncSf6Params() {
  if (!sf6Params) sf6Params = sf6Defaults();
  const put = (id, key) => { const el = $('#' + id); if (el) sf6Params[key] = el.value; };
  put('sf6-cal', 'cal_date');
  put('sf6-approve', 'approve_date');
  put('sf6-year', 'cert_year');
  put('sf6-start', 'cert_start');
  put('sf6-commission', 'commission');
  ['calibrator', 'reviewer', 'approver'].forEach(role => {
    const el = $('#sf6-sig-' + role);
    if (el) {
      if (el.value) sf6Params.signatures[role] = el.value;
      else delete sf6Params.signatures[role];
    }
  });
  const cb = $('#sf6-cloud');
  if (cb) sf6Params.register_cloud = cb.checked;
}

async function renderSf6() {
  const content = $('#content');
  content.innerHTML = `
    <div class="dcs-backbar"><button class="btn" id="sf6-back">← 返回生产工具</button></div>
    <div class="card">
      <div class="card-title">🧪 SF6 气体密度继电器校验证书生成</div>
      <p style="color:var(--muted);font-size:13px;margin:0 0 16px;">
        上传校准记录 PDF，自动 OCR 识别 14 项字段，填写日期/编号/委托单位并选择签名人后一键生成校验证书，
        支持合并下载与金山文档台账登记。
      </p>
      <div class="sf6-steps">
        <button class="sf6-step active" data-sstep="1">① 上传并识别</button>
        <button class="sf6-step" data-sstep="2">② 参数与签名</button>
        <button class="sf6-step" data-sstep="3">③ 生成与下载</button>
      </div>
      <div id="sf6-body"><div class="empty"><div class="big">⏳</div>加载配置…</div></div>
    </div>`;

  $('#sf6-back').onclick = () => navigate('tools');
  content.querySelectorAll('[data-sstep]').forEach(b => {
    b.onclick = () => {
      content.querySelectorAll('[data-sstep]').forEach(x => x.classList.toggle('active', x === b));
      renderSf6Step(b.dataset.sstep);
    };
  });

  try {
    sf6Meta = await api('/api/sf6/meta');
    sf6Records = [];
    sf6Params = sf6Defaults();
    renderSf6Step('1');
    loadSf6Reports();
  } catch (e) {
    $('#sf6-body').innerHTML = `<div class="empty" style="color:#c0392b;">配置加载失败：${escapeHtml(e.message)}</div>`;
  }
}

function sf6GoStep(n) {
  document.querySelectorAll('[data-sstep]').forEach(x => x.classList.toggle('active', x.dataset.sstep === String(n)));
  renderSf6Step(String(n));
}

function renderSf6Step(step) {
  const body = $('#sf6-body');
  if (!body) return;
  // 离开步骤②前先保存表单值（DOM 即将被整体替换）。
  if ($('#sf6-year')) syncSf6Params();
  if (step === '1') return renderSf6Upload(body);
  if (step === '2') return renderSf6Params(body);
  return renderSf6Generate(body);
}

function renderSf6Upload(body) {
  const ready = sf6Meta && sf6Meta.template_ready;
  body.innerHTML = `
    ${ready ? '' : '<div class="sf6-warn">⚠ 证书模板缺失，无法生成，请联系管理员。</div>'}
    <div class="sf6-upload" id="sf6-drop">
      <div class="big">📄</div>
      <div>点击选择或拖拽 SF6 校准记录 PDF 到这里</div>
      <div style="font-size:12px;color:var(--muted);margin-top:6px;">云端已支持扫描全能王 OCR；若提示未授权请点右上角「OCR 授权」完成一次授权。也可直接上传已识别的 .md / .txt 结构化文本</div>
      <input type="file" id="sf6-file" accept=".pdf,.md,.txt" style="display:none;">
    </div>
    <div id="sf6-parse-status" style="margin-top:12px;color:var(--muted);font-size:13px;"></div>
    <div id="sf6-preview"></div>`;
  const pick = $('#sf6-file');
  const drop = $('#sf6-drop');
  drop.onclick = () => pick.click();
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('drag'); };
  drop.ondragleave = () => drop.classList.remove('drag');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('drag'); if (e.dataTransfer.files[0]) doSf6Parse(e.dataTransfer.files[0]); };
  pick.onchange = () => { if (pick.files[0]) doSf6Parse(pick.files[0]); };
}

async function doSf6Parse(file) {
  const status = $('#sf6-parse-status');
  const preview = $('#sf6-preview');
  const isText = /\.(md|txt|markdown)$/i.test(file.name || '');
  status.textContent = isText ? '正在解析结构化文本…' : '正在上传并识别（扫描全能王 OCR）…';
  preview.innerHTML = '';
  try {
    let d;
    if (isText) {
      const text = await file.text();
      d = await api('/api/sf6/parse-text', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      });
    } else {
      const fd = new FormData();
      fd.append('file', file);
      d = await api('/api/sf6/parse', { method: 'POST', body: fd });
    }
    sf6Records = d.records;
    status.innerHTML = `✅ 识别成功：<strong>${d.count}</strong> 页记录，可在下方核对字段。`;
    preview.innerHTML = sf6RecordsTable();
  } catch (e) {
    status.innerHTML = `<span style="color:#c0392b;">识别失败：${escapeHtml(e.message)}</span>`;
  }
}

function sf6RecordsTable() {
  const labels = [
    ['page', '页'], ['location', '测点位置'], ['manufacturer', '厂家'], ['model', '型号'],
    ['serial_no', '出厂编号'], ['rated_pressure', '额定压力'], ['alarm_action', '报警动作值'],
    ['alarm_up_on', '报警上切换'], ['alarm_off_on', '报警下切换'],
  ];
  let blocks = sf6Records.map((r, i) => {
    const rows = labels.map(([k, label]) => `<tr><th>${label}</th><td>${escapeHtml(r[k] ?? '')}</td></tr>`).join('');
    return `<div class="sf6-rec"><div class="sf6-rec-title">记录 ${i + 1}</div><table class="sf6-rec-tbl">${rows}</table></div>`;
  }).join('');
  return `<div class="sf6-recs">${blocks}</div>
    <div style="margin-top:12px;"><button class="btn" id="sf6-to-params">字段无误，下一步：参数与签名 →</button></div>`;
}

function renderSf6Params(body) {
  if (!sf6Records.length) {
    body.innerHTML = '<div class="empty">尚未识别到记录，请先完成「上传并识别」。</div>';
    return;
  }
  if (!sf6Params) sf6Params = sf6Defaults();
  const d = sf6Params;
  const signatures = (sf6Meta && sf6Meta.signatures) || [];
  const labels = (sf6Meta && sf6Meta.signature_labels) || {};
  const cloud = (sf6Meta && sf6Meta.cloud) || {};
  const sigSelect = role => `
    <select id="sf6-sig-${role}">
      <option value="">（保留模板签名）</option>
      ${signatures.map(n => `<option value="${escapeHtml(n)}" ${(d.signatures || {})[role] === n ? 'selected' : ''}>${escapeHtml(n)}</option>`).join('')}
    </select>`;
  body.innerHTML = `
    <div class="sf6-form">
      <div class="sf6-field"><label>校准日期</label><input type="date" id="sf6-cal" value="${escapeHtml(d.cal_date || '')}"></div>
      <div class="sf6-field"><label>批准日期</label><input type="date" id="sf6-approve" value="${escapeHtml(d.approve_date || '')}"></div>
      <div class="sf6-field"><label>证书编号年份</label><input id="sf6-year" value="${escapeHtml(d.cert_year || '')}" maxlength="4"></div>
      <div class="sf6-field"><label>编号起始值</label><input id="sf6-start" value="${escapeHtml(d.cert_start || '')}" placeholder="如 279 或 Z279"></div>
      <div class="sf6-field sf6-wide"><label>委托单位</label><input id="sf6-commission" value="${escapeHtml(d.commission || '')}" placeholder="留空保留模板原值"></div>
      <div class="sf6-field"><label>${escapeHtml(labels.calibrator || '校准人员')}</label>${sigSelect('calibrator')}</div>
      <div class="sf6-field"><label>${escapeHtml(labels.reviewer || '审核人员')}</label>${sigSelect('reviewer')}</div>
      <div class="sf6-field"><label>${escapeHtml(labels.approver || '批准人')}</label>${sigSelect('approver')}</div>
      <div class="sf6-field sf6-wide sf6-check"><label><input type="checkbox" id="sf6-cloud" ${d.register_cloud && d.cloud_available ? 'checked' : ''} ${d.cloud_available ? '' : 'disabled'}> <span id="sf6-cloud-text">生成后登记到金山文档台账（${escapeHtml(cloud.sheet_name || '未配置')}）${d.cloud_available ? '' : ' · 未授权，请点右上角「云端授权」'}</span></label></div>
    </div>
    <div id="sf6-cert-preview" style="margin:14px 0;color:var(--muted);font-size:13px;"></div>
    <div style="display:flex;gap:8px;">
      <button class="btn" id="sf6-back-step1">← 上一步</button>
      <button class="btn primary" id="sf6-to-generate">下一步：生成 →</button>
    </div>`;
  $('#sf6-back-step1').onclick = () => { syncSf6Params(); sf6GoStep('1'); };
  $('#sf6-to-generate').onclick = () => { syncSf6Params(); sf6GoStep('3'); };
  const refreshPreview = () => {
    syncSf6Params();
    const y = $('#sf6-year').value, s = $('#sf6-start').value;
    api(`/api/sf6/cert-preview?year=${encodeURIComponent(y)}&start=${encodeURIComponent(s)}&count=${sf6Records.length}`)
      .then(d => { $('#sf6-cert-preview').textContent = '本次编号：' + d.numbers.join('、'); })
      .catch(() => {});
  };
  ['sf6-year', 'sf6-start'].forEach(id => { $('#' + id).oninput = refreshPreview; });
  ['sf6-cal', 'sf6-approve', 'sf6-commission'].forEach(id => { $('#' + id).oninput = syncSf6Params; });
  ['calibrator', 'reviewer', 'approver'].forEach(role => { $('#sf6-sig-' + role).onchange = syncSf6Params; });
  $('#sf6-cloud').onchange = syncSf6Params;
  refreshPreview();
  refreshSf6Meta(false);
}

// 授权状态可能在页面停留期间变化：实时刷新 SF6 云登记复选框，避免显示过期禁用态。
function applySf6CloudState() {
  const cb = $('#sf6-cloud');
  const txt = $('#sf6-cloud-text');
  if (!cb) return;
  const available = !!(sf6Meta && sf6Meta.cloud_available);
  const cloud = (sf6Meta && sf6Meta.cloud) || {};
  cb.disabled = !available;
  if (available && sf6Params && sf6Params.register_cloud) cb.checked = true;
  if (!available) cb.checked = false;
  if (txt) txt.textContent = `生成后登记到金山文档台账（${cloud.sheet_name || '未配置'}）${available ? '' : ' · 未授权，请点右上角「云端授权」'}`;
}

async function refreshSf6Meta(autoCheckCloud = false) {
  try {
    const prev = sf6Meta && sf6Meta.cloud_available;
    sf6Meta = await api('/api/sf6/meta');
    const now = !!(sf6Meta && sf6Meta.cloud_available);
    if (autoCheckCloud && now && !prev && sf6Params) sf6Params.register_cloud = true;
    applySf6CloudState();
    const btn = $('#ocr-auth-btn');
    if (btn && window.PT_CLOUD_MODE) {
      Promise.all([
        api('/api/ocr/status').catch(() => ({})),
        api('/api/kdocs/status').catch(() => ({}))
      ]).then(([o, k]) => {
        btn.textContent = (o.authenticated && k.authenticated) ? '云端已授权' : '⚠ 云端待授权';
      });
    }
  } catch (_) {}
}

function sf6CollectPayload() {
  // 步骤③时步骤②的 DOM 已被替换，必须从快照读取，不能再从 #sf6-year 等元素读取。
  syncSf6Params();
  const p = sf6Params || sf6Defaults();
  return {
    records: sf6Records,
    cal_date: p.cal_date || '',
    approve_date: p.approve_date || '',
    cert_year: p.cert_year || '',
    cert_start: p.cert_start || '',
    commission: p.commission || '',
    signatures: p.signatures || {},
    register_cloud: !!p.register_cloud,
  };
}

function renderSf6Generate(body) {
  if (!sf6Records.length) {
    body.innerHTML = '<div class="empty">尚未识别到记录，请先完成「上传并识别」。</div>';
    return;
  }
  const p = sf6Params || sf6Defaults();
  body.innerHTML = `
    <div class="sf6-gen-box">
      <div class="sf6-gen-info" id="sf6-gen-info">
        本次参数：编号年份 <strong>${escapeHtml(p.cert_year || '—')}</strong>
        · 起始值 <strong>${escapeHtml(p.cert_start || '—')}</strong>
        · 校准日期 <strong>${escapeHtml(p.cal_date || '—')}</strong>
        · 委托单位 <strong>${escapeHtml(p.commission || '（模板原值）')}</strong>
        <button class="btn" id="sf6-edit-params" style="margin-left:10px;">← 返回修改</button>
      </div>
      <button class="btn primary" id="sf6-gen-btn">⚙️ 生成校验证书</button>
      <div id="sf6-gen-result"></div>
    </div>
    <div class="card" style="margin-top:18px;box-shadow:none;border:1px solid var(--border);">
      <div class="card-title">已生成报告
        <button class="btn" id="sf6-list-refresh" style="margin-left:auto;">刷新</button>
        <button class="btn danger" id="sf6-list-clear">🗑️ 一键删除</button>
      </div>
      <div id="sf6-report-list"></div>
    </div>`;
  $('#sf6-gen-btn').onclick = generateSf6;
  $('#sf6-edit-params').onclick = () => sf6GoStep('2');
  $('#sf6-list-refresh').onclick = loadSf6Reports;
  $('#sf6-list-clear').onclick = clearAllSf6Reports;
  loadSf6Reports();
}

async function generateSf6() {
  const btn = $('#sf6-gen-btn');
  const result = $('#sf6-gen-result');
  btn.disabled = true; btn.textContent = '生成中…';
  result.innerHTML = '';
  try {
    const d = await api('/api/sf6/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(sf6CollectPayload()),
    });
    let cloudMsg = '';
    if (d.cloud && d.cloud.attempted) {
      cloudMsg = d.cloud.ok
        ? `<div class="sf6-ok">✅ 已登记到金山文档台账（第 ${d.cloud.row + 1} 行）</div>`
        : `<div class="sf6-warn">⚠ 证书已生成，但云登记失败：${escapeHtml(d.cloud.error || '')}</div>`;
    }
    result.innerHTML = `
      <div class="sf6-ok">✅ 已生成 ${d.files.length} 个文件，编号 ${escapeHtml(d.number_range)}</div>
      ${cloudMsg}
      <div class="sf6-dl-list">${d.files.map(f => `<a class="file-link" href="/api/sf6/reports/${encodeURIComponent(f)}/download">↓ ${escapeHtml(f)}</a>`).join('')}</div>`;
    loadSf6Reports();
  } catch (e) {
    result.innerHTML = `<div class="sf6-warn">生成失败：${escapeHtml(e.message)}</div>`;
  } finally {
    btn.disabled = false; btn.textContent = '⚙️ 生成校验证书';
  }
}

async function loadSf6Reports() {
  const box = $('#sf6-report-list');
  if (!box) return;
  try {
    const d = await api('/api/sf6/reports');
    if (!d.items.length) { box.innerHTML = '<div class="empty">暂无已生成报告</div>'; return; }
    box.innerHTML = `<table><thead><tr><th>文件名</th><th>大小</th><th>生成时间</th><th>操作</th></tr></thead><tbody>
      ${d.items.map(x => `<tr>
        <td>${escapeHtml(x.name)}</td>
        <td>${(x.size / 1024).toFixed(0)} KB</td>
        <td>${fmtTime(x.modified * 1000)}</td>
        <td><a class="file-link" href="/api/sf6/reports/${encodeURIComponent(x.name)}/download">下载</a>
            <button class="btn danger" style="margin-left:6px;" data-del="${escapeHtml(x.name)}">删除</button></td>
      </tr>`).join('')}
    </tbody></table>`;
    box.querySelectorAll('button[data-del]').forEach(b => {
      b.onclick = () => {
        if (!confirm('确定删除该报告？')) return;
        api('/api/sf6/reports/' + encodeURIComponent(b.dataset.del), { method: 'DELETE' })
          .then(() => loadSf6Reports())
          .catch(e => alert('删除失败：' + e.message));
      };
    });
  } catch (e) { box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`; }
}

async function clearAllSf6Reports() {
  if (!confirm('确定删除全部已生成报告？此操作不可恢复。')) return;
  try {
    const d = await api('/api/sf6/reports', { method: 'DELETE' });
    alert(`已删除 ${d.ok} 份报告${d.fail ? `，失败 ${d.fail} 份` : ''}。`);
    loadSf6Reports();
  } catch (e) { alert('删除失败：' + e.message); }
}

/* ============ 生产工具 ============ */
/* ============ DCS 性能试验 ============ */
const DCS_SUBMODULES = [
  { key: 'soe', name: 'SOE性能测试', icon: '⏱️', ready: true },
  { key: 'rf', name: 'DCS抗射频干扰及模件可维护性试验', icon: '📡', ready: false },
  { key: 'ground', name: '接地引下线连通电阻测试', icon: '🔌', ready: false },
  { key: 'redundancy', name: '控制器及网络冗余切换试验', icon: '🔄', ready: false },
  { key: 'power', name: '热控电源切换试验', icon: '⚡', ready: false },
];
let dcsActive = 'soe';
let dcsPickedFiles = [];   // 用户选中的图片 File 列表

async function renderDcs() {
  const content = $('#content');
  const tabs = DCS_SUBMODULES.map(m => `
    <button class="dcs-tab ${m.key === dcsActive ? 'active' : ''}" data-key="${m.key}" ${m.ready ? '' : 'disabled'}>
      <span>${m.icon}</span> ${escapeHtml(m.name)} ${m.ready ? '' : '<em>开发中</em>'}
    </button>`).join('');
  content.innerHTML = `
    <div class="dcs-backbar">
      <button class="btn" id="dcs-back">← 返回生产工具</button>
    </div>
    <div class="dcs-tabs">${tabs}</div>
    <div id="dcs-body"></div>`;
  $('#dcs-back').onclick = () => navigate('tools');
  content.querySelectorAll('.dcs-tab').forEach(b => {
    b.onclick = () => { if (b.disabled) return; dcsActive = b.dataset.key; renderDcs(); };
  });
  if (dcsActive === 'soe') await renderSoe();
  else $('#dcs-body').innerHTML = '<div class="empty"><div class="big">🚧</div>该试验模块开发中，敬请期待</div>';
}

async function renderSoe() {
  const body = $('#dcs-body');
  body.innerHTML = '<div class="empty">加载模板信息…</div>';
  let info;
  try { info = await api('/api/dcs/soe/template'); }
  catch (e) { body.innerHTML = `<div class="empty">模板加载失败：${escapeHtml(e.message)}</div>`; return; }

  const today = new Date();
  const p = n => String(n).padStart(2, '0');
  const todayStr = `${today.getFullYear()}-${p(today.getMonth()+1)}-${p(today.getDate())}`;

  const catCards = (info.categories || []).map(c => `
    <div class="soe-cat" data-cat="${c.key}">
      <div class="soe-cat-label">${escapeHtml(c.label)}</div>
      <div class="soe-cat-kw">匹配：${c.keywords.map(k => escapeHtml(k)).join(' / ')}</div>
      <div class="soe-cat-files" id="soe-files-${c.key}"><span style="color:var(--muted)">未选择图片</span></div>
    </div>`).join('');

  body.innerHTML = `
    <div class="card">
      <div class="card-title">SOE 性能测试 · 报告生成</div>
      <p style="color:var(--muted);font-size:13px;margin:0 0 16px;">
        选择试验日期与三张屏拷图，自动生成与模板格式一致的测试报告。图片按文件名关键词自动归类到附图1/2/3。
      </p>
      <div class="soe-form">
        <div class="soe-field">
          <label>试验时间</label>
          <input type="date" id="soe-date" value="${todayStr}">
        </div>
        <div class="soe-field">
          <label>报告文件名（可选）</label>
          <input type="text" id="soe-name" placeholder="留空则按日期自动命名">
        </div>
      </div>
      <div class="soe-upload" id="soe-drop">
        <div class="soe-upload-ico">📁</div>
        <div>点击选择图片，或将文件夹中的图片拖拽到这里</div>
        <div style="color:var(--muted);font-size:12px;margin-top:4px;">支持 PNG / JPG / BMP / GIF / TIFF，可多选。文件名需含「同站同卡 / 同站不同卡 / 不同站不同卡」</div>
        <input type="file" id="soe-file-input" multiple accept="image/*" style="display:none;">
      </div>
      <div class="soe-cats">${catCards}</div>
      <div id="soe-unmatched" class="soe-unmatched" style="display:none;"></div>
      <div style="display:flex;gap:10px;align-items:center;margin-top:16px;">
        <button class="btn primary" id="soe-generate">📄 生成报告</button>
        <button class="btn" id="soe-clear">清空选择</button>
        <span id="soe-selected-count" style="color:var(--muted);font-size:13px;">已选 0 张图片</span>
      </div>
      <div id="soe-result" style="margin-top:16px;"></div>
    </div>
    <div class="card" style="margin-top:20px;">
      <div class="card-title">
        已生成报告
        <button class="btn danger" id="soe-list-clear" style="margin-left:auto;">🗑️ 一键删除</button>
        <button class="btn" id="soe-list-refresh" style="margin-left:8px;">刷新</button>
      </div>
      <div id="soe-report-list"></div>
    </div>`;

  // 绑定上传
  const input = $('#soe-file-input');
  const drop = $('#soe-drop');
  drop.onclick = () => input.click();
  input.onchange = () => { addSoeFiles(input.files); input.value = ''; };
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('drag'); };
  drop.ondragleave = () => drop.classList.remove('drag');
  drop.ondrop = e => {
    e.preventDefault(); drop.classList.remove('drag');
    addSoeFiles(e.dataTransfer.files);
  };

  $('#soe-clear').onclick = () => { dcsPickedFiles = []; renderSoePreview(); };
  $('#soe-generate').onclick = generateSoe;
  $('#soe-list-refresh').onclick = loadSoeReports;
  $('#soe-list-clear').onclick = clearAllSoeReports;
  loadSoeReports();
  renderSoePreview();
}

function addSoeFiles(fileList) {
  const imgs = Array.from(fileList).filter(f => /\.(png|jpe?g|bmp|gif|tiff?)$/i.test(f.name));
  // 按 name+size 去重
  const existing = new Set(dcsPickedFiles.map(f => f.name + '|' + f.size));
  imgs.forEach(f => { const k = f.name + '|' + f.size; if (!existing.has(k)) dcsPickedFiles.push(f); });
  renderSoePreview();
}

function renderSoePreview() {
  const norm = s => String(s).replace(/[\s_\-—∕/\\()（）]/g, '').toLowerCase();
  const rules = [
    ['different_station', ['不同站不同卡','不同站不同模件']],
    ['same_station_diff_card', ['同站不同卡','同站不同模件']],
    ['same_station_same_card', ['同站同卡','同站同模件']],
  ];
  const groups = { same_station_same_card: [], same_station_diff_card: [], different_station: [], unmatched: [] };
  dcsPickedFiles.forEach(f => {
    const n = norm(f.name);
    let hit = null;
    for (const [k, kws] of rules) { if (kws.some(kw => n.includes(norm(kw)))) { hit = k; break; } }
    groups[hit || 'unmatched'].push(f);
  });
  Object.keys(groups).forEach(k => {
    const box = $(`#soe-files-${k}`);
    if (box) box.innerHTML = groups[k].length
      ? groups[k].map(f => `<div class="soe-file-item">🖼️ ${escapeHtml(f.name)} <span>${(f.size/1024).toFixed(0)}KB</span></div>`).join('')
      : '<span style="color:var(--muted)">未选择图片</span>';
  });
  const un = $('#soe-unmatched');
  if (un) {
    un.style.display = groups.unmatched.length ? 'block' : 'none';
    un.innerHTML = groups.unmatched.length
      ? `⚠️ ${groups.unmatched.length} 张图片文件名未匹配任何附图关键词，将被忽略：${groups.unmatched.map(f => escapeHtml(f.name)).join('、')}`
      : '';
  }
  const cnt = $('#soe-selected-count');
  if (cnt) cnt.textContent = `已选 ${dcsPickedFiles.length} 张图片`;
}

async function generateSoe() {
  const btn = $('#soe-generate');
  const date = $('#soe-date').value;
  const name = $('#soe-name').value.trim();
  if (!date) { toast('请选择试验时间', true); return; }
  if (!dcsPickedFiles.length) { toast('请先选择图片', true); return; }
  btn.disabled = true; btn.textContent = '生成中…';
  $('#soe-result').innerHTML = '<div class="empty">正在归类图片并生成报告…</div>';
  try {
    const fd = new FormData();
    fd.append('test_date', date);
    if (name) fd.append('output_name', name);
    dcsPickedFiles.forEach(f => fd.append('files', f, f.name));
    const r = await api('/api/dcs/soe/generate', { method: 'POST', body: fd });
    const miss = (r.missing || []).length
      ? `<div style="color:#b26a00;font-size:13px;margin-top:8px;">提示：${r.missing.map(escapeHtml).join('；')}</div>` : '';
    $('#soe-result').innerHTML = `
      <div class="soe-ok">
        <div class="soe-ok-title">✅ 报告生成成功</div>
        <div>文件名：${escapeHtml(r.file_name)}</div>
        <div>试验时间：${escapeHtml(r.date_text)}</div>
        <div>已替换附图：${Object.entries(r.replaced || {}).map(([n,f]) => `附图${n}←${escapeHtml(f)}`).join('、') || '无'}</div>
        <div style="margin-top:10px;">
          <a class="btn primary" href="/api/dcs/soe/reports/${encodeURIComponent(r.file_name)}/download">⬇️ 下载报告</a>
        </div>
        ${miss}
      </div>`;
    toast('报告已生成');
    loadSoeReports();
  } catch (e) {
    $('#soe-result').innerHTML = `<div class="empty" style="color:#c0392b;">生成失败：${escapeHtml(e.message)}</div>`;
    toast('生成失败：' + e.message, true);
  } finally {
    btn.disabled = false; btn.textContent = '📄 生成报告';
  }
}

async function loadSoeReports() {
  const box = $('#soe-report-list');
  if (!box) return;
  try {
    const d = await api('/api/dcs/soe/reports');
    if (!d.items.length) { box.innerHTML = '<div class="empty">暂无已生成报告</div>'; return; }
    box.innerHTML = `<table><thead><tr><th>文件名</th><th>大小</th><th>生成时间</th><th>操作</th></tr></thead><tbody>
      ${d.items.map(x => `<tr>
        <td>${escapeHtml(x.name)}</td>
        <td>${(x.size/1024).toFixed(0)} KB</td>
        <td>${fmtTime(x.modified*1000)}</td>
        <td>
          <a class="file-link" href="/api/dcs/soe/reports/${encodeURIComponent(x.name)}/download">下载</a>
          <button class="btn danger" data-del="${escapeHtml(x.name)}" style="margin-left:8px;padding:3px 10px;font-size:12px;">删除</button>
        </td>
      </tr>`).join('')}
    </tbody></table>`;
    // 每行单独删除；data-del 用 escapeHtml 转义，读回 dataset 时浏览器会还原原名。
    box.querySelectorAll('[data-del]').forEach(btn => {
      btn.onclick = () => deleteSoeReport(btn.dataset.del);
    });
  } catch (e) { box.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`; }
}

async function deleteSoeReport(name) {
  if (!window.confirm(`确定删除报告「${name}」吗？此操作不可撤销。`)) return;
  try {
    await api(`/api/dcs/soe/reports/${encodeURIComponent(name)}`, { method: 'DELETE' });
    toast('报告已删除');
    await loadSoeReports();
  } catch (e) {
    toast('删除失败：' + e.message, true);
  }
}

async function clearAllSoeReports() {
  const btn = $('#soe-list-clear');
  try {
    const d = await api('/api/dcs/soe/reports');
    if (!d.items.length) { toast('暂无已生成报告'); return; }
    if (!window.confirm(`确定删除全部 ${d.items.length} 份报告吗？此操作不可撤销。`)) return;
    if (btn) { btn.disabled = true; btn.textContent = '删除中…'; }

    // 复用单条删除接口逐份删除，Any 文件删除失败也不阻断其余报告。
    let ok = 0;
    for (const x of d.items) {
      try {
        await api(`/api/dcs/soe/reports/${encodeURIComponent(x.name)}`, { method: 'DELETE' });
        ok += 1;
      } catch (e) {
        // 单份失败继续删下一份，最后汇总提示
      }
    }
    toast(ok === d.items.length ? `已删除 ${ok} 份报告` : `已删除 ${ok} 份，${d.items.length - ok} 份失败`, ok !== d.items.length);
    await loadSoeReports();
  } catch (e) {
    toast('读取报告列表失败：' + e.message, true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🗑️ 一键删除'; }
  }
}

/* ============ 设备库（金山文档仪器台账） ============ */
let devStats = null;
let devCategory = '';
let devDueOnly = false;

function devStatusBadge(status) {
  const cls = status === '在用' ? 'dev-in-use' : (status === '停用' ? 'dev-disabled' : (status === '移交' ? 'dev-transferred' : 'dev-other'));
  return `<span class="dev-status ${cls}">${escapeHtml(status || '未标注')}</span>`;
}

async function renderDevices() {
  const content = $('#content');
  content.innerHTML = `
    <div class="card">
      <div class="card-title">📦 设备库
        <button class="btn primary" id="dev-sync" style="margin-left:auto;">🔄 从金山文档同步最新台账</button>
      </div>
      <p style="color:var(--muted);font-size:13px;margin:0 0 16px;">
        数据来源：金山文档「热控室仪器台账台账2018-2026」，自动识别并展示<strong>最新年度</strong>工作表。
        点击同步可拉取在线最新数据；Token 失效时自动回退到本地缓存。
      </p>
      <div id="dev-summary" class="dev-summary"><div class="empty"><div class="big">⏳</div>加载统计…</div></div>
    </div>
    <div class="card" style="margin-top:16px;">
      <div class="card-title">设备明细 <span id="dev-count" style="color:var(--muted);font-size:13px;font-weight:400;"></span></div>
      <div class="dev-filters">
        <input type="text" id="dev-search" placeholder="搜索名称 / 出厂编码 / 型号 / 厂家 / 存放位置…" style="flex:1;min-width:220px;">
        <select id="dev-status"><option value="">全部状态</option><option value="在用">在用</option><option value="停用">停用</option><option value="移交">移交</option></select>
        <select id="dev-category"><option value="">全部类别</option></select>
        <label class="dev-due-toggle"><input type="checkbox" id="dev-due-only"> 仅看1月内待送检</label>
        <button class="btn" id="dev-reset">重置</button>
      </div>
      <div id="dev-table" class="table-wrap"><div class="empty"><div class="big">⏳</div>加载设备…</div></div>
    </div>`;

  $('#dev-sync').onclick = syncDevices;
  let timer = null;
  $('#dev-search').oninput = () => { clearTimeout(timer); timer = setTimeout(loadDeviceTable, 300); };
  $('#dev-status').onchange = loadDeviceTable;
  $('#dev-category').onchange = () => { devCategory = $('#dev-category').value; loadDeviceTable(); };
  $('#dev-due-only').onchange = e => { devDueOnly = e.target.checked; loadDeviceTable(); };
  $('#dev-reset').onclick = () => {
    $('#dev-search').value = ''; $('#dev-status').value = ''; $('#dev-category').value = '';
    $('#dev-due-only').checked = false;
    devCategory = ''; devDueOnly = false; loadDeviceTable();
  };

  try {
    devStats = await api('/api/devices/stats');
    renderDevSummary();
    const catSel = $('#dev-category');
    devStats.categories.forEach(c => {
      const o = document.createElement('option');
      o.value = c.name; o.textContent = `${c.name} (${c.count})`;
      catSel.appendChild(o);
    });
    await loadDeviceTable();
  } catch (e) {
    $('#dev-summary').innerHTML = `<div class="empty" style="color:#c0392b;">统计加载失败：${escapeHtml(e.message)}</div>`;
  }
}

function renderDevSummary() {
  const s = devStats;
  if (!s) return;
  const box = $('#dev-summary');
  box.innerHTML = `
    <div class="dev-kpis">
      <div class="dev-kpi"><div class="dev-kpi-num">${s.total}</div><div class="dev-kpi-label">设备总数</div></div>
      <div class="dev-kpi"><div class="dev-kpi-num dev-c-green">${s.in_use}</div><div class="dev-kpi-label">在用</div></div>
      <div class="dev-kpi"><div class="dev-kpi-num dev-c-gray">${s.disabled}</div><div class="dev-kpi-label">停用</div></div>
      <div class="dev-kpi"><div class="dev-kpi-num dev-c-blue">${s.transferred}</div><div class="dev-kpi-label">移交</div></div>
      <div class="dev-kpi dev-kpi-due ${devDueOnly ? 'active' : ''}" id="dev-kpi-due" role="button" tabindex="0" title="点击查看/取消待送检筛选">
        <div class="dev-kpi-num dev-c-orange">${s.due_soon}</div><div class="dev-kpi-label">1月内待送检</div>
      </div>
    </div>
    <div class="dev-meta">
      最新年度：<strong>${escapeHtml(s.latest_year || '—')}</strong>
      · 同步时间：${escapeHtml(s.synced_at || '—')}
      · 来源：<a href="${escapeHtml(s.source_url)}" target="_blank" rel="noopener">金山文档台账 ↗</a>
      <div style="margin-top:4px;color:var(--muted);font-size:12px;">⏰ 待送检口径：${escapeHtml(s.due_soon_note || '在用且下次检定日期≤1个月内（含已逾期）')}；此类设备在明细中置顶并标黄。</div>
    </div>`;
  // KPI 卡片点击切换「仅看待送检」筛选，与筛选区复选框联动
  const dueKpi = $('#dev-kpi-due');
  if (dueKpi) {
    dueKpi.onclick = () => {
      devDueOnly = !devDueOnly;
      const cb = $('#dev-due-only');
      if (cb) cb.checked = devDueOnly;
      dueKpi.classList.toggle('dev-kpi-active', devDueOnly);
      loadDeviceTable();
    };
  }
}

async function loadDeviceTable() {
  const box = $('#dev-table');
  if (!box) return;
  const params = new URLSearchParams();
  const kw = $('#dev-search') ? $('#dev-search').value.trim() : '';
  const st = $('#dev-status') ? $('#dev-status').value : '';
  if (kw) params.set('search', kw);
  if (st) params.set('status', st);
  if (devCategory) params.set('category', devCategory);
  if (devDueOnly) params.set('due_soon_only', 'true');
  try {
    const d = await api('/api/devices?' + params.toString());
    $('#dev-count').textContent = `共 ${d.total} 条${devDueOnly ? '（仅待送检）' : ''}`;
    if (!d.items.length) { box.innerHTML = '<div class="empty">无匹配设备</div>'; return; }
    const rows = d.items.map(x => {
      const dueTag = x.due_soon
        ? `<span class="dev-due-tag">${x.overdue ? '⚠ 已逾期' : '⏰ 1月内送检'}</span>` : '';
      return `
      <tr class="${x.due_soon ? 'dev-row-due' : ''}">
        <td>${escapeHtml(x.seq)}</td>
        <td><strong>${escapeHtml(x.name)}</strong>${dueTag}${x.old_name && x.old_name !== x.name ? `<div style="color:var(--muted);font-size:11px;">旧：${escapeHtml(x.old_name)}</div>` : ''}</td>
        <td>${escapeHtml(x.category)}</td>
        <td>${escapeHtml(x.model)}</td>
        <td>${escapeHtml(x.serial_no)}</td>
        <td>${escapeHtml(x.manufacturer)}</td>
        <td>${devStatusBadge(x.status)}</td>
        <td>${escapeHtml(x.next_verify_date)}</td>
        <td>${escapeHtml(x.location)}</td>
        <td class="wrap">${escapeHtml(x.remark)}</td>
      </tr>`;
    }).join('');
    box.innerHTML = `<table>
      <thead><tr><th>序号</th><th>名称</th><th>类别</th><th>型号规格</th><th>出厂编码</th><th>生产厂家</th><th>状态</th><th>下次检定</th><th>存放位置</th><th>备注</th></tr></thead>
      <tbody>${rows}</tbody></table>`;
  } catch (e) {
    box.innerHTML = `<div class="empty" style="color:#c0392b;">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

async function syncDevices() {
  const btn = $('#dev-sync');
  if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }
  try {
    const r = await api('/api/devices/sync', { method: 'POST' });
    if (r.fallback) {
      toast(`在线同步失败，已用本地缓存（${r.total} 条，${r.year} 年）。原因：${r.error || '未知'}`, true);
    } else {
      toast(`同步成功：${r.year} 年 ${r.total} 台设备`);
    }
    devStats = await api('/api/devices/stats');
    renderDevSummary();
    await loadDeviceTable();
  } catch (e) {
    toast('同步失败：' + e.message, true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔄 从金山文档同步最新台账'; }
  }
}

/* 只有已接入页面的工具才配置卡片跳转，避免把未开发工具做成假入口。 */
const TOOL_PAGE_ROUTES = {
  'dcs-performance-test': 'dcs',
  'thermal-primary-frequency': 'frequency',
  'sf6-density-relay-check': 'sf6',
  'analog-disturbance-test': 'analog',
  'equipment-library': 'devices',
};

async function renderTools() {
  const content = $('#content');
  try {
    const d = await api('/api/tools');
    if (!d.items.length) { content.innerHTML = '<div class="empty">暂无工具</div>'; return; }
    const cards = d.items.map(t => {
      const route = TOOL_PAGE_ROUTES[t.code];
      // 可进入的工具直接用 <a href="#route">，即使 JS 事件绑定失败也能靠原生 hash 跳转。
      const tag = route ? 'a' : 'div';
      const attrs = route ? `href="#${route}" data-route="${route}" aria-label="进入${escapeHtml(t.name)}"` : '';
      return `
      <${tag} class="tool-card" ${attrs}>
        <div class="tool-head">
          <div class="tool-icon">${escapeHtml(t.icon || '🛠️')}</div>
          <div>
            <div class="tool-name">${escapeHtml(t.name)}</div>
            <div class="tool-cat">${escapeHtml(t.category)}</div>
          </div>
        </div>
        <div class="tool-desc">${escapeHtml(t.description || '')}</div>
        <div class="tool-foot">
          <span class="tool-version">v${escapeHtml(t.version)}</span>
          <span style="display:flex; align-items:center; gap:8px;">
            ${statusBadge(t.status)}
            ${route ? '<span class="tool-enter">进入 →</span>' : ''}
          </span>
        </div>
      </${tag}>`;
    }).join('');
    content.innerHTML = `<div class="tool-grid">${cards}</div>
      <div class="card" style="margin-top:20px;"><div class="card-title">开发计划</div>
        <p style="color:var(--muted);">已开放「火电一次调频」「DCS 性能试验 · SOE 性能测试」「SF6气体密度继电器校验」「模拟量扰动试验」（原始记录提取、指导书判定与试验报告生成）与「设备库」（金山文档仪器台账），点击对应卡片进入；其余模块仍在开发中。</p>
      </div>`;
  } catch (e) {
    content.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

/* ============ 任务调度 ============ */
async function renderTasks() {
  const content = $('#content');
  try {
    const d = await api('/api/tasks');
    const cards = d.items.map(t => `
      <div class="card" style="margin-bottom:16px;">
        <div class="card-title">${escapeHtml(t.name)}
          <button class="btn primary" data-run="${escapeHtml(t.code)}">立即执行</button>
        </div>
        <div style="color:var(--muted); margin-bottom:8px;">${escapeHtml(t.description || '')}</div>
        <div style="display:flex; gap:28px; font-size:13px; flex-wrap:wrap;">
          <span>触发方式：<strong>${t.trigger_type === 'interval' ? `每 ${t.interval_days} 天` : escapeHtml(t.cron_expr || '—')}</strong></span>
          <span>状态：${t.enabled ? '已启用' : '已停用'}</span>
          <span>上次执行：${fmtTime(t.last_run_at)}</span>
          <span>下次执行：${fmtTime(t.next_run_at)}</span>
        </div>
        <div id="runs-${escapeHtml(t.code)}" style="margin-top:14px;"></div>
      </div>`).join('');
    content.innerHTML = cards || '<div class="empty">暂无定时任务</div>';

    content.querySelectorAll('[data-run]').forEach(btn => {
      btn.onclick = async () => {
        const code = btn.dataset.run;
        btn.disabled = true; btn.textContent = '触发中…';
        try { const r = await api(`/api/tasks/${code}/run`, { method: 'POST' }); toast(r.message || '已触发'); }
        catch (e) { toast('触发失败：' + e.message, true); }
        setTimeout(() => { btn.disabled = false; btn.textContent = '立即执行'; }, 1500);
      };
    });

    for (const t of d.items) await loadRuns(t.code);
  } catch (e) {
    content.innerHTML = `<div class="empty">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

async function loadRuns(code) {
  const box = $(`#runs-${code}`);
  if (!box) return;
  try {
    const d = await api(`/api/tasks/${code}/runs`);
    if (!d.items.length) { box.innerHTML = '<div style="font-size:12px; color:var(--muted);">暂无执行记录</div>'; return; }
    const rows = d.items.map(r => `
      <tr><td>#${r.id}</td><td>${statusBadge(r.status)}</td>
      <td class="wrap">${escapeHtml(r.message || '')}</td>
      <td>${fmtTime(r.started_at)}</td><td>${fmtTime(r.finished_at)}</td></tr>`).join('');
    box.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>ID</th><th>状态</th><th>说明</th><th>开始</th><th>结束</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  } catch (e) {
    box.innerHTML = `<div style="font-size:12px; color:var(--red);">加载失败：${escapeHtml(e.message)}</div>`;
  }
}

/* ============ 初始化 ============ */
async function checkHealth() {
  try {
    await api('/api/health');
    $('#api-status').textContent = '服务正常';
    $('.dot').classList.add('ok');
  } catch (e) {
    $('#api-status').textContent = '服务未连接';
    $('.dot').classList.add('err');
  }
}

document.querySelectorAll('.nav-item').forEach(a => {
  a.addEventListener('click', e => {
    e.preventDefault();
    navigate(a.dataset.page);
  });
});

// <a href="#dcs"> 卡片走 hashchange；侧边栏 pushState 后前进/后退走 popstate。
window.addEventListener('hashchange', () => navigate(pageFromHash(), false));
window.addEventListener('popstate', () => navigate(pageFromHash(), false));

const logoutBtn = $('#logout-btn');
if (logoutBtn) {
  logoutBtn.addEventListener('click', async () => {
    try { await fetch('/api/auth/logout', { method: 'POST' }); } catch (e) {}
    location.href = '/login';
  });
}

/* ============ 云端授权管理（扫描全能王 OCR + 金山文档） ============ */
function openOcrAuthModal() {
  const old = $('#ocr-auth-overlay');
  if (old) old.remove();
  const overlay = document.createElement('div');
  overlay.id = 'ocr-auth-overlay';
  overlay.className = 'dirpick-overlay';
  overlay.innerHTML = `<div class="dirpick-modal" role="dialog" aria-modal="true" aria-label="云端授权管理" style="width:min(620px,100%);">
    <div class="dirpick-head"><div class="dirpick-title">🔑 云端授权管理</div>
      <button class="dirpick-close" id="ocr-auth-close" type="button">×</button></div>
    <div style="padding:18px;font-size:13px;line-height:1.7;">
      <div id="ocr-auth-status" style="margin-bottom:10px;color:var(--muted);">正在查询授权状态…</div>
      <p style="margin:0 0 10px;color:var(--muted);">SF6 与模拟量 PDF 通过扫描全能王云端 OCR 识别。首次使用或到期（约 20 天）时需完成一次授权，授权对整个班组生效，token 仅存服务端密钥链。</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <button class="btn" id="ocr-get-code" type="button">获取 OCR 授权链接</button>
        <button class="btn secondary" id="ocr-do-poll" type="button" disabled>我已授权，确认</button>
      </div>
      <div id="ocr-auth-link" style="word-break:break-all;margin-bottom:18px;"></div>
      <hr style="border:none;border-top:1px solid var(--border);margin:6px 0 16px;">
      <div id="kdocs-auth-status" style="margin-bottom:10px;color:var(--muted);">正在查询金山文档授权状态…</div>
      <p style="margin:0 0 10px;color:var(--muted);">SF6 证书自动登记金山台账、设备库在线同步依赖金山文档授权，有效期约 1 年；授权后对整个班组生效。</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <button class="btn" id="kdocs-get-code" type="button">获取金山文档授权链接</button>
      </div>
      <div id="kdocs-auth-link" style="word-break:break-all;"></div>
    </div>
  </div>`;
  document.body.appendChild(overlay);
  let kdTimer = null;
  const close = () => { if (kdTimer) clearInterval(kdTimer); overlay.remove(); };
  $('#ocr-auth-close', overlay).onclick = close;
  overlay.addEventListener('click', e => { if (e.target === overlay) close(); });

  const statusEl = $('#ocr-auth-status', overlay);
  const linkEl = $('#ocr-auth-link', overlay);
  const pollBtn = $('#ocr-do-poll', overlay);
  let lastCode = '';

  async function refresh() {
    try {
      const d = await api('/api/ocr/status');
      statusEl.innerHTML = d.authenticated
        ? `<span style="color:#16a34a;font-weight:700;">✅ OCR 已授权</span> · 有效期：${escapeHtml(d.expires_at || '未知')}`
        : `<span style="color:#dc2626;font-weight:700;">⚠️ OCR 未授权</span> · ${escapeHtml(d.message || '')}`;
    } catch (e) {
      statusEl.textContent = '状态查询失败：' + e.message;
    }
  }
  refresh();

  $('#ocr-get-code', overlay).onclick = async (e) => {
    e.target.disabled = true;
    try {
      const d = await api('/api/ocr/login-code', { method: 'POST' });
      if (d.auth_url) {
        lastCode = d.code || '';
        linkEl.innerHTML = `请在浏览器打开：<a href="${escapeHtml(d.auth_url)}" target="_blank" rel="noopener" style="color:var(--accent);font-weight:600;">${escapeHtml(d.auth_url)}</a><div style="margin-top:8px;color:var(--muted);font-size:12px;">打开并确认授权后，点击上方「我已授权，确认」</div>`;
        pollBtn.disabled = false;
      } else {
        linkEl.innerHTML = `<span style="color:#dc2626;">${escapeHtml(d.message || '获取授权链接失败')}</span>`;
      }
    } catch (err) { toast('获取授权链接失败：' + err.message, true); }
    e.target.disabled = false;
  };

  pollBtn.onclick = async () => {
    pollBtn.disabled = true;
    pollBtn.textContent = '等待授权中…（最长 2 分钟）';
    try {
      const d = await api('/api/ocr/login-poll', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: lastCode, timeout: 120 })
      });
      toast(d.message || (d.authenticated ? 'OCR 授权成功' : '授权未完成'), !d.authenticated);
      await refresh();
      if (d.authenticated) setTimeout(close, 1200);
    } catch (err) { toast('确认授权失败：' + err.message, true); }
    pollBtn.disabled = false;
    pollBtn.textContent = '我已授权，确认';
  };

  // ---- 金山文档授权 ----
  const kdStatusEl = $('#kdocs-auth-status', overlay);
  const kdLinkEl = $('#kdocs-auth-link', overlay);
  async function refreshKdocs() {
    try {
      const d = await api('/api/kdocs/status');
      kdStatusEl.innerHTML = d.authenticated
        ? `<span style="color:#16a34a;font-weight:700;">✅ 金山文档已授权</span> · ${escapeHtml(d.source || '')}`
        : `<span style="color:#dc2626;font-weight:700;">⚠️ 金山文档未授权</span> · ${escapeHtml(d.message || '')}${d.waiting ? '（等待浏览器确认中…）' : ''}`;
      if (d.authenticated) {
        const justAuthorized = !!kdTimer;
        if (kdTimer) {
          clearInterval(kdTimer); kdTimer = null;
          toast('金山文档授权成功', false);
        }
        refreshSf6Meta(justAuthorized);
      }
    } catch (e) { kdStatusEl.textContent = '状态查询失败：' + e.message; }
  }
  refreshKdocs();

  $('#kdocs-get-code', overlay).onclick = async () => {
    try {
      const d = await api('/api/kdocs/login', { method: 'POST' });
      if (d.auth_url) {
        kdLinkEl.innerHTML = `请在浏览器打开：<a href="${escapeHtml(d.auth_url)}" target="_blank" rel="noopener" style="color:var(--accent);font-weight:600;">${escapeHtml(d.auth_url)}</a><div style="margin-top:8px;color:var(--muted);font-size:12px;">确认授权后页面会自动完成，无需再点按钮</div>`;
        if (!kdTimer) kdTimer = setInterval(refreshKdocs, 3000);
      } else {
        kdLinkEl.innerHTML = `<span style="color:#dc2626;">${escapeHtml(d.message || '获取授权链接失败')}</span>`;
      }
      await refreshKdocs();
    } catch (err) { toast('获取金山文档授权链接失败：' + err.message, true); }
  };
}

const ocrAuthBtn = $('#ocr-auth-btn');
if (window.PT_CLOUD_MODE && ocrAuthBtn) {
  ocrAuthBtn.style.display = '';
  ocrAuthBtn.addEventListener('click', openOcrAuthModal);
  Promise.all([api('/api/ocr/status').catch(() => ({})), api('/api/kdocs/status').catch(() => ({}))])
    .then(([o, k]) => {
      ocrAuthBtn.textContent = (o.authenticated && k.authenticated)
        ? '云端已授权'
        : '⚠ 云端待授权';
    });
}

checkHealth();
navigate(pageFromHash(), false);
