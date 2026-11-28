import { state, cget, bus } from '../state.js';
import { asList } from '../api.js';
import { esc, fmt, D, isNum } from '../ui.js';
import { funnelHTML } from '../components.js';
import { chartOn, col, dateTick } from '../charts.js';

let root, last = null, off = [];

export default {
  title: 'Overview',
  mount(el) {
    root = el;
    el.innerHTML = `
      <div class="view-head">
        <div><h1>Attendee growth, CampusFest 2025</h1>
        <p id="ovTarget" class="target-tag"></p></div>
      </div>
      <div class="board" id="ovBoard"></div>
      <div class="strip" id="ovStrip"></div>
      <div class="grid2 section">
        <section class="panel"><h2 style="margin-bottom:10px">Registrations against target pace</h2>
          <div class="chart-box"><canvas id="ovChart" aria-label="Cumulative registrations versus target pace"></canvas></div>
          <p class="small muted" style="margin-top:8px">Target pace is a straight line from the first day to the goal on event day, using the target version in effect on the selected date. The shaded fan is the projection band.</p>
        </section>
        <section class="panel"><h2 style="margin-bottom:12px">Funnel to date</h2><div id="ovFunnel"></div></section>
      </div>
      <section class="section panel" id="ovProj"></section>`;
    off.push(bus.on('theme', () => last && paint(last)));
  },
  unmount() { off.forEach(f => f()); off = []; last = null; },
  async update(signal) {
    root.querySelector('#ovBoard').classList.add('stale');
    const a = state.asOf;
    const [ov, cum] = await Promise.all([
      cget('/api/overview', { as_of: a }, signal),
      cget('/api/timeseries', { metric: 'registrations', cumulative: true, as_of: a }, signal),
    ]);
    if (signal.aborted) return;
    last = { ov, cum: asList(cum) };
    paint(last);
  },
};

function paceFrac() {
  const ev = state.meta?.event || {};
  const es = String(ev.event_starts_at || state.maxDate).slice(0, 10);
  const tot = Math.max(1, D.diff(es, state.minDate));
  return Math.min(1, Math.max(0, D.diff(state.asOf, state.minDate) / tot));
}

function kpi(label, val, goal, pctVal, { money = false, extra = '', noPace = '' } = {}) {
  const pct = isNum(pctVal) ? pctVal : (isNum(val) && goal ? (val / goal) * 100 : null);
  const pace = paceFrac() * 100;
  let foot = '';
  if (isNum(pct)) {
    if (money) foot = `<span>${fmt.pctv(pct)} used</span><span>${fmt.inrShort(goal - val)} left</span>`;
    else if (noPace) foot = `<span>${fmt.pctv(pct)} of goal</span><span class="muted">${noPace}</span>`;
    else {
      const gap = pct - pace;
      foot = `<span>${fmt.pctv(pct)} of goal</span><span class="${gap >= 0 ? 'delta-good' : 'delta-bad'}" title="Versus a straight-line pace to event day (${pace.toFixed(0)}% of the way there)">${gap >= 0 ? '+' : '-'}${Math.abs(gap).toFixed(1)} pts vs pace</span>`;
    }
  }
  return `<div class="kpi">
    <div class="lbl">${label}</div>
    <div class="big">${money ? fmt.inrShort(val) : fmt.int(val)}</div>
    <div class="of">of <b>${money ? fmt.inr(goal) : fmt.int(goal)}</b> ${money ? 'approved budget' : 'goal'}</div>
    <div class="meter"><i class="${isNum(pct) && pct > 100 && money ? 'over' : ''}" style="width:${Math.min(100, pct || 0)}%"></i>${money || noPace ? '' : `<span class="pace" style="left:calc(${pace}% - 1px)" title="Linear pace marker"></span>`}</div>
    <div class="foot">${foot}</div>${extra}
  </div>`;
}

function paint({ ov, cum }) {
  const t = ov.targets || {}, k = ov.kpis || {}, p = ov.progress || {};
  root.querySelector('#ovTarget').innerHTML = `Targets in effect: <b>${esc(t.version || t.target_version || 'n/a')}</b>${t.effective_at ? `, since ${fmt.date(t.effective_at)}` : ''}. Version changes apply from their effective date, never backwards.`;
  const board = root.querySelector('#ovBoard');
  board.classList.remove('stale');
  board.innerHTML =
    kpi('Identified external people', k.identified_external_people, t.identified_external_people_goal, p.identified_pct) +
    kpi('Registered external people', k.registered_external, t.registration_goal, p.registration_pct) +
    // visitors only exist on event days, so a straight-line pace before the event is meaningless
    kpi('Verified external visitors', k.unique_external_visitors, t.unique_external_visitors_goal, p.visitors_pct,
      { noPace: ov.phase === 'pre_event' ? `event not started, projected ${fmt.int(ov.projection?.visitors?.base).replace(/<[^>]+>/g, '')}` : '' }) +
    kpi('Marketing spend', k.spend_inr, t.marketing_budget_inr, p.budget_used_pct, { money: true });

  const sc = k.status_counts || {};
  root.querySelector('#ovStrip').innerHTML = `
    <span><b>${fmt.int(k.active_registrations)}</b>active registrations</span>
    ${['confirmed', 'interested', 'waitlisted', 'cancelled'].map(s => `<span><b>${fmt.int(sc[s] ?? 0)}</b>${s}</span>`).join('')}
    <span><b>${fmt.inr(k.cpr_inr)}</b>per registration</span>
    <span><b>${fmt.inr(k.cpv_inr)}</b>per verified visitor</span>
    ${isNum(k.walk_in_visitors) && k.walk_in_visitors ? `<span><b>${fmt.int(k.walk_in_visitors)}</b>walk-in visitors</span>` : ''}`;

  root.querySelector('#ovFunnel').innerHTML = funnelHTML(ov.funnel);
  paintChart(ov, cum);
  paintProjection(ov);
}

function paintChart(ov, cum) {
  const ev = state.meta?.event || {};
  const es = String(ev.event_starts_at || state.maxDate).slice(0, 10);
  const end = state.asOf > es ? state.asOf : es;
  const labels = [];
  for (let d = state.minDate; d <= end; d = D.add(d, 1)) labels.push(d);
  const byDate = new Map(cum.map(r => [String(r.date).slice(0, 10), +r.value]));
  let lastV = 0;
  const actual = labels.map(d => {
    if (d > state.asOf) return null;
    if (byDate.has(d)) lastV = byDate.get(d);
    return lastV;
  });
  const goal = ov.targets?.registration_goal;
  const N = Math.max(1, D.diff(es, state.minDate));
  const pace = labels.map(d => goal ? Math.min(goal, goal * D.diff(d, state.minDate) / N) : null);
  const pr = ov.projection?.registrations;
  const proj = { base: [], low: [], high: [] };
  const showProj = pr && isNum(pr.base) && state.asOf < es;
  if (showProj) {
    const i0 = labels.indexOf(state.asOf), i1 = labels.indexOf(es);
    const cur = actual[i0] ?? 0;
    for (const key of ['base', 'low', 'high']) {
      proj[key] = labels.map((_, i) => (i < i0 || i > i1) ? null : cur + ((pr[key] ?? pr.base) - cur) * ((i - i0) / Math.max(1, i1 - i0)));
    }
  }
  chartOn(root.querySelector('#ovChart'), () => ({
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'Actual (cumulative)', data: actual, borderColor: col('--ink'), borderWidth: 2.2, pointRadius: 0, tension: 0 },
        { label: `Target pace (${goal ? fmt.int(goal).replace(/<[^>]+>/g, '') : 'n/a'} by event)`, data: pace, borderColor: col('--accent'), borderDash: [5, 4], borderWidth: 1.6, pointRadius: 0 },
        ...(showProj ? [
          { label: 'Projection high', data: proj.high, borderColor: 'transparent', pointRadius: 0, fill: '+1', backgroundColor: col('--accent-wash') },
          { label: 'Projection low', data: proj.low, borderColor: 'transparent', pointRadius: 0 },
          { label: 'Projection base', data: proj.base, borderColor: col('--accent-ink'), borderWidth: 1.6, pointRadius: 0, borderDash: [2, 3] },
        ] : []),
      ],
    },
    options: {
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { position: 'bottom', labels: { filter: (it) => !/Projection (high|low)/.test(it.text) } },
        tooltip: { callbacks: { title: (it) => fmt.date(labels[it[0].dataIndex]).replace(/<[^>]+>/g, ''), label: (c) => c.raw === null ? null : `${c.dataset.label}: ${Math.round(c.raw).toLocaleString('en-IN')}` } },
      },
      scales: {
        x: { grid: { display: false }, ticks: { callback: dateTick(labels), maxTicksLimit: 8, autoSkip: true, maxRotation: 0 } },
        y: { beginAtZero: true, ticks: { callback: (v) => Number(v).toLocaleString('en-IN') } },
      },
    },
  }));
}

function paintProjection(ov) {
  const pj = ov.projection || {};
  const t = ov.targets || {};
  const ev = state.meta?.event || {};
  const es = String(ev.event_starts_at || '').slice(0, 10);
  const pre = es && state.asOf < es;
  const block = (label, r, goal) => {
    if (!r || !isNum(r.base)) return `<div><div class="lbl">${label}</div><div class="empty small">No projection available.</div></div>`;
    const lo = r.low ?? r.base, hi = r.high ?? r.base;
    const max = Math.max(goal || 0, hi, r.base) * 1.12 || 1;
    const x = (v) => (v / max) * 100;
    return `<div>
      <div class="lbl">${label} ${r.assumed ? '<span class="flag">uses an assumption</span>' : ''}</div>
      <div class="rng">${fmt.int(r.base)} <span class="small muted" style="font-size:14px;font-weight:500">range ${fmt.int(lo)} to ${fmt.int(hi)}</span></div>
      <div class="band" role="img" aria-label="${label}: low ${lo}, base ${r.base}, high ${hi}, goal ${goal}">
        <span class="lh" style="left:${x(lo)}%;width:${Math.max(0.5, x(hi) - x(lo))}%"></span>
        <span class="b" style="left:calc(${x(r.base)}% - 1px)"></span>
        ${goal ? `<span class="g" style="left:calc(${x(goal)}% - 1px)" title="Goal ${goal}"></span>` : ''}
      </div>
      <div class="bandlbl"><span>0</span><span>${goal ? `Goal ${fmt.int(goal)}: ${r.base >= goal ? '<span class="delta-good">base case meets it</span>' : `<span class="delta-bad">base case short by ${fmt.int(goal - r.base)}</span>`}` : ''}</span></div>
    </div>`;
  };
  const assumptions = asList(pj.assumptions);
  const visAssumed = pj.visitors && (pj.visitors.assumed || pj.assumed);
  if (pj.visitors && visAssumed) pj.visitors.assumed = true;
  root.querySelector('#ovProj').innerHTML = `
    <h2 style="margin-bottom:4px">Projection at event</h2>
    <p class="small muted" style="margin-bottom:14px">${pre ? 'Base uses the trailing 14-day registration pace; the band uses the trailing 7 and 28-day paces.' : 'The event has started on this date, so these figures are close to final actuals.'}</p>
    <div class="proj">${block('Registrations', pj.registrations, t.registration_goal)}${block('Verified visitors', pj.visitors, t.unique_external_visitors_goal)}</div>
    ${assumptions.length ? `<ul class="assume">${assumptions.map(a => `<li>${esc(typeof a === 'string' ? a : (a.text || a.description || JSON.stringify(a)))}</li>`).join('')}</ul>` : ''}`;
}
