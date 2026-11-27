import { state, cget, campaignName, dataChanged } from '../state.js';
import { api, asList } from '../api.js';
import { esc, fmt, D, sortRows, thSort, bindSort, confirmDialog, toast, errToast } from '../ui.js';
import { taskDialog, TASK_STATUSES } from '../taskform.js';

let root, tasks = [];
const sort = { key: 'due_date', dir: 'asc' };
const filt = { owner: '', campaign: '', source: '', q: '' };
let mode = (() => { try { return localStorage.getItem('rgc.taskview') || 'board'; } catch { return 'board'; } })();
const PRI = { P0: 0, P1: 1, P2: 2 };

const overdue = (t) => t.status !== 'done' && t.due_date && String(t.due_date).slice(0, 10) < state.asOf;

export default {
  title: 'Execution',
  mount(el) {
    root = el;
    el.innerHTML = `
      <div class="view-head"><div><h1>Execution</h1>
        <p>Tasks and owners for the campaign. A task is overdue when it is not done and its deadline is before the selected date (<span id="refDate"></span>). Tasks are live app data and are not rewound by the date control.</p></div>
        <div class="toolbar">
          <div class="seg" role="group" aria-label="Layout"><button type="button" data-mode="board">Board</button><button type="button" data-mode="table">Table</button></div>
          <button class="btn primary" id="newTask" type="button">New task</button>
        </div></div>
      <div class="toolbar" style="margin-bottom:14px" id="tFilters"></div>
      <div id="tBody"></div>`;
    el.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => { mode = b.dataset.mode; try { localStorage.setItem('rgc.taskview', mode); } catch { /* ignore */ } paint(); });
    el.querySelector('#newTask').onclick = () => taskDialog({});
  },
  async update(signal) {
    root.querySelector('#tBody').classList.add('stale');
    const t = await cget('/api/tasks', {}, signal);
    if (signal.aborted) return;
    tasks = asList(t, 'tasks');
    paintFilters(); paint();
  },
};

function paintFilters() {
  const owners = [...new Set(tasks.map(t => t.owner_name).filter(Boolean))].sort();
  const camps = state.meta?.campaigns || [];
  const box = root.querySelector('#tFilters');
  box.innerHTML = `
    <label class="sr" for="fQ">Search tasks</label><input id="fQ" type="search" placeholder="Search tasks" value="${esc(filt.q)}">
    <label class="sr" for="fO">Owner</label><select id="fO"><option value="">All owners</option>${owners.map(o => `<option ${o === filt.owner ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>
    <label class="sr" for="fC">Campaign</label><select id="fC"><option value="">All campaigns</option>${camps.map(c => `<option value="${esc(c.campaign_id)}" ${c.campaign_id === filt.campaign ? 'selected' : ''}>${esc(c.campaign_name)}</option>`).join('')}</select>
    <label class="sr" for="fS">Source</label><select id="fS"><option value="">Any source</option><option value="manual" ${filt.source === 'manual' ? 'selected' : ''}>Manual</option><option value="copilot" ${filt.source === 'copilot' ? 'selected' : ''}>Copilot</option></select>
    <span class="small muted" id="tSummary"></span>`;
  box.querySelector('#fQ').oninput = (e) => { filt.q = e.target.value; paint(); };
  box.querySelector('#fO').onchange = (e) => { filt.owner = e.target.value; paint(); };
  box.querySelector('#fC').onchange = (e) => { filt.campaign = e.target.value; paint(); };
  box.querySelector('#fS').onchange = (e) => { filt.source = e.target.value; paint(); };
}

function filtered() {
  const q = filt.q.toLowerCase();
  return tasks.filter(t => (!filt.owner || t.owner_name === filt.owner) && (!filt.campaign || t.campaign_id === filt.campaign)
    && (!filt.source || t.source === filt.source) && (!q || `${t.title} ${t.description || ''}`.toLowerCase().includes(q)));
}

function paint() {
  root.querySelector('#refDate').textContent = fmt.date(state.asOf).replace(/<[^>]+>/g, '');
  root.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === mode)));
  const list = filtered();
  const od = list.filter(overdue).length;
  const s = root.querySelector('#tSummary');
  if (s) s.innerHTML = `${list.length} tasks, <span class="${od ? 'od' : ''}">${od} overdue</span>, ${list.filter(t => t.source === 'copilot').length} from copilot`;
  const body = root.querySelector('#tBody');
  body.classList.remove('stale');
  if (!tasks.length) { body.innerHTML = '<div class="empty">No tasks yet. Create one here, or use "Create task from this insight" in Diagnose and decide.</div>'; return; }
  mode === 'table' ? paintTable(body, list) : paintBoard(body, list);
}

function metaLine(t) {
  const due = t.due_date ? String(t.due_date).slice(0, 10) : null;
  const late = overdue(t);
  return `<span class="pri ${esc(t.priority)}">${esc(t.priority || 'P?')}</span>
    <span>${esc(t.owner_name || 'Unassigned')}</span>
    ${due ? `<span class="${late ? 'od' : ''}">${late ? `Overdue ${D.diff(state.asOf, due)}d, ` : 'Due '}${fmt.dshort(due)}</span>` : ''}
    <span class="chip src-${esc(t.source || 'manual')}">${esc(t.source || 'manual')}</span>`;
}

function paintBoard(body, list) {
  body.innerHTML = `<div class="kanban">${TASK_STATUSES.map(([st, label]) => {
    const col = list.filter(t => (t.status || 'todo') === st).sort((a, b) => (PRI[a.priority] ?? 9) - (PRI[b.priority] ?? 9) || String(a.due_date || '9').localeCompare(String(b.due_date || '9')));
    return `<section class="col" data-col="${st}" aria-label="${label}">
      <div class="col-head"><span>${label}</span><span class="c">${col.length}</span></div>
      ${col.map(t => `<article class="card ${overdue(t) ? 'overdue' : ''}" draggable="true" data-id="${t.id}">
        <div class="tt">${esc(t.title)}</div>
        ${t.campaign_id ? `<div class="small muted">${esc(campaignName(t.campaign_id))}${t.linked_insight ? ', from an insight' : ''}</div>` : t.linked_insight ? '<div class="small muted">From an insight</div>' : ''}
        <div class="meta">${metaLine(t)}</div>
        <div class="row"><label class="sr" for="s${t.id}">Status</label><select id="s${t.id}" data-st="${t.id}">${TASK_STATUSES.map(([v, l]) => `<option value="${v}" ${v === st ? 'selected' : ''}>${l}</option>`).join('')}</select>
          <span><button class="btn ghost sm" data-edit="${t.id}" type="button">Edit</button><button class="btn ghost sm danger" data-del="${t.id}" type="button" aria-label="Delete task ${esc(t.title)}">Delete</button></span></div>
      </article>`).join('') || '<div class="small muted" style="padding:6px">Nothing here</div>'}
    </section>`;
  }).join('')}</div>`;
  bindCommon(body);
  body.querySelectorAll('.card').forEach(c => c.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/plain', c.dataset.id); e.dataTransfer.effectAllowed = 'move'; }));
  body.querySelectorAll('.col').forEach(col => {
    col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('drop'); });
    col.addEventListener('dragleave', () => col.classList.remove('drop'));
    col.addEventListener('drop', (e) => { e.preventDefault(); col.classList.remove('drop'); setStatus(+e.dataTransfer.getData('text/plain'), col.dataset.col); });
  });
}

function paintTable(body, list) {
  const rows = sortRows(list.map(t => ({ ...t, _camp: campaignName(t.campaign_id), _pri: PRI[t.priority] ?? 9 })), sort.key, sort.dir);
  body.innerHTML = `<div class="tbl-wrap"><table class="t"><thead><tr>
    ${thSort('title', 'Task', sort)}${thSort('status', 'Status', sort)}${thSort('_pri', 'Priority', sort)}${thSort('owner_name', 'Owner', sort)}${thSort('due_date', 'Deadline', sort)}${thSort('_camp', 'Campaign', sort)}${thSort('source', 'Source', sort)}<th>Insight</th><th></th></tr></thead>
    <tbody>${rows.map(t => `<tr class="${overdue(t) ? 'od-row' : ''}">
      <td class="wrap"><b>${esc(t.title)}</b>${t.description ? `<div class="small muted" style="white-space:pre-line">${esc(String(t.description).slice(0, 160))}</div>` : ''}</td>
      <td><label class="sr" for="ts${t.id}">Status</label><select id="ts${t.id}" data-st="${t.id}">${TASK_STATUSES.map(([v, l]) => `<option value="${v}" ${v === t.status ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
      <td><span class="pri ${esc(t.priority)}">${esc(t.priority)}</span></td><td>${fmt.plain(t.owner_name)}</td>
      <td class="${overdue(t) ? 'od' : ''}">${t.due_date ? fmt.date(t.due_date) : fmt.plain(null)}${overdue(t) ? ' (overdue)' : ''}</td>
      <td>${t.campaign_id ? esc(t._camp) : fmt.plain(null)}</td><td><span class="chip src-${esc(t.source || 'manual')}">${esc(t.source || 'manual')}</span></td>
      <td class="small muted">${t.linked_insight ? esc(t.linked_insight) : ''}</td>
      <td><button class="btn ghost sm" data-edit="${t.id}" type="button">Edit</button><button class="btn ghost sm danger" data-del="${t.id}" type="button">Delete</button></td></tr>`).join('')}</tbody></table></div>`;
  bindSort(body, sort, paint);
  bindCommon(body);
}

function bindCommon(body) {
  body.querySelectorAll('[data-st]').forEach(s => s.onchange = () => setStatus(+s.dataset.st, s.value));
  body.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => taskDialog(tasks.find(t => t.id === +b.dataset.edit)));
  body.querySelectorAll('[data-del]').forEach(b => b.onclick = async () => {
    const t = tasks.find(x => x.id === +b.dataset.del);
    if (!await confirmDialog({ title: 'Delete this task?', body: `"${esc(t.title)}" will be removed. The deletion is recorded in the audit log.`, confirm: 'Delete task', danger: true })) return;
    try { await api.del(`/api/tasks/${t.id}`); toast('Task deleted'); dataChanged('tasks'); } catch (e) { errToast(e, 'Could not delete task'); }
  });
}

async function setStatus(id, status) {
  const t = tasks.find(x => x.id === id);
  if (!t || t.status === status) return;
  const prev = t.status; t.status = status; paint();   // optimistic
  try { await api.patch(`/api/tasks/${id}`, { status }); toast(`Moved to ${TASK_STATUSES.find(s => s[0] === status)[1]}`); dataChanged('tasks'); }
  catch (e) { t.status = prev; paint(); errToast(e, 'Could not update task'); }
}
