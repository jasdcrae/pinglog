/* logs.js — raw event stream. */
(function () {
  'use strict';

  const LIMIT = 200;

  async function load() {
    const kind = document.getElementById('logKind').value;
    let q = `${rangeQuery()}&limit=${LIMIT}`;
    if (kind) q += `&kind=${encodeURIComponent(kind)}`;
    let data;
    try {
      data = await api(`/api/logs?${q}`);
    } catch (e) {
      return;
    }
    render(data);
  }

  function render(d) {
    const host = document.getElementById('logList');
    const events = d.events || [];
    document.getElementById('logCount').textContent =
      events.length === 0
        ? '0 events'
        : events.length === LIMIT
          ? `${events.length} events (capped)`
          : `${events.length} events`;

    if (events.length === 0) {
      host.innerHTML = '<div class="empty">No events in range.</div>';
      return;
    }

    host.innerHTML = events
      .map((e) => {
        const detailStr = e.detail == null ? '' : prettyJson(e.detail);
        const target = e.target ? escapeHtml(targetLabel(e.target)) : '<span class="muted">—</span>';
        return `
        <div class="log-row">
          <span class="log-ts">${escapeHtml(fmtDate(e.ts))}</span>
          <span>${kindChip(e.kind)}</span>
          <span class="log-target">${target}</span>
          <span class="log-detail">${escapeHtml(detailStr)}</span>
        </div>`;
      })
      .join('');
  }

  function prettyJson(obj) {
    try {
      return JSON.stringify(obj);
    } catch (_) {
      return String(obj);
    }
  }

  pinglogReady(() => {
    load();
    document.getElementById('logKind').addEventListener('change', load);
    window.addEventListener('rangeChanged', load);
  });
})();

for (const o of el('logKind').options) if (o.value) o.textContent = human(o.value);
