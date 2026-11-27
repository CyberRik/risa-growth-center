// Thin API client. ?mock=1 serves contract-shaped JSON from ./mock/ (no backend needed).
export const MOCK = new URLSearchParams(location.search).has('mock');

let inflight = 0;
const busyEl = () => document.getElementById('busy');
function busy(d) { inflight += d; const b = busyEl(); if (b) b.classList.toggle('on', inflight > 0); }

export class ApiError extends Error {
  constructor(status, detail) { super(detail || `HTTP ${status}`); this.status = status; this.detail = detail; }
}

function qs(params) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== '') u.set(k, v);
  const s = u.toString();
  return s ? `?${s}` : '';
}

async function request(method, path, { params, body, signal, form } = {}) {
  if (MOCK) return mock(method, path, params, body);
  busy(1);
  try {
    const opts = { method, signal, headers: {} };
    if (form) opts.body = form;
    else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
    const res = await fetch(path + qs(params), opts);
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    if (!res.ok) {
      let d = data && data.detail !== undefined ? data.detail : data;
      if (Array.isArray(d)) d = d.map(x => (x.loc ? x.loc.slice(1).join('.') + ': ' : '') + (x.msg || JSON.stringify(x))).join('; ');
      else if (d && typeof d === 'object') d = JSON.stringify(d);
      throw new ApiError(res.status, d || res.statusText);
    }
    return data;
  } finally { busy(-1); }
}

export const api = {
  get: (p, params, signal) => request('GET', p, { params, signal }),
  post: (p, body, params) => request('POST', p, { body, params }),
  patch: (p, body) => request('PATCH', p, { body }),
  del: (p) => request('DELETE', p),
  upload: (p, form) => request('POST', p, { form }),
};

/** Normalise list responses: accept a bare array or {items|rows|data|...: [...]}. */
export function asList(x, ...keys) {
  if (Array.isArray(x)) return x;
  if (!x || typeof x !== 'object') return [];
  for (const k of [...keys, 'items', 'rows', 'data', 'results', 'tasks', 'versions', 'campaigns', 'entries', 'log']) {
    if (Array.isArray(x[k])) return x[k];
  }
  const firstArr = Object.values(x).find(Array.isArray);
  return firstArr || [];
}

/* ---------------- mock mode ---------------- */
const cache = {};
async function file(name) {
  if (!cache[name]) cache[name] = fetch(`mock/${name}.json`).then(r => r.json());
  return structuredClone(await cache[name]);
}
const mockTasks = { list: null, next: 100 };
async function mock(method, path, params = {}, body) {
  busy(1);
  await new Promise(r => setTimeout(r, 120));
  try {
    const p = path.replace(/^\/api\//, '');
    const asOf = params.as_of || '2025-04-20';
    if (method === 'GET') {
      if (p === 'overview') { const o = await file('overview'); o.as_of = asOf; return o; }
      if (p === 'timeseries') {
        let s = (await file(params.metric === 'spend' ? 'ts_spend' : 'ts_registrations')).filter(r => r.date <= asOf);
        if (String(params.cumulative) === 'true') { let c = 0; s = s.map(r => ({ date: r.date, value: (c += r.value) })); }
        return s;
      }
      if (p === 'funnel') { const f = await file('funnel'); f.campaign_id = params.campaign_id || null; f.attribution = params.attribution || 'registration'; return f; }
      if (p === 'campaigns') { const c = await file('campaigns'); c.forEach(r => r.attribution = params.attribution || 'registration'); return c; }
      if (p === 'tasks') { if (!mockTasks.list) mockTasks.list = await file('tasks'); return structuredClone(mockTasks.list); }
      if (p === 'data-quality') return file('data_quality');
      if (p === 'budget-reallocation') { const b = await file('budget_reallocation'); if (params.total_budget_inr) b.total_budget_inr = +params.total_budget_inr; return b; }
      if (p === 'health') return { ok: true };
      return file(p.replace(/-/g, '_'));
    }
    if (p === 'chat') return mockChat(body);
    if (p.startsWith('tasks')) {
      if (!mockTasks.list) mockTasks.list = await file('tasks');
      const id = +p.split('/')[1];
      if (method === 'POST') { const t = { id: mockTasks.next++, status: 'todo', priority: 'P1', source: 'manual', ...body, created_at: new Date().toISOString() }; mockTasks.list.push(t); return t; }
      if (method === 'PATCH') { const t = mockTasks.list.find(x => x.id === id); Object.assign(t, body); return t; }
      if (method === 'DELETE') { mockTasks.list = mockTasks.list.filter(x => x.id !== id); return { ok: true }; }
    }
    if (p === 'chat/confirm') {
      const a = body.action;
      if (a.type === 'create_task') { if (!mockTasks.list) mockTasks.list = await file('tasks'); mockTasks.list.push({ id: mockTasks.next++, status: 'todo', source: 'copilot', ...a.payload }); }
      return { ok: true, type: a.type, summary: `Created task "${a.payload.title}"`, result: { id: mockTasks.next - 1, ...a.payload } };
    }
    return { ok: true, ...body };
  } finally { busy(-1); }
}
function mockChat(body) {
  const q = body.messages[body.messages.length - 1].content;
  return {
    reply: `**Mock mode.** You asked: _${q.replace(/[*_]/g, '')}_\n\nAs of **${body.as_of}**, registrations stand at **2,800** against a goal of **3,200** (87.5%).\n\n| Campaign | CPR (Rs) | Verdict |\n|---|---:|---|\n| Student Referrals | 41 | scale |\n| Paid Social | 214 | stop |\n\n- Paid Social costs about 2.2x the blended CPR.\n- Show-up data after the event is final; before it, the projection uses an assumed 70% rate.`,
    tool_trace: [{ tool: 'get_overview', args: { as_of: body.as_of }, summary: 'registered_external=2800, goal=3200' }, { tool: 'get_campaign_table', args: { attribution: 'registration' }, summary: '7 campaigns' }],
    proposed_actions: [{ id: 'a1', type: 'create_task', payload: { title: 'Cut Paid Social daily cap to Rs 1,500', campaign_id: 'C02', owner_name: 'Arjun Verma', due_date: '2025-03-22', priority: 'P0' }, summary: 'Create a P0 task for Arjun to cut Paid Social spend' }],
    grounding: { checked: 5, verified: 5, unverified: [], retried: false },
    model: 'mock',
  };
}
