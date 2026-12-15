(() => {
  let mode = 'icmp',
    trend,
    summary,
    series,
    scale,
    serial = 0;
  const N = 144,
    plot = el('plot');
  const x = (i) => (i * 1000) / (N - 1);
  const y = (v) => 199 - (v * 196) / scale;
  const time = (i) => trend.from_ts + (i * (trend.to_ts - trend.from_ts)) / N;
  function label(i, full = false) {
    const ts = time(i);
    const opts = { timeZone: document.documentElement.dataset.timezone };
    if (full || trend.to_ts - trend.from_ts > 86400) Object.assign(opts, { month: 'short', day: 'numeric' });
    if (full || trend.to_ts - trend.from_ts <= 86400)
      Object.assign(opts, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    return new Date(ts * 1000).toLocaleString('en-GB', opts);
  }
  function inspect(i, visible = true) {
    if (!series) return;
    const value = series[i],
      pos = x(i) / 10;
    const incident = summary.compressed_timeline.find(
      (o) => o.start_ts < time(i + 1) && (o.end_ts || Infinity) > time(i),
    );
    const desc =
      label(i, true) +
      ' · ' +
      (value == null ? 'No data' : value.toFixed(1) + (mode === 'loss' ? '%' : ' ms'));
    plot.setAttribute('aria-valuenow', i);
    plot.setAttribute('aria-valuetext', desc);
    el('cursor').hidden = !visible;
    el('cursor').style.left = pos + '%';
    el('cursor').firstChild.hidden = value == null;
    el('cursor').firstChild.style.top = y(value) / 2 + '%';
    el('bubble').textContent = desc + (incident ? ' · ' + human(incident.kind) : '');
    plot.setAttribute('aria-valuetext', el('bubble').textContent);
    el('bubble').style.left = Math.min(-2, Math.max(-172, -pos * 1.72)) + 'px';
  }
  plot.onpointermove = plot.onpointerdown = (e) => {
    const rect = plot.getBoundingClientRect();
    inspect(Math.max(0, Math.min(N - 1, Math.round(((e.clientX - rect.left) / rect.width) * (N - 1)))));
  };
  plot.onfocus = () => inspect(+plot.getAttribute('aria-valuenow'));
  plot.onblur = plot.onpointerleave = () => (el('cursor').hidden = true);
  plot.onkeydown = (e) => {
    const i = +plot.getAttribute('aria-valuenow');
    if (e.key === 'Escape') return plot.onblur();
    const next = {
      ArrowLeft: i - 1,
      ArrowRight: i + 1,
      ArrowUp: i + 1,
      ArrowDown: i - 1,
      Home: 0,
      End: N - 1,
    }[e.key];
    if (next != null) {
      e.preventDefault();
      inspect(Math.max(0, Math.min(N - 1, next)));
    }
  };
  function render() {
    const proto = mode === 'loss' ? primary() : mode;
    const rows = trend.buckets.filter((r) => r.proto === proto);
    series = Array(N).fill(null);
    rows.forEach((r) => (series[r.slot] = mode === 'loss' ? r.loss : r.ms));
    const max = Math.max(...series);
    const step =
      [0.25, 0.5, 1, 2, 2.5, 5, 10, 15, 20, 25, 50, 100, 250, 500, 1000, 2500].find((v) => v * 4 >= max) ||
      Math.ceil(max / 4);
    scale = step * 4;
    el('grid').innerHTML = Array.from(
      { length: 5 },
      (_, i) => '<span data-tick="' + step * (4 - i) + (mode === 'loss' ? '%' : ' ms') + '"></span>',
    ).join('');
    el('axis').innerHTML = Array.from(
      { length: 7 },
      (_, i) => '<span>' + label((i * N) / 6) + '</span>',
    ).join('');
    el('chartLabel').textContent = {
      icmp: 'Network latency',
      dns: 'DNS response time',
      tcp: 'TCP connection time',
      loss: proto.toUpperCase() + ' packet loss',
    }[mode];
    el('chartEmpty').hidden = series.some(Number.isFinite);
    el('chartEmpty').textContent = 'No public measurements for this period';
    let svg =
      '<defs><linearGradient id="wash" x1="0" x2="0" y1="0" y2="1"><stop stop-color="currentColor" stop-opacity=".34"/><stop offset="1" stop-color="currentColor" stop-opacity=".025"/></linearGradient></defs>';
    for (let i = 0; i < N;) {
      if (series[i] == null) {
        i++;
        continue;
      }
      const start = i;
      let d = 'M' + x(i) + ' ' + y(series[i]);
      while (++i < N && series[i] != null) d += ' L' + x(i) + ' ' + y(series[i]);
      if (i === start + 1) d += 'h1';
      svg +=
        '<path fill="url(#wash)" d="' + d + ' V200 H' + x(start) + 'Z"/><path class="trace" d="' + d + '"/>';
    }
    el('area').innerHTML = svg;
    document
      .querySelectorAll('[data-mode]')
      .forEach((b) => b.setAttribute('aria-pressed', mode === b.dataset.mode));
    inspect(N - 1, false);
  }
  function primary() {
    return trend.buckets.some((r) => r.proto === 'icmp') ? 'icmp' : 'tcp';
  }
  function stats() {
    const incidents = summary.compressed_timeline.sort((a, b) => b.start_ts - a.start_ts);
    const rows = trend.buckets.filter((r) => r.proto === primary());
    const count = rows.reduce((s, r) => s + r.n, 0);
    const coverage = new Set(trend.buckets.map((r) => r.slot));
    const up = coverage.size ? summary.uptime_pct : null;
    el('uptime').textContent = fmtPct(up);
    el('uptime').title = 'Estimated from recorded outage duration across the selected period';
    el('ring').setAttribute('stroke-dasharray', (up || 0) + ' 100');
    el('uptick').setAttribute('visibility', up >= 99 ? 'visible' : 'hidden');
    el('downtime').textContent = coverage.size
      ? fmtDuration(summary.total_outage_seconds) + ' downtime' + (coverage.size < N ? ' · Partial data' : '')
      : 'No measurements';
    el('avg').innerHTML = count
      ? (rows.reduce((s, r) => s + r.ms * r.n, 0) / count).toFixed(1) + ' <em>ms</em>'
      : '—';
    el('peak').textContent =
      primary().toUpperCase() + ' peak ' + (count ? fmtMs(Math.max(...rows.map((r) => r.peak))) : '—');
    el('latencyMini').innerHTML = spark(rows.slice(-48).map((r) => r.ms));
    el('events').textContent = incidents.length;
    el('longest').textContent = incidents.some((r) => !r.end_ts)
      ? 'Ongoing outage'
      : incidents.length
        ? 'Longest ' + fmtDuration(Math.max(...incidents.map((r) => r.duration_s)))
        : 'No incidents';
    const bars = Array(20).fill(0);
    for (const o of incidents)
      bars[Math.min(19, Math.max(0, Math.floor((20 * (o.start_ts - time(0))) / (time(N) - time(0)))))]++;
    el('eventMini').innerHTML = bars
      .map(
        (v) =>
          '<i style="height:' +
          (v ? Math.round((v * 90) / Math.max(...bars)) : 10) +
          '%;opacity:' +
          (v ? 1 : 0.32) +
          '"></i>',
      )
      .join('');
    const linked = new Set();
    el('ticks').innerHTML = Array.from({ length: N }, (_, i) => {
      const issue = incidents.find((o) => o.start_ts < time(i + 1) && (o.end_ts || Infinity) > time(i));
      if (issue && !linked.has(issue.id)) {
        linked.add(issue.id);
        return (
          '<a href="/outages/' +
          issue.id +
          '" aria-label="' +
          escapeHtml(human(issue.kind)) +
          ' · ' +
          label(i, true) +
          '" title="' +
          escapeHtml(human(issue.kind)) +
          ' · ' +
          label(i, true) +
          '" class="incident"></a>'
        );
      }
      return (
        '<i class="' +
        (issue ? 'incident' : coverage.has(i) ? 'available' : '') +
        '" title="' +
        label(i, true) +
        ' · ' +
        (issue ? 'Outage' : coverage.has(i) ? 'No incident' : 'No data') +
        '"></i>'
      );
    }).join('');
    el('recent').innerHTML =
      incidents
        .slice(0, 4)
        .map(
          (o) =>
            '<a class="item" href="/outages/' +
            o.id +
            '"><span class="tile kind-' +
            escapeHtml(o.kind) +
            '">' +
            icon(o.kind === 'DNS_ONLY' ? 'dns' : o.kind === 'FULL_OUTAGE' ? 'disconnect' : 'outages') +
            '</span><div class="grow">' +
            escapeHtml(human(o.kind)) +
            '<small>' +
            fmtDateShort(o.start_ts) +
            ' · ' +
            fmtTime(o.start_ts) +
            '</small></div><b>' +
            (o.end_ts ? fmtDuration(o.duration_s) : 'Ongoing') +
            '</b>' +
            icon('right') +
            '</a>',
        )
        .join('') || '<div class="empty">No outages recorded</div>';
    el('breakRows').innerHTML = ['kind', 'blame']
      .map(
        (k) =>
          '<div><h3>' +
          (k === 'kind' ? 'Type' : 'Likely cause') +
          '</h3>' +
          Object.entries(summary['outage_count_by_' + k])
            .map(
              ([key, v]) =>
                '<div class="item"><span class="grow">' +
                escapeHtml(human(key)) +
                '</span>' +
                v +
                ' · ' +
                fmtPct((100 * v) / (incidents.length || 1), 1) +
                '</div>',
            )
            .join('') +
          '</div>',
      )
      .join('');
    render();
  }
  let first = true;
  async function load() {
    const request = ++serial;
    try {
      const data = await Promise.all(
        ['summary', 'trend'].map((path) => api('/api/' + path + '?' + rangeQuery())),
      );
      if (request !== serial) return;
      [summary, trend] = data;
      if (first && trend.buckets.length) mode = primary();
      first = false;
      stats();
    } catch {
      if (request === serial) {
        el('chartEmpty').hidden = false;
        el('chartEmpty').textContent = 'Unable to refresh. Values may be out of date.';
      }
    }
  }
  document.querySelectorAll('[data-mode]').forEach(
    (b) =>
      (b.onclick = () => {
        mode = b.dataset.mode;
        if (trend) render();
      }),
  );
  addEventListener('probes', ({ detail }) => {
    const devices = new Map();
    for (const t of detail) {
      const host = t.target.split(':')[0];
      if (!devices.has(host) || t.probe_type === 'icmp') devices.set(host, t);
    }
    const unique = [...devices.values()].sort(
      (a, b) =>
        Number(a.last_status === 'OK') - Number(b.last_status === 'OK') || Number(!a.name) - Number(!b.name),
    );
    el('quick').innerHTML =
      unique
        .slice(0, 4)
        .map(
          (t) =>
            '<div class="item"><span class="tile blue">' +
            icon(probeIcon(t)) +
            '</span><div class="grow">' +
            escapeHtml(probeName(t)) +
            '<small>' +
            escapeHtml(t.target) +
            ' · ' +
            escapeHtml(t.probe_type.toUpperCase()) +
            '</small></div>' +
            spark(t.recent.map((r) => r.avg_ms)) +
            '<b>' +
            fmtMs(t.last_avg_ms) +
            '</b><i class="dot ' +
            (!t.stale && t.last_status === 'OK' ? 'good' : 'warn') +
            '" title="' +
            escapeHtml(t.stale ? 'Stale' : t.last_status) +
            '"></i></div>',
        )
        .join('') || '<div class="empty">Waiting for probes</div>';
  });
  addEventListener('rangeChanged', load);
  load();
  setInterval(() => {
    if (!document.hidden && getRange().kind === 'day') load();
  }, 60000);
})();
