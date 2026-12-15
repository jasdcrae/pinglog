/* diagnostics.js — histogram, path compare, uptime ladder. */
(function () {
  'use strict';

  const PATH_REFRESH_MS = 30000;
  let histChart = null;
  let pathTimer = null;

  const BUCKET_LABELS = [
    '0-10',
    '10-20',
    '20-50',
    '50-100',
    '100-250',
    '250-500',
    '500-1000',
    '1000-2500',
    '2500+',
  ];
  // bucket color escalates with latency
  const BUCKET_COLORS = [
    '#147cf6',
    '#499fff',
    '#52b8de',
    '#17b787',
    '#f4b942',
    '#f08c4a',
    '#f06b6b',
    '#d04a4a',
    '#b03030',
  ];

  async function loadTargets() {
    // /api/live is the cheapest source of "current targets" — read once.
    try {
      const live = await api('/api/live');
      const list = (live.targets || []).map((t) => ({
        target: t.target,
        probe_type: t.probe_type,
      }));
      populateTargetSelectors(list);
      return list;
    } catch (e) {
      return [];
    }
  }

  function populateTargetSelectors(list) {
    const histT = document.getElementById('histTarget');
    const pathT = document.getElementById('pathTarget');

    const proto = el('histProto');
    for (const o of proto.options) {
      o.disabled = !list.some((t) => t.probe_type === o.value);
      o.textContent = o.value.toUpperCase();
    }
    if (proto.selectedOptions[0]?.disabled) proto.value = list[0]?.probe_type || '';
    function populate() {
      const old = histT.value;
      histT.replaceChildren(
        ...list
          .filter((t) => t.probe_type === proto.value)
          .map((t) => new Option(targetLabel(t.target), t.target)),
      );
      if ([...histT.options].some((o) => o.value === old)) histT.value = old;
    }
    proto.addEventListener('change', populate);
    populate();
    pathT.replaceChildren(
      ...list.filter((t) => t.probe_type === 'icmp').map((t) => new Option(targetLabel(t.target), t.target)),
    );
  }

  async function loadHistogram() {
    const target = document.getElementById('histTarget').value;
    const probe = document.getElementById('histProto').value;
    if (!target) return;
    let data;
    try {
      data = await api(
        `/api/diagnostics/histogram?target=${encodeURIComponent(target)}&probe_type=${encodeURIComponent(probe)}&${rangeQuery()}`,
      );
    } catch (e) {
      return;
    }
    renderHistogram(data);
  }

  function renderHistogram(d) {
    const buckets = d.buckets || [];
    const counts = BUCKET_LABELS.map((_, i) => {
      const b = buckets[i];
      return b ? b.count : 0;
    });
    const ctx = document.getElementById('histChart');
    if (histChart) histChart.destroy();
    histChart = new Chart(ctx, {
      type: 'bar',
      data: {
        labels: BUCKET_LABELS,
        datasets: [
          {
            label: `${targetLabel(d.target || '')} (${d.probe_type || ''})`,
            data: counts,
            backgroundColor: BUCKET_COLORS,
            borderColor: BUCKET_COLORS,
            borderWidth: 0,
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: {
            grid: { display: false },
            ticks: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
            },
            title: {
              display: true,
              text: 'latency bucket (ms)',
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              font: { size: 11 },
            },
          },
          y: {
            beginAtZero: true,
            grid: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--line').trim(),
            },
            ticks: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              precision: 0,
            },
            title: {
              display: true,
              text: 'sample count',
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              font: { size: 11 },
            },
          },
        },
        plugins: { legend: { display: false } },
      },
    });
  }

  async function loadPathCompare() {
    const target = document.getElementById('pathTarget').value;
    if (!target) return;
    let data;
    try {
      data = await api(`/api/diagnostics/path_compare?target=${encodeURIComponent(target)}`);
    } catch (e) {
      return;
    }
    renderPathCompare(data);
    document.getElementById('pathUpdated').textContent =
      'updated ' + fmtRelative(Math.floor(Date.now() / 1000));
  }

  function renderPathCompare(d) {
    const host = document.getElementById('pathContainer');
    const bl = (d.baseline && d.baseline.hops) || [];
    const cur = (d.current && d.current.hops) || [];
    const diffSet = new Set(d.diff_hops || []);

    if (bl.length === 0 && cur.length === 0) {
      host.innerHTML = '<div class="empty">No path data for this target yet.</div>';
      return;
    }
    host.innerHTML = `
      <div class="path-compare">
        <div>
          <h3>Baseline${d.baseline && d.baseline.ts ? ` (${escapeHtml(fmtDate(d.baseline.ts))})` : ''}</h3>
          <ol class="hop-list">${renderHops(bl, diffSet)}</ol>
        </div>
        <div>
          <h3>Current${d.current && d.current.ts ? ` (${escapeHtml(fmtDate(d.current.ts))})` : ''}</h3>
          <ol class="hop-list">${renderHops(cur, diffSet)}</ol>
        </div>
      </div>
    `;
  }

  function renderHops(hops, diffSet) {
    if (!hops || hops.length === 0)
      return '<li class="muted"><span class="hop-num">—</span><span>no path</span></li>';
    return hops
      .map((h) => {
        const isDiff = diffSet && diffSet.has(h.hop);
        const ip = h.ip || '*';
        const rtts =
          Array.isArray(h.rtt) && h.rtt.length
            ? (h.rtt.reduce((a, b) => a + b, 0) / h.rtt.length).toFixed(1) + ' ms'
            : '—';
        return `<li class="${isDiff ? 'divergent' : ''}">
        <span class="hop-num">${escapeHtml(String(h.hop))}.</span>
        <span>${escapeHtml(ip)}</span>
        <span class="hop-rtt">${escapeHtml(rtts)}</span>
      </li>`;
      })
      .join('');
  }

  async function loadLadder() {
    let data;
    try {
      data = await api(`/api/diagnostics/uptime_ladder?${rangeQuery()}`);
    } catch (e) {
      return;
    }
    renderLadder(data);
  }

  function renderLadder(d) {
    const host = document.getElementById('ladderHost');
    const targets = (d.targets || []).slice().sort((a, b) => (a.uptime_pct ?? 0) - (b.uptime_pct ?? 0));
    if (targets.length === 0) {
      host.innerHTML = '<div class="empty">No targets in range.</div>';
      return;
    }
    host.innerHTML = targets
      .map((t) => {
        const overallCls = toneClass(t.uptime_pct);
        const bp = t.by_probe_type || {};
        const protoRows = ['icmp', 'dns', 'tcp']
          .map((p) => {
            const v = bp[p];
            if (v == null) return '';
            const tone = toneClass(v);
            const w = Math.max(0, Math.min(100, v));
            return `<div class="ladder-bar-row">
          <span class="proto">${p.toUpperCase()}</span>
          <div class="bar-track"><div class="bar-fill ${tone}" style="width:${w}%"></div></div>
          <span class="pct">${fmtPct(v, 2)}</span>
        </div>`;
          })
          .join('');
        return `<div class="ladder-row">
        <span class="target">${escapeHtml(targetLabel(t.target))}</span>
        <span class="pct ${overallCls === 'bad' ? 'bad' : overallCls === 'warn' ? 'warn' : 'ok'}" style="color: var(--${overallCls === 'bad' ? 'bad' : overallCls === 'warn' ? 'warn' : 'ok'})">${fmtPct(t.uptime_pct, 2)}</span>
        <div class="ladder-bars">${protoRows}</div>
      </div>`;
      })
      .join('');
  }

  function toneClass(pct) {
    if (pct == null) return '';
    if (pct >= 99.9) return 'ok';
    if (pct >= 99) return 'warn';
    return 'bad';
  }

  // ---------- visibility / lifecycle ----------
  function startPathTimer() {
    stopPathTimer();
    pathTimer = setInterval(loadPathCompare, PATH_REFRESH_MS);
  }
  function stopPathTimer() {
    if (pathTimer) {
      clearInterval(pathTimer);
      pathTimer = null;
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopPathTimer();
    else {
      loadPathCompare();
      startPathTimer();
    }
  });

  pinglogReady(async () => {
    await loadTargets();
    loadHistogram();
    loadPathCompare();
    loadLadder();
    startPathTimer();

    document.getElementById('histTarget').addEventListener('change', loadHistogram);
    document.getElementById('histProto').addEventListener('change', loadHistogram);
    document.getElementById('pathTarget').addEventListener('change', loadPathCompare);

    window.addEventListener('rangeChanged', () => {
      loadHistogram();
      loadLadder();
    });
  });
})();
