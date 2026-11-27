import { state, cget, campaignName, dataChanged } from '../state.js';
import { api, asList } from '../api.js';
import { esc, fmt, isNum, confirmDialog, toast, errToast } from '../ui.js';
import { evidenceHTML, verdictChip, fmtAny } from '../components.js';
import { taskDialog } from '../taskform.js';

let root, diags = [], recs = [], budget = null, budgetInput = null, ovT = null;
const SEV = { high: 0, medium: 1, low: 2 };

export default {
  title: 'Diagnose and decide',
  mount(el) {
    root = el;
    el.innerHTML = `
      <div class="view-head"><div><h1>Diagnose and decide</h1>
        <p>What is going wrong, what to scale, change or stop, and where the remaining budget should go. Turn any insight into a tracked task.</p></div>
        <div class="toolbar"><label class="small muted" for="sevF">Show</label>
          <select id="sevF"><option value="">All severities</option><option value="high">High only</option><option value="medium">High and medium</option></select></div>
      </div>
      <section class="section" style="margin-top:0"><h2>Diagnostics <span class="aside" id="dCount"></span></h2><div class="panel" id="dList"></div></section>
      <section class="section"><h2>Recommendations <span class="aside">verdict per campaign with the thresholds behind it</span></h2><div class="small muted" id="rTh" style="margin-bottom:12px;max-width:110ch"></div><div class="recs" id="rList"></div></section>
      <section class="section"><h2>Budget reallocation simulator <span class="aside">marginal cost per registration</span></h2><div class="panel" id="bSim"></div></section>`;
    el.querySelector('#sevF').onchange = paintDiags;
    budgetInput = null;
  },
  async update(signal) {
    root.querySelector('#dList').classList.add('stale');
    const [d, r, ov] = await Promise.all([
      cget('/api/diagnostics', { as_of: state.asOf }, signal),
      cget('/api/recommendations', { as_of: state.asOf }, signal),
      cget('/api/overview', { as_of: state.asOf }, signal),
    ]);
    if (signal.aborted) return;
    diags = asList(d, 'diagnostics').sort((a, b) => (SEV[a.severity] ?? 3) - (SEV[b.severity] ?? 3));
    recs = asList(r, 'recommendations');
    ovT = ov.targets || {};
    paintDiags(); paintRecs();
    await loadBudget(signal);
  },
};

const thText = (th) => Object.entries(th).map(([k, v]) => `${esc(k.replace(/_/g, ' '))} ${fmtAny(k, v)}`).join('; ');

function insightId(d) { return d.id || `diag:${d.kind || 'insight'}:${d.campaign_id || 'all'}`; }

function paintDiags() {
  const box = root.querySelector('#dList');
  box.classList.remove('stale');
  const f = root.querySelector('#sevF').value;
  const list = diags.filter(d => !f || (SEV[d.severity] ?? 3) <= SEV[f]);
  root.querySelector('#dCount').textContent = `${diags.filter(d => d.severity === 'high').length} high, ${diags.filter(d => d.severity === 'medium').length} medium, ${diags.filter(d => d.severity === 'low').length} low on ${fmt.date(state.asOf).replace(/<[^>]+>/g, '')}`;
  if (!list.length) { box.innerHTML = '<div class="empty">No issues flagged for this date and filter.</div>'; return; }
  box.innerHTML = list.map((d, i) => `<article class="ins">
      <div><span class="chip ${esc(d.severity)}">${esc(d.severity)}</span></div>
      <div><h3>${esc(d.title)}</h3>
        <div class="small muted">${esc((d.kind || '').replace(/_/g, ' '))}${d.campaign_id ? ` on ${esc(campaignName(d.campaign_id))}` : ', all campaigns'}</div>
        ${evidenceHTML(d.evidence)}
        ${d.suggestion ? `<p class="sugg">${esc(d.suggestion)}</p>` : ''}</div>
      <div><button class="btn sm" data-dtask="${i}" type="button">Create task from this insight</button></div>
    </article>`).join('');
  box.querySelectorAll('[data-dtask]').forEach(b => b.onclick = () => {
    const d = list[+b.dataset.dtask];
    const c = (state.meta?.campaigns || []).find(x => x.campaign_id === d.campaign_id);
    const ev = d.evidence && typeof d.evidence === 'object' ? Object.entries(d.evidence).map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`).join(', ') : '';
    taskDialog({
      title: d.suggestion ? d.suggestion.slice(0, 120) : d.title,
      description: `Insight (${d.severity}, as of ${state.asOf}): ${d.title}\nEvidence: ${ev}`,
      campaign_id: d.campaign_id || '', owner_name: c?.owner_name, priority: d.severity === 'high' ? 'P0' : d.severity === 'medium' ? 'P1' : 'P2',
      linked_insight: insightId(d),
    }, { lead: 'Pre-filled from the diagnostic. Edit anything before creating.' });
  });
}

function paintRecs() {
  const box = root.querySelector('#rList');
  if (!recs.length) { box.innerHTML = '<div class="empty">No recommendations for this date.</div>'; return; }
  const order = { stop: 0, fix: 1, scale: 2, keep: 3 };
  const list = [...recs].sort((a, b) => (order[a.verdict] ?? 9) - (order[b.verdict] ?? 9));
  const th0 = list.find(r => r.thresholds)?.thresholds;
  const sharedTh = th0 && list.every(r => !r.thresholds || JSON.stringify(r.thresholds) === JSON.stringify(th0)) ? JSON.stringify(th0) : null;
  const pf = list.find(r => r.portfolio)?.portfolio;
  root.querySelector('#rTh').innerHTML = (sharedTh ? `<p><b>Rules used for every campaign:</b> ${thText(th0)}.</p>` : '') +
    (pf ? `<p style="margin-top:4px"><b>Portfolio benchmark:</b> ${Object.entries(pf).filter(([, v]) => v === null || typeof v !== 'object').map(([k, v]) => `${esc(k.replace(/_/g, ' '))} ${fmtAny(k, v)}`).join('; ')}.</p>` : '');
  box.innerHTML = list.map((r, i) => `<article class="rec v-${esc(r.verdict)}">
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
        <h3>${esc(r.campaign_name || campaignName(r.campaign_id))}</h3>${verdictChip(r)}</div>
      <ul>${asList(r.reasons).map(x => `<li>${esc(typeof x === 'string' ? x : JSON.stringify(x))}</li>`).join('')}</ul>
      ${r.thresholds && JSON.stringify(r.thresholds) !== sharedTh ? `<div class="small muted">Thresholds: ${thText(r.thresholds)}</div>` : ''}
      <div class="foot"><span class="score">${isNum(r.score) ? `score ${fmt.dec(r.score)}` : ''}</span><button class="btn sm" data-rtask="${i}" type="button">Create task from this insight</button></div>
    </article>`).join('');
  box.querySelectorAll('[data-rtask]').forEach(b => b.onclick = () => {
    const r = list[+b.dataset.rtask];
    const name = r.campaign_name || campaignName(r.campaign_id);
    const c = (state.meta?.campaigns || []).find(x => x.campaign_id === r.campaign_id);
    const verb = { scale: 'Scale up', stop: 'Stop', fix: 'Fix the funnel of', keep: 'Keep running' }[r.verdict] || 'Review';
    taskDialog({
      title: `${verb} ${name}`, description: `Recommendation "${r.verdict}" as of ${state.asOf}.\n- ${asList(r.reasons).join('\n- ')}`,
      campaign_id: r.campaign_id, owner_name: c?.owner_name, priority: r.verdict === 'stop' || r.verdict === 'scale' ? 'P0' : 'P1',
      linked_insight: `rec:${r.verdict}:${r.campaign_id}`,
    }, { lead: 'Pre-filled from the recommendation.' });
  });
}

/* ---------------- budget simulator ---------------- */
async function loadBudget(signal) {
  const box = root.querySelector('#bSim');
  if (budgetInput === null) budgetInput = ovT?.marketing_budget_inr ?? null;
  try {
    budget = await cget('/api/budget-reallocation', { as_of: state.asOf, total_budget_inr: budgetInput ?? undefined }, signal);
    if (signal && signal.aborted) return;
    paintBudget();
  } catch (e) { if (e.name !== 'AbortError') box.innerHTML = `<div class="err-box">${esc(e.detail || e.message)}</div>`; }
}

const LBL = { before_inr: 'At current pace', after_inr: 'Proposed', unit_cost_cpr_inr: 'Marginal CPR', cost_per_expected_visitor_inr: 'Cost per expected visitor',
  expected_show_up: 'Expected show-up', before_registrations: 'Regs at current pace', after_registrations: 'Regs if proposed', after_visitors: 'Visitors if proposed',
  marginal_cost_per_visitor_after_inr: 'Marginal cost per visitor after', pool_inr: 'Pool to allocate', spent_inr: 'Spent to date', days_left: 'Days left' };
const lbl = (k) => LBL[k] || k.replace(/_/g, ' ');
const pick = (o, re) => Object.keys(o).find(k => re.test(k));

function paintBudget() {
  const box = root.querySelector('#bSim');
  const b = budget || {};
  const rows = asList(b, 'allocations', 'proposal', 'campaigns', 'rows');
  const approved = ovT?.marketing_budget_inr;
  const total = b.total_budget_inr ?? b.budget_inr ?? budgetInput;
  const spent = b.spent_inr ?? b.spend_to_date_inr ?? b.spent_to_date_inr;
  const sample = rows[0] || {};
  const kName = pick(sample, /campaign_name|name/) , kId = pick(sample, /campaign_id/);
  const kCur = pick(sample, /^(before_inr|current|spent|spend)/i) || pick(sample, /current|spent|spend|before/);
  const kProp = pick(sample, /^after_inr|proposed|recommended|new_|allocat/) || pick(sample, /after/);
  const kDelta = pick(sample, /delta|change|diff/);
  const shown = new Set([kName, kId, kCur, kProp, kDelta, 'attribution']);
  const PREF = ['unit_cost_cpr_inr', 'cost_per_expected_visitor_inr', 'expected_show_up', 'before_registrations', 'after_registrations', 'after_visitors', 'marginal_cost_per_visitor_after_inr'];
  let extra = PREF.filter(k => k in sample);
  if (!extra.length) extra = Object.keys(sample).filter(k => !shown.has(k) && (typeof sample[k] === 'number' || typeof sample[k] === 'string' || sample[k] === null));
  const delta = (r) => isNum(r[kDelta]) ? r[kDelta] : (isNum(r[kProp]) && isNum(r[kCur]) ? r[kProp] - r[kCur] : null);
  const maxD = Math.max(1, ...rows.map(r => Math.abs(delta(r) || 0)));
  const meta = Object.entries(b).filter(([k, v]) => !Array.isArray(v) && (v === null || typeof v !== 'object') && !/^(as_of|total_budget_inr|budget_inr|phase)$/.test(k));
  const notes = asList(b.assumptions).concat(asList(b.notes)).concat(asList(b.caveats));
  const min = Math.max(0, Math.round((spent || 0) / 1000) * 1000), max = Math.max((approved || 300000) * 2, min + 10000);
  box.innerHTML = `
    <div style="display:flex;gap:18px;align-items:flex-end;flex-wrap:wrap;margin-bottom:14px">
      <label class="f">Total marketing budget (Rs)
        <input type="number" id="bVal" min="0" step="5000" value="${total ?? ''}" style="width:150px;font-weight:700"></label>
      <input type="range" id="bRange" min="${min}" max="${max}" step="5000" value="${total ?? approved ?? min}" style="flex:1;min-width:180px;accent-color:var(--accent)" aria-label="Total budget">
      <button class="btn ghost sm" id="bReset" type="button">Use approved budget${approved ? ` (${fmt.inrShort(approved).replace(/<[^>]+>/g, '')})` : ''}</button>
    </div>
    ${meta.length ? `<div class="ev-list" style="margin-bottom:12px">${meta.map(([k, v]) => `<span>${esc(lbl(k))}: <b>${fmtAny(k, v)}</b></span>`).join('')}</div>` : ''}
    ${rows.length ? `<div class="tbl-wrap"><table class="t"><thead><tr><th>Campaign</th>${kCur ? `<th class="n">${esc(lbl(kCur))}</th>` : ''}${kProp ? `<th class="n">${esc(lbl(kProp))}</th>` : ''}<th class="n">Change</th><th style="width:180px">Cut / add</th>${extra.map(k => `<th class="${typeof sample[k] === 'number' ? 'n' : ''}">${esc(lbl(k))}</th>`).join('')}</tr></thead>
      <tbody>${rows.map(r => { const d = delta(r); return `<tr><td><b>${esc(r[kName] || campaignName(r[kId]))}</b></td>
        ${kCur ? `<td class="n">${fmt.inr(r[kCur])}</td>` : ''}${kProp ? `<td class="n"><b>${fmt.inr(r[kProp])}</b></td>` : ''}
        <td class="n ${isNum(d) ? (d > 0 ? 'delta-good' : d < 0 ? 'delta-bad' : '') : ''}">${isNum(d) ? (d > 0 ? '+' : '') + fmt.inr(d) : fmt.plain(null)}</td>
        <td><div class="diverge"><div class="l">${d < 0 ? `<i style="width:${Math.abs(d) / maxD * 100}%"></i>` : ''}</div><div class="mid"></div><div class="r">${d > 0 ? `<i style="width:${d / maxD * 100}%"></i>` : ''}</div></div></td>
        ${extra.map(k => `<td class="${typeof r[k] === 'number' ? 'n' : 'wrap'}">${fmtAny(k, r[k])}</td>`).join('')}</tr>`; }).join('')}</tbody></table></div>`
    : '<div class="empty">The simulator returned no allocation rows for this budget.</div>'}
    ${notes.length ? `<ul class="assume">${notes.map(n => `<li>${esc(typeof n === 'string' ? n : JSON.stringify(n))}</li>`).join('')}</ul>` : ''}
    <div class="form-actions" style="justify-content:flex-start">
      ${kProp && kId ? `<button class="btn primary sm" id="bApply" type="button">Apply as planned budgets</button>` : ''}
      <button class="btn sm" id="bTask" type="button">Create task from this insight</button>
    </div>`;
  const val = box.querySelector('#bVal'), rng = box.querySelector('#bRange');
  let t;
  const go = (v) => { budgetInput = v; clearTimeout(t); t = setTimeout(() => loadBudget(), 220); };
  val.oninput = () => { rng.value = val.value; go(+val.value); };
  rng.oninput = () => { val.value = rng.value; go(+rng.value); };
  box.querySelector('#bReset').onclick = () => { val.value = approved; rng.value = approved; go(approved); };
  const poolMode = /remaining|pool/.test(String(b.mode || '')) || isNum(b.pool_inr);
  const changes = rows.filter(r => isNum(delta(r)) && Math.abs(delta(r)) >= 1);
  box.querySelector('#bTask').onclick = () => taskDialog({
    title: `Reallocate marketing budget (total ${fmt.inr(total).replace(/<[^>]+>/g, '')})`,
    description: `Simulator as of ${state.asOf}:\n` + changes.map(r => `- ${r[kName] || campaignName(r[kId])}: ${delta(r) > 0 ? '+' : ''}${Math.round(delta(r))} INR`).join('\n'),
    priority: 'P0', linked_insight: `budget:${state.asOf}:${total}`,
  }, { lead: 'Pre-filled from the reallocation simulator.' });
  const ap = box.querySelector('#bApply');
  if (ap) ap.onclick = async () => {
    const ok = await confirmDialog({ title: 'Apply proposed planned budgets?', body: `This sets the planned budget on ${rows.length} campaigns to ${poolMode ? 'spend to date plus the proposed share of the remaining pool' : 'the proposed amounts'}. Planned budgets are app-side allocations; source spend is not changed. Every change is written to the audit log.`, confirm: 'Apply budgets' });
    if (!ok) return;
    try {
      const ct = asList(await cget('/api/campaigns', { as_of: state.asOf, attribution: state.attribution }));
      const spent = new Map(ct.map(c => [c.campaign_id, c.spend_inr || 0]));
      const add = poolMode ? (r) => spent.get(r[kId]) || 0 : () => 0;
      for (const r of rows) if (isNum(r[kProp])) await api.patch(`/api/campaigns/${encodeURIComponent(r[kId])}`, { planned_budget_inr: Math.round(add(r) + r[kProp]) });
      toast(`Planned budgets applied to ${rows.length} campaigns`);
      dataChanged('campaigns');
    } catch (e) { errToast(e, 'Could not apply budgets'); }
  };
}
