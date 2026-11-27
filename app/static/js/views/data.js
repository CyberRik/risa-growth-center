import { state, cget, campaignName, dataChanged } from '../state.js';
import { api, asList } from '../api.js';
import { esc, fmt, formDialog, confirmDialog, toast, errToast } from '../ui.js';
import { fmtAny } from '../components.js';

let root, tab = 'daily', dailyRows = [], editing = null;
const df = { campaign: '', upto: true };
const NUM = ['impressions', 'clicks', 'reported_reach', 'landing_page_sessions', 'registration_starts', 'marketing_spend_inr'];
const NUM_L = { impressions: 'Impr.', clicks: 'Clicks', reported_reach: 'Reach (reported)', landing_page_sessions: 'Sessions', registration_starts: 'Reg. starts', marketing_spend_inr: 'Spend (Rs)' };
const TABS = [['daily', 'Daily marketing'], ['targets', 'Targets'], ['quality', 'Data quality'], ['audit', 'Audit log'], ['admin', 'Reset and upload']];

export default {
  title: 'Data',
  mount(el, ctx = {}) {
    root = el;
    if (ctx.sub && TABS.some(t => t[0] === ctx.sub)) tab = ctx.sub;
    el.innerHTML = `
      <div class="view-head"><div><h1>Data</h1><p>Source records the analytics read from. Every edit is saved, written to the audit log, and reflected in all views immediately.</p></div>
        <div class="seg" role="tablist" aria-label="Data sections">${TABS.map(([k, l]) => `<button type="button" role="tab" data-tab="${k}">${l}</button>`).join('')}</div></div>
      <div id="dBody"></div>`;
    el.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => { tab = b.dataset.tab; editing = null; history.replaceState(null, '', `${location.pathname}${location.search}#/data/${tab}`); this.update(new AbortController().signal); });
  },
  async update(signal) {
    root.querySelectorAll('[data-tab]').forEach(b => { b.setAttribute('aria-pressed', String(b.dataset.tab === tab)); b.setAttribute('aria-selected', String(b.dataset.tab === tab)); });
    const body = root.querySelector('#dBody');
    body.classList.add('stale');
    try {
      if (tab === 'daily') await daily(body, signal);
      else if (tab === 'targets') await targets(body, signal);
      else if (tab === 'quality') await quality(body, signal);
      else if (tab === 'audit') await audit(body, signal);
      else admin(body);
    } finally { body.classList.remove('stale'); }
  },
};

/* ---------------- daily marketing ---------------- */
async function daily(body, signal) {
  const params = { campaign_id: df.campaign || undefined, end: df.upto ? state.asOf : undefined, limit: 2000 };
  const r = await cget('/api/daily', params, signal);
  if (signal.aborted) return;
  dailyRows = asList(r).sort((a, b) => String(b.activity_date).localeCompare(String(a.activity_date)) || String(a.campaign_id).localeCompare(String(b.campaign_id)));
  const camps = state.meta?.campaigns || [];
  const tot = Object.fromEntries(NUM.map(k => [k, dailyRows.reduce((s, x) => s + (+x[k] || 0), 0)]));
  body.innerHTML = `
    <div class="toolbar" style="margin-bottom:12px">
      <label class="sr" for="dC">Campaign</label><select id="dC"><option value="">All campaigns</option>${camps.map(c => `<option value="${esc(c.campaign_id)}" ${c.campaign_id === df.campaign ? 'selected' : ''}>${esc(c.campaign_name)}</option>`).join('')}</select>
      <label class="small" style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="dU" ${df.upto ? 'checked' : ''}> Only rows up to the selected date</label>
      <span class="small muted">${fmt.int(dailyRows.length)} rows. Impressions, clicks, reach and sessions are anonymous events. Negative spend is a credit.</span>
      <span style="flex:1"></span><button class="btn primary" id="dAdd" type="button">Add daily row</button>
    </div>
    <div class="tbl-wrap" style="max-height:calc(100vh - 330px)"><table class="t">
      <thead><tr><th>Date</th><th>Campaign</th>${NUM.map(k => `<th class="n">${NUM_L[k]}</th>`).join('')}<th>Platform</th><th>Activity id</th><th></th></tr></thead>
      <tbody>${dailyRows.map((x, i) => rowHTML(x, i)).join('') || `<tr><td colspan="11"><div class="empty">No rows match. Add one, or widen the filter.</div></td></tr>`}</tbody>
      <tfoot><tr><td>Total</td><td></td>${NUM.map(k => `<td class="n">${k === 'marketing_spend_inr' ? fmt.inr(tot[k]) : fmt.int(tot[k])}</td>`).join('')}<td></td><td></td><td></td></tr></tfoot>
    </table></div>`;
  body.querySelector('#dC').onchange = (e) => { df.campaign = e.target.value; daily(body, new AbortController().signal); };
  body.querySelector('#dU').onchange = (e) => { df.upto = e.target.checked; daily(body, new AbortController().signal); };
  body.querySelector('#dAdd').onclick = addDaily;
  body.querySelectorAll('[data-e]').forEach(b => b.onclick = () => { editing = dailyRows[+b.dataset.e].activity_id; rerow(body); });
  body.querySelectorAll('[data-d]').forEach(b => b.onclick = () => delDaily(dailyRows[+b.dataset.d]));
  bindEditRow(body);
}
function rowHTML(x, i) {
  if (editing === x.activity_id) {
    return `<tr class="sel" data-row="${i}"><td><input type="date" name="activity_date" value="${esc(String(x.activity_date).slice(0, 10))}" aria-label="Date"></td><td>${esc(campaignName(x.campaign_id))}</td>
      ${NUM.map(k => `<td class="n"><input type="number" name="${k}" value="${x[k] ?? ''}" aria-label="${NUM_L[k]}" style="width:92px"></td>`).join('')}
      <td><input type="text" name="platform" value="${esc(x.platform || '')}" aria-label="Platform"></td><td class="small muted">${esc(x.activity_id)}</td>
      <td><button class="btn primary sm" data-save="${i}" type="button">Save</button> <button class="btn ghost sm" data-cancel type="button">Cancel</button></td></tr>`;
  }
  return `<tr><td>${fmt.date(x.activity_date)}</td><td>${esc(campaignName(x.campaign_id) || x.campaign_name)}</td>
    ${NUM.map(k => `<td class="n">${k === 'marketing_spend_inr' ? fmt.inr(x[k]) : fmt.int(x[k])}</td>`).join('')}
    <td class="small">${esc(x.platform || '')}</td><td class="small muted">${esc(x.activity_id)}</td>
    <td><button class="btn ghost sm" data-e="${i}" type="button" aria-label="Edit row ${esc(x.activity_id)}">Edit</button><button class="btn ghost sm danger" data-d="${i}" type="button" aria-label="Delete row ${esc(x.activity_id)}">Delete</button></td></tr>`;
}
function rerow(body) {
  const tb = body.querySelector('tbody');
  tb.innerHTML = dailyRows.map((x, i) => rowHTML(x, i)).join('');
  tb.querySelectorAll('[data-e]').forEach(b => b.onclick = () => { editing = dailyRows[+b.dataset.e].activity_id; rerow(body); });
  tb.querySelectorAll('[data-d]').forEach(b => b.onclick = () => delDaily(dailyRows[+b.dataset.d]));
  bindEditRow(body);
  const first = tb.querySelector('tr.sel input'); if (first) first.focus();
}
function bindEditRow(body) {
  const tr = body.querySelector('tr.sel'); if (!tr) return;
  tr.querySelector('[data-cancel]').onclick = () => { editing = null; rerow(body); };
  const save = async () => {
    const x = dailyRows[+tr.dataset.row];
    const patch = {};
    tr.querySelectorAll('input').forEach(inp => {
      let v = inp.value; if (NUM.includes(inp.name)) v = v === '' ? null : Math.round(Number(v));
      const before = inp.name === 'activity_date' ? String(x.activity_date).slice(0, 10) : x[inp.name];
      if (String(v ?? '') !== String(before ?? '')) patch[inp.name] = v;
    });
    if (!Object.keys(patch).length) { editing = null; rerow(body); return; }
    try { await api.patch(`/api/daily/${encodeURIComponent(x.activity_id)}`, patch); editing = null; toast(`Saved ${x.activity_id}. Analytics updated.`); dataChanged('daily'); }
    catch (e) { errToast(e, 'Could not save row'); }
  };
  tr.querySelector('[data-save]').onclick = save;
  tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } if (e.key === 'Escape') { editing = null; rerow(body); } });
}
async function addDaily() {
  const camps = state.meta?.campaigns || [];
  const res = await formDialog({
    title: 'Add daily marketing row',
    lead: 'One row per campaign per day. Counts are anonymous platform events, not people.',
    fields: [
      { name: 'campaign_id', label: 'Campaign', type: 'select', options: camps.map(c => [c.campaign_id, c.campaign_name]), value: df.campaign || camps[0]?.campaign_id, required: true },
      { name: 'activity_date', label: 'Date', type: 'date', value: state.asOf, required: true },
      ...NUM.map(k => ({ name: k, label: NUM_L[k], type: 'number', value: 0, required: true })),
      { name: 'platform', label: 'Platform', value: 'campaign link analytics' },
    ],
    submit: 'Add row',
    onSubmit: (v) => api.post('/api/daily', v),
  });
  if (res) { toast('Row added. Analytics updated.'); dataChanged('daily'); }
}
async function delDaily(x) {
  if (!await confirmDialog({ title: 'Delete this daily row?', body: `${esc(x.activity_id)} (${esc(campaignName(x.campaign_id))}, ${esc(String(x.activity_date).slice(0, 10))}) will be removed and spend, funnel and cost metrics will be recomputed.`, confirm: 'Delete row', danger: true })) return;
  try { await api.del(`/api/daily/${encodeURIComponent(x.activity_id)}`); toast('Row deleted. Analytics updated.'); dataChanged('daily'); } catch (e) { errToast(e, 'Could not delete row'); }
}

/* ---------------- targets ---------------- */
async function targets(body, signal) {
  const list = asList(await cget('/api/targets', { as_of: state.asOf }, signal), 'targets', 'versions');
  if (signal.aborted) return;
  const sorted = [...list].sort((a, b) => String(a.effective_at).localeCompare(String(b.effective_at)));
  const inEffect = sorted.find(t => t.in_effect === true) || [...sorted].reverse().find(t => String(t.effective_at).slice(0, 10) <= state.asOf);
  body.innerHTML = `
    <div class="toolbar" style="margin-bottom:12px"><span class="small muted">Each version replaces the whole target set from its effective date. Earlier dates keep the version that was in effect then.</span><span style="flex:1"></span><button class="btn primary" id="tAdd" type="button">Add target version</button></div>
    <div class="tbl-wrap"><table class="t"><thead><tr><th>Version</th><th>Effective from</th><th class="n">Identified people goal</th><th class="n">Registration goal</th><th class="n">Verified visitors goal</th><th class="n">Marketing budget</th><th></th></tr></thead>
    <tbody>${sorted.map(t => `<tr class="${t === inEffect ? 'sel' : ''}"><td><b>${esc(t.version || t.target_version)}</b></td><td>${fmt.ts(t.effective_at)}</td>
      <td class="n">${fmt.int(t.identified_external_people_goal)}</td><td class="n">${fmt.int(t.registration_goal)}</td><td class="n">${fmt.int(t.unique_external_visitors_goal)}</td><td class="n">${fmt.inr(t.marketing_budget_inr)}</td>
      <td class="small">${t === inEffect ? 'In effect on selected date' : String(t.effective_at).slice(0, 10) > state.asOf ? 'Not yet in effect' : ''}</td></tr>`).join('')}</tbody></table></div>`;
  body.querySelector('#tAdd').onclick = async () => {
    const base = sorted[sorted.length - 1] || {};
    const res = await formDialog({
      title: 'Add target version',
      lead: 'The new version applies from its effective date onward. It does not rewrite history.',
      fields: [
        { name: 'target_version', label: 'Version name', required: true, value: '', full: true },
        { name: 'effective_date', label: 'Effective from (date)', type: 'date', required: true, value: state.asOf },
        { name: 'marketing_budget_inr', label: 'Marketing budget (Rs)', type: 'number', min: 0, required: true, value: base.marketing_budget_inr },
        { name: 'identified_external_people_goal', label: 'Identified people goal', type: 'number', min: 0, required: true, value: base.identified_external_people_goal },
        { name: 'registration_goal', label: 'Registration goal', type: 'number', min: 0, required: true, value: base.registration_goal },
        { name: 'unique_external_visitors_goal', label: 'Verified visitors goal', type: 'number', min: 0, required: true, value: base.unique_external_visitors_goal },
      ],
      submit: 'Add version',
      onSubmit: (v) => {
        const { effective_date, ...rest } = v;
        return api.post('/api/targets', { ...rest, effective_at: `${effective_date}T00:00:00+05:30` });
      },
    });
    if (res) { toast('Target version added'); dataChanged('targets'); }
  };
}

/* ---------------- data quality ---------------- */
function generic(v, depth = 0) {
  if (Array.isArray(v)) {
    if (!v.length) return '<span class="muted">none</span>';
    if (typeof v[0] !== 'object') return `<ul class="assume">${v.map(x => `<li>${esc(x)}</li>`).join('')}</ul>`;
    const cols = [...new Set(v.flatMap(o => Object.keys(o || {})))];
    return `<div class="tbl-wrap"><table class="t"><thead><tr>${cols.map(c => `<th>${esc(c.replace(/_/g, ' '))}</th>`).join('')}</tr></thead><tbody>${v.map(o => `<tr>${cols.map(c => `<td class="${typeof o[c] === 'number' ? 'n' : 'wrap'}">${typeof o[c] === 'object' && o[c] !== null ? esc(JSON.stringify(o[c])) : fmtAny(c, o[c])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  }
  if (v && typeof v === 'object') {
    const ent = Object.entries(v);
    const scalars = ent.filter(([, x]) => x === null || typeof x !== 'object');
    const nested = ent.filter(([, x]) => x !== null && typeof x === 'object');
    return `${scalars.length ? `<dl class="kv" style="margin-bottom:12px">${scalars.map(([k, x]) => `<dt>${esc(k.replace(/_/g, ' '))}</dt><dd>${fmtAny(k, x)}</dd>`).join('')}</dl>` : ''}
      ${nested.map(([k, x]) => `<h3 style="margin:${depth ? 10 : 18}px 0 8px">${esc(k.replace(/_/g, ' '))}</h3>${generic(x, depth + 1)}`).join('')}`;
  }
  return esc(v);
}
async function quality(body, signal) {
  const q = await cget('/api/data-quality', {}, signal);
  if (signal.aborted) return;
  body.innerHTML = `<div class="panel"><p class="small muted" style="margin-bottom:8px">What the ETL did to the source workbook: exact duplicate IDs dropped after import retries, and checks on records that must not count as attendance or people.</p>${generic(q)}</div>`;
}

/* ---------------- audit ---------------- */
async function audit(body, signal) {
  const list = asList(await cget('/api/audit', { limit: 300 }, signal), 'audit');
  if (signal.aborted) return;
  const diff = (d) => {
    let o = d; if (typeof d === 'string') { try { o = JSON.parse(d); } catch { return esc(d); } }
    if (!o || typeof o !== 'object') return esc(o);
    const show = (v) => v === null || v === undefined ? 'empty' : typeof v === 'object' ? JSON.stringify(v) : v;
    const parts = Object.entries(o).filter(([k]) => !/^(created_at|updated_at)$/.test(k)).map(([k, v]) => {
      if (Array.isArray(v) && v.length === 2) return `<span>${esc(k)}: ${esc(show(v[0]))} <span class="muted">to</span> <b>${esc(show(v[1]))}</b></span>`;
      if (v && typeof v === 'object' && ('from' in v || 'to' in v)) return `<span>${esc(k)}: ${esc(show(v.from))} <span class="muted">to</span> <b>${esc(show(v.to))}</b></span>`;
      return `<span>${esc(k)}: <b>${esc(show(v))}</b></span>`;
    });
    if (parts.length <= 4) return parts.join('<br>');
    return `${parts.slice(0, 3).join('<br>')}<details><summary class="muted" style="cursor:pointer">${parts.length - 3} more fields</summary>${parts.slice(3).join('<br>')}</details>`;
  };
  body.innerHTML = list.length ? `<div class="tbl-wrap" style="max-height:calc(100vh - 280px)"><table class="t"><thead><tr><th>When</th><th>Actor</th><th>Entity</th><th>Id</th><th>Action</th><th>Change</th></tr></thead>
    <tbody>${list.map(a => `<tr><td>${fmt.ts(a.at)}</td><td><span class="chip ${a.actor === 'copilot' ? 'src-copilot' : 'src-manual'}">${esc(a.actor)}</span></td><td>${esc(a.entity)}</td><td>${esc(a.entity_id)}</td><td>${esc(a.action)}</td><td class="wrap small">${diff(a.diff_json ?? a.diff)}</td></tr>`).join('')}</tbody></table></div>`
    : '<div class="empty">No changes recorded yet. Edits to campaigns, tasks, targets and daily rows appear here.</div>';
}

/* ---------------- admin ---------------- */
function admin(body) {
  body.innerHTML = `<div class="grid2">
    <section class="panel"><h2>Reset to the original data</h2>
      <p class="muted" style="margin:6px 0 14px">Reloads <code>attendee_dataset.xlsx</code> and wipes every app edit: daily-row changes, added campaigns, target versions, tasks and planned budgets. The audit log is kept.</p>
      <button class="btn danger" id="aReset" type="button">Reset to original data</button></section>
    <section class="panel"><h2>Upload a workbook</h2>
      <p class="muted" style="margin:6px 0 14px">Replace all source data with an .xlsx that has the same sheets and columns as the original. The file is fully validated before anything changes. Tasks and campaign status, budget and notes are kept for campaigns that still exist.</p>
      <div class="toolbar"><label class="sr" for="aFile">Workbook file</label><input type="file" id="aFile" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"><button class="btn" id="aUp" type="button" disabled>Upload and reload</button></div></section></div>`;
  const f = body.querySelector('#aFile'), up = body.querySelector('#aUp');
  f.onchange = () => { up.disabled = !f.files.length; };
  body.querySelector('#aReset').onclick = async () => {
    if (!await confirmDialog({ title: 'Reset all data?', body: 'Every edit made in the app will be lost, including tasks. This cannot be undone.', confirm: 'Reset data', danger: true })) return;
    try { await api.post('/api/admin/reset', {}); await reloadMeta(); toast('Data reset to the original workbook'); dataChanged('reset'); } catch (e) { errToast(e, 'Reset failed'); }
  };
  up.onclick = async () => {
    const file = f.files[0]; if (!file) return;
    if (!await confirmDialog({ title: `Replace data with ${esc(file.name)}?`, body: 'Source data (daily rows, people, registrations, check-ins, targets) will be replaced. Tasks and campaign settings are kept for campaigns that still exist.', confirm: 'Upload and reload', danger: true })) return;
    const fd = new FormData(); fd.append('file', file);
    up.disabled = true;
    try { const r = await api.upload('/api/admin/upload', fd); await reloadMeta(); toast(`Loaded ${file.name}`); dataChanged('upload'); if (r && typeof r === 'object') body.insertAdjacentHTML('beforeend', `<div class="panel section">${generic(r)}</div>`); }
    catch (e) { errToast(e, 'Upload failed'); } finally { up.disabled = false; }
  };
}
async function reloadMeta() { try { state.meta = await api.get('/api/meta'); } catch { /* ignore */ } }
