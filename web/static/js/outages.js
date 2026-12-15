/* outages.js — filterable outage table. Client-side multi-select chips. */
(function () {
  'use strict';

  const KINDS = ['FULL_OUTAGE', 'TCP_OUTAGE', 'DEGRADED', 'INTERMITTENT', 'DNS_ONLY', 'ICMP_ONLY', 'PARTIAL'];
  const BLAMES = ['LAN', 'ISP_LAST_MILE', 'ISP_BACKBONE', 'UPSTREAM', 'INCONCLUSIVE'];

  // Sub-30s "outages" are almost always single-sample noise (one missed
  // ping, the classifier opens + closes a window within a single cycle).
  // The user's real targets are minutes-to-hours-long events. Hide short
  // events by default; the toggle reveals them for debugging.
  const SHORT_OUTAGE_THRESHOLD_S = 30;
  const SHORT_TOGGLE_KEY = 'pinglog.showShort';

  const state = {
    rows: [],
    kindFilter: new Set(),
    blameFilter: new Set(),
    showShort: localStorage.getItem(SHORT_TOGGLE_KEY) === '1',
  };

  function buildChips() {
    const k = document.getElementById('filterKind');
    k.innerHTML = KINDS.map(
      (x) =>
        `<button type="button" aria-pressed="false" class="filter-chip kind-${x}" data-kind="${x}"><span class="dot"></span>${human(x)}</button>`,
    ).join('');
    k.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () => {
        const v = b.dataset.kind;
        if (state.kindFilter.has(v)) state.kindFilter.delete(v);
        else state.kindFilter.add(v);
        b.setAttribute('aria-pressed', state.kindFilter.has(v));
        render();
      });
    });

    const bl = document.getElementById('filterBlame');
    bl.innerHTML = BLAMES.map(
      (x) =>
        `<button type="button" aria-pressed="false" class="filter-chip blame-${x}" data-blame="${x}"><span class="dot"></span>${human(x)}</button>`,
    ).join('');
    bl.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () => {
        const v = b.dataset.blame;
        if (state.blameFilter.has(v)) state.blameFilter.delete(v);
        else state.blameFilter.add(v);
        b.setAttribute('aria-pressed', state.blameFilter.has(v));
        render();
      });
    });

    const sh = document.getElementById('showShortToggle');
    if (sh) {
      sh.checked = state.showShort;
      sh.addEventListener('change', () => {
        state.showShort = sh.checked;
        localStorage.setItem(SHORT_TOGGLE_KEY, sh.checked ? '1' : '0');
        render();
      });
    }
  }

  async function load() {
    let data;
    try {
      data = await api(`/api/outages?${rangeQuery()}`);
    } catch (e) {
      return;
    }
    state.rows = data.outages || [];
    render();
  }

  function render() {
    const body = document.getElementById('outageBody');
    const filtered = state.rows.filter((o) => {
      if (!state.showShort && o.duration_s != null && o.duration_s < SHORT_OUTAGE_THRESHOLD_S) return false;
      if (state.kindFilter.size && !state.kindFilter.has(o.kind)) return false;
      if (state.blameFilter.size && o.blame && !state.blameFilter.has(o.blame)) return false;
      if (state.blameFilter.size && !o.blame) return false;
      return true;
    });

    const hiddenShort = !state.showShort
      ? state.rows.filter((o) => o.duration_s != null && o.duration_s < SHORT_OUTAGE_THRESHOLD_S).length
      : 0;

    const counter = document.getElementById('outageCount');
    if (state.rows.length === 0) {
      counter.textContent = 'No outages';
    } else if (hiddenShort > 0) {
      counter.textContent = `${filtered.length} of ${state.rows.length} (${hiddenShort} short hidden)`;
    } else {
      counter.textContent = `${filtered.length} of ${state.rows.length}`;
    }

    if (filtered.length === 0) {
      body.innerHTML = `<tr><td colspan="7" class="empty">No outages match filters</td></tr>`;
      return;
    }

    body.innerHTML = filtered
      .map((o) => {
        const recoveryClass = o.recovery_duration_s && o.recovery_duration_s > 300 ? 'warn' : '';
        const recoveryTxt = o.recovery_duration_s == null ? '—' : fmtDuration(o.recovery_duration_s);
        return `
      <tr class="clickable" data-id="${o.id}">
        <td class="mono"><a href="/outages/${o.id}">${fmtDate(o.start_ts)}</a></td>
        <td class="mono">${o.end_ts ? fmtDate(o.end_ts) : '<span class="muted">ongoing</span>'}</td>
        <td class="num mono">${fmtDuration(o.duration_s)}</td>
        <td>${kindChip(o.kind)}</td>
        <td>${blameChip(o.blame)}</td>
        <td class="num mono">${o.max_latency_ms == null ? '—' : fmtMs(o.max_latency_ms)}</td>
        <td class="${recoveryClass} mono">${recoveryTxt}</td>
      </tr>`;
      })
      .join('');

    body.querySelectorAll('tr.clickable').forEach((tr) => {
      tr.addEventListener('click', (e) => {
        if (e.target.closest('a')) return;
        window.location.href = `/outages/${tr.dataset.id}`;
      });
    });
  }

  pinglogReady(() => {
    buildChips();
    load();
    window.addEventListener('rangeChanged', load);
  });
})();
