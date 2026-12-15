(() => {
  let selected = 'all',
    data = [];
  const grid = el('probes');

  function balanceRows() {
    const cards = grid.querySelectorAll('.probeCard');
    if (!cards.length) return;
    const style = getComputedStyle(grid);
    const gap = parseFloat(style.columnGap);
    const minWidth = parseFloat(style.getPropertyValue('--probe-min-width'));
    const capacity = Math.max(1, Math.floor((grid.clientWidth + gap) / (minWidth + gap)));
    const rows = Math.ceil(cards.length / capacity);
    const columns = Math.ceil(cards.length / rows);

    // Two tracks per card let a shorter row start half a card farther in.
    // Spread spare space across rows, preserving probe order (10 -> 4, 3, 3).
    grid.style.setProperty('--probe-tracks', 2 * columns);
    let index = 0;
    for (let row = 0; row < rows; row++) {
      const size = Math.ceil((cards.length - index) / (rows - row));
      for (let col = 0; col < size; col++) {
        cards[index++].style.gridColumnStart = 1 + columns - size + 2 * col;
      }
    }
  }

  new ResizeObserver(balanceRows).observe(grid);

  function render() {
    grid.innerHTML =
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
    balanceRows();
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
