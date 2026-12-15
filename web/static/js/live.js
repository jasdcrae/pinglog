/* live.js — per-target current status grid. Auto-refresh every 5s. */
(function () {
  'use strict';

  const REFRESH_MS = 5000;
  let timer = null;
  let firstRender = true;

  async function load() {
    let data;
    try {
      data = await api('/api/live');
    } catch (e) {
      return;
    }
    render(data);
  }

  function render(data) {
    const grid = document.getElementById('liveGrid');
    const targets = data.targets || [];
    if (targets.length === 0) {
      firstRender = true;
      grid.innerHTML = '<div class="empty">Waiting for active measurements.</div>';
      return;
    }
    if (firstRender) grid.innerHTML = '';
    firstRender = false;

    // build/update cards by stable key
    const seen = new Set();
    for (const t of targets) {
      const key = `${t.probe_type}:${t.target}`;
      seen.add(key);
      let card = grid.querySelector(`[data-key="${cssEscape(key)}"]`);
      if (!card) {
        card = document.createElement('div');
        card.className = 'live-card';
        card.dataset.key = key;
        grid.appendChild(card);
      }
      updateCard(card, t);
    }
    // remove cards for targets no longer present
    grid.querySelectorAll('.live-card').forEach((c) => {
      if (!seen.has(c.dataset.key)) c.remove();
    });
  }

  function cssEscape(s) {
    // for use inside an attribute selector value
    return s.replace(/(["\\])/g, '\\$1');
  }

  function updateCard(card, t) {
    const status = t.last_status || '—';
    const lat = t.last_avg_ms;
    const loss = t.last_loss_pct;

    card.innerHTML = `
      <div class="live-card-head">
        <div class="live-card-target">${escapeHtml(t.name || t.target)}
          <span class="device-address">${escapeHtml(t.role)}${t.name ? ' · ' + escapeHtml(t.target) : ''}</span>
        </div>
        ${probeChip(t.probe_type)}
      </div>
      <div>
        <span class="status-pill ${escapeHtml(status)}"><span class="dot"></span>${escapeHtml(status)}</span>
      </div>
      <div class="live-card-body">
        <div class="live-card-latency">${lat == null ? '—' : fmtMs(lat)}</div>
        <div class="live-card-loss">${loss == null ? '' : fmtPct(loss, 1) + ' loss'}</div>
      </div>
      <svg class="sparkline" viewBox="0 0 200 36" preserveAspectRatio="none" aria-hidden="true"></svg>
      <div class="live-card-foot">
        <span>last 10 min</span>
        <span class="mono">${fmtRelative(t.last_ts)}</span>
      </div>
    `;
    drawSparkline(card.querySelector('.sparkline'), t.recent || [], status);
  }

  function drawSparkline(svg, recent, currentStatus) {
    if (!svg || !recent.length) return;
    const W = 200, H = 36;
    // y: log-ish scaled by min/max
    const vals = recent.map((s) => s.avg_ms == null ? null : Math.max(1, s.avg_ms));
    const finiteVals = vals.filter((v) => v != null);
    if (finiteVals.length < 2) return;
    const minV = Math.min(...finiteVals);
    const maxV = Math.max(...finiteVals);
    const logMin = Math.log10(Math.max(1, minV));
    const logMax = Math.log10(Math.max(2, maxV));
    const range = (logMax - logMin) || 1;

    const n = recent.length;
    const pts = [];
    for (let i = 0; i < n; i++) {
      const v = vals[i];
      const x = (i / (n - 1)) * W;
      if (v == null) { pts.push(null); continue; }
      const y = H - ((Math.log10(v) - logMin) / range) * (H - 4) - 2;
      pts.push({ x, y, status: recent[i].status });
    }

    // build path, split at nulls
    let d = '';
    let prev = false;
    for (const p of pts) {
      if (p == null) { prev = false; continue; }
      d += prev ? ` L${p.x.toFixed(1)} ${p.y.toFixed(1)}` : `M${p.x.toFixed(1)} ${p.y.toFixed(1)}`;
      prev = true;
    }

    const color = currentStatus === 'FAIL' ? '#f06b6b'
                : currentStatus === 'SLOW' ? '#f4b942'
                : '#4ade80';
    svg.innerHTML = `
      <path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" />
      ${pts.filter(p => p && p.status === 'FAIL').map(p => `<circle cx="${p.x.toFixed(1)}" cy="${H - 2}" r="1.6" fill="#f06b6b" />`).join('')}
    `;
  }

  function start() {
    load();
    if (timer) clearInterval(timer);
    timer = setInterval(load, REFRESH_MS);
  }
  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop();
    else start();
  });

  pinglogReady(start);
})();
