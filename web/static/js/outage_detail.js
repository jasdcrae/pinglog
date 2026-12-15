/* outage_detail.js — full forensic view of a single outage. */
(function () {
  'use strict';

  const OUTAGE_ID = Number(document.querySelector('meta[name="outage-id"]').content);
  let latencyChart = null;
  let ifaceChart = null;

  async function load() {
    let data;
    try {
      data = await api(`/api/outages/${OUTAGE_ID}`);
    } catch (e) {
      return;
    }
    renderHeader(data);
    renderLatency(data);
    renderProtoStats(data);
    renderPathCompare(data);
    renderIface(data);
  }

  function setStat(k, value, sub) {
    const v = document.querySelector(`[data-k="${k}"]`);
    if (v) v.innerHTML = value;
    const s = document.querySelector(`[data-k="${k}_sub"]`);
    if (s) s.innerHTML = sub == null ? '&nbsp;' : sub;
  }

  function renderHeader(d) {
    const o = d.outage || {};
    setStat(
      'duration',
      escapeHtml(fmtDuration(o.duration_s)),
      `${fmtDate(o.start_ts)} → ${o.end_ts ? fmtDate(o.end_ts) : 'ongoing'}`,
    );
    el('outageDate').textContent = fmtDate(o.start_ts);
    setStat('kind', kindChip(o.kind), o.sample_count != null ? `${o.sample_count} samples` : '');
    setStat(
      'blame',
      blameChip(o.blame),
      o.affected_targets && o.affected_targets.length ? `${o.affected_targets.length} target${o.affected_targets.length===1?'':'s'} affected` : '',
    );
    setStat(
      'maxlat',
      o.max_latency_ms == null ? '—' : escapeHtml(fmtMs(o.max_latency_ms)),
      `Recovery: ${o.recovery_duration_s == null ? '—' : fmtDuration(o.recovery_duration_s)}`,
    );

    document.getElementById('likelyCause').textContent = d.likely_cause || '—';
  }

  function renderLatency(d) {
    const samples = d.samples_by_target || {};
    const o = d.outage || {};
    const targets = Object.keys(samples);

    const datasets = [];
    let i = 0;
    for (const target of targets) {
      const all = samples[target] || [];
      const icmp = all.filter((s) => s.probe_type === 'icmp');
      if (icmp.length === 0) continue;
      const color = PINGLOG_COLORS.target[i % PINGLOG_COLORS.target.length];
      i++;
      datasets.push({
        label: targetLabel(target),
        data: icmp.map((s) => ({
          x: s.ts * 1000,
          y: s.status === 'FAIL' || s.avg_ms == null ? null : Math.max(1, s.avg_ms),
        })),
        borderColor: color,
        backgroundColor: 'transparent',
        pointRadius: 1.5,
        pointHoverRadius: 4,
        borderWidth: 1.5,
        tension: 0.2,
        spanGaps: false,
      });
    }

    const ctx = document.getElementById('latencyChart');
    if (latencyChart) latencyChart.destroy();
    if (datasets.length === 0) {
      ctx.parentElement.innerHTML = '<div class="empty">No ICMP samples in this window.</div>';
      return;
    }

    // outage window shading via annotation-less approach: a background dataset
    const shadeStart = o.start_ts ? o.start_ts * 1000 : null;
    const shadeEnd = o.end_ts ? o.end_ts * 1000 : null;

    const outagePlugin = {
      id: 'outageShade',
      beforeDatasetsDraw(chart) {
        if (!shadeStart || !shadeEnd) return;
        const xs = chart.scales.x.getPixelForValue(shadeStart);
        const xe = chart.scales.x.getPixelForValue(shadeEnd);
        const top = chart.chartArea.top;
        const bot = chart.chartArea.bottom;
        const c = chart.ctx;
        c.save();
        c.fillStyle = 'rgba(240, 107, 107, 0.10)';
        c.fillRect(xs, top, xe - xs, bot - top);
        c.strokeStyle = 'rgba(240, 107, 107, 0.40)';
        c.lineWidth = 1;
        c.beginPath();
        c.moveTo(xs, top);
        c.lineTo(xs, bot);
        c.stroke();
        c.beginPath();
        c.moveTo(xe, top);
        c.lineTo(xe, bot);
        c.stroke();
        c.restore();
      },
    };

    const thresholdPlugin = {
      id: 'thresholdLine',
      afterDatasetsDraw(chart) {
        const y = chart.scales.y.getPixelForValue(500);
        if (!Number.isFinite(y)) return;
        const c = chart.ctx;
        c.save();
        c.strokeStyle = 'rgba(244, 185, 66, 0.5)';
        c.setLineDash([4, 3]);
        c.lineWidth = 1;
        c.beginPath();
        c.moveTo(chart.chartArea.left, y);
        c.lineTo(chart.chartArea.right, y);
        c.stroke();
        c.setLineDash([]);
        c.fillStyle = 'rgba(244, 185, 66, 0.8)';
        c.font = '10px -apple-system, sans-serif';
        c.fillText('500ms', chart.chartArea.right - 38, y - 4);
        c.restore();
      },
    };

    latencyChart = new Chart(ctx, {
      type: 'line',
      data: { datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'nearest', axis: 'x', intersect: false },
        scales: {
          x: {
            type: 'time',
            time: { tooltipFormat: 'yyyy-MM-dd HH:mm:ss' },
            grid: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--line').trim(),
              drawTicks: false,
            },
            ticks: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              maxRotation: 0,
            },
          },
          y: {
            type: 'logarithmic',
            min: 1,
            grid: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--line').trim(),
              drawTicks: false,
            },
            ticks: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              callback: (v) => v + ' ms',
            },
            title: {
              display: true,
              text: 'latency (log)',
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              font: { size: 11 },
            },
          },
        },
        plugins: {
          legend: {
            labels: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
              usePointStyle: true,
              pointStyle: 'line',
              boxWidth: 18,
            },
          },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.dataset.label}: ${ctx.raw.y == null ? 'FAIL' : fmtMs(ctx.raw.y)}`,
            },
          },
        },
      },
      plugins: [outagePlugin, thresholdPlugin],
    });
  }

  function renderProtoStats(d) {
    const samples = d.samples_by_target || {};
    const o = d.outage || {};
    const winStart = o.start_ts;
    const winEnd = o.end_ts;

    const counts = { icmp: { ok: 0, tot: 0 }, dns: { ok: 0, tot: 0 }, tcp: { ok: 0, tot: 0 } };
    for (const target of Object.keys(samples)) {
      for (const s of samples[target]) {
        if (winStart && s.ts < winStart) continue;
        if (winEnd && s.ts > winEnd) continue;
        const c = counts[s.probe_type];
        if (!c) continue;
        c.tot++;
        if (s.status === 'OK') c.ok++;
      }
    }
    for (const p of ['icmp', 'dns', 'tcp']) {
      const el = document.querySelector(`[data-p="${p}"]`);
      if (!el) continue;
      const c = counts[p];
      if (c.tot === 0) {
        el.textContent = '—';
        continue;
      }
      const pct = (c.ok / c.tot) * 100;
      el.textContent = fmtPct(pct, 1);
      el.style.color = pct >= 99 ? 'var(--ok)' : pct >= 80 ? 'var(--warn)' : 'var(--bad)';
    }
  }

  function renderPathCompare(d) {
    const host = document.getElementById('pathCompare');
    const tr = d.traceroutes || [];
    const baseline = d.baseline_traceroutes || {};

    // For each target with a traceroute during the outage, pair against baseline.
    const targets = [...new Set(tr.map((t) => t.target))];
    if (targets.length === 0) {
      host.innerHTML = '<div class="empty">No traceroutes captured during this outage.</div>';
      return;
    }

    const parts = [];
    for (const target of targets) {
      const cur = tr.filter((t) => t.target === target).slice(-1)[0];
      const bl = baseline[target] || [];
      const curHops = cur ? cur.hops : [];
      const diff = diffHops(bl, curHops);
      parts.push(`
        <div style="margin-bottom: 16px;">
          <h3 style="margin:0 0 8px; font-size:12px; font-family:var(--font-mono); color:var(--text);">${escapeHtml(targetLabel(target))}</h3>
          <div class="path-compare">
            <div>
              <h3>Baseline</h3>
              <ol class="hop-list">${renderHops(bl, diff)}</ol>
            </div>
            <div>
              <h3>During outage</h3>
              <ol class="hop-list">${renderHops(curHops, diff)}</ol>
            </div>
          </div>
        </div>
      `);
    }
    host.innerHTML = parts.join('');
  }

  function diffHops(a, b) {
    const out = new Set();
    const n = Math.max(a.length, b.length);
    for (let i = 0; i < n; i++) {
      const ai = a[i] ? a[i].ip : null;
      const bi = b[i] ? b[i].ip : null;
      if (ai !== bi) out.add(i + 1);
    }
    return out;
  }

  function renderHops(hops, diff) {
    if (!hops || hops.length === 0)
      return '<li class="muted"><span class="hop-num">—</span><span>no path</span></li>';
    return hops
      .map((h) => {
        const isDiff = diff && diff.has(h.hop);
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

  function renderIface(d) {
    const stats = d.iface_stats || [];
    const ctx = document.getElementById('ifaceChart');
    if (ifaceChart) ifaceChart.destroy();
    if (stats.length === 0) {
      ctx.parentElement.innerHTML = '<div class="empty">No interface counter samples.</div>';
      return;
    }
    const data = stats.map((s) => ({
      x: s.ts * 1000,
      y: (s.rx_errors || 0) + (s.tx_errors || 0) + (s.rx_dropped || 0) + (s.tx_dropped || 0),
    }));
    ifaceChart = new Chart(ctx, {
      type: 'line',
      data: {
        datasets: [
          {
            label: 'errors + drops',
            data,
            borderColor: '#f4b942',
            backgroundColor: 'rgba(244, 185, 66, 0.08)',
            fill: true,
            pointRadius: 1.5,
            borderWidth: 1.5,
            tension: 0.2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: {
            type: 'time',
            grid: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--line').trim(),
            },
            ticks: {
              color: () => getComputedStyle(document.documentElement).getPropertyValue('--label-2').trim(),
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
          },
        },
        plugins: {
          legend: { display: false },
        },
      },
    });
  }

  pinglogReady(load);
})();
