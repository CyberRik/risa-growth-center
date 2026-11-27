import { state, cget, bus, setAttribution, dataChanged } from '../state.js';
import { api, asList } from '../api.js';
import { esc, fmt, sortRows, thSort, bindSort, formDialog, toast, errToast, isNum } from '../ui.js';
import { funnelHTML, verdictChip, statusChip } from '../components.js';
import { chartOn, col, dateTick } from '../charts.js';
import { taskDialog } from '../taskform.js';

let root, rows = [], recs = new Map(), sel = null, off = [];
const saved = new Map();   // last PATCH response per campaign (carries notes/objective until /api/meta exposes them)
const sort = { key: 'registered', dir: 'desc' };

const COLS = [
  ['spend_inr', 'Spend', 'inr'], ['planned_budget_inr', 'Planned budget', 'inr'],
  ['impressions', 'Impr.', 'int', 'ev'], ['clicks', 'Clicks', 'int', 'ev'], ['ctr', 'CTR', 'pct2'],
  ['landing_page_sessions', 'Sessions', 'int', 'ev'], ['registration_starts', 'Reg. starts', 'int', 'ev'], ['session_to_reg_start', 'Session to start', 'pct'],
  ['identified', 'Identified', 'int'], ['registered', 'Registered', 'int'], ['confirmed', 'Confirmed', 'int'], ['visitors', 'Visitors', 'int'],
  ['lead_to_reg', 'Lead to reg.', 'pct'], ['show_up_rate', 'Show-up', 'pct'],
  ['cpl_inr', 'CPL', 'inr'], ['cpr_inr', 'CPR', 'inr'], ['marginal_cpr_inr', 'Marginal CPR', 'inr'], ['cpv_inr', 'CPV', 'inr'],
  ['share_of_registrations', 'Share of regs', 'pct'], ['trend_7d', '7-day trend', 'trend'],
];
const F = { inr: fmt.inr, int: fmt.int, pct: (v) => fmt.pct(v), pct2: (v) => fmt.pct(v, 2), trend: (v) => isNum(v) ? `<span class="${v >= 0 ? 'delta-good' : 'delta-bad'}">${fmt.signedPct(v)}</span>` : fmt.plain(null) };
const TIPS = {
  ctr: 'Clicks / impressions (anonymous events)', lead_to_reg: 'Registered / identified (first-touch identified people)',
  show_up_rate: 'Verified visitors / registered', cpl_inr: 'Spend / identified people', cpr_inr: 'Spend / registered people',
  cpv_inr: 'Spend / verified visitors', session_to_reg_start: 'Registration starts / landing page sessions (both anonymous events)', marginal_cpr_inr: 'Spend / registrations over the trailing 14-day window: the cost of the next registration', impressions: 'Anonymous events, not people', clicks: 'Anonymous events, not people',
  landing_page_sessions: 'Anonymous events, not people', registration_starts: 'Anonymous events, not people',
  trend_7d: 'Registrations in the last 7 days vs the 7 days before', planned_budget_inr: 'App-side allocation (an assumption, not source data)',
};

export default {
  title: 'Campaigns',
  mount(el) {
    root = el;
    el.innerHTML = `
      <div class="view-head">
        <div><h1>Campaigns</h1><p>Every campaign's funnel, cost and verdict on the selected date. Select a campaign to drill down and edit it.</p></div>
        <div class="toolbar">
          <span class="small muted" id="attrLbl">Attribution</span>
          <div class="seg" role="group" aria-labelledby="attrLbl">
            <button type="button" data-attr="registration">Registration source</button>
            <button type="button" data-attr="first_touch">First touch</button>
          </div>
          <button class="btn primary" id="addCamp" type="button">Add campaign</button>
        </div>
      </div>
      <p class="small muted" id="attrNote" style="margin:-6px 0 12px"></p>
      <div class="tbl-wrap" id="cTable"></div>
      <div id="cDrawer"></div>`;
    el.querySelectorAll('[data-attr]').forEach(b => b.onclick = () => setAttribution(b.dataset.attr));
    el.querySelector('#addCamp').onclick = addCampaign;
    off.push(bus.on('theme', () => sel && paintDrawer()));
  },
  unmount() { off.forEach(f => f()); off = []; },
  async update(signal) {
    root.querySelector('#cTable').classList.add('stale');
    const [c, r] = await Promise.all([
      cget('/api/campaigns', { as_of: state.asOf, attribution: state.attribution }, signal),
      cget('/api/recommendations', { as_of: state.asOf }, signal).catch(() => []),
    ]);
    if (signal.aborted) return;
    rows = asList(c);
    recs = new Map(asList(r, 'recommendations').map(x => [x.campaign_id, x]));
    paintTable();
    if (sel) paintDrawer(signal);
  },
};

function paintTable() {
  root.querySelectorAll('[data-attr]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.attr === state.attribution)));
  const used = rows[0]?.attribution || state.attribution;
  root.querySelector('#attrNote').textContent = used === 'first_touch'
    ? 'Attribution: first touch. Registrations and visitors are credited to the campaign that first identified the person.'
    : 'Attribution: registration source. Registrations and visitors are credited to the campaign on the registration. Walk-ins without a registration are unattributed.';
  const box = root.querySelector('#cTable');
  box.classList.remove('stale');
  if (!rows.length) { box.innerHTML = '<div class="empty">No campaigns yet. Add one to start tracking.</div>'; return; }
  const list = sortRows(rows, sort.key, sort.dir);
  const sum = (k) => rows.reduce((s, r) => s + (isNum(r[k]) ? r[k] : 0), 0);
  const tot = { spend_inr: sum('spend_inr'), planned_budget_inr: sum('planned_budget_inr'), impressions: sum('impressions'), clicks: sum('clicks'), landing_page_sessions: sum('landing_page_sessions'), registration_starts: sum('registration_starts'), identified: sum('identified'), registered: sum('registered'), confirmed: sum('confirmed'), visitors: sum('visitors') };
  const dv = (a, b) => b ? a / b : null;
  Object.assign(tot, { marginal_cpr_inr: null, session_to_reg_start: dv(tot.registration_starts, tot.landing_page_sessions), ctr: dv(tot.clicks, tot.impressions), lead_to_reg: dv(tot.registered, tot.identified), show_up_rate: dv(tot.visitors, tot.registered), cpl_inr: dv(tot.spend_inr, tot.identified), cpr_inr: dv(tot.spend_inr, tot.registered), cpv_inr: dv(tot.spend_inr, tot.visitors), share_of_registrations: null, trend_7d: null });
  box.innerHTML = `<table class="t stick">
    <thead><tr>${thSort('campaign_name', 'Campaign', sort)}${thSort('owner_name', 'Owner', sort)}${thSort('status', 'Status', sort)}${thSort('verdict', 'Verdict', sort)}
      ${COLS.map(([k, l]) => thSort(k, `<span title="${esc(TIPS[k] || '')}">${l}</span>`, sort, 'n')).join('')}</tr></thead>
    <tbody>${list.map(r => {
      const v = typeof r.verdict === 'object' && r.verdict ? r.verdict : null;
      return `<tr class="${sel === r.campaign_id ? 'sel' : ''}">
      <td><button class="linkish" data-open="${esc(r.campaign_id)}">${esc(r.campaign_name)}</button><div class="small muted">${esc(r.channel || '')} ${esc(r.campaign_id)}</div></td>
      <td>${fmt.plain(r.owner_name)}</td><td>${statusChip(r.status)}</td>
      <td>${verdictChip(recs.get(r.campaign_id) || v, v ? v.verdict : r.verdict)}</td>
      ${COLS.map(([k, , f]) => `<td class="n">${F[f](r[k])}</td>`).join('')}</tr>`;
    }).join('')}</tbody>
    <tfoot><tr><td>All campaigns</td><td></td><td></td><td></td>${COLS.map(([k, , f]) => `<td class="n">${tot[k] === null ? '' : F[f](tot[k])}</td>`).join('')}</tr></tfoot>
  </table>`;
  bindSort(box, sort, paintTable);
  box.querySelectorAll('[data-open]').forEach(b => b.onclick = () => {
    sel = sel === b.dataset.open ? null : b.dataset.open;
    paintTable();
    const ctrl = new AbortController();
    paintDrawer(ctrl.signal).then(() => sel && root.querySelector('#cDrawer').scrollIntoView({ block: 'nearest' }));
  });
}

async function paintDrawer(signal) {
  const dr = root.querySelector('#cDrawer');
  if (!sel) { dr.innerHTML = ''; return; }
  const r = rows.find(x => x.campaign_id === sel);
  if (!r) { dr.innerHTML = ''; sel = null; return; }
  const metaC = { ...((state.meta?.campaigns || []).find(c => c.campaign_id === sel) || {}), ...(saved.get(sel) || {}) };
  const ms = state.meta?.statuses; const statuses = Array.isArray(ms) ? ms : (ms && ms.campaign) || ['planned', 'active', 'paused', 'stopped'];
  const owners = [...new Set([...(state.meta?.owners || []).map(o => typeof o === 'string' ? o : o.owner_name), r.owner_name].filter(Boolean))];
  const rec = recs.get(sel);
  if (!dr.querySelector(`[data-c="${sel}"]`)) {
    dr.innerHTML = `<section class="drawer" data-c="${esc(sel)}" aria-label="${esc(r.campaign_name)} details">
      <div class="drawer-head">
        <div><h2>${esc(r.campaign_name)}</h2><p class="small muted">${esc(metaC.objective || r.objective || '')}</p></div>
        <div class="toolbar"><button class="btn sm" data-task type="button">Create task for this campaign</button><button class="btn ghost sm" data-close type="button">Close</button></div>
      </div>
      <div class="grid3">
        <div>
          <h3 style="margin-bottom:8px">Manage</h3>
          <form class="form" data-edit>
            <label class="f">Status<select name="status">${statuses.map(s => `<option ${s === r.status ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></label>
            <label class="f">Planned budget (Rs)<input name="planned_budget_inr" type="number" min="0" step="500" value="${r.planned_budget_inr ?? ''}" placeholder="not set"></label>
            <label class="f">Owner<select name="owner_name">${owners.map(o => `<option ${o === r.owner_name ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select></label>
            <label class="f">Planned end<input name="planned_end_at" type="date" value="${esc(String(metaC.planned_end_at || r.planned_end_at || '').slice(0, 10))}"></label>
            <label class="f full">Notes<textarea name="notes" rows="3">${esc(r.notes || metaC.notes || '')}</textarea></label>
            <div class="full" style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span class="small muted">Planned budget is an app-side assumption, not source data.</span><button class="btn primary sm" type="submit">Save changes</button></div>
          </form>
          ${rec ? `<h3 style="margin:16px 0 6px">Why "${esc(rec.verdict)}"</h3><ul class="small" style="margin:0;padding-left:16px">${asList(rec.reasons).map(x => `<li>${esc(typeof x === 'string' ? x : JSON.stringify(x))}</li>`).join('')}</ul>` : ''}
        </div>
        <div><h3 style="margin-bottom:8px">Funnel (${esc(state.attribution.replace('_', ' '))} attribution)</h3><div data-funnel></div></div>
        <div><h3 style="margin-bottom:8px">Daily registrations and spend</h3><div class="chart-box sm"><canvas data-ts></canvas></div></div>
      </div></section>`;
    dr.querySelector('[data-close]').onclick = () => { sel = null; dr.innerHTML = ''; paintTable(); };
    dr.querySelector('[data-task]').onclick = () => taskDialog({ campaign_id: sel, owner_name: r.owner_name, title: `${r.campaign_name}: ` }, { lead: `Linked to ${esc(r.campaign_name)}.` });
    dr.querySelector('[data-edit]').onsubmit = (e) => saveCampaign(e, r);
  }
  try {
    const [f, regs, spend] = await Promise.all([
      cget('/api/funnel', { as_of: state.asOf, campaign_id: sel, attribution: state.attribution }, signal),
      cget('/api/timeseries', { metric: 'registrations', campaign_id: sel, as_of: state.asOf }, signal),
      cget('/api/timeseries', { metric: 'spend', campaign_id: sel, as_of: state.asOf }, signal),
    ]);
    if (signal && signal.aborted) return;
    dr.querySelector('[data-funnel]').innerHTML = funnelHTML(f);
    const R = asList(regs), S = asList(spend);
    const labels = [...new Set([...R, ...S].map(x => String(x.date).slice(0, 10)))].sort();
    const rm = new Map(R.map(x => [String(x.date).slice(0, 10), x.value])), sm = new Map(S.map(x => [String(x.date).slice(0, 10), x.value]));
    chartOn(dr.querySelector('[data-ts]'), () => ({
      type: 'bar',
      data: { labels, datasets: [
        { type: 'bar', label: 'Registrations', data: labels.map(d => rm.get(d) ?? 0), backgroundColor: col('--ink'), yAxisID: 'y', barPercentage: 1, categoryPercentage: .9 },
        { type: 'line', label: 'Spend (Rs)', data: labels.map(d => sm.get(d) ?? 0), borderColor: col('--accent'), borderWidth: 1.5, pointRadius: 0, yAxisID: 'y1' },
      ] },
      options: { plugins: { legend: { position: 'bottom' } }, scales: { x: { grid: { display: false }, ticks: { callback: dateTick(labels), maxTicksLimit: 6, maxRotation: 0 } }, y: { beginAtZero: true, position: 'left' }, y1: { beginAtZero: true, position: 'right', grid: { display: false } } } },
    }));
  } catch (e) { if (e.name !== 'AbortError') dr.querySelector('[data-funnel]').innerHTML = `<div class="err-box">${esc(e.message)}</div>`; }
}

async function saveCampaign(e, r) {
  e.preventDefault();
  const fd = new FormData(e.target);
  const body = {};
  for (const [k, v] of fd.entries()) {
    let val = v === '' ? null : v;
    if (k === 'planned_budget_inr' && val !== null) val = Math.round(Number(val));
    const before = k === 'planned_end_at' ? String(r[k] || (state.meta?.campaigns || []).find(c => c.campaign_id === r.campaign_id)?.planned_end_at || '').slice(0, 10) || null : (r[k] ?? null);
    if (String(val ?? '') !== String(before ?? '')) body[k] = val;
  }
  if (!Object.keys(body).length) { toast('No changes to save'); return; }
  const btn = e.target.querySelector('button[type=submit]'); btn.disabled = true;
  try {
    const res = await api.patch(`/api/campaigns/${encodeURIComponent(r.campaign_id)}`, body);
    if (res && typeof res === 'object') saved.set(r.campaign_id, res);
    toast(`Saved ${r.campaign_name}: ${Object.keys(body).join(', ').replace(/_/g, ' ')}`);
    root.querySelector('#cDrawer').innerHTML = '';
    await refreshMeta();
    dataChanged('campaigns');
  } catch (err) { errToast(err, 'Could not save campaign'); }
  finally { btn.disabled = false; }
}

async function refreshMeta() { try { state.meta = await api.get('/api/meta'); } catch { /* keep old */ } }

async function addCampaign() {
  const owners = [...new Set((state.meta?.owners || []).map(o => typeof o === 'string' ? o : o.owner_name))];
  const res = await formDialog({
    title: 'Add campaign',
    lead: 'New campaigns start with no activity. Add daily rows in Data to track their funnel.',
    fields: [
      { name: 'campaign_name', label: 'Campaign name', required: true, full: true },
      { name: 'channel', label: 'Channel', value: '', hint: 'e.g. paid_social', required: true },
      { name: 'owner_name', label: 'Owner', type: 'select', options: owners.map(o => [o, o]), value: owners[0] },
      { name: 'target_audience', label: 'Target audience', full: true },
      { name: 'objective', label: 'Objective', full: true },
      { name: 'planned_start_at', label: 'Planned start', type: 'date', value: state.asOf },
      { name: 'planned_end_at', label: 'Planned end', type: 'date', value: String(state.meta?.event?.event_ends_at || '').slice(0, 10) },
      { name: 'status', label: 'Status', type: 'select', options: [['planned', 'planned'], ['active', 'active'], ['paused', 'paused']], value: 'planned' },
      { name: 'planned_budget_inr', label: 'Planned budget (Rs)', type: 'number', min: 0, step: 500 },
    ],
    submit: 'Add campaign',
    onSubmit: (v) => api.post('/api/campaigns', v),
  });
  if (res) { toast(`Added ${res.campaign_name || 'campaign'}`); await refreshMeta(); dataChanged('campaigns'); }
}
