/* ==========================================================================
   志愿突击 · 控制台前端逻辑（无依赖，原生 JS）
   ========================================================================== */
'use strict';
const $ = (id) => document.getElementById(id);
const qs = (s, r = document) => r.querySelector(s);
const qsa = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const splitList = (s) => String(s || '').split(/[,，\n]/).map((x) => x.trim()).filter(Boolean);
const splitLines = (s) => String(s || '').split(/\n/).map((x) => x.trim()).filter(Boolean);

const S = {
  state: null,
  tab: 'dash',
  cfg: null,        // {raw, data, warnings, path}
  cfgDirty: false,
  logs: [],
  ws: null,
  acct: null,
  qrData: null,
  qrFetchedAt: 0,
  lastQr: null,
  groups: [],
  job: null,
};

const PF_FIELDS = [
  ['name', '姓名'], ['student_id', '学号'], ['phone', '手机号'], ['qq', 'QQ 号'],
  ['email', '邮箱'], ['gender', '性别'], ['grade', '年级'], ['college', '学院'],
  ['major', '专业'], ['class', '班级'],
];

async function api(path, body) {
  try {
    const opt = body === undefined
      ? { method: 'GET', headers: { 'X-App-Token': localStorage.getItem('vs_token') || '' } }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    const d = await r.json().catch(() => ({ ok: false, error: 'HTTP ' + r.status }));
    if (!d.ok && d.error && r.status >= 400) toast(d.error, 'err');
    return d;
  } catch (e) {
    return { ok: false, error: '网络错误: ' + e };
  }
}

function toast(msg, type = '', ms = 3600) {
  const box = $('toastBox');
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; setTimeout(() => el.remove(), 320); }, ms);
}

async function copyText(t) {
  try {
    await navigator.clipboard.writeText(t);
    toast('已复制到剪贴板 ✔', 'ok', 1600);
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = t; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('已复制 ✔', 'ok', 1600); } catch (_) { toast('复制失败，请手动选择复制', 'warn'); }
    ta.remove();
  }
}

/* ------------------------------------------------------------------ 弹窗 */
function openModal(title, html) {
  $('modalTitle').textContent = title;
  $('modalBody').innerHTML = html;
  $('modalMask').classList.add('show');
}
function closeModal() { $('modalMask').classList.remove('show'); }

function showJobResult(res, title) {
  const ok = res && res.ok;
  const rc = res && res.rc !== undefined ? res.rc : '?';
  const out = (res && (res.output || res.error || '')) || '（无输出）';
  openModal(title || '任务结果', `
    <div class="row" style="margin-bottom:10px">
      <span class="badge ${ok ? 'ok' : 'warn'}">${ok ? '✔ 成功' : '⚠ 未成功'} · 退出码 ${esc(rc)}</span>
    </div>
    <pre class="code" style="max-height:56vh;overflow:auto">${esc(out)}</pre>`);
}

/* ------------------------------------------------------------------ 导航 */
function switchTab(name) {
  S.tab = name;
  qsa('#nav button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  qsa('.tab').forEach((s) => s.classList.toggle('active', s.id === 'tab-' + name));
  window.scrollTo({ top: 0 });
  try { localStorage.setItem('vs_tab', name); } catch (e) { }
  if (name === 'config' && !S.cfg) loadConfig();
  if (name === 'account') loadAccount(true);
  if (name === 'groups') loadGroups(false);
  if (name === 'settings') renderSettings();
  if (name === 'wechat') renderWechat();
  if (name === 'dash') scrollConsole();
}

/* ------------------------------------------------------------------ WebSocket 实时日志 */
function connectWS() {
  if (typeof WebSocket === 'undefined') return;
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  let ws;
  try { ws = new WebSocket(`${proto}://${location.host}/ws`); } catch (e) { return; }
  S.ws = ws;
  ws.onopen = () => setWsBadge(true);
  ws.onclose = () => { setWsBadge(false); setTimeout(connectWS, 2500); };
  ws.onmessage = (ev) => {
    let d; try { d = JSON.parse(ev.data); } catch (e) { return; }
    handleWs(d);
  };
}
function setWsBadge(ok) {
  const b = $('wsBadge');
  b.textContent = ok ? '实时连接' : '重连中…';
  b.className = 'badge ' + (ok ? 'ok' : 'warn');
}
function classifyLog(l) {
  if (l.level !== 'raw') return l.level || '';
  const m = l.msg || '';
  if (/Traceback|Error|Exception|✖|失败|错误|已退出/.test(m)) return 'err';
  if (/✔|提交成功|解码成功/.test(m)) return 'ok';
  if (/⚠|警告|WARN|未被规则|重复链接/.test(m)) return 'warn';
  if (/»|====|已启动|开始抢报名|目标链接/.test(m)) return 'stage';
  return '';
}
function logLineHtml(l) {
  const cls = classifyLog(l);
  const tag = l.tag && l.tag !== '引擎' ? `<span class="tag">${esc(l.tag)}</span>` : '';
  return `<div class="ln ${cls}"><span class="ts">${esc(l.t || '')}</span>${tag}${esc(l.msg || '')}</div>`;
}
function renderConsole() {
  const body = $('consoleBody');
  body.innerHTML = S.logs.slice(-600).map(logLineHtml).join('');
  scrollConsole();
}
function scrollConsole() {
  const body = $('consoleBody');
  if ($('logAuto') && $('logAuto').checked) body.scrollTop = body.scrollHeight;
}
function appendLog(l) {
  S.logs.push(l);
  if (S.logs.length > 1000) S.logs.splice(0, S.logs.length - 1000);
  const body = $('consoleBody');
  body.insertAdjacentHTML('beforeend', logLineHtml(l));
  while (body.childElementCount > 800) body.removeChild(body.firstElementChild);
  scrollConsole();
}

function handleWs(d) {
  if (d.type === 'hello') {
    S.logs = d.logs || [];
    renderConsole();
    if (d.engine) applyEngine(d.engine);
  } else if (d.type === 'log') {
    appendLog(d);
  } else if (d.type === 'engine') {
    applyEngine(d);
  } else if (d.type === 'result') {
    if (S.state) {
      S.state.results = [d.row, ...(S.state.results || [])].slice(0, 30);
      renderResults(S.state.results);
    }
    toast(d.row.ok ? `✔ 提交成功 · ${d.row.latency_ms} ms` : `✖ 本次未成功：${d.row.outcome || ''}`, d.row.ok ? 'ok' : 'warn');
    loadState();
  } else if (d.type === 'job') {
    S.job = d.state === 'start' ? d.label : null;
    renderJobState();
  }
}

/* ------------------------------------------------------------------ 状态轮询 */
async function loadState() {
  const s = await api('/api/state');
  if (!s.ok) return;
  S.state = s;
  renderPills(s);
  renderHero(s);
  renderStats(s);
  if (s.results && !S._resultsLoaded) { renderResults(s.results); S._resultsLoaded = true; }
  $('mockUrlTxt') && ($('mockUrlTxt').textContent = s.mock.url);
  if (S.tab === 'groups') renderGroups(s.groups || []);
  if (S.tab === 'account') { loadAccount(false); }
  if (S.tab === 'settings') renderSettings();
  if (S.tab === 'wechat') renderWechat();
}

function applyEngine(info) {
  if (!S.state) S.state = {};
  S.state.engine = info;
  renderHero(S.state);
  renderJobState();
}

function renderPills(s) {
  const en = s.engine || {};
  const ob = s.onebot || {};
  const nst = s.napcat || {};
  const qqOk = ob.up && nst.isLogin;
  $('pillQqDot').className = 'dot ' + (qqOk ? 'ok' : (nst.webui_up ? 'warn' : 'err'));
  $('pillQqTxt').textContent = qqOk ? `小号 ${ob.user_id || ''} 在线` : (nst.webui_up ? (nst.isLogin ? '登录中…' : (nst.loginPhase === 'waiting_qrcode' ? '等待扫码' : nst.loginPhase || '未登录')) : 'NapCat 未启动');
  $('pillQq').className = 'pill ' + (qqOk ? 'ok' : 'warn');
  $('pillEnDot').className = 'dot ' + (en.running ? 'ok pulse' : '');
  $('pillEnTxt').textContent = en.running ? '运行中' : '未启动';
  $('pillEngine').className = 'pill ' + (en.running ? 'ok' : '');
  // 侧边栏
  $('sdDotQq').className = 'dot ' + (qqOk ? 'ok' : (nst.webui_up ? 'warn' : 'err'));
  $('sdQq').textContent = qqOk ? `${ob.nickname || '机器人'} · ${ob.user_id}` : (nst.webui_up ? '未登录' : '未启动');
  $('sdDotEn').className = 'dot ' + (en.running ? 'ok pulse' : '');
  $('sdEn').textContent = en.running ? '运行中' : '未启动';
  const p = (s.config || {}).profile || {};
  $('sdProfile').textContent = p.name ? `填表人：${p.name} · ${p.student_id || '未填学号'}` : '填表人信息未填';
  renderJobState();
}

function renderJobState() {
  const running = !!S.job;
  $('jobbar').classList.toggle('show', running);
  $('jobText').textContent = `正在执行：${S.job || ''} …（过程日志在实时日志里）`;
  $('pillJob').style.display = running ? 'inline-flex' : 'none';
  $('pillJobTxt').textContent = S.job || '';
  qsa('[data-job]').forEach((b) => (b.disabled = running));
}

function fmtUptime(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s2 = sec % 60;
  return (h ? h + ':' : '') + String(m).padStart(2, '0') + ':' + String(s2).padStart(2, '0');
}

function renderHero(s) {
  const en = s.engine || {};
  const btn = $('btnToggleEngine');
  if (en.running) {
    btn.textContent = '■ 停止抢名额';
    btn.classList.remove('primary'); btn.classList.add('danger');
    const started = en.started_at ? (Date.now() / 1000 - en.started_at) : en.uptime_s || 0;
    $('engineState').innerHTML = `<span class="dot ok pulse"></span>运行中 · PID ${esc(en.pid || '')} · 已运行 ${fmtUptime(started)}`;
  } else {
    btn.textContent = '▶ 开始抢名额';
    btn.classList.add('primary'); btn.classList.remove('danger');
    $('engineState').innerHTML = `<span class="dot"></span>引擎未启动`;
  }
  // 概要 chips
  const c = s.config || {};
  const groups = c.group_ids || [];
  const groupNames = {};
  (s.groups || []).forEach((g) => { groupNames[g.group_id] = g.group_name; });
  const chips = [];
  chips.push(`<span class="badge info">👤 ${esc((c.profile || {}).name || '未填姓名')} · ${esc((c.profile || {}).student_id || '未填学号')}</span>`);
  if (groups.length) groups.forEach((g) => chips.push(`<span class="badge ok">👥 ${esc(groupNames[g] || g)}</span>`));
  else chips.push(`<span class="badge warn">👥 未选择监听群</span>`);
  chips.push(`<span class="badge ${c.fill_headless ? 'ok' : 'warn'}">${c.fill_headless ? '⚡ 无头加速' : '🖥️ 显示浏览器'}</span>`);
  chips.push(`<span class="badge">🧩 字段规则 ${c.match_rules_count || 0} 条 · 选项偏好 ${c.choice_rules_count || 0} 条</span>`);
  $('heroChips').innerHTML = chips.join('');
}

function renderStats(s) {
  const st = s.stats || {};
  $('stTotal').textContent = st.total || 0;
  $('stSuccess').textContent = st.success || 0;
  $('stLast').innerHTML = st.last_latency_ms != null ? `${Math.round(st.last_latency_ms)}<small>ms</small>` : '—';
  $('stAvg').innerHTML = st.avg_latency_ms != null ? `${Math.round(st.avg_latency_ms)}<small>ms</small>` : '—';
}

function outcomeLabel(r) {
  if (r.ok) return '提交成功';
  const map = {
    already_submitted: '已提交过', closed: '名额已满/已截止', validation_failed: '表单校验未通过',
    submit_not_found: '未找到提交按钮', no_fields: '页面没有可填写的表单', timeout_unknown: '结果未知（需人工确认）', error: '执行出错',
  };
  return map[r.outcome] || r.outcome || '未成功';
}
function renderResults(rows) {
  const box = $('resultList');
  if (!rows || !rows.length) {
    box.innerHTML = `<div class="hint" style="padding:18px 4px">还没有记录。到「🧰 工具箱」用一张测试二维码演练一次，或启动引擎等待群里的报名码。</div>`;
    return;
  }
  box.innerHTML = rows.map((r) => `
    <div class="result-item ${r.ok ? '' : 'bad'}">
      <div class="ic">${r.ok ? '✔' : '✖'}</div>
      <div style="flex:1;min-width:0">
        <div class="ti">${esc(outcomeLabel(r))} · <span class="lat">${esc(r.latency_ms != null ? r.latency_ms + ' ms' : '')}</span></div>
        <div class="me">${esc(r.time || '')} · ${esc(r.source || '')}</div>
        <div class="me">${esc(r.message || '')} ${r.url ? '· <span class="mono">' + esc(String(r.url).slice(0, 60)) + '</span>' : ''}</div>
      </div>
    </div>`).join('');
}

/* ------------------------------------------------------------------ 引擎按钮 */
async function toggleEngine() {
  const running = S.state && S.state.engine && S.state.engine.running;
  const btn = $('btnToggleEngine');
  btn.disabled = true;
  const res = running ? await api('/api/engine/stop', {}) : await api('/api/engine/start', {});
  btn.disabled = false;
  if (res.ok) {
    toast(running ? '引擎已停止' : `引擎已启动${res.pid ? '（PID ' + res.pid + '）' : ''}`, 'ok');
    setTimeout(loadState, 600);
    if (!running) setTimeout(loadState, 2600);
  } else {
    toast(res.error || '操作失败', 'err');
    if (!running && /config|配置/.test(res.error || '')) switchTab('config');
  }
}

/* ==========================================================================
   配置页
   ========================================================================== */
async function loadConfig() {
  const d = await api('/api/config');
  if (!d.ok) { toast(d.error || '读取配置失败', 'err'); return; }
  S.cfg = d;
  renderConfig();
  setDirty(false);
}

function renderConfig() {
  const d = S.cfg;
  if (!d) return;
  const data = d.data || {};
  $('cfgPathBadge').textContent = d.path || 'config.yaml';
  // 警告
  const ws = d.warnings || [];
  $('cfgWarnings').innerHTML = ws.length
    ? `<div class="warn-list"><b>配置提醒（不影响保存）：</b><ul>${ws.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : '';
  renderProfileFields(data.profile || {});
  renderQqFields(data.qq || {});
  renderChoiceRules(data.choice_rules || []);
  renderFillFields(data.fill || {});
  $('rawYaml').value = d.raw || '';
}

function renderProfileFields(prof) {
  $('pfFields').innerHTML = PF_FIELDS.map(([k, label]) => `
    <label class="f"><span><b>${label}</b> <span class="mono">${k}</span></span>
      <input type="text" id="pf_${k}" value="${esc(prof[k] ?? '')}" placeholder="请输入${label}"></label>`).join('');
  const extras = Object.keys(prof).filter((k) => !PF_FIELDS.some(([x]) => x === k));
  $('pfExtra').innerHTML = extras.map((k) => extraRowHtml(k, prof[k])).join('');
}
function extraRowHtml(k = '', v = '') {
  return `<div class="rule-row extra-row" style="grid-template-columns:1fr 1.6fr 36px">
    <input type="text" class="ek mono" placeholder="字段名，如 dorm" value="${esc(k)}">
    <input type="text" class="ev" placeholder="字段值，如 3栋502" value="${esc(v)}">
    <button class="del" title="删除">🗑</button></div>`;
}

function renderQqFields(qq) {
  const headless = (S.cfg.data.fill || {}).headless;
  $('qqFields').innerHTML = `
    <label class="f"><span><b>OneBot WS 地址</b> ws_url</span><input type="text" id="qq_ws_url" class="mono" value="${esc(qq.ws_url || '')}"></label>
    <label class="f"><span><b>Access Token</b> access_token</span><input type="text" id="qq_access_token" class="mono" value="${esc(qq.access_token || '')}"></label>
    <label class="f"><span><b>去重窗口（秒）</b> dedupe_seconds</span><input type="number" id="qq_dedupe" value="${esc(qq.dedupe_seconds ?? 600)}"></label>
    <label class="f"><span><b>附加关键词（可选，逗号分隔）</b> text_keywords：图片附带文字包含才处理</span><input type="text" id="qq_keywords" value="${esc((qq.text_keywords || []).join(', '))}" placeholder="留空=所有图片都处理"></label>
    <label class="f"><span><b>也识别文字链接</b> handle_text_url</span><span class="switch"><input type="checkbox" id="qq_handle_text" ${qq.handle_text_url ? 'checked' : ''}><i></i><span>开启后群里发的文字链接也会抢</span></span></label>
    <label class="f"><span><b>允许的链接域名（每行一个正则）</b> url_allow_regex</span><textarea id="qq_allow" style="min-height:64px" spellcheck="false">${esc((qq.url_allow_regex || []).join('\n'))}</textarea></label>`;
}

function choiceRuleRow(r = {}) {
  const div = document.createElement('div');
  div.className = 'rule-row';
  const pref = Array.isArray(r.prefer) ? r.prefer.join(', ') : '';
  div.innerHTML = `
    <input type="text" class="rp mono" value="${esc(r.pattern || '')}" placeholder="如 时段|时间|场次|批次">
    <input type="text" class="rpre" value="${esc(pref)}" placeholder="如 上午, 下午（按顺序优先）">
    <label class="switch"><input type="checkbox" class="rmul" ${r.multi ? 'checked' : ''}><i></i></label>
    <select class="rfield"><option value="">（用资料字段）</option>${PF_FIELDS.map(([k, l]) => `<option value="${k}" ${r.field === k ? 'selected' : ''}>${l} (${k})</option>`).join('')}</select>
    <button class="del" title="删除这条规则">🗑</button>`;
  qs('.del', div).onclick = () => { div.remove(); setDirty(true); };
  return div;
}
function renderChoiceRules(rules) {
  const box = $('choiceRules');
  box.innerHTML = '';
  rules.forEach((r) => box.appendChild(choiceRuleRow(r)));
  if (!rules.length) box.appendChild(choiceRuleRow({}));
}

function renderFillFields(f) {
  const opt = (v, cur, label) => `<option value="${v}" ${String(cur) === v ? 'selected' : ''}>${label}</option>`;
  $('fillFields').innerHTML = `
    <label class="f"><span><b>无头模式（不显示浏览器窗口，更快）</b> headless</span><span class="switch"><input type="checkbox" id="fill_headless" ${f.headless ? 'checked' : ''}><i></i><span>推荐开启</span></span></label>
    <label class="f"><span><b>页面加载完成标准</b> wait_until</span><select id="fill_wait_until">${['domcontentloaded', 'load', 'commit', 'networkidle'].map((v) => opt(v, f.wait_until || 'domcontentloaded', v)).join('')}</select></label>
    <label class="f"><span><b>浏览器内核</b> browser_channel</span><select id="fill_channel">${opt('', f.browser_channel || '', '自动（Chrome → Edge）')}${opt('chrome', f.browser_channel || '', 'Chrome')}${opt('msedge', f.browser_channel || '', 'Edge')}</select></label>
    <label class="f"><span><b>打开页面超时 ms</b> nav_timeout_ms</span><input type="number" id="fill_nav" value="${esc(f.nav_timeout_ms ?? 8000)}"></label>
    <label class="f"><span><b>等表单出现最长 ms</b> form_wait_ms</span><input type="number" id="fill_form" value="${esc(f.form_wait_ms ?? 2500)}"></label>
    <label class="f"><span><b>提交后等结果最长 ms</b> submit_wait_ms</span><input type="number" id="fill_submit" value="${esc(f.submit_wait_ms ?? 5000)}"></label>
    <label class="f"><span><b>慢动作调试 ms</b> slow_mo_ms（0=关闭）</span><input type="number" id="fill_slow" value="${esc(f.slow_mo_ms ?? 0)}"></label>
    <label class="f"><span><b>没有偏好时选项组怎么选</b> choice_default</span><select id="fill_choice_default">${opt('first', f.choice_default || 'first', '选第一项 (first)')}${opt('skip', f.choice_default || 'first', '不选 (skip)')}</select></label>
    <label class="f"><span><b>覆盖页面已预填内容</b> overwrite_existing</span><span class="switch"><input type="checkbox" id="fill_overwrite" ${f.overwrite_existing ? 'checked' : ''}><i></i></span></label>
    <label class="f"><span><b>自动勾选单个必填同意框</b> check_required_single_checkbox</span><span class="switch"><input type="checkbox" id="fill_agreebox" ${f.check_required_single_checkbox ? 'checked' : ''}><i></i></span></label>
    <label class="f"><span><b>结果无法判断时当作成功</b> unknown_as_success</span><span class="switch"><input type="checkbox" id="fill_unknown" ${f.unknown_as_success ? 'checked' : ''}><i></i></span></label>
    <label class="f"><span><b>结果未知时保存截图</b> screenshot_on_unknown</span><span class="switch"><input type="checkbox" id="fill_shot" ${f.screenshot_on_unknown ? 'checked' : ''}><i></i></span></label>
    <label class="f"><span><b>拦截的资源（加速，逗号分隔）</b> block_resources</span><input type="text" id="fill_block" class="mono" value="${esc((f.block_resources || []).join(', '))}"></label>`;
  const ta = (id, key, label) => `<label class="f" style="grid-column:span 2"><span><b>${label}</b> <span class="mono">${key}</span>（逗号或换行分隔，前→后优先级）</span><textarea id="${id}" style="min-height:56px" spellcheck="false">${esc((f[key] || []).join(', '))}</textarea></label>`;
  const taNarrow = (id, key, label) => `<label class="f"><span><b>${label}</b> <span class="mono">${key}</span></span><textarea id="${id}" style="min-height:56px" spellcheck="false">${esc((f[key] || []).join(', '))}</textarea></label>`;
  $('fillTexts').innerHTML =
    taNarrow('ft_submit', 'submit_texts', '提交按钮文字') +
    taNarrow('ft_neg', 'submit_negative_texts', '排除按钮文字') +
    ta('ft_success', 'success_texts', '成功判定文字') +
    taNarrow('ft_closed', 'closed_texts', '名额已满/截止文字') +
    taNarrow('ft_error', 'error_texts', '校验错误文字');
}

function collectStructured() {
  const data = JSON.parse(JSON.stringify((S.cfg && S.cfg.data) || {}));
  // ---- profile
  const prof = {};
  PF_FIELDS.forEach(([k]) => { const el = $('pf_' + k); if (el) prof[k] = el.value.trim(); });
  qsa('#pfExtra .extra-row').forEach((row) => {
    const k = qs('.ek', row).value.trim(), v = qs('.ev', row).value.trim();
    if (k) prof[k] = v;
  });
  data.profile = prof;
  // ---- qq
  const qq = Object.assign({}, data.qq || {});
  qq.ws_url = $('qq_ws_url').value.trim();
  qq.access_token = $('qq_access_token').value.trim();
  qq.dedupe_seconds = Number($('qq_dedupe').value || 600);
  qq.text_keywords = splitList($('qq_keywords').value);
  qq.handle_text_url = $('qq_handle_text').checked;
  qq.url_allow_regex = splitLines($('qq_allow').value);
  data.qq = qq;
  // ---- choice_rules
  const rules = [];
  qsa('#choiceRules .rule-row').forEach((row) => {
    const pattern = qs('.rp', row).value.trim();
    if (!pattern) return;
    const r = { pattern };
    const pref = splitList(qs('.rpre', row).value);
    const field = qs('.rfield', row).value;
    if (field) r.field = field;
    if (pref.length) r.prefer = pref;
    if (qs('.rmul', row).checked) r.multi = true;
    rules.push(r);
  });
  data.choice_rules = rules;
  // ---- fill
  const f = Object.assign({}, data.fill || {});
  f.headless = $('fill_headless').checked;
  f.wait_until = $('fill_wait_until').value;
  f.browser_channel = $('fill_channel').value;
  f.nav_timeout_ms = Number($('fill_nav').value || 8000);
  f.form_wait_ms = Number($('fill_form').value || 2500);
  f.submit_wait_ms = Number($('fill_submit').value || 5000);
  f.slow_mo_ms = Number($('fill_slow').value || 0);
  f.choice_default = $('fill_choice_default').value;
  f.overwrite_existing = $('fill_overwrite').checked;
  f.check_required_single_checkbox = $('fill_agreebox').checked;
  f.unknown_as_success = $('fill_unknown').checked;
  f.screenshot_on_unknown = $('fill_shot').checked;
  f.block_resources = splitList($('fill_block').value);
  f.submit_texts = splitList($('ft_submit').value);
  f.submit_negative_texts = splitList($('ft_neg').value);
  f.success_texts = splitList($('ft_success').value);
  f.closed_texts = splitList($('ft_closed').value);
  f.error_texts = splitList($('ft_error').value);
  data.fill = f;
  return { profile: data.profile, qq: data.qq, choice_rules: data.choice_rules, fill: data.fill };
}
S.collectStructured = collectStructured;

function setDirty(v) {
  S.cfgDirty = v;
  $('dirtyLabel').textContent = v ? '● 有未保存的修改' : '● 配置已同步';
  $('dirtyLabel').className = v ? 'dirty' : 'clean';
  $('btnSaveCfg').style.boxShadow = v ? '0 0 0 3px rgba(79,140,255,.35)' : '';
}

async function saveConfigStructured() {
  if (!S.cfg) return;
  const patch = collectStructured();
  const res = await api('/api/config/structured', { patch });
  if (!res.ok) { toast(res.error || '保存失败', 'err', 6000); openModal('保存失败', `<pre class="code">${esc(res.error || '')}</pre>`); return; }
  toast(res.warnings && res.warnings.length ? '已保存并生效（有配置提醒，见页首）' : '已保存并热重载 ✔', 'ok');
  await loadConfig();
}

async function saveConfigRaw() {
  const res = await api('/api/config/raw', { raw: $('rawYaml').value });
  if (!res.ok) { $('rawMsg').innerHTML = `<span style="color:var(--err)">${esc(res.error)}</span>`; toast('YAML 保存失败', 'err'); return; }
  $('rawMsg').innerHTML = `<span style="color:var(--ok)">✔ 已保存并热重载</span>`;
  toast('YAML 已保存并热重载 ✔', 'ok');
  await loadConfig();
}

/* ==========================================================================
   账号登录页
   ========================================================================== */
async function loadAccount(forceQr) {
  const d = await api('/api/napcat/status');
  if (!d.ok) return;
  S.acct = d;
  renderAccount(forceQr);
}

function renderAccount(forceQr) {
  const d = S.acct;
  if (!d) return;
  const n = d.napcat || {}, info = d.info || {}, ob = d.onebot || {};
  const rows = [
    ['NapCat 服务', d.exists ? (n.webui_up ? '<span class="badge ok">WebUI 在线</span>' : '<span class="badge err">未启动</span>') : `<span class="badge err">目录不存在</span>`],
    ['QQ 登录状态', n.isLogin ? `<span class="badge ok">已登录${n.coreReady ? ' · 核心就绪' : ''}</span>` : `<span class="badge warn">${esc(n.loginPhase === 'waiting_qrcode' ? '等待扫码' : (n.loginPhase || '未登录'))}</span>`],
    ['登录 QQ', info.uin ? `<b>${esc(info.uin)}</b>（${esc(info.nick || '')}）` : '—'],
    ['OneBot WS', ob.up ? `<span class="badge ok">在线</span> ${esc(ob.user_id || '')} ${esc(ob.nickname || '')}` : `<span class="badge err">未连接</span>`],
    ['NapCat 目录', `<span class="mono">${esc(d.napcat_dir || '')}</span>`],
  ];
  $('qqKv').innerHTML = rows.map(([k, v]) => `<div class="k">${k}</div><div class="v">${v}</div>`).join('');

  // 二维码区
  const area = $('qrArea');
  if (n.isLogin) {
    area.innerHTML = `<div style="padding:14px 0"><div style="font-size:42px">✅</div><div style="font-size:16px;font-weight:700;margin-top:6px">小号已登录在线</div>
      <div class="hint" style="margin-top:4px">${esc(info.uin || '')} ${esc(info.nick || '')} · 可以回仪表盘点「开始抢名额」了</div></div>`;
  } else if (n.webui_up) {
    const fresh = S.qrData && S.qrData.image && (Date.now() - S.qrFetchedAt < 65000);
    if (!fresh && !S._qrLoading) fetchQr(false);
    area.innerHTML = `
      <div class="qr-frame">${(fresh || forceQr) && S.qrData && S.qrData.image ? `<img src="${S.qrData.image}" alt="QQ 登录二维码">` : `<div class="hint" style="color:#555;text-align:center">正在生成二维码…<br>若一直空白请点刷新</div>`}</div>
      <div class="qr-info">
        <div style="font-size:16px;font-weight:700">用手机 QQ 小号扫码登录</div>
        <div class="hint">打开手机 QQ（切到小号）→ 扫一扫 → 确认登录。二维码约 2 分钟过期，过期点「换一张二维码」。</div>
        <div class="row"><button class="btn primary" id="btnQrReload">↻ 换一张二维码</button></div>
      </div>`;
    const b = $('btnQrReload'); if (b) b.onclick = () => fetchQr(true);
  } else {
    area.innerHTML = `<div style="padding:14px 0"><div style="font-size:38px">💤</div><div style="font-weight:700;margin-top:6px">NapCat 还没有启动</div>
      <div class="hint" style="margin-top:4px">点上方「🚀 启动 NapCat」（会弹 UAC 请点『是』），几秒后回到这里点「↻ 刷新状态」。</div></div>`;
  }

  // 快速登录
  const ql = d.quick || [];
  $('quickList').innerHTML = ql.length ? ql.map((q) => `
    <div class="group-row">
      <div style="flex:1">
        <div class="gn">${esc(q.nickName || q.uin)} <span class="badge ${q.isQuickLogin ? 'ok' : ''}">${esc(q.uin)}</span></div>
        <div class="gi">${q.isQuickLogin ? '支持快速登录' : '需要扫码登录'}${q.isAutoLogin ? ' · 已设自动登录' : ''}</div>
      </div>
      <button class="btn sm" data-quick="${esc(q.uin)}" ${n.isLogin ? 'disabled' : ''}>⚡ 快速登录</button>
    </div>`).join('') : `<div class="hint">暂无记录（首次需要用手机扫码登录一次）</div>`;
  qsa('#quickList [data-quick]').forEach((b) => { b.onclick = () => quickLogin(b.dataset.quick); });
}

let _qrBusy = false;
async function fetchQr(refresh) {
  if (_qrBusy) return;
  _qrBusy = true; S._qrLoading = true;
  try {
    const d = await api('/api/napcat/qr', { refresh: !!refresh });
    if (d.ok) { S.qrData = { image: d.image, url: d.url }; S.qrFetchedAt = Date.now(); }
    else if (refresh) toast(d.error || '获取二维码失败', 'err');
  } finally { _qrBusy = false; S._qrLoading = false; }
  if (S.tab === 'account' && S.acct) renderAccount(false);
  // 轮询登录状态：扫码过程中自动刷新
  clearTimeout(fetchQr._t);
  fetchQr._t = setTimeout(() => { if (S.tab === 'account') loadAccount(false); }, 2500);
}

async function quickLogin(uin) {
  toast('正在尝试快速登录 ' + uin + ' …');
  const d = await api('/api/napcat/quicklogin', { uin });
  if (!d.ok) { toast(d.error || '快速登录失败', 'err'); return; }
  setTimeout(() => loadAccount(false), 2500);
  setTimeout(() => loadAccount(false), 6000);
}

/* ==========================================================================
   群组监听页
   ========================================================================== */
async function loadGroups(force) {
  const d = await api('/api/groups' + (force ? '?force=1' : ''));
  if (!d.ok) return;
  S.groups = d.groups || [];
  renderGroups(S.groups);
  $('groupsHint').textContent = S.groups.length ? `共 ${S.groups.length} 个群` : '机器人小号还没加入任何群：先用主号把它拉进志愿群，再点刷新';
}

async function removeListen(gid) {
  const res = await api('/api/groups/listen', { group_id: Number(gid), listen: false });
  if (res.ok) { toast('已移除群 ' + gid, 'ok'); loadState(); loadGroups(true); } else toast(res.error || '移除失败', 'err');
}

function renderGroups(groups) {
  const box = $('groupList');
  const configured = (((S.state || {}).config || {}).group_ids) || [];
  const present = new Set((groups || []).map((g) => String(g.group_id)));
  const missing = configured.filter((id) => !present.has(String(id)));
  const missingHtml = missing.length
    ? `<div class="tip warn">配置里还保留着不在群列表中的群号：${missing.map((id) => `${esc(id)} <button class="btn sm ghost" data-rmgid="${esc(id)}">移除</button>`).join('、')}（小号可能已退群或被移出）。</div>`
    : '';
  if (!groups || !groups.length) {
    box.innerHTML = missingHtml + `<div class="hint" style="padding:14px 2px">还没有群。把机器人小号拉进志愿群后点「刷新群列表」。<br>如果刚入群还没刷新出来，稍等 2 秒再点一次。</div>`;
    qsa('#groupList [data-rmgid]').forEach((b) => { b.onclick = () => removeListen(b.dataset.rmgid); });
    return;
  }
  box.innerHTML = missingHtml + groups.map((g) => `
    <div class="group-row">
      <div style="flex:1;min-width:0">
        <div class="gn">${esc(g.group_name || '(未命名群)')}</div>
        <div class="gi">群号 ${esc(g.group_id)} · ${esc(g.member_count || 0)} 人${g.listening ? ' · <span style="color:var(--ok)">正在监听</span>' : ''}</div>
      </div>
      <label class="switch"><input type="checkbox" data-gid="${esc(g.group_id)}" ${g.listening ? 'checked' : ''}><i></i><span>监听</span></label>
    </div>`).join('');
  qsa('#groupList [data-rmgid]').forEach((b) => { b.onclick = () => removeListen(b.dataset.rmgid); });
  qsa('#groupList input[data-gid]').forEach((cb) => {
    cb.onchange = async () => {
      const res = await api('/api/groups/listen', { group_id: Number(cb.dataset.gid), listen: cb.checked });
      if (res.ok) {
        toast(cb.checked ? '已加入监听并热重载 ✔' : '已取消监听并热重载', 'ok');
        const g = S.groups.find((x) => String(x.group_id) === cb.dataset.gid);
        if (g) g.listening = cb.checked;
        loadState();
      } else { toast(res.error || '修改失败', 'err'); cb.checked = !cb.checked; }
    };
  });
}

/* ==========================================================================
   工具箱
   ========================================================================== */
function readFileB64(input) {
  return new Promise((resolve, reject) => {
    const f = input.files && input.files[0];
    if (!f) { reject(new Error('请先选择图片文件')); return; }
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(new Error('读取文件失败'));
    r.readAsDataURL(f);
  });
}

/* ==========================================================================
   微信接入页
   ========================================================================== */
function renderWechat() {
  const s = S.state;
  if (!s) return;
  const wx = s.wechat || {};
  const port = (s.server || {}).port || 8788;
  const secret = wx.secret || '';
  const ips = (s.server.lan_urls || []).map((u) => { try { return new URL(u).hostname; } catch (e) { return ''; } }).filter(Boolean);
  const hosts = ['127.0.0.1', ...ips];
  $('wxHookUrls').innerHTML = hosts.map((h) => {
    const url = `http://${h}:${port}/api/wechat/hook?secret=${secret}`;
    return `<div class="url-item"><span class="u">${esc(url)}${h === '127.0.0.1' ? '（仅本机）' : '（局域网/公网转发用这个）'}</span><button class="btn sm ghost" data-copy="${esc(url)}">复制</button></div>`;
  }).join('');
  const lan = ips[0] || '127.0.0.1';
  const hookUrl = `http://${lan}:${port}/api/wechat/hook?secret=${secret}`;
  $('wxCurlSample').innerHTML = `curl -X POST "${esc(hookUrl)}" -F "image=@测试二维码.png" -F "group=软研241志愿群" -F "sender=转发脚本"<button class="btn sm copy" data-copy='curl -X POST "${hookUrl}" -F "image=@测试二维码.png" -F "group=软研241志愿群" -F "sender=转发脚本"'>复制</button>`;
  // 通知设置（只在未编辑时同步，避免覆盖输入）
  if (document.activeElement !== $('wxNotifyUrl')) $('wxNotifyUrl').value = wx.notify_webhook_url || '';
  $('wxNotifyEnabled').checked = !!wx.notify_enabled;
  $('wxNotifyEnabledTxt').textContent = wx.notify_enabled ? '已开启' : '关闭';
  if (!$('wxTestUrl').value) $('wxTestUrl').value = s.mock.url;
}

/* ==========================================================================
   设置页
   ========================================================================== */
let _settingsLoaded = false;
async function loadSettingsForm() {
  const d = await api('/api/settings');
  if (!d.ok) return;
  const st = d.settings || {};
  $('setHost').value = (st.server || {}).host || '0.0.0.0';
  $('setPort').value = (st.server || {}).port || 8788;
  $('setOpen').checked = !!(st.server || {}).open_browser;
  $('setNapDir').value = (st.napcat || {}).dir || '';
  $('setNapUin').value = (st.napcat || {}).account_uin || '';
  $('setNapLauncher').value = (st.napcat || {}).launcher || '';
  $('setMockPort').value = (st.mock_form || {}).port || 8765;
  _settingsLoaded = true;
}

let _phoneQrFor = '';
function renderSettings() {
  const s = S.state;
  if (!s) return;
  if (!_settingsLoaded) loadSettingsForm();
  const srv = s.server || {};
  const urls = srv.lan_urls || [];
  $('lanUrls').innerHTML = (urls.length ? urls : [srv.local_url || '']).map((u) => `
    <div class="url-item"><span class="u">${esc(u)}</span><button class="btn sm ghost" data-copy="${esc(u)}">复制</button></div>`).join('')
    + (urls.length === 0 ? `<div class="hint">没有检测到局域网 IP（可能没连 WiFi/网线）。</div>` : '');
  const target = urls[0] || (location.origin + '/');
  if (target && target !== _phoneQrFor) {
    _phoneQrFor = target;
    api('/api/tools/qr_make', { text: target }).then((d) => { if (d.ok) $('phoneQr').src = d.image; });
  }
  $('aboutToken').textContent = srv.token || '';
  $('aboutCfg').textContent = (S.cfg && S.cfg.path) || 'config.yaml';
  $('aboutRoot').textContent = 'qq-volunteer-sniper（面板 gui/server.py · 配置 config.yaml · 日志 run_logs/）';
}

/* ==========================================================================
   事件绑定 & 启动
   ========================================================================== */
function bindEvents() {
  qsa('#nav button').forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));
  qsa('[data-goto]').forEach((b) => (b.onclick = () => switchTab(b.dataset.goto)));
  $('modalClose').onclick = closeModal;
  $('modalMask').onclick = (e) => { if (e.target === $('modalMask')) closeModal(); };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });
  document.addEventListener('click', (e) => {
    const c = e.target.closest('[data-copy]');
    if (c) copyText(c.dataset.copy);
  });

  // 仪表盘
  $('btnToggleEngine').onclick = toggleEngine;
  $('btnRestartEngine').onclick = async () => {
    if (!S.state || !S.state.engine.running) { toast('引擎还没启动', 'warn'); return; }
    const r = await api('/api/engine/restart', {});
    toast(r.ok ? '引擎已重启' : (r.error || '重启失败'), r.ok ? 'ok' : 'err');
    setTimeout(loadState, 700);
  };
  $('btnClearLog').onclick = () => { S.logs = []; renderConsole(); };
  $('btnRefreshResults').onclick = async () => {
    const d = await api('/api/results');
    if (d.ok) { renderResults(d.results); if (S.state) S.state.stats = d.stats; renderStats({ stats: d.stats }); toast('结果已刷新', 'ok', 1200); }
  };

  // 配置页
  $('tab-config').addEventListener('input', (e) => { if (e.target.id !== 'rawYaml') setDirty(true); });
  $('tab-config').addEventListener('change', (e) => { if (e.target.id !== 'rawYaml') setDirty(true); });
  $('tab-config').addEventListener('click', (e) => {
    const d = e.target.closest('#pfExtra .del');
    if (d) { d.closest('.extra-row').remove(); setDirty(true); }
  });
  $('btnAddProfileField').onclick = () => { $('pfExtra').insertAdjacentHTML('beforeend', extraRowHtml()); setDirty(true); };
  $('btnAddChoiceRule').onclick = () => { $('choiceRules').appendChild(choiceRuleRow({})); setDirty(true); };
  $('btnSaveCfg').onclick = saveConfigStructured;
  $('btnResetCfg').onclick = async () => { await loadConfig(); toast('已放弃未保存的修改', '', 1600); };
  $('btnSaveRaw').onclick = saveConfigRaw;
  $('btnReloadRaw').onclick = async () => { await loadConfig(); toast('已重新载入 config.yaml', 'ok', 1600); };
  $('btnRestoreBak').onclick = async () => {
    if (!confirm('确定用上次保存前的备份覆盖当前 config.yaml 吗？')) return;
    const r = await api('/api/config/restore', {});
    if (r.ok) { await loadConfig(); toast('已恢复备份', 'ok'); } else toast(r.error || '没有备份', 'warn');
  };
  $('btnDownloadCfg').onclick = () => {
    const blob = new Blob([$('rawYaml').value], { type: 'text/yaml;charset=utf-8' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'config.yaml'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };

  // 账号页
  $('btnQqRefresh').onclick = () => { loadAccount(true); toast('已刷新状态', 'ok', 1200); };
  $('btnNapLaunch').onclick = async () => {
    const d = await api('/api/napcat/launch', {});
    toast(d.ok ? (d.message || '已触发启动') : (d.error || '启动失败'), d.ok ? 'ok' : 'err', 6000);
    setTimeout(() => loadAccount(true), 6000);
    setTimeout(() => loadAccount(true), 14000);
  };
  $('btnObTest').onclick = async () => {
    const d = await api('/api/onebot/test', {});
    if (d.ok) toast(`OneBot 正常：${(d.login_info || {}).nickname || ''} (${(d.login_info || {}).user_id || ''}) · ${d.ms} ms`, 'ok', 4500);
    else toast('OneBot 连接失败：' + (d.error || ''), 'err', 5000);
  };
  $('btnOpenWebui').onclick = () => { const s = S.state && S.state.server; if (s && s.webui_url) window.open(s.webui_url, '_blank'); };

  // 群组页
  $('btnGroupsRefresh').onclick = async () => { await loadGroups(true); toast('群列表已刷新', 'ok', 1400); };

  // 工具页按钮
  qsa('[data-job]').forEach((b) => {
    b.onclick = async () => {
      const kind = b.dataset.job;
      const label = kind === 'selftest-qq' ? 'QQ 模拟自测' : '离线自测（40 项）';
      toast(label + ' 运行中…', '', 2000);
      const res = await api('/api/tools/selftest', { kind: kind === 'selftest-qq' ? 'qq' : 'local' });
      showJobResult(res, label + ' 结果');
    };
  });
  $('btnQrDec').onclick = async () => {
    try {
      const b64 = await readFileB64($('qrDecFile'));
      const d = await api('/api/tools/qr_decode', { image_base64: b64 });
      const out = $('qrDecOut'); out.style.display = 'block';
      out.textContent = d.ok ? `二维码内容：\n${(d.payloads || []).join('\n')}\n\n识别到的链接：\n${(d.urls || []).join('\n') || '（无）'}` : '识别失败：' + d.error;
    } catch (e) { toast(e.message, 'warn'); }
  };
  $('btnQrMake').onclick = async () => {
    const text = $('qrMakeText').value.trim();
    if (!text) { toast('请先输入二维码内容（链接）', 'warn'); return; }
    const d = await api('/api/tools/qr_make', { text });
    if (!d.ok) { toast(d.error || '生成失败', 'err'); return; }
    S.lastQr = d; $('qrMakeImg').src = d.image; $('qrMakeBox').style.display = 'block';
    toast('二维码已生成', 'ok', 1600);
  };
  $('btnQrMakeRun').onclick = async () => {
    if (!S.lastQr || !S.lastQr.image) { toast('请先生成二维码', 'warn'); return; }
    toast('正在用这张二维码走完整流程…');
    const res = await api('/api/tools/sniper_qr', { image_base64: S.lastQr.image });
    showJobResult(res, '单张二维码抢报名 结果');
    loadState();
  };
  $('btnProbe').onclick = async () => {
    const url = $('probeUrl').value.trim();
    if (!/^https?:\/\//.test(url)) { toast('请输入 http(s) 开头的链接', 'warn'); return; }
    toast('正在探测表单…');
    const res = await api('/api/tools/probe', { url });
    showJobResult(res, '表单探测 probe 结果');
    if (res.report) {
      $('modalBody').insertAdjacentHTML('beforeend', `<h3 style="margin:14px 0 6px">probe_report.yaml</h3><pre class="code" style="max-height:36vh;overflow:auto">${esc(res.report)}</pre>`);
    }
  };
  $('btnQrRun').onclick = async () => {
    try {
      const b64 = await readFileB64($('qrRunFile'));
      toast('正在解码并抢报名…');
      const res = await api('/api/tools/sniper_qr', { image_base64: b64 });
      showJobResult(res, '单张二维码抢报名 结果');
      loadState();
    } catch (e) { toast(e.message, 'warn'); }
  };
  $('btnRunUrl').onclick = async () => {
    const url = $('runUrl').value.trim();
    if (!/^https?:\/\//.test(url)) { toast('请输入 http(s) 开头的链接', 'warn'); return; }
    toast('正在抢报名…');
    const res = await api('/api/tools/sniper_url', { url });
    showJobResult(res, '直接链接抢报名 结果');
    loadState();
  };
  $('btnMockStart').onclick = async () => { const r = await api('/api/tools/mock/start', {}); toast(r.ok ? '模拟表单已启动：' + (r.url || '') : (r.error || '启动失败'), r.ok ? 'ok' : 'err'); loadState(); };
  $('btnMockStop').onclick = async () => { await api('/api/tools/mock/stop', {}); toast('模拟表单已停止', ''); loadState(); };
  $('btnMockSubs').onclick = async () => {
    const d = await api('/api/tools/mock/submissions');
    const subs = (d.submissions || []);
    openModal('模拟表单收到的提交', subs.length
      ? `<div class="hint" style="margin-bottom:10px">共 ${subs.length} 条（最新的在最后）</div>` + subs.map((x, i) => `<pre class="code" style="margin-bottom:8px">#${i + 1} ${esc(JSON.stringify(x, null, 2))}</pre>`).join('')
      : `<div class="hint">还没有收到提交（先启动模拟表单并演练一次）</div>`);
  };
  $('lnkMockOpen').onclick = (e) => { const s = S.state; if (!s) return; e.target.href = s.mock.url; };

  // 微信页
  $('wxNotifyEnabled').onchange = () => { $('wxNotifyEnabledTxt').textContent = $('wxNotifyEnabled').checked ? '已开启' : '关闭'; };
  $('btnWxSaveNotify').onclick = async () => {
    const patch = { wechat: { notify_enabled: $('wxNotifyEnabled').checked, notify_webhook_url: $('wxNotifyUrl').value.trim() } };
    const d = await api('/api/settings', { patch });
    if (d.ok) { toast('微信通知设置已保存', 'ok'); loadState(); } else toast(d.error || '保存失败', 'err');
  };
  $('btnWxTestNotify').onclick = async () => {
    // 先保存再测试，符合直觉
    await api('/api/settings', { patch: { wechat: { notify_enabled: $('wxNotifyEnabled').checked, notify_webhook_url: $('wxNotifyUrl').value.trim() } } });
    const d = await api('/api/wechat/test_notify', {});
    toast(d.ok ? (d.pushed ? '测试通知已推送，请到微信查看 ✔' : '推送未成功，请检查 Webhook 地址') : (d.error || '测试失败'), d.ok && d.pushed ? 'ok' : 'warn', 5000);
    loadState();
  };
  $('btnWxTestHook').onclick = async () => {
    const url = $('wxTestUrl').value.trim() || 'http://127.0.0.1:8765/form';
    if (url.includes('127.0.0.1:8765') && S.state && !S.state.mock.running) {
      toast('先启动本地模拟表单…');
      await api('/api/tools/mock/start', {});
      loadState();
    }
    toast('正在通过微信链路测试…');
    const res = await api('/api/wechat/test_hook', { url });
    showJobResult(res, '微信链路测试结果');
    loadState();
  };

  // 设置页
  $('btnSaveSettings').onclick = async () => {
    const patch = {
      server: { host: $('setHost').value.trim() || '0.0.0.0', port: Number($('setPort').value || 8788), open_browser: $('setOpen').checked },
      napcat: { dir: $('setNapDir').value.trim(), account_uin: $('setNapUin').value.trim(), launcher: $('setNapLauncher').value.trim() },
      mock_form: { port: Number($('setMockPort').value || 8765) },
    };
    const d = await api('/api/settings', { patch });
    if (d.ok) { toast('设置已保存' + (d.note ? '：' + d.note : ''), 'ok', 4500); loadState(); } else toast(d.error || '保存失败', 'err');
  };

  // 工具：日志与导出
  $('btnViewLog').onclick = async () => {
    try {
      const r = await fetch('/api/logfile?tail=200');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const t = await r.text();
      openModal('run_logs/sniper.log（末尾）', `<pre class="code" style="max-height:60vh;overflow:auto">${esc(t || '（日志为空）')}</pre>`);
    } catch (e) { toast('读取日志失败: ' + e, 'err'); }
  };
  $('btnExportResults').onclick = async () => {
    try {
      const r = await fetch('/api/results/download');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const blob = await r.blob();
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'results.jsonl'; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      toast('已导出 results.jsonl', 'ok');
    } catch (e) { toast('导出失败: ' + e, 'err'); }
  };
}

async function boot() {
  // 保存 URL 里的 token（远程访问时由服务端写入 cookie，本地则忽略）
  bindEvents();
  connectWS();
  await loadState();
  await loadConfig();
  const saved = localStorage.getItem('vs_tab');
  switchTab(saved && $(['dash', 'config', 'account', 'groups', 'tools', 'wechat', 'guide', 'settings'].map((x) => 'tab-' + x).includes('tab-' + saved) ? 'tab-' + saved : 'tab-dash') ? saved : 'dash');
  setInterval(() => { if (document.visibilityState === 'visible') loadState(); }, 2600);
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/static/sw.js').catch(() => { });
  }
}
document.addEventListener('DOMContentLoaded', boot);
