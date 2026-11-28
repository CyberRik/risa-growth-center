// Reusable rendering pieces: funnel, evidence lists, verdict chips.
import { esc, fmt, isNum } from './ui.js';
import { asList } from './api.js';

const ANON = new Set(['anonymous_events', 'anonymous', 'events', 'event']);

/** Funnel with a visible identity boundary between anonymous events and identified people. */
export function funnelHTML(raw) {
  const stages = asList(raw, 'stages', 'funnel');
  if (!stages.length) return '<div class="empty">No funnel data for this date.</div>';
  const ev = stages.filter(s => ANON.has(s.kind));
  const pp = stages.filter(s => !ANON.has(s.kind));
  const maxEv = Math.max(1, ...ev.map(s => +s.value || 0));
  const maxPp = Math.max(1, ...pp.map(s => +s.value || 0));
  const row = (s, i, arr, max, cls) => {
    const v = +s.value || 0;
    const prev = i > 0 ? +arr[i - 1].value : null;
    // the API sets conversion_basis when the raw ratio would mix populations (e.g. walk-ins vs confirmed)
    const conv = s.conversion_basis && isNum(s.conversion_from_prev) ? s.conversion_from_prev : (prev ? v / prev : null);
    const convLbl = s.conversion_basis ? esc(s.conversion_basis) : 'of ' + esc(i > 0 ? arr[i - 1].stage.toLowerCase() : '');
    return `<div class="st">${esc(s.stage)}</div>
      <div class="bar ${cls}" role="img" aria-label="${esc(s.stage)}: ${v}"><i style="width:${Math.max(0.4, (v / max) * 100)}%"></i></div>
      <div class="v">${fmt.int(s.value)}</div>
      ${i > 0 ? `<div class="cv" style="grid-column:2/4">${isNum(conv) ? fmt.pct(conv) + ' ' + convLbl : ''}</div>` : ''}`;
  };
  return `<div class="funnel">
    ${ev.length ? `<div class="grp">Anonymous events: platform counts, not people. One person can create many.</div>` : ''}
    ${ev.map((s, i) => row(s, i, ev, maxEv, 'ev')).join('')}
    ${ev.length && pp.length ? `<div class="boundary">Identity boundary: below this line every count is distinct people</div>` : ''}
    ${pp.map((s, i) => row(s, i, pp, maxPp, 'pp')).join('')}
  </div>
  <div class="legend"><span><span class="sw ev"></span>Anonymous events (scaled to impressions)</span><span><span class="sw pp"></span>Identified people (scaled to first people stage)</span></div>`;
}

export function evidenceHTML(ev) {
  if (!ev || typeof ev !== 'object') return ev ? `<div class="ev-list">${esc(ev)}</div>` : '';
  const items = Object.entries(ev).map(([k, v]) => `<span>${esc(k.replace(/_/g, ' '))}: <b>${fmtAny(k, v)}</b></span>`);
  return `<div class="ev-list">${items.join('')}</div>`;
}

/** Format a value by its key name (inr, pct/rate, counts). */
export function fmtAny(k, v) {
  if (v === null || v === undefined) return fmt.plain(null);
  if (typeof v === 'number') {
    if (/(^|_)ratio/i.test(k)) return `${fmt.dec(Math.round(v * 100) / 100)}x`;
    if (/days|count|min_reg|regs|registrations|visitors/i.test(k) && !/_inr$/.test(k)) return Number.isInteger(v) ? fmt.int(v) : fmt.dec(v);
    if (/pct|percent/i.test(k)) return fmt.pctv(v);
    if (/rate|ctr|share|lead_to|show_up|conv|trend/i.test(k) && !/_inr$/.test(k) && Math.abs(v) <= 5) return fmt.pct(v);
    if (/inr|cost|spend|budget|cpr|cpl|cpv|pool/i.test(k)) return fmt.inr(v);
    if (/change/i.test(k) && Math.abs(v) <= 5) return fmt.pct(v);
    return Number.isInteger(v) ? fmt.int(v) : fmt.dec(v);
  }
  if (Array.isArray(v)) return v.map(x => typeof x === 'object' ? esc(JSON.stringify(x)) : esc(x)).join(', ');
  if (typeof v === 'object') return esc(JSON.stringify(v));
  return esc(v);
}

export function verdictChip(rec, verdict) {
  const v = (rec && rec.verdict) || verdict || '';
  if (!v) return fmt.plain(null);
  const reasons = asList(rec && rec.reasons);
  const th = rec && rec.thresholds;
  const tip = rec ? `<div class="tip" role="tooltip"><b>${esc(v[0].toUpperCase() + v.slice(1))}</b>${isNum(rec.score) ? ` <span class="muted">score ${fmt.dec(rec.score)}</span>` : ''}
      ${reasons.length ? `<ul>${reasons.map(r => `<li>${esc(typeof r === 'string' ? r : JSON.stringify(r))}</li>`).join('')}</ul>` : ''}
      ${th ? `<div class="th">Thresholds: ${Object.entries(th).map(([k, x]) => `${esc(k.replace(/_/g, ' '))} ${fmtAny(k, x)}`).join('; ')}</div>` : ''}</div>` : '';
  return `<span class="pop"><button type="button" class="chip ${esc(v)}" aria-label="Verdict ${esc(v)}, show reasons"><span class="dot"></span>${esc(v)}</button>${tip}</span>`;
}

export const statusChip = (s) => s ? `<span class="chip st-${esc(s)}">${esc(s)}</span>` : fmt.plain(null);
