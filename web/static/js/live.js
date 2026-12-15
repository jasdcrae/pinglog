(() => {
  let selected = 'all',
    data = [];
  function render() {
    el('probes').innerHTML =
      data
        .filter((t) => selected === 'all' || t.probe_type === selected)
        .map(
          (t) =>
            '<article class="panel probeCard"><div class="item"><span class="tile blue">' +
            icon(probeIcon(t)) +
            '</span><div class="grow"><h2>' +
            escapeHtml(probeName(t)) +
            '</h2><small>' +
            escapeHtml(t.role) +
            ' · ' +
            escapeHtml(t.probe_type.toUpperCase()) +
            '</small></div>' +
            statusChip(t.stale ? 'Stale' : t.last_status) +
            '</div><p>' +
            escapeHtml(t.target) +
            '</p><div class="reading"><strong>' +
            fmtMs(t.last_avg_ms) +
            '</strong>' +
            spark(t.recent.map((r) => r.avg_ms)) +
            '</div><small>Loss ' +
            fmtPct(t.last_loss_pct, 1) +
            ' · ' +
            fmtTime(t.last_ts) +
            '</small></article>',
        )
        .join('') || '<div class="panel empty">No recent probes</div>';
  }
  addEventListener('probes', (e) => {
    data = e.detail;
    render();
  });
  const buttons = document.querySelectorAll('[data-proto]');
  buttons.forEach(
    (b) =>
      (b.onclick = () => {
        selected = b.dataset.proto;
        buttons.forEach((x) => x.setAttribute('aria-pressed', x === b));
        render();
      }),
  );
})();
