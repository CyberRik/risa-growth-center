// Plan 2027: the Bengaluru strategy (the 3 slides) as a live model. Every slider reruns
// strategy/model.py through /api/plan/run; defaults reproduce the slide numbers exactly.
import { api } from '../api.js';
import { esc, fmt, isNum, errToast } from '../ui.js';

let root = null;
let spec = null, plan0 = null, cur = null;         // spec + slide plan load once per session
const over = {};                                    // changed params only (survives view switches)
const ideas = { I1: true, I2: true, I3: true, I4: true, I5: true };
let timer = null, seq = 0;

const GROUPS = [
  ['budget', 'Budget and costs', 'What the plan spends and where. Extra budget goes to crew passes and ambassadors; cuts start with paid social.'],
  ['mechanics', 'Mechanics', 'How spend turns into verified attendees. These set the base case.'],
  ['capacity', 'Venue capacity', 'The ceiling: concurrent licence x turnover x days, divided by 1.37 day-visits per person (D).'],
];
const IDEA_NAMES = { I1: 'Club Crew Passes', I2: 'Ambassadors paid per verified visitor', I3: 'Show-up-gated referral loop', I4: 'Confirm-and-Arrive engine', I5: 'Tech-park After-Hours pass' };
const VIEW_NAME = { overview: 'Overview', campaigns: 'Campaigns', decide: 'Diagnose & decide', execution: 'Execution', data: 'Data', copilot: 'Analyst' };

const tag = (t) => `<span class="tg tg-${t.toLowerCase()}" title="${t === 'D' ? 'From the CampusFest 2025 dataset' : t === 'S' ? 'Public source, listed in docs/STRATEGY.md' : 'Assumption: change it on the left'}">${t}</span>`;
const lakh = (v) => isNum(v) ? `Rs ${(v / 1e5).toFixed(2)}L` : fmt.plain(null);
const signed = (v) => !isNum(v) || v === 0 ? '' : `${v > 0 ? '+' : '-'}${fmt.int(Math.abs(v))}`;
const dcls = (v) => v > 0 ? 'delta-good' : v < 0 ? 'delta-bad' : '';
const plainTxt = (h) => String(h).replace(/<[^>]+>/g, '');

/* display units: pct params are fractions in the model, percents on screen */
const toDisp = (s, v) => s.unit === 'pct' ? +(v * 100).toFixed(2) : v;
const fromDisp = (s, v) => s.unit === 'pct' ? v / 100 : v;
function showVal(s, v) {
  if (s.unit === 'pct') return `${(v * 100).toFixed(Math.abs(v * 100 - Math.round(v * 100)) > 1e-6 ? 1 : 0)}%`;
  if (s.unit === 'inr') return fmt.inr(v);
  if (s.unit === 'x') return `${(+v).toFixed(2)}x`;
  if (s.unit === 'ratio') return (+v).toFixed(2);
  return fmt.int(v);
}

export default {
  title: 'Plan 2027',
  mount(el) {
    root = el;
    el.innerHTML = `<div class="plan">
      <div class="view-head"><div><h1>Plan 2027: CampusFest Bengaluru, 20 and 21 Feb 2027</h1>
        <p>The 3-slide strategy as a live model. Change any assumption and the plan reruns through the same code that produced the slides (<code>strategy/model.py</code>). It does not depend on the as-of date above.</p></div>
        <div class="toolbar"><span id="plState"></span>
          <button class="btn sm" id="plAsk" type="button">Ask the analyst about this scenario</button>
          <button class="btn primary sm" id="plReset" type="button">Reset to slide numbers</button></div>
      </div>
      <div class="plan-grid">
        <aside class="plan-ctl panel" id="plCtl" aria-label="Plan assumptions"><div class="empty">Loading the plan model</div></aside>
        <div class="plan-out" id="plOut" aria-live="polite"></div>
      </div></div>`;
    el.querySelector('#plReset').onclick = resetAll;
    el.querySelector('#plAsk').onclick = askCopilot;
  },
  unmount() { root = null; },
  async update(signal) {
    if (!spec) {
      const d = await api.get('/api/plan/defaults', {}, signal);
      spec = d.spec; plan0 = d.plan;
    }
    if (!root) return;
    if (readHash()) { buildControls(); await recompute(); return; }
    buildControls();
    if (cur && !isDefaultState()) paint(cur); else { cur = plan0; paint(plan0); }
  },
};

/** #/plan?budget_inr=400000&referral_k=0.15&off=I5 -> a shareable scenario link (read once per navigation). */
let lastHash = null;
function readHash() {
  const h = location.hash;
  if (h === lastHash) return false;
  lastHash = h;
  const q = new URLSearchParams(h.split('?')[1] || '');
  if (![...q.keys()].length) return false;
  for (const k of Object.keys(over)) delete over[k];
  for (const i of Object.keys(ideas)) ideas[i] = true;
  for (const [k, v] of q) {
    if (k === 'off') v.split(',').forEach(i => { if (i in ideas) ideas[i] = false; });
    else if (spec[k] && spec[k].min !== undefined && isNum(+v)) over[k] = Math.min(spec[k].max, Math.max(spec[k].min, +v));
  }
  return true;
}
function writeHash() {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(over)) q.set(k, v);
  const off = Object.keys(ideas).filter(i => !ideas[i]);
  if (off.length) q.set('off', off.join(','));
  const h = '#/plan' + (q.toString() ? '?' + q : '');
  lastHash = h;
  try { history.replaceState(null, '', location.pathname + location.search + h); } catch { /* ignore */ }
}

function isDefaultState() { return !Object.keys(over).length && Object.values(ideas).every(Boolean); }
function changeCount() { return Object.keys(over).length + Object.values(ideas).filter(v => !v).length; }

/* ---------------- controls ---------------- */
function value(k) { return k in over ? over[k] : spec[k].default; }

function ctlHTML(k) {
  const s = spec[k], v = value(k), chg = k in over;
  return `<div class="pc ${chg ? 'chg' : ''}" data-k="${k}">
    <div class="pc-top"><label for="pc_${k}">${esc(s.label)}</label>${tag(s.tag || 'A')}
      <input type="number" class="pc-num" aria-label="${esc(s.label)} value" step="${toDisp(s, s.step)}" min="${toDisp(s, s.min)}" max="${toDisp(s, s.max)}" value="${toDisp(s, v)}">${s.unit === 'pct' ? '<span class="pc-u">%</span>' : ''}</div>
    <input type="range" id="pc_${k}" min="${s.min}" max="${s.max}" step="${s.step}" value="${v}">
    <div class="pc-foot"><span>slide ${showVal(s, s.default)}</span><button class="pc-reset" type="button" ${chg ? '' : 'hidden'}>reset</button></div>
  </div>`;
}

function buildControls() {
  const box = root.querySelector('#plCtl');
  const keys = Object.keys(spec).filter(k => spec[k].group && !['ideas', 'output'].includes(spec[k].group));
  const open = (() => { try { return JSON.parse(localStorage.getItem('rgc.planOpen') || 'null'); } catch { return null; } })() || { ideas: true, budget: true, mechanics: true, capacity: false };
  box.innerHTML = `
    <details class="pg" data-g="ideas" ${open.ideas ? 'open' : ''}><summary>Ideas on / off <span class="pg-n" data-n="ideas"></span></summary>
      <p class="pg-h">An idea switched off runs its channel the 2025 way (2025 spend and rates).</p>
      ${Object.keys(IDEA_NAMES).map(i => `<label class="sw-row"><input type="checkbox" data-idea="${i}" ${ideas[i] ? 'checked' : ''}><span class="sw-ui" aria-hidden="true"></span><b>${i}</b><span>${esc(IDEA_NAMES[i])}</span></label>`).join('')}
    </details>
    ${GROUPS.map(([g, title, help]) => `<details class="pg" data-g="${g}" ${open[g] ? 'open' : ''}><summary>${title} <span class="pg-n" data-n="${g}"></span></summary>
      <p class="pg-h">${help}</p>${keys.filter(k => spec[k].group === g).map(ctlHTML).join('')}</details>`).join('')}`;
  box.querySelectorAll('details.pg').forEach(d => d.addEventListener('toggle', () => {
    const o = {}; box.querySelectorAll('details.pg').forEach(x => { o[x.dataset.g] = x.open; });
    try { localStorage.setItem('rgc.planOpen', JSON.stringify(o)); } catch { /* ignore */ }
  }));
  box.querySelectorAll('.pc').forEach(row => {
    const k = row.dataset.k, s = spec[k];
    const rng = row.querySelector('input[type=range]'), num = row.querySelector('.pc-num');
    const set = (v, from) => {
      if (!isNum(v)) return;
      v = Math.min(s.max, Math.max(s.min, v));
      if (from !== 'range') rng.value = v;
      if (from !== 'num') num.value = toDisp(s, +(+v).toFixed(6));
      if (Math.abs(v - s.default) < 1e-9) delete over[k]; else over[k] = v;
      row.classList.toggle('chg', k in over);
      row.querySelector('.pc-reset').hidden = !(k in over);
      schedule();
    };
    rng.addEventListener('input', () => set(+rng.value, 'range'));
    num.addEventListener('change', () => set(fromDisp(s, +num.value), 'num'));
    row.querySelector('.pc-reset').onclick = () => set(s.default);
  });
  box.querySelectorAll('[data-idea]').forEach(cb => cb.addEventListener('change', () => { ideas[cb.dataset.idea] = cb.checked; schedule(); }));
  counts();
}

function counts() {
  if (!root) return;
  const n = { ideas: Object.values(ideas).filter(v => !v).length };
  for (const k of Object.keys(over)) n[spec[k].group] = (n[spec[k].group] || 0) + 1;
  root.querySelectorAll('.pg-n').forEach(el => { const c = n[el.dataset.n] || 0; el.textContent = c ? `${c} changed` : ''; });
  const st = root.querySelector('#plState');
  const c = changeCount();
  st.innerHTML = c ? `<span class="chip fix">Scenario: ${c} change${c === 1 ? '' : 's'}</span>` : '<span class="chip keep">Slide numbers</span>';
}

function payload() {
  const p = { ...over };
  if (!Object.values(ideas).every(Boolean)) p.ideas = { ...ideas };
  return p;
}

function schedule() {
  counts();
  clearTimeout(timer);
  root.querySelector('#plOut').classList.add('stale');
  timer = setTimeout(recompute, 160);
}

async function recompute() {
  const my = ++seq;
  writeHash();
  if (isDefaultState()) { cur = plan0; if (root) paint(plan0); return; }
  try {
    const r = await api.post('/api/plan/run', { params: payload() });
    if (my !== seq || !root) return;
    cur = r; paint(r);
  } catch (e) { if (my === seq) { errToast(e, 'Plan model'); root?.querySelector('#plOut').classList.remove('stale'); } }
}

function resetAll() {
  for (const k of Object.keys(over)) delete over[k];
  for (const i of Object.keys(ideas)) ideas[i] = true;
  buildControls();
  seq++; cur = plan0; paint(plan0); writeHash();
}

function askCopilot() {
  const bits = Object.entries(over).map(([k, v]) => `${spec[k].label.toLowerCase()} = ${plainTxt(showVal(spec[k], v))}`);
  const off = Object.keys(ideas).filter(i => !ideas[i]);
  if (off.length) bits.push(`${off.map(i => `${i} ${IDEA_NAMES[i]}`).join(', ')} switched off`);
  const q = bits.length
    ? `In the Bengaluru 2027 plan, what if ${bits.join('; ')}? Compare low, base and stretch with the slide plan and tell me which gate to watch.`
    : 'In the Bengaluru 2027 plan, what if the budget is cut to Rs 4L? Compare low, base and stretch with the slide plan.';
  document.getElementById('shell').classList.remove('cp-off');
  const inp = document.getElementById('cpInput');
  inp.value = q; inp.focus();
}

/* ---------------- results ---------------- */
function paint(r) {
  if (!root) return;
  const out = root.querySelector('#plOut');
  out.classList.remove('stale');
  out.innerHTML = boardHTML(r) + ceilingHTML(r) + warnHTML(r) + funnelTableHTML(r) + channelHTML(r) + ideasHTML(r) + sensHTML(r) + gatesHTML(r) + rulesHTML(r);
  out.querySelectorAll('[data-ask]').forEach(b => b.onclick = askCopilot);
}

function boardHTML(r) {
  const H = r.headline, H0 = plan0.headline, c25 = r.compare_2025 || plan0.compare_2025;
  const k = (lbl, t, v, v0, extra) => `<div class="kpi">
    <div class="lbl">${lbl} ${t ? tag(t) : ''}</div>
    <div class="big ${lbl.startsWith('Base') ? 'pl-base' : ''}">${fmt.int(v)}</div>
    <div class="of">${v !== v0 ? `slide <b>${fmt.int(v0)}</b> <span class="${dcls(v - v0)}">${signed(v - v0)}</span>` : 'as on the slides'}</div>
    <div class="foot">${extra}</div></div>`;
  const mult = (v) => c25 ? `<span>${(v / c25.verified_visitors).toFixed(1)}x 2025's ${fmt.int(c25.verified_visitors)}&nbsp;${tag('D')}</span>` : '';
  return `<div class="board">
    ${k('Low case', '', H.low, H0.low, mult(H.low))}
    ${k('Base case', '', H.base, H0.base, mult(H.base) + `<span>${lakh(H.base_spend_inr)} spent, Rs ${fmt.int(H.base_cpv_inr)} per attendee</span>`)}
    ${k('Stretch case', '', H.stretch, H0.stretch, mult(H.stretch))}
    ${k('Venue limit', 'A', H.venue_limit, H0.venue_limit, `<span>${fmt.int(r.capacity.licensed_concurrent)} concurrent x ${r.capacity.turnover_per_day} turnover x ${r.capacity.days} days / 1.3732 ${tag('D')}</span>`)}
  </div>`;
}

function ceilingHTML(r) {
  const H = r.headline, H0 = plan0.headline, c25 = r.compare_2025 || plan0.compare_2025;
  const top = Math.max(H.venue_limit, H.stretch_uncapped, H0.stretch, 2050) * 1.08;
  const step = top > 12000 ? 2000 : 1000;
  const max = Math.ceil(top / step) * step;
  const x = (v) => `${Math.min(100, Math.max(0, (v / max) * 100)).toFixed(2)}%`;
  const ticks = []; for (let t = 0; t <= max; t += step) ticks.push(`<span style="left:${x(t)}">${t ? `${t / 1000}k` : '0'}</span>`);
  const demand = H.stretch_uncapped > H.venue_limit
    ? `<div class="cl-demand" style="left:${x(H.venue_limit)};width:calc(${x(H.stretch_uncapped)} - ${x(H.venue_limit)})" title="Demand the venue cannot admit"></div>` : '';
  const ghost = H.base !== H0.base ? `<div class="cl-mk ghost" style="left:${x(H0.base)}"><span>slide ${fmt.int(H0.base)}</span></div>` : '';
  return `<section class="section panel"><h2>Target against the venue ceiling <span class="aside">verified external attendees; band = low to stretch</span></h2>
    <div class="ceil" role="img" aria-label="Low ${H.low}, base ${H.base}, stretch ${H.stretch}, venue limit ${H.venue_limit}, 2025 actual 2050">
      <div class="cl-track"></div>
      <div class="cl-over" style="left:${x(H.venue_limit)}"></div>
      <div class="cl-band" style="left:${x(H.low)};width:calc(${x(H.stretch)} - ${x(H.low)})"></div>
      ${demand}
      <div class="cl-mk up base l" style="left:${x(H.base)}"><span><b>${fmt.int(H.base)}</b> base</span></div>
      <div class="cl-mk up r" style="left:${x(H.stretch)}"><span><b>${fmt.int(H.stretch)}</b> stretch</span></div>
      ${ghost}
      <div class="cl-mk dn l" style="left:${x(c25 ? c25.verified_visitors : 2050)}"><span>2025 actual <b>${fmt.int(c25 ? c25.verified_visitors : 2050)}</b> ${tag('D')}</span></div>
      <div class="cl-mk dn r" style="left:${x(H.low)}"><span>low <b>${fmt.int(H.low)}</b></span></div>
      <div class="cl-cap" style="left:${x(H.venue_limit)}"><span>venue limit <b>${fmt.int(H.venue_limit)}</b></span></div>
      <div class="cl-ticks">${ticks.join('')}</div>
    </div>
    <p class="small muted" style="margin-top:6px">${H.stretch_uncapped > H.venue_limit ? `Stretch demand is ${fmt.int(H.stretch_uncapped)}; the venue admits ${fmt.int(H.venue_limit)}. Above the limit the venue, not demand, is the constraint. ` : ''}Stretch peak hour about ${fmt.int(r.scenarios.stretch.totals.peak_hour_admissions)} admissions, so ${r.scenarios.stretch.totals.scanner_lanes_needed} scanner lanes at ${fmt.int(r.capacity.scanner_lane_per_hour)} per hour ${tag('A')}.</p>
  </section>`;
}

function warnHTML(r) {
  if (!r.warnings?.length) return '';
  return `<div class="plan-warn section">${r.warnings.map(w => `<p>${esc(w)}</p>`).join('')}</div>`;
}

function funnelTableHTML(r) {
  const S = r.scenarios, c = r.compare_2025 || plan0.compare_2025 || {};
  const L = S.low.totals, B = S.base.totals, T = S.stretch.totals, B0 = plan0.scenarios.base.totals;
  const pct = (v) => fmt.pct(v, 1);
  const base0 = [B0.est_unique_reach, B0.impressions, B0.identified, B0.registered, null, B0.registered_visitors, B0.walk_ins];
  const rows = [
    ['Est. unique people reached', 'A', 'impressions / 3 frequency', c.est_unique_reach, L.est_unique_reach, B.est_unique_reach, T.est_unique_reach, fmt.int],
    ['Impressions (anonymous events)', 'D', '2025 impressions per identified person', c.impressions, L.impressions, B.impressions, T.impressions, fmt.int],
    ['Identified people', 'D', 'spend / (2025 CPL x city index), saturating', c.identified, L.identified, B.identified, T.identified, fmt.int],
    ['Registered', 'D', '2025 identified to registered by channel', c.registered, L.registered, B.registered, T.registered, fmt.int],
    ['Show-up of registered', 'D', '2025 channel show-up, mix + idea lift', c.show_up_registered, L.show_up_registered, B.show_up_registered, T.show_up_registered, pct],
    ['Registered verified visitors', 'D', 'admitted + verified at gate', c.registered_visitors, L.registered_visitors, B.registered_visitors, T.registered_visitors, fmt.int],
    ['Walk-ins (verified, unregistered)', 'D', '6.5% of registered visitors x capture', c.walk_ins, L.walk_ins, B.walk_ins, T.walk_ins, fmt.int],
  ];
  const tot = ['Verified attendees', c.verified_visitors, L.verified_visitors, B.verified_visitors, T.verified_visitors];
  const cost = [
    ['Spend', c.spend_inr, L.spend_inr, B.spend_inr, T.spend_inr, lakh],
    ['Cost per registration', c.cpr_inr, L.cpr_inr, B.cpr_inr, T.cpr_inr, (v) => isNum(v) ? `Rs ${fmt.int(v)}` : fmt.plain(null)],
    ['Cost per verified attendee', c.cpv_inr, L.cpv_inr, B.cpv_inr, T.cpv_inr, (v) => isNum(v) ? `Rs ${fmt.int(v)}` : fmt.plain(null)],
    ['Unspent reserve', null, L.reserve_inr, B.reserve_inr, T.reserve_inr, lakh],
  ];
  const d0 = (cur0, now) => (isNum(cur0) && isNum(now) && Math.round(now) !== Math.round(cur0) && Math.abs(now) > 2) ? `<span class="pl-d ${dcls(now - cur0)}">${signed(now - cur0)}</span>` : '';
  return `<section class="section"><h2>Funnel model: reach to verified attendee <span class="aside">12 weeks, ${lakh(r.params.budget_inr)} budget</span></h2>
    <div class="tbl-wrap"><table class="t plan-t"><thead><tr><th>Funnel stage</th><th class="n">2025 actual ${tag('D')}</th><th class="n">Low</th><th class="n col-base">Base</th><th class="n">Stretch</th><th>Basis</th></tr></thead>
    <tbody>${rows.map(([l, t, basis, a, lo, b, s, f], i) => `<tr><td class="lbl">${l}</td><td class="n">${f(a)}</td><td class="n">${f(lo)}</td><td class="n col-base"><b>${f(b)}</b>${f === fmt.int ? d0(base0[i], b) : ''}</td><td class="n">${f(s)}</td><td class="basis muted">${tag(t)} ${basis}</td></tr>`).join('')}
      <tr class="pl-tot"><td>${tot[0]}</td><td class="n">${fmt.int(tot[1])}</td><td class="n">${fmt.int(tot[2])}</td><td class="n col-base">${fmt.int(tot[3])}${d0(B0.verified_visitors, tot[3])}</td><td class="n">${fmt.int(tot[4])}</td><td class="basis muted">${B.capacity_bound || T.capacity_bound ? `capped at venue limit ${fmt.int(r.headline.venue_limit)}` : `below the venue limit ${fmt.int(r.headline.venue_limit)}`}</td></tr>
      ${cost.map(([l, a, lo, b, s, f]) => `<tr><td>${l}</td><td class="n">${a === null ? '' : f(a)}</td><td class="n">${f(lo)}</td><td class="n col-base"><b>${f(b)}</b></td><td class="n">${f(s)}</td><td></td></tr>`).join('')}
    </tbody></table></div></section>`;
}

function channelHTML(r) {
  const ch0 = Object.fromEntries(plan0.channels.map(c => [c.channel_id, c]));
  const changed = !r.is_default;
  const rows = r.channels;
  const sum = (k) => rows.reduce((a, c) => a + (c[k] || 0), 0);
  const B = r.scenarios.base.totals;
  return `<section class="section"><h2>Base plan by channel <span class="aside">the 2025 rate behind every row is data; the mix is the plan</span></h2>
    <div class="tbl-wrap"><table class="t plan-t"><thead><tr><th>Channel</th><th class="n">Spend</th><th class="n">Identified</th><th class="n">Registered</th><th class="n">Show-up</th><th class="n">Visitors</th>${changed ? '<th class="n">vs slide</th>' : ''}<th class="n">CPV <span class="muted">/ 2025</span> ${tag('D')}</th></tr></thead>
    <tbody>${rows.map(c => {
      const d = c.visitors - (ch0[c.channel_id]?.visitors ?? c.visitors);
      return `<tr class="${c.idea_active === false ? 'pl-off' : ''}"><td class="lbl">${c.idea ? `<span class="idtag">${c.idea}</span>` : '<span class="idtag none"></span>'}${esc(c.label)}${c.idea_active === false ? ' <span class="small muted">(idea off: 2025 playbook)</span>' : ''}</td>
        <td class="n">${lakh(c.spend_inr)}</td><td class="n">${fmt.int(c.identified)}</td><td class="n">${fmt.int(c.registered)}</td><td class="n">${fmt.pct(c.show_up, 0)}</td><td class="n"><b>${fmt.int(c.visitors)}</b></td>
        ${changed ? `<td class="n ${dcls(d)}">${signed(d)}</td>` : ''}<td class="n">${isNum(c.cpv_inr) ? `Rs ${fmt.int(c.cpv_inr)}` : fmt.plain(null)}<span class="pl-d muted">Rs ${fmt.int(c.cpv_2025_inr)}</span></td></tr>`;
    }).join('')}
      <tr><td class="lbl"><span class="idtag">I4</span>Confirm-and-Arrive engine (all channels)</td><td class="n">${r.params.ideas.I4 ? lakh(r.params.confirm_engine_inr) : lakh(0)}</td><td colspan="${changed ? 6 : 5}" class="wrap small muted">${r.params.ideas.I4 ? `lifts show-up ${fmt.pct(r.params.show_uplift, 0)} relative (capped at ${fmt.pct(r.params.show_cap, 0)}) and walk-in capture ${r.params.walkin_mult}x; ${fmt.int(B.walk_ins)} walk-ins` : `off: 2025 show-up and walk-in rate; ${fmt.int(B.walk_ins)} walk-ins`}</td></tr>
    </tbody><tfoot><tr><td>Total registered channels</td><td class="n">${lakh(sum('spend_inr'))}</td><td class="n">${fmt.int(sum('identified'))}</td><td class="n">${fmt.int(sum('registered'))}</td><td class="n">${fmt.pct(B.show_up_registered, 1)}</td><td class="n">${fmt.int(sum('visitors'))}</td>${changed ? `<td class="n ${dcls(sum('visitors') - plan0.channels.reduce((a, c) => a + c.visitors, 0))}">${signed(sum('visitors') - plan0.channels.reduce((a, c) => a + c.visitors, 0))}</td>` : ''}<td></td></tr></tfoot></table></div></section>`;
}

function ideasHTML(r) {
  const P = r.prioritization, rank0 = Object.fromEntries(plan0.prioritization.ideas.map(x => [x.idea, x]));
  const maxInc = Math.max(1, ...P.ideas.map(x => x.incremental_visitors), ...(P.ideas_off || []).map(x => x.incremental_visitors_if_on));
  const mv = (x) => {
    const r0 = rank0[x.idea]?.rank; if (!r0 || r0 === x.rank) return '';
    return `<span class="rk-mv ${r0 > x.rank ? 'delta-good' : 'delta-bad'}" title="Rank on the slides: ${r0}">${r0 > x.rank ? '&#9650;' : '&#9660;'}${Math.abs(r0 - x.rank)}</span>`;
  };
  const d = (x) => { const v = x.incremental_visitors - (rank0[x.idea]?.incremental_visitors ?? x.incremental_visitors); return v ? ` <span class="pl-d ${dcls(v)}">${signed(v)}</span>` : ''; };
  return `<section class="section"><h2>Five bets ranked by CIVR <span class="aside">confidence x incremental verified attendees / resource units; re-ranked live</span></h2>
    <div class="tbl-wrap"><table class="t plan-t"><thead><tr><th class="n">Rank</th><th>Idea</th><th class="n">+Attendees</th><th class="n">+Spend</th><th class="n">Team h</th><th class="n">Conf. ${tag('A')}</th><th class="n">CIVR</th><th class="n">Rs/added</th></tr></thead>
    <tbody>${P.ideas.map(x => `<tr><td class="n"><b class="rk">${x.rank}</b>${mv(x)}</td><td class="lbl"><span class="idtag">${x.idea}</span>${esc(x.name)}</td>
      <td class="n"><b class="pl-acc">${fmt.int(x.incremental_visitors)}</b><div class="ibar inl"><i style="width:${Math.max(0, x.incremental_visitors / maxInc * 100)}%"></i></div>${d(x)}</td>
      <td class="n">${lakh(x.incremental_spend_inr)}</td><td class="n">${fmt.int(x.team_hours)}</td><td class="n">${x.confidence.toFixed(2)}</td><td class="n"><b>${fmt.int(x.civr)}</b></td><td class="n">${isNum(x.cost_per_incremental_visitor) ? `Rs ${fmt.int(x.cost_per_incremental_visitor)}` : fmt.plain(null)}</td></tr>`).join('')}
    ${(P.ideas_off || []).map(x => `<tr class="pl-off"><td class="n">off</td><td class="lbl"><span class="idtag">${x.idea}</span>${esc(x.name)}</td><td class="n">+${fmt.int(x.incremental_visitors_if_on)}<div class="ibar inl off"><i style="width:${Math.max(0, x.incremental_visitors_if_on / maxInc * 100)}%"></i></div></td><td class="n">${lakh(x.incremental_spend_inr_if_on)}</td><td class="n">${fmt.int(x.team_hours)}</td><td class="n">${x.confidence.toFixed(2)}</td><td colspan="2" class="small muted">attendees gained if switched back on</td></tr>`).join('')}
    </tbody></table></div>
    <p class="small muted" style="margin-top:8px">Leave-one-out on the base case before the venue cap: switch one idea off (its channel goes back to the 2025 playbook), rerun, take the difference. Standalone increments sum to ${fmt.int(P.sum_of_leave_one_out)}; switching all ${P.ideas.length} off together loses ${fmt.int(P.total_increment_all_ideas)}, so ${fmt.int(P.overlap_or_synergy)} attendees overlap. Team load ${fmt.int(P.hours_used)} of ${fmt.int(P.hours_available)} hours. 1 resource unit = Rs 1L or 100 team-hours (Rs 1,000/h ${tag('A')}).</p>
  </section>`;
}

function sensHTML(r) {
  const S = r.sensitivity, rows = S.rows;
  const lo = Math.min(...rows.map(x => Math.min(x.visitors_low, x.visitors_high)), S.base_uncapped);
  const hi = Math.max(...rows.map(x => Math.max(x.visitors_low, x.visitors_high)), S.base_uncapped);
  const pad = (hi - lo) * 0.08 || 100, a = lo - pad, b = hi + pad;
  const x = (v) => `${((v - a) / (b - a) * 100).toFixed(2)}%`;
  return `<section class="section"><h2>What moves the outcome most <span class="aside">one assumption at a time around the current base (${fmt.int(S.base_uncapped)} before the venue cap)</span></h2>
    <div class="panel tornado">${rows.map(s => {
      const l = Math.min(s.visitors_low, s.visitors_high), h = Math.max(s.visitors_low, s.visitors_high);
      return `<div class="tn-row"><div class="tn-l">${esc(s.variable)} ${tag('A')}</div>
        <div class="tn-bar"><div class="tn-mid" style="left:${x(S.base_uncapped)}"></div>
          <i class="dn" style="left:${x(l)};width:calc(${x(Math.min(h, S.base_uncapped))} - ${x(l)})"></i>
          <i class="up" style="left:${x(Math.max(l, S.base_uncapped))};width:calc(${x(h)} - ${x(Math.max(l, S.base_uncapped))})"></i></div>
        <div class="tn-v">${fmt.int(s.visitors_low)} to ${fmt.int(s.visitors_high)}</div></div>`;
    }).join('')}
    <div class="legend"><span><span class="sw" style="background:var(--ink)"></span>attendees lost at the pessimistic value</span><span><span class="sw" style="background:var(--accent)"></span>gained at the optimistic value</span><span>Vertical line = current base</span></div></div>
  </section>`;
}

function gatesHTML(r) {
  const cps = r.pace_checkpoints;
  const link = (t) => t.view === 'copilot'
    ? `<button type="button" class="linkish" data-ask="1">${esc(VIEW_NAME[t.view])}</button>: ${esc(t.what)}`
    : `<a href="#/${t.view}">${esc(VIEW_NAME[t.view])}</a>: ${esc(t.what)}`;
  return `<section class="section"><h2>Gates: how we know what is working <span class="aside">dated leading indicators from slide 3, recomputed for this scenario</span></h2>
    <div class="ckpts">${cps.map(c => `<div class="ck ${c.close ? 'close' : ''}"><div class="ck-d">${esc(c.close ? '18 Feb close' : c.date_label.replace(/^\w+ /, '').replace(/ 20\d\d$/, ''))}</div><div class="ck-v">${fmt.int(c.registrations_target)}</div><div class="ck-s">${c.close ? 'base registrations' : `${fmt.pct(c.cum_share_2025, 0)} of final`}</div></div>`).join('')}</div>
    <p class="small muted" style="margin:6px 0 12px">Registration checkpoints for the base case from the 2025 pace curve ${tag('D')}: in 2025, 46% of registrations arrived in the final 28 days.</p>
    <div class="tbl-wrap"><table class="t plan-t gates"><thead><tr><th>Idea</th><th>Gate</th><th><span class="chip scale">Scale</span> if</th><th><span class="chip fix">Change</span> if</th><th><span class="chip stop">Stop</span> if</th></tr></thead>
    <tbody>${r.gates.map(g => `<tr class="g-main ${g.active ? '' : 'pl-off'}"><td class="wrap" style="min-width:170px"><b>${g.idea.startsWith('I') ? `${g.idea} ` : ''}${esc(g.name)}</b>${g.active ? '' : ' <span class="small muted">(off)</span>'}<div class="small muted">${esc(g.signal)}</div></td>
      <td><b>${esc(g.date_label || '')}</b></td><td class="wrap">${esc(g.scale)}</td><td class="wrap">${esc(g.change)}</td><td class="wrap">${esc(g.stop)}</td></tr>
      <tr class="g-sub ${g.active ? '' : 'pl-off'}"><td colspan="5"><b>Tracked in:</b> ${g.tracked_in.map(link).join('; ')}. ${esc(g.derivation)}</td></tr>`).join('')}</tbody></table></div>
  </section>`;
}

function rulesHTML(r) {
  return `<section class="section"><h2>How changed inputs are handled</h2>
    <ul class="assume">${r.rules.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
    <p class="small muted" style="margin-top:10px">${tag('D')} CampusFest 2025 dataset (deduplicated, latest status, admitted + verified external only) &nbsp; ${tag('S')} public source, listed in docs/STRATEGY.md &nbsp; ${tag('A')} assumption, a control on the left</p>
  </section>`;
}
