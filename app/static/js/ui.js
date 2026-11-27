// Shared UI helpers: escaping, number formats, toasts, dialogs, sortable tables.

export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const nf0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 });
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const NA = '<span class="null" title="Not computable: denominator is zero or data missing">n/a</span>';

export const fmt = {
  int: (v) => isNum(v) ? nf0.format(v) : NA,
  dec: (v) => isNum(v) ? nf1.format(v) : NA,
  inr: (v) => isNum(v) ? (v < 0 ? '-' : '') + 'Rs ' + nf0.format(Math.abs(v)) : NA,
  inrShort: (v) => {
    if (!isNum(v)) return NA;
    const a = Math.abs(v), s = v < 0 ? '-' : '';
    if (a >= 1e7) return `${s}Rs ${nf1.format(a / 1e7)} Cr`;
    if (a >= 1e5) return `${s}Rs ${nf1.format(a / 1e5)} L`;
    if (a >= 1e3) return `${s}Rs ${nf1.format(a / 1e3)}k`;
    return `${s}Rs ${nf0.format(a)}`;
  },
  /** ratio 0..1 -> "12.3%" */
  pct: (v, d = 1) => isNum(v) ? (v * 100).toFixed(d) + '%' : NA,
  /** already-percent value -> "12.3%" */
  pctv: (v, d = 1) => isNum(v) ? Number(v).toFixed(d) + '%' : NA,
  signedPct: (v) => isNum(v) ? (v > 0 ? '+' : '') + (v * 100).toFixed(1) + '%' : NA,
  plain: (v) => (v === null || v === undefined || v === '') ? NA : esc(v),
  date: (s) => {
    if (!s) return NA;
    const d = new Date(String(s).slice(0, 10) + 'T00:00:00');
    if (isNaN(d)) return esc(s);
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  },
  dshort: (s) => {
    const d = new Date(String(s).slice(0, 10) + 'T00:00:00');
    return isNaN(d) ? esc(s) : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  },
  ts: (s) => {
    if (!s) return NA;
    const d = new Date(s);
    if (isNaN(d)) return esc(s);
    return d.toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  },
};
export { isNum };

/* date math on YYYY-MM-DD strings (UTC-safe) */
export const D = {
  toN: (s) => Math.round(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) / 864e5),
  fromN: (n) => new Date(n * 864e5).toISOString().slice(0, 10),
  add: (s, k) => D.fromN(D.toN(s) + k),
  diff: (a, b) => D.toN(a) - D.toN(b),
};

/* toasts */
export function toast(msg, kind = '') {
  const box = document.getElementById('toasts');
  const t = document.createElement('div');
  t.className = 'toast ' + kind;
  t.textContent = msg;
  box.appendChild(t);
  setTimeout(() => t.remove(), kind === 'err' ? 6000 : 3200);
}
export function errToast(e, what = 'Request failed') {
  console.error(e);
  toast(`${what}: ${e && (e.detail || e.message) || e}`, 'err');
}

/* dialogs */
const dlg = () => document.getElementById('dlg');

export function confirmDialog({ title, body, confirm = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    const d = dlg();
    d.innerHTML = `<form method="dialog" class="dlg-body">
      <h2>${esc(title)}</h2><p class="lead">${body}</p>
      <div class="form-actions"><button class="btn ghost" value="no">Cancel</button>
      <button class="btn ${danger ? 'danger solid' : 'primary'}" value="yes" autofocus>${esc(confirm)}</button></div></form>`;
    d.onclose = () => resolve(d.returnValue === 'yes');
    d.returnValue = '';
    d.showModal();
  });
}

/**
 * Form dialog. fields: [{name, label, type:'text'|'number'|'date'|'select'|'textarea', options:[[v,l]], value, required, hint, full}]
 * onSubmit(values) may throw; the error is shown inline and the dialog stays open.
 */
export function formDialog({ title, lead = '', fields, submit = 'Save', onSubmit }) {
  return new Promise((resolve) => {
    const d = dlg();
    const fh = fields.map(f => {
      const id = 'f_' + f.name;
      const req = f.required ? 'required' : '';
      let input;
      if (f.type === 'select') {
        input = `<select id="${id}" name="${f.name}" ${req}>${f.options.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(f.value ?? '') ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
      } else if (f.type === 'textarea') {
        input = `<textarea id="${id}" name="${f.name}" rows="3" ${req}>${esc(f.value ?? '')}</textarea>`;
      } else {
        input = `<input id="${id}" name="${f.name}" type="${f.type || 'text'}" value="${esc(f.value ?? '')}" ${f.step ? `step="${f.step}"` : ''} ${f.min !== undefined ? `min="${f.min}"` : ''} ${req}>`;
      }
      return `<label class="f ${f.full ? 'full' : ''}" for="${id}">${esc(f.label)}${f.hint ? ` <span class="h">${esc(f.hint)}</span>` : ''}${input}</label>`;
    }).join('');
    d.innerHTML = `<form class="dlg-body" novalidate>
      <h2>${esc(title)}</h2>${lead ? `<p class="lead">${lead}</p>` : '<div style="height:12px"></div>'}
      <div class="form">${fh}</div>
      <div class="err-box" hidden style="margin-top:12px"></div>
      <div class="form-actions"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary" type="submit">${esc(submit)}</button></div></form>`;
    const form = d.querySelector('form');
    const errBox = d.querySelector('.err-box');
    let result = null;
    d.querySelector('[data-x]').onclick = () => d.close();
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      if (!form.reportValidity()) return;
      const vals = {};
      for (const f of fields) {
        let v = form.elements[f.name].value;
        if (f.type === 'number') v = v === '' ? null : Number(v);
        else if (v === '' && !f.keepEmpty) v = null;
        vals[f.name] = v;
      }
      const btn = form.querySelector('button[type=submit]');
      btn.disabled = true;
      try { result = await onSubmit(vals); d.close(); }
      catch (e) { errBox.hidden = false; errBox.textContent = e.detail || e.message || String(e); }
      finally { btn.disabled = false; }
    };
    d.onclose = () => resolve(result);
    d.showModal();
    const first = form.querySelector('input,select,textarea');
    if (first) first.focus();
  });
}

/* sortable table state helper */
export function sortRows(rows, key, dir) {
  if (!key) return rows;
  const m = dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    const xn = x === null || x === undefined, yn = y === null || y === undefined;
    if (xn && yn) return 0; if (xn) return 1; if (yn) return -1;   // nulls last
    if (typeof x === 'number' && typeof y === 'number') return (x - y) * m;
    return String(x).localeCompare(String(y)) * m;
  });
}
export function thSort(key, label, state, cls = '') {
  const s = state.key === key ? (state.dir === 'asc' ? 'ascending' : 'descending') : 'none';
  return `<th class="${cls}" aria-sort="${s}"><button class="sort" data-sort="${key}">${label}</button></th>`;
}
export function bindSort(root, state, rerender) {
  root.querySelectorAll('button.sort').forEach(b => b.addEventListener('click', () => {
    const k = b.dataset.sort;
    if (state.key === k) state.dir = state.dir === 'asc' ? 'desc' : 'asc';
    else { state.key = k; state.dir = 'desc'; }
    rerender();
  }));
}

/* css var reader for charts */
export const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
