// App state: as-of date, meta, a tiny event bus and a per-as_of request cache.
import { api } from './api.js';

const listeners = {};
export const bus = {
  on(ev, fn) { (listeners[ev] ||= new Set()).add(fn); return () => listeners[ev].delete(fn); },
  emit(ev, data) { (listeners[ev] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } }); },
};

export const state = {
  meta: null,
  asOf: null,
  minDate: null,
  maxDate: null,
  version: 0,          // bumps after every write so caches invalidate
  attribution: (() => { try { return localStorage.getItem('rgc.attr') || 'registration'; } catch { return 'registration'; } })(),
};

const cache = new Map();
/** Cached GET. Keys include the data version, so any write invalidates everything. */
export function cget(path, params = {}, signal) {
  const key = state.version + '|' + path + '|' + JSON.stringify(params);
  if (cache.has(key)) return cache.get(key);
  const p = api.get(path, params, signal).catch(e => { cache.delete(key); throw e; });
  cache.set(key, p);
  if (cache.size > 400) cache.delete(cache.keys().next().value);
  return p;
}

/** Call after any successful write: drops caches and tells every view to refresh. */
export function dataChanged(what = 'data') {
  state.version++;
  cache.clear();
  bus.emit('data', what);
}

export function setAsOf(d, { silent = false } = {}) {
  if (!d) return;
  if (state.minDate && d < state.minDate) d = state.minDate;
  if (state.maxDate && d > state.maxDate) d = state.maxDate;
  if (d === state.asOf) return;
  state.asOf = d;
  try { const u = new URL(location.href); u.searchParams.set('as_of', d); history.replaceState(null, '', u); } catch { /* ignore */ }
  if (!silent) bus.emit('asof', d);
}

export function setAttribution(a) {
  state.attribution = a;
  try { localStorage.setItem('rgc.attr', a); } catch { /* ignore */ }
  bus.emit('attribution', a);
}

export const campaignName = (id) => {
  if (!id) return '';
  const c = (state.meta?.campaigns || []).find(c => c.campaign_id === id);
  return c ? c.campaign_name : id;
};
