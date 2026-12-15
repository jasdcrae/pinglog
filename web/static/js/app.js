/* pinglog — shared helpers.
   Loaded with defer on every page (before per-tab scripts).
   Exposes globals on window: api, getRange, setRange, escapeHtml,
   fmtTime, fmtDate, fmtRelative, fmtDuration, fmtMs, fmtPct,
   showToast, kindChip, blameChip, statusChip. */
(function () {
  'use strict';

  // ---------- Chart.js defaults (only if loaded) ----------
  if (typeof window.Chart !== 'undefined') {
    const C = window.Chart;
    C.defaults.color = '#8b95a4';
    C.defaults.font.family =
      '-apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", sans-serif';
    C.defaults.font.size = 11;
    C.defaults.borderColor = '#1c2128';
    C.defaults.plugins = C.defaults.plugins || {};
    C.defaults.plugins.legend = C.defaults.plugins.legend || {};
    C.defaults.plugins.legend.labels = C.defaults.plugins.legend.labels || {};
    C.defaults.plugins.legend.labels.color = '#8b95a4';
    C.defaults.plugins.tooltip = C.defaults.plugins.tooltip || {};
    C.defaults.plugins.tooltip.backgroundColor = '#0a0c10';
    C.defaults.plugins.tooltip.borderColor = '#2a313c';
    C.defaults.plugins.tooltip.borderWidth = 1;
    C.defaults.plugins.tooltip.titleColor = '#e6e8eb';
    C.defaults.plugins.tooltip.bodyColor = '#e6e8eb';
    C.defaults.plugins.tooltip.padding = 10;
    C.defaults.plugins.tooltip.cornerRadius = 6;
    C.defaults.plugins.tooltip.titleFont = { weight: '600', size: 11 };
    C.defaults.plugins.tooltip.bodyFont = { size: 11 };
  }

  // ---------- safe HTML helper ----------
  const ENTITY_MAP = {
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  };
  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, (c) => ENTITY_MAP[c]);
  }
  window.escapeHtml = escapeHtml;

  // ---------- toast ----------
  function showToast(msg, severity) {
    const el = document.getElementById('toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('severity-bad', 'severity-warn', 'severity-ok');
    if (severity) el.classList.add('severity-' + severity);
    el.classList.add('visible');
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove('visible'), 4500);
  }
  window.showToast = showToast;

  // ---------- fetch wrapper ----------
  async function api(path, opts) {
    try {
      const res = await fetch(path, opts);
      if (!res.ok) {
        let detail = res.statusText;
        try {
          const j = await res.json();
          if (j && j.error) detail = j.error;
        } catch (_) { /* not json */ }
        const err = new Error('HTTP ' + res.status + ': ' + detail);
        err.status = res.status;
        throw err;
      }
      const ct = res.headers.get('content-type') || '';
      if (ct.includes('application/json')) return await res.json();
      return await res.text();
    } catch (e) {
      console.error('api error', path, e);
      showToast('Request failed: ' + (e.message || 'network error'), 'bad');
      throw e;
    }
  }
  window.api = api;

  // ---------- range picker ----------
  const RANGE_KEY = 'pinglog.range';
  const FROM_KEY = 'pinglog.from';
  const TO_KEY = 'pinglog.to';

  function getRange() {
    const kind = localStorage.getItem(RANGE_KEY) || 'day';
    const from = Number(localStorage.getItem(FROM_KEY) || 0) || null;
    const to = Number(localStorage.getItem(TO_KEY) || 0) || null;
    return { kind, from, to };
  }
  window.getRange = getRange;

  function setRange(kind, from, to) {
    localStorage.setItem(RANGE_KEY, kind);
    if (kind === 'custom' && from && to) {
      localStorage.setItem(FROM_KEY, String(from));
      localStorage.setItem(TO_KEY, String(to));
    } else {
      localStorage.removeItem(FROM_KEY);
      localStorage.removeItem(TO_KEY);
    }
    window.dispatchEvent(new CustomEvent('rangeChanged', {
      detail: getRange(),
    }));
    renderRangePicker();
  }
  window.setRange = setRange;

  // build a querystring fragment from current range
  function rangeQuery() {
    const r = getRange();
    if (r.kind === 'custom' && r.from && r.to) {
      return `range=custom&from=${r.from}&to=${r.to}`;
    }
    return `range=${encodeURIComponent(r.kind)}`;
  }
  window.rangeQuery = rangeQuery;

  function renderRangePicker() {
    const host = document.getElementById('rangePicker');
    if (!host) return;
    const cur = getRange();
    host.querySelectorAll('button[data-range]').forEach((b) => {
      b.classList.toggle('active', b.dataset.range === cur.kind);
    });
    const custom = document.getElementById('rangeCustom');
    if (custom) custom.classList.toggle('visible', cur.kind === 'custom');
    if (cur.kind === 'custom' && cur.from && cur.to) {
      const f = document.getElementById('rangeFrom');
      const t = document.getElementById('rangeTo');
      if (f) f.value = toIsoDate(cur.from * 1000);
      if (t) t.value = toIsoDate(cur.to * 1000);
    }
  }
  function toIsoDate(ms) {
    const d = new Date(ms);
    return d.toISOString().slice(0, 10);
  }

  function initRangePicker() {
    const host = document.getElementById('rangePicker');
    if (!host) return;
    host.querySelectorAll('button[data-range]').forEach((b) => {
      b.addEventListener('click', () => {
        const kind = b.dataset.range;
        if (kind === 'custom') {
          const cur = getRange();
          // if no custom dates yet, prefill last 24h
          const now = Math.floor(Date.now() / 1000);
          const from = cur.from || (now - 86400);
          const to = cur.to || now;
          setRange('custom', from, to);
        } else {
          setRange(kind);
        }
      });
    });
    const apply = document.getElementById('rangeApply');
    if (apply) {
      apply.addEventListener('click', () => {
        const f = document.getElementById('rangeFrom');
        const t = document.getElementById('rangeTo');
        if (!f || !t || !f.value || !t.value) return;
        const fromTs = Math.floor(new Date(f.value + 'T00:00:00').getTime() / 1000);
        const toTs = Math.floor(new Date(t.value + 'T23:59:59').getTime() / 1000);
        if (toTs <= fromTs) {
          showToast('End date must be after start date', 'warn');
          return;
        }
        setRange('custom', fromTs, toTs);
      });
    }
    renderRangePicker();
  }

  // ---------- time formatting ----------
  const TZ = document.documentElement.dataset.timezone || 'UTC';

  const fmtTimeShort = new Intl.DateTimeFormat('en-GB', {
    timeZone: TZ, hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
  const fmtDateTime = new Intl.DateTimeFormat('en-GB', {
    timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
  const fmtDateOnly = new Intl.DateTimeFormat('en-GB', {
    timeZone: TZ, year: 'numeric', month: 'short', day: '2-digit',
  });

  function fmtTime(ts) {
    if (!ts) return '—';
    return fmtTimeShort.format(new Date(ts * 1000));
  }
  function fmtDate(ts) {
    if (!ts) return '—';
    return fmtDateTime.format(new Date(ts * 1000)).replace(',', '');
  }
  function fmtDateShort(ts) {
    if (!ts) return '—';
    return fmtDateOnly.format(new Date(ts * 1000));
  }
  function fmtRelative(ts) {
    if (!ts) return '—';
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (diff < 5) return 'just now';
    if (diff < 60) return diff + 's ago';
    if (diff < 3600) return Math.floor(diff / 60) + 'm ago';
    if (diff < 86400) return Math.floor(diff / 3600) + 'h ago';
    return Math.floor(diff / 86400) + 'd ago';
  }
  function fmtDuration(s) {
    if (s == null) return '—';
    s = Math.floor(s);
    if (s < 60) return s + 's';
    if (s < 3600) {
      const m = Math.floor(s / 60), r = s % 60;
      return r ? `${m}m ${r}s` : `${m}m`;
    }
    if (s < 86400) {
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
      return m ? `${h}h ${m}m` : `${h}h`;
    }
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
    return h ? `${d}d ${h}h` : `${d}d`;
  }
  function fmtMs(v) {
    if (v == null || Number.isNaN(v)) return '—';
    if (v < 10)   return v.toFixed(1) + ' ms';
    if (v < 1000) return Math.round(v) + ' ms';
    return (v / 1000).toFixed(2) + ' s';
  }
  function fmtPct(v, digits) {
    if (v == null || Number.isNaN(v)) return '—';
    return Number(v).toFixed(digits == null ? 2 : digits) + '%';
  }

  window.fmtTime = fmtTime;
  window.fmtDate = fmtDate;
  window.fmtDateShort = fmtDateShort;
  window.fmtRelative = fmtRelative;
  window.fmtDuration = fmtDuration;
  window.fmtMs = fmtMs;
  window.fmtPct = fmtPct;

  // ---------- chip helpers ----------
  function kindChip(kind) {
    if (!kind) return '<span class="chip">—</span>';
    return `<span class="chip kind-${escapeHtml(kind)}"><span class="dot"></span>${escapeHtml(kind)}</span>`;
  }
  function blameChip(blame) {
    if (!blame) return '<span class="chip">—</span>';
    return `<span class="chip blame-${escapeHtml(blame)}"><span class="dot"></span>${escapeHtml(blame)}</span>`;
  }
  function statusChip(status) {
    if (!status) return '<span class="chip">—</span>';
    return `<span class="chip status-${escapeHtml(status)}"><span class="dot"></span>${escapeHtml(status)}</span>`;
  }
  function probeChip(t) {
    if (!t) return '';
    return `<span class="chip probe">${escapeHtml(t)}</span>`;
  }
  window.kindChip = kindChip;
  window.blameChip = blameChip;
  window.statusChip = statusChip;
  window.probeChip = probeChip;

  // ---------- color helpers ----------
  window.PINGLOG_COLORS = {
    kind: {
      FULL_OUTAGE: '#f06b6b',
      TCP_OUTAGE: '#f43f5e',
      DEGRADED: '#f4b942',
      INTERMITTENT: '#f08c4a',
      DNS_ONLY: '#b46df0',
      ICMP_ONLY: '#4ad8e8',
      PARTIAL: '#e84a9c',
    },
    blame: {
      LAN: '#5b6573',
      ISP_LAST_MILE: '#f06b6b',
      ISP_BACKBONE: '#d04a4a',
      UPSTREAM: '#b46df0',
      INCONCLUSIVE: '#8b95a4',
    },
    target: ['#4a8df0', '#4ade80', '#f4b942', '#b46df0', '#4ad8e8', '#e84a9c', '#f08c4a', '#f06b6b'],
  };

  // ---------- init on load ----------
  function ready(fn) {
    if (document.readyState !== 'loading') fn();
    else document.addEventListener('DOMContentLoaded', fn);
  }
  ready(initRangePicker);

  // expose a small "ready" helper for per-page scripts
  window.pinglogReady = ready;
})();

async function monitorStatus() {
  const box = document.getElementById('monitorStatus');
  try {
    const data = await (await fetch('/api/monitor')).json();
    box.textContent = !data.healthy ? 'Waiting for fresh measurements. Check the collector if this persists.' :
      (data.icmp ? '' : 'ICMP disabled. Ping targets are inactive. ') +
      (data.unverified.length ? 'Excluded until first success: ' + data.unverified.join(', ') : '');
  } catch {
    box.textContent = 'Dashboard connection lost. Refresh to reconnect.';
  }
  box.hidden = !box.textContent;
}
monitorStatus();
setInterval(monitorStatus,30000);

const namesByAddress = JSON.parse(document.body.dataset.names || '{}');
window.targetLabel = function (target) {
  const name = namesByAddress[target.split(':')[0]];
  return name ? name + ' · ' + target : target;
};
