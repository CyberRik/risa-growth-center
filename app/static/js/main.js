// Boot, router, the as-of "reel" (time-travel control), theme, keyboard shortcuts.
import { api, MOCK, asList } from './api.js';
import { state, bus, setAsOf, cget } from './state.js';
import { D, fmt, cssVar, esc, errToast } from './ui.js';
import { initCopilot } from './copilot.js';
import overview from './views/overview.js';
import campaigns from './views/campaigns.js';
import decide from './views/decide.js';
import execution from './views/execution.js';
import data from './views/data.js';
import plan from './views/plan.js';

const VIEWS = { overview, campaigns, decide, execution, data, plan };
const $ = (id) => document.getElementById(id);
const main = $('main');
let current = null, currentName = null, ctrl = null, timer = null, updating = null;

/* ---------------- theme ---------------- */
function applyThemeBtn() {
  const t = document.documentElement.dataset.theme;
  $('themeBtn').textContent = t === 'dark' ? 'Light theme' : t === 'light' ? 'Dark theme' : 'Theme: auto';
}
$('themeBtn').onclick = () => {
  const cur = document.documentElement.dataset.theme;
  const sysDark = matchMedia('(prefers-color-scheme: dark)').matches;
  const next = cur ? (cur === 'dark' ? 'light' : 'dark') : (sysDark ? 'light' : 'dark');
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('rgc.theme', next); } catch { /* ignore */ }
  applyThemeBtn();
  drawReel();
  bus.emit('theme');
};

/* ---------------- view updates ---------------- */
async function runUpdate() {
  if (!current) return;
  if (ctrl) ctrl.abort();
  ctrl = new AbortController();
  const sig = ctrl.signal;
  main.classList.add('loading');
  const p = (async () => {
    try { await current.update(sig); }
    catch (e) { if (e.name !== 'AbortError') { console.error(e); showViewError(e); } }
    finally { if (!sig.aborted) main.classList.remove('loading'); }
  })();
  updating = p;
  return p;
}
function scheduleUpdate(ms = 90) { clearTimeout(timer); timer = setTimeout(runUpdate, ms); }
function showViewError(e) {
  const box = main.querySelector('[data-view-error]') || main.insertBefore(Object.assign(document.createElement('div'), { className: 'err-box' }), main.firstChild);
  box.dataset.viewError = '1';
  box.textContent = `Could not load this view: ${e.detail || e.message}. Check that the API is running, then change the date or reload.`;
}

function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('?')[0].split('/');
  const name = parts[0] || 'overview';
  const v = VIEWS[name] || overview;
  const vn = VIEWS[name] ? name : 'overview';
  document.querySelectorAll('.nav a').forEach(a => a.dataset.view === vn ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  if (current && current.unmount) current.unmount();
  current = v; currentName = vn;
  main.innerHTML = '';
  main.scrollTop = 0;
  v.mount(main, { refresh: () => runUpdate(), sub: parts[1] });
  document.title = `${v.title} | CampusFest Growth Center`;
  runUpdate();
}

/* ---------------- reel ---------------- */
let reelSeries = [], targetMarks = [];
async function loadReel() {
  try {
    const [s, t] = await Promise.all([
      cget('/api/timeseries', { metric: 'registrations', as_of: state.maxDate }),
      cget('/api/targets').catch(() => []),
    ]);
    reelSeries = asList(s);
    targetMarks = asList(t).map(x => ({ date: String(x.effective_at || '').slice(0, 10), label: x.version || x.target_version || 'Targets' })).filter(x => x.date);
  } catch (e) { reelSeries = []; console.warn('reel', e); }
  drawReel();
  renderMarks();
}
function xOf(date, w) {
  const span = Math.max(1, D.diff(state.maxDate, state.minDate));
  return (D.diff(date, state.minDate) / span) * w;
}
function drawReel() {
  const cv = $('reelCanvas'); if (!cv || !state.minDate) return;
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
  const span = Math.max(1, D.diff(state.maxDate, state.minDate));
  const bw = Math.max(1, w / (span + 1) - 1);
  const max = Math.max(1, ...reelSeries.map(r => +r.value || 0));
  const ink = cssVar('--ink'), rule = cssVar('--rule'), accent = cssVar('--accent');
  g.fillStyle = rule; g.fillRect(0, h - 1, w, 1);
  for (const r of reelSeries) {
    const d = String(r.date).slice(0, 10);
    if (d > state.asOf) continue;   // no look-ahead: future days stay empty
    const v = +r.value || 0; if (!v) continue;
    const bh = Math.max(1, (v / max) * (h - 8));
    g.fillStyle = ink; g.globalAlpha = 0.78;
    g.fillRect(xOf(d, w) - bw / 2, h - bh, bw, bh);
  }
  g.globalAlpha = 1;
  // future region: hatched
  const px = xOf(state.asOf, w);
  g.strokeStyle = rule; g.lineWidth = 1;
  g.save(); g.beginPath(); g.rect(px + 2, 0, w - px, h - 1); g.clip();
  for (let x = px - h; x < w; x += 7) { g.beginPath(); g.moveTo(x, h); g.lineTo(x + h, 0); g.stroke(); }
  g.restore();
  // playhead
  g.fillStyle = accent; g.fillRect(px - 1.5, 0, 3, h);
  g.beginPath(); g.moveTo(px - 6, 0); g.lineTo(px + 6, 0); g.lineTo(px, 7); g.closePath(); g.fill();
}
function renderMarks() {
  const el = $('reelMarks'); const w = $('reelTrack').clientWidth;
  if (!state.minDate || !w) return;
  const pct = (d) => (D.diff(d, state.minDate) / Math.max(1, D.diff(state.maxDate, state.minDate))) * 100;
  let out = '';
  const ev = state.meta?.event || {};
  const es = String(ev.event_starts_at || '').slice(0, 10), ee = String(ev.event_ends_at || '').slice(0, 10);
  if (es) out += `<div class="m ev" style="left:${pct(es)}%;width:${Math.max(0.6, pct(D.add(ee || es, 1)) - pct(es))}%"><span>Event</span></div>`;
  for (const t of targetMarks) if (t.date > state.minDate) out += `<div class="m" style="left:${pct(t.date)}%"><span>${esc(t.label)}</span></div>`;
  // month ticks
  let d = state.minDate.slice(0, 8) + '01';
  while (d <= state.maxDate) {
    if (d >= state.minDate) out += `<span class="tick" style="left:${pct(d)}%">${new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { month: 'short' })}</span>`;
    const m = +d.slice(5, 7); d = (m === 12 ? (+d.slice(0, 4) + 1) + '-01' : d.slice(0, 4) + '-' + String(m + 1).padStart(2, '0')) + '-01';
  }
  el.innerHTML = out;
}
function renderCtx() {
  const ev = state.meta?.event || {};
  const es = String(ev.event_starts_at || '').slice(0, 10), ee = String(ev.event_ends_at || '').slice(0, 10);
  const a = state.asOf;
  let phase, cls = '';
  if (es && a < es) { const n = D.diff(es, a); phase = `${n} day${n === 1 ? '' : 's'} to event`; cls = 'live'; }
  else if (ee && a <= ee) { phase = 'Event in progress'; cls = 'live'; }
  else phase = 'Post-event';
  const dow = new Date(a + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'long' });
  $('asofCtx').innerHTML = `<span class="phase ${cls}">${phase}</span>
    <span>${dow}, end of day IST</span>
    <span>Day <b>${D.diff(a, state.minDate) + 1}</b> of ${D.diff(state.maxDate, state.minDate) + 1}</span>`;
}
function syncControls() {
  $('asofDate').value = state.asOf;
  $('asofRange').value = D.diff(state.asOf, state.minDate);
  $('asofRange').setAttribute('aria-valuetext', fmt.date(state.asOf).replace(/<[^>]+>/g, ''));
  $('stepBack').disabled = state.asOf <= state.minDate;
  $('stepFwd').disabled = state.asOf >= state.maxDate;
  renderCtx(); drawReel();
}

let playing = false;
async function play() {
  if (playing) { playing = false; return; }
  playing = true;
  const btn = $('playBtn'); btn.textContent = 'Pause'; btn.setAttribute('aria-pressed', 'true');
  if (state.asOf >= state.maxDate) setAsOf(state.minDate);
  while (playing && state.asOf < state.maxDate) {
    setAsOf(D.add(state.asOf, 1), { silent: true });
    syncControls(); bus.emit('asof-quiet', state.asOf);
    clearTimeout(timer);
    const t0 = performance.now();
    await runUpdate();
    const dt = performance.now() - t0;
    await new Promise(r => setTimeout(r, Math.max(60, 260 - dt)));
  }
  playing = false; btn.textContent = 'Play'; btn.setAttribute('aria-pressed', 'false');
}

function bindReel() {
  const r = $('asofRange');
  r.max = D.diff(state.maxDate, state.minDate);
  r.addEventListener('input', () => { playing = false; setAsOf(D.add(state.minDate, +r.value)); });
  $('asofDate').min = state.minDate; $('asofDate').max = state.maxDate;
  $('asofDate').addEventListener('change', (e) => { if (e.target.value) setAsOf(e.target.value); });
  $('stepBack').onclick = () => setAsOf(D.add(state.asOf, -1));
  $('stepFwd').onclick = () => setAsOf(D.add(state.asOf, 1));
  $('latestBtn').onclick = () => setAsOf(state.maxDate);
  $('playBtn').onclick = play;
  new ResizeObserver(() => { drawReel(); renderMarks(); }).observe($('reelTrack'));
}

bus.on('asof', () => { syncControls(); scheduleUpdate(); });
bus.on('attribution', () => runUpdate());
bus.on('data', () => { loadReel(); runUpdate(); });

/* keyboard */
document.addEventListener('keydown', (e) => {
  const tag = (e.target.tagName || '').toLowerCase();
  if (['input', 'textarea', 'select'].includes(tag) || e.target.isContentEditable || e.metaKey || e.ctrlKey || e.altKey) return;
  if (document.querySelector('dialog[open]')) return;
  const names = Object.keys(VIEWS);
  if (/^[1-6]$/.test(e.key)) { location.hash = '#/' + names[+e.key - 1]; e.preventDefault(); }
  else if (e.key === '[') { setAsOf(D.add(state.asOf, -1)); }
  else if (e.key === ']') { setAsOf(D.add(state.asOf, 1)); }
  else if (e.key === '/') { e.preventDefault(); document.getElementById('shell').classList.remove('cp-off'); $('cpInput').focus(); }
});

/* ---------------- boot ---------------- */
async function boot() {
  applyThemeBtn();
  if (MOCK) $('modeTag').textContent = 'Mock data (?mock=1)';
  try {
    state.meta = await api.get('/api/meta');
  } catch (e) {
    main.innerHTML = `<div class="err-box">The API is not reachable (${esc(e.message)}). Start the server with <code>uvicorn app.main:app</code>, or open <a href="?mock=1">mock mode</a>.</div>`;
    return;
  }
  const m = state.meta, ev = m.event || {};
  state.minDate = String(m.min_date || m.date_min || ev.history_start || '2025-01-15').slice(0, 10);
  state.maxDate = String(m.max_date || m.date_max || ev.history_end || '2025-04-20').slice(0, 10);
  const urlAsOf = new URL(location.href).searchParams.get('as_of');
  setAsOf(urlAsOf || String(m.default_as_of || state.maxDate).slice(0, 10), { silent: true });
  bindReel(); syncControls();
  initCopilot();
  window.addEventListener('hashchange', route);
  route();
  loadReel();
}
boot();
