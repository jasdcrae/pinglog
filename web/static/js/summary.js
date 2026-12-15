/* summary.js — Summary tab. Screenshot-friendly customer view. */
(function () {
  'use strict';

  const KINDS = ['FULL_OUTAGE', 'TCP_OUTAGE', 'DEGRADED', 'INTERMITTENT', 'DNS_ONLY', 'ICMP_ONLY', 'PARTIAL'];
  const BLAMES = ['LAN', 'ISP_LAST_MILE', 'ISP_BACKBONE', 'UPSTREAM', 'INCONCLUSIVE'];

  async function load() {
    let data;
    try {
      data = await api(`/api/summary?${rangeQuery()}`);
    } catch (e) {
      // toast already shown
      return;
    }
    renderStats(data);
    renderTimeline(data);
    renderByKind(data);
    renderByBlame(data);
    setExportLinks(data);
  }

  function setStat(k, value, sub) {
    const elV = document.querySelector(`[data-k="${k}"]`);
    if (elV) elV.textContent = value;
    const elS = document.querySelector(`[data-k="${k}_sub"]`);
    if (elS) elS.innerHTML = sub == null ? '&nbsp;' : sub;
  }

  function renderStats(d) {
    // uptime
    const card = document.querySelector('[data-k="uptime"]').closest('.stat-card');
    card.classList.remove('tone-ok', 'tone-warn', 'tone-bad');
    if (d.uptime_pct != null) {
      const u = Number(d.uptime_pct);
      card.classList.add(u >= 99.9 ? 'tone-ok' : u >= 99 ? 'tone-warn' : 'tone-bad');
      setStat('uptime', fmtPct(u, 2));
    } else {
      setStat('uptime', '—');
    }

    // total outage time
    const totalCard = document.querySelector('[data-k="total"]').closest('.stat-card');
    totalCard.classList.remove('tone-ok', 'tone-warn', 'tone-bad');
    if (d.total_outage_seconds != null) {
      const s = Number(d.total_outage_seconds);
      totalCard.classList.add(s === 0 ? 'tone-ok' : s < 600 ? 'tone-warn' : 'tone-bad');
      setStat('total', fmtDuration(s));
    } else {
      setStat('total', '—');
    }

    // outage count
    const countCard = document.querySelector('[data-k="count"]').closest('.stat-card');
    countCard.classList.remove('tone-ok', 'tone-warn', 'tone-bad');
    if (d.outage_count != null) {
      countCard.classList.add(d.outage_count === 0 ? 'tone-ok' : d.outage_count <= 2 ? 'tone-warn' : 'tone-bad');
      setStat('count', String(d.outage_count));
    } else {
      setStat('count', '—');
    }

    // worst outage = longest in compressed_timeline
    const timeline = d.compressed_timeline || [];
    let worst = null;
    for (const o of timeline) {
      if (!worst || o.duration_s > worst.duration_s) worst = o;
    }
    const worstCard = document.querySelector('[data-k="worst"]').closest('.stat-card');
    worstCard.classList.remove('tone-ok', 'tone-warn', 'tone-bad');
    if (worst) {
      worstCard.classList.add('tone-bad');
      setStat('worst', fmtDuration(worst.duration_s));
      const sub = worst.id
        ? `${escapeHtml(worst.kind)} · <a class="stat-sub" href="/outages/${worst.id}">view</a>`
        : `${escapeHtml(worst.kind)} · ${fmtDate(worst.start_ts)}`;
      setStat('worst', fmtDuration(worst.duration_s), sub);
    } else {
      setStat('worst', '0', 'No outages in range');
    }

    // range subtitle on uptime card
    if (d.from_ts && d.to_ts) {
      setStat('uptime', fmtPct(d.uptime_pct, 2),
        `${fmtDateShort(d.from_ts)} → ${fmtDateShort(d.to_ts)}`);
    }
  }

  function renderTimeline(d) {
    const strip = document.getElementById('timelineStrip');
    const axis = document.getElementById('timelineAxis');
    const empty = document.getElementById('timelineEmpty');
    strip.querySelectorAll('.seg').forEach((n) => n.remove());

    const items = d.compressed_timeline || [];
    const from = d.from_ts;
    const to = d.to_ts;

    if (!from || !to || to <= from) {
      empty.textContent = 'No data in range';
      empty.style.display = 'flex';
      axis.innerHTML = '';
      return;
    }
    const span = to - from;

    if (items.length === 0) {
      empty.textContent = 'No outages in this period';
      empty.style.display = 'flex';
    } else {
      empty.style.display = 'none';
    }

    for (const o of items) {
      const leftPct = ((o.start_ts - from) / span) * 100;
      const widthPct = Math.max(0.15, ((o.end_ts - o.start_ts) / span) * 100);
      const seg = document.createElement('div');
      seg.className = 'seg';
      seg.style.left = leftPct + '%';
      seg.style.width = widthPct + '%';
      seg.style.background = PINGLOG_COLORS.kind[o.kind] || '#5b6573';
      seg.title = `${o.kind} · ${o.blame || '—'} · ${fmtDate(o.start_ts)} · ${fmtDuration(o.duration_s)}`;
      if (o.id) {
        seg.style.cursor = 'pointer';
        seg.addEventListener('click', () => { window.location.href = `/outages/${o.id}`; });
      }
      strip.appendChild(seg);
    }

    // axis ticks
    axis.innerHTML = '';
    const t0 = document.createElement('span'); t0.textContent = fmtDateShort(from); axis.appendChild(t0);
    if (span > 86400 * 2) {
      const tm = document.createElement('span');
      tm.textContent = fmtDateShort(from + Math.floor(span / 2));
      axis.appendChild(tm);
    } else {
      const tm = document.createElement('span');
      tm.textContent = fmtTime(from + Math.floor(span / 2));
      axis.appendChild(tm);
    }
    const t1 = document.createElement('span'); t1.textContent = fmtDateShort(to); axis.appendChild(t1);
  }

  function renderByKind(d) {
    const body = document.getElementById('byKindBody');
    const counts = d.outage_count_by_kind || {};
    // compute % of outage time per kind from compressed_timeline
    const timeByKind = {};
    let totalT = 0;
    for (const o of (d.compressed_timeline || [])) {
      timeByKind[o.kind] = (timeByKind[o.kind] || 0) + (o.duration_s || 0);
      totalT += (o.duration_s || 0);
    }
    const rows = KINDS.map((k) => {
      const n = counts[k] || 0;
      const t = timeByKind[k] || 0;
      const pct = totalT > 0 ? (t / totalT * 100) : 0;
      return `<tr>
        <td>${kindChip(k)}</td>
        <td class="num">${n}</td>
        <td class="num">${totalT === 0 ? '—' : fmtPct(pct, 1)}</td>
      </tr>`;
    });
    body.innerHTML = rows.join('');
  }

  function renderByBlame(d) {
    const body = document.getElementById('byBlameBody');
    const counts = d.outage_count_by_blame || {};
    const rows = BLAMES.map((b) => {
      const n = counts[b] || 0;
      return `<tr>
        <td>${blameChip(b)}</td>
        <td class="num">${n}</td>
      </tr>`;
    });
    body.innerHTML = rows.join('');
  }

  function setExportLinks(d) {
    const from = d.from_ts;
    const to = d.to_ts;
    if (!from || !to) return;
    document.getElementById('exportCsv').href = `/api/export/outages.csv?from=${from}&to=${to}`;
    document.getElementById('exportPdf').href = `/api/export/report.pdf?from=${from}&to=${to}`;
  }

  pinglogReady(() => {
    load();
    window.addEventListener('rangeChanged', load);
  });
})();
