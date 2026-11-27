// Docked copilot: chat with the growth analyst, trace of tool calls, grounding badge,
// proposed actions that only run after the user confirms them.
import { api, asList } from './api.js';
import { state, bus, dataChanged, campaignName } from './state.js';
import { esc, fmt, toast, errToast } from './ui.js';
import { md } from './md.js';

const KEY = 'rgc.chat.v1';
const $ = (id) => document.getElementById(id);
let log = [];
let sending = false;

const STARTERS = [
  'Are we on track for the registration goal? Show the numbers.',
  'Which campaign should we stop or scale, and why?',
  'Why did registrations change over the last 14 days?',
  'Where is the biggest drop-off in the funnel, and for which campaign?',
  'Create a task for the owner of the weakest campaign to fix it.',
  'How many registrants came from Hyderabad colleges?',
];

function load() { try { log = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch { log = []; } }
function save() { try { localStorage.setItem(KEY, JSON.stringify(log.slice(-60))); } catch { /* storage full or blocked */ } }

export function initCopilot() {
  load();
  const shell = $('shell');
  try { if (localStorage.getItem('rgc.cp') === 'off' || matchMedia('(max-width: 1180px)').matches) shell.classList.add('cp-off'); } catch { /* ignore */ }
  $('cpHide').onclick = () => { shell.classList.add('cp-off'); try { localStorage.setItem('rgc.cp', 'off'); } catch { /* ignore */ } $('cpShow').focus(); };
  $('cpShow').onclick = () => { shell.classList.remove('cp-off'); try { localStorage.setItem('rgc.cp', 'on'); } catch { /* ignore */ } $('cpInput').focus(); requestAnimationFrame(() => window.dispatchEvent(new Event('resize'))); };
  $('cpClear').onclick = () => { log = []; save(); render(); $('cpInput').focus(); };
  $('cpForm').onsubmit = (e) => { e.preventDefault(); send($('cpInput').value); };
  $('cpInput').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send($('cpInput').value); } });
  render();
  // ?ask=... opens the panel and asks a question (shareable demo links)
  const ask = new URLSearchParams(location.search).get('ask');
  if (ask) { shell.classList.remove('cp-off'); send(ask); }
}

function hint() { $('cpHint').textContent = `Answers use data as of ${fmt.date(state.asOf).replace(/<[^>]+>/g, '')}. Enter to send.`; }

function groundingBadge(g) {
  if (g === undefined || g === null) return '';
  let status, title = '';
  if (typeof g === 'object' && g.checked !== undefined) {
    // copilot's deterministic number check: {checked, verified, unverified[], retried}
    const un = asList(g.unverified);
    if (!g.checked) return `<span class="ground ok" title="The answer states no figures that need checking.">No figures to check</span>`;
    const cls = un.length ? (g.verified ? 'partial' : 'none') : 'ok';
    const t = `${g.verified}/${g.checked} figures matched tool outputs${un.length ? '. Not matched: ' + un.join(', ') : ''}${g.retried ? '. The model was asked to correct itself once.' : ''}`;
    return `<span class="ground ${cls}" title="${esc(t)}">${un.length ? `${g.verified}/${g.checked} figures verified` : `All ${g.checked} figures verified`}</span>`;
  }
  if (typeof g === 'object') {
    status = g.status || g.level || g.label || (g.grounded === true ? 'grounded' : g.grounded === false ? 'ungrounded' : '');
    const src = asList(g.sources || g.tools || g.evidence);
    const parts = [];
    if (src.length) parts.push('Sources: ' + src.map(s => typeof s === 'string' ? s : (s.tool || s.name || JSON.stringify(s))).join(', '));
    if (g.note || g.reason) parts.push(g.note || g.reason);
    if (g.numbers_checked !== undefined) parts.push(`Numbers checked: ${g.numbers_checked}`);
    if (g.unverified && asList(g.unverified).length) parts.push(`Unverified: ${asList(g.unverified).join(', ')}`);
    title = parts.join('. ');
  } else status = g === true ? 'grounded' : g === false ? 'ungrounded' : String(g);
  const s = String(status).toLowerCase();
  const cls = /^(grounded|ok|verified|high|pass|full)/.test(s) ? 'ok' : /partial|medium|mixed|some/.test(s) ? 'partial' : 'none';
  const label = cls === 'ok' ? 'Grounded in app data' : cls === 'partial' ? 'Partly grounded' : (s && s !== 'ungrounded' ? s.replace(/_/g, ' ') : 'Not grounded');
  return `<span class="ground ${cls}" title="${esc(title)}">${esc(label)}</span>`;
}

function payloadHTML(p) {
  if (!p || typeof p !== 'object') return '';
  return Object.entries(p).map(([k, v]) => {
    let val = v;
    if (k === 'campaign_id' && v) val = `${campaignName(v)} (${v})`;
    if (typeof val === 'object') val = JSON.stringify(val);
    return `<span><span class="muted">${esc(k.replace(/_/g, ' '))}:</span> ${esc(val)}</span>`;
  }).join('');
}

function render() {
  hint();
  const box = $('cpLog');
  if (!log.length) {
    box.innerHTML = `<div class="starters"><p>The analyst reads the live campaign data for the selected date, shows how it got each number, and asks before changing anything. Try:</p>
      ${STARTERS.map(s => `<button type="button" data-q="${esc(s)}">${esc(s)}</button>`).join('')}</div>`;
    box.querySelectorAll('[data-q]').forEach(b => b.onclick = () => send(b.dataset.q));
    return;
  }
  box.innerHTML = log.map((m, i) => {
    if (m.role === 'user') return `<div class="msg user">${esc(m.content)}</div>`;
    if (m.error) return `<div class="msg bot"><div class="err-box">${esc(m.content)}</div><button class="btn sm" style="margin-top:6px" data-retry type="button">Retry</button></div>`;
    const trace = asList(m.trace);
    const acts = asList(m.actions);
    return `<div class="msg bot"><div class="md">${md(m.content)}</div>
      <div class="msg-meta">${groundingBadge(m.grounding)}${m.as_of ? `<span>as of ${esc(m.as_of)}</span>` : ''}${m.model ? `<span>${esc(String(m.model).split('/').pop())}</span>` : ''}</div>
      ${trace.length ? `<details class="trace"><summary>How I got this (${trace.length} step${trace.length > 1 ? 's' : ''})</summary><ol>${trace.map(t => `<li><b>${esc(t.tool || t.name)}</b> ${t.summary ? esc(t.summary) : ''}${t.args && Object.keys(t.args).length ? `<br><code>${esc(JSON.stringify(t.args))}</code>` : ''}</li>`).join('')}</ol></details>` : ''}
      ${acts.map((a, j) => {
        const st = (m.actionStates || {})[j];
        return `<div class="act ${st ? esc(st.state) : ''}"><div class="ty">Proposed action: ${esc((a.type || '').replace(/_/g, ' '))}</div>
          <div>${esc(a.summary || '')}</div><div class="pl">${payloadHTML(a.payload)}</div>
          ${st ? `<div class="small">${st.state === 'done' ? 'Done. ' + esc(st.note || '') : st.state === 'dismissed' ? 'Dismissed.' : ''}</div>` :
          `<div class="row"><button class="btn primary sm" data-ok="${i}:${j}" type="button">Confirm</button><button class="btn ghost sm" data-no="${i}:${j}" type="button">Dismiss</button></div>`}</div>`;
      }).join('')}</div>`;
  }).join('') + (sending ? '<div class="msg bot"><span class="typing" aria-label="Analyst is working"><i></i><i></i><i></i></span> <span class="small muted">Querying the data</span></div>' : '');
  box.querySelectorAll('[data-ok]').forEach(b => b.onclick = () => confirmAction(b.dataset.ok, b));
  box.querySelectorAll('[data-no]').forEach(b => b.onclick = () => { const [i, j] = b.dataset.no.split(':').map(Number); (log[i].actionStates ||= {})[j] = { state: 'dismissed' }; save(); render(); });
  const r = box.querySelector('[data-retry]');
  if (r) r.onclick = () => { log = log.filter(m => !m.error); const lastU = log.pop(); save(); if (lastU) send(lastU.content); };
  box.scrollTop = box.scrollHeight;
}

async function send(text) {
  text = (text || '').trim();
  if (!text || sending) return;
  $('cpInput').value = '';
  log.push({ role: 'user', content: text });
  sending = true; save(); render();
  $('cpSend').disabled = true;
  try {
    const messages = log.filter(m => !m.error).map(m => ({ role: m.role, content: m.content }));
    const r = await api.post('/api/chat', { messages, as_of: state.asOf });
    log.push({ role: 'assistant', content: r.reply ?? r.content ?? '', trace: r.tool_trace, actions: r.proposed_actions, grounding: r.grounding, model: r.model, as_of: state.asOf });
  } catch (e) {
    log.push({ role: 'assistant', error: true, content: `The analyst could not answer: ${e.detail || e.message}` });
  } finally {
    sending = false; $('cpSend').disabled = false; save(); render();
  }
}

async function confirmAction(key, btn) {
  const [i, j] = key.split(':').map(Number);
  const a = log[i].actions[j];
  btn.disabled = true;
  try {
    const res = await api.post('/api/chat/confirm', { action: { id: a.id, type: a.type, payload: a.payload } });
    const obj = res && (res.result || res.task || res.campaign || res);
    let note = (res && res.summary) || '';
    if (a.type === 'create_task') note = `${note || 'Task created.'} ${obj && obj.id !== undefined ? `Task #${obj.id} is on the Execution board.` : ''}`.trim();
    else if (/campaign|budget|status|note/.test(a.type || '')) note = `${note || 'Campaign updated.'} See Campaigns.`;
    else note = note || 'Saved.';
    (log[i].actionStates ||= {})[j] = { state: 'done', note };
    save(); render();
    toast(note);
    dataChanged('copilot');
  } catch (e) { btn.disabled = false; errToast(e, 'Action failed'); }
}

// keep the hint's date current
bus.on('asof', hint);
bus.on('asof-quiet', hint);
