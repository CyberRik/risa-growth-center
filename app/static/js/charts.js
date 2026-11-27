// Chart.js glue: theme-aware defaults and in-place updates (no re-create on every scrub).
import { cssVar } from './ui.js';

const charts = new WeakMap();

export function themeDefaults() {
  const C = window.Chart; if (!C) return;
  C.defaults.font.family = 'Archivo, system-ui, sans-serif';
  C.defaults.font.size = 12;
  C.defaults.color = cssVar('--muted');
  C.defaults.borderColor = cssVar('--chart-grid');
  C.defaults.animation = false;
  C.defaults.maintainAspectRatio = false;
  C.defaults.plugins.legend.labels.boxWidth = 12;
  C.defaults.plugins.legend.labels.boxHeight = 2;
  C.defaults.plugins.tooltip.backgroundColor = cssVar('--ink');
  C.defaults.plugins.tooltip.titleColor = cssVar('--surface');
  C.defaults.plugins.tooltip.bodyColor = cssVar('--surface');
  C.defaults.plugins.tooltip.cornerRadius = 3;
  C.defaults.plugins.tooltip.displayColors = true;
}

/** Create or update a chart on a canvas. buildConfig() is called each time; data/options are swapped in place. */
export function chartOn(canvas, buildConfig) {
  if (!window.Chart || !canvas) return null;
  themeDefaults();
  const cfg = buildConfig();
  let ch = charts.get(canvas);
  if (ch && ch.config.type === cfg.type) {
    ch.data = cfg.data;
    ch.options = cfg.options || {};
    ch.update('none');
    return ch;
  }
  if (ch) ch.destroy();
  ch = new window.Chart(canvas, cfg);
  charts.set(canvas, ch);
  return ch;
}

export const col = (n) => cssVar(n);
export const dateTick = (labels) => (v, i) => {
  const s = labels[i]; if (!s) return '';
  const d = new Date(s + 'T00:00:00');
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
};
