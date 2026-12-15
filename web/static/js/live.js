(() => {
  const grid = el('probes');
  const dialog = el('probeDetails');
  const pager = el('probePages');
  const previous = el('previousProbes');
  const next = el('nextProbes');
  let inspected;
  const controls = document.querySelectorAll('[data-proto]');
  let data = [],
    selected = 'all',
    page = 0,
    pageCount = 1;

  // Prefer the most detailed layout that fits all measurements. At the
  // smallest size keep text legible and use pages for the remaining probes.
  const layouts = [
    ['full', 274, 205],
    ['compact', 224, 148],
    ['small', 188, 108],
    ['mini', 154, 78],
    ['line', 260, 47],
    ['dense', 140, 55],
  ];

  function plan(count, width, height) {
    const gap = parseFloat(getComputedStyle(grid).columnGap);
    const scale = parseFloat(getComputedStyle(document.documentElement).fontSize) / 16;
    let best;
    for (const [mode, w, h] of layouts) {
      const across = Math.max(1, Math.floor((width + gap) / (w * scale + gap)));
      const down = Math.floor((height + gap) / (h * scale + gap));
      if ((width < w * scale && mode !== 'mini' && mode !== 'line') || !down) continue;
      const limit = across * down;
      if (!best || limit > best.limit) best = { mode, across, limit };
      if (limit >= count) break;
    }
    return best || { mode: 'line', across: 1, limit: 1 };
  }

  function contents(t) {
    const protocol = t.probe_type.toUpperCase();
    const role = t.role === protocol ? protocol : protocol + ' · ' + t.role;
    const state = t.stale ? 'Stale' : t.last_status;
    return (
      '<span class="tile blue">' +
      icon(probeIcon(t)) +
      '</span>' +
      '<span class="who"><strong>' +
      escapeHtml(probeName(t)) +
      '</strong>' +
      '<small>' +
      escapeHtml(role) +
      '</small></span>' +
      statusChip(state) +
      '<span class="address">' +
      escapeHtml(t.target) +
      '</span>' +
      '<strong class="latency">' +
      fmtMs(t.last_avg_ms) +
      '</strong>' +
      spark(t.recent.map((r) => r.avg_ms)) +
      '<small class="loss">Loss ' +
      fmtPct(t.last_loss_pct, 1) +
      '</small>' +
      '<small class="stamp">' +
      fmtTime(t.last_ts) +
      '</small>'
    );
  }

  const filtered = () => data.filter((t) => selected === 'all' || t.probe_type === selected);
  function render() {
    const list = filtered();
    const width = grid.clientWidth;
    // The pager shares the footer slot, so showing it never shrinks the grid.
    const { mode, across, limit } = plan(list.length, width, grid.clientHeight);
    pageCount = Math.max(1, Math.ceil(list.length / limit));
    page = Math.min(page, pageCount - 1);
    pager.hidden = pageCount === 1;
    const caption = page + 1 + ' / ' + pageCount;
    if (el('probePage').textContent !== caption) el('probePage').textContent = caption;
    const size = Math.ceil(list.length / pageCount);
    const visible = list.slice(page * size, (page + 1) * size);
    grid.dataset.mode = mode;
    if (!visible.length) {
      grid.innerHTML = '<div class="panel empty">No recent probes</div>';
      return;
    }
    // Half tracks keep shorter rows centered and stable across refreshes.
    const rows = Math.ceil(size / across);
    const columns = Math.ceil(size / rows);
    grid.style.setProperty('--probe-tracks', 2 * columns);
    grid.style.setProperty('--probe-rows', rows);
    const focusIndex = Array.from(grid.children).indexOf(document.activeElement);
    const cards = [];
    for (let row = 0; row < rows; row++) {
      const n = Math.ceil((visible.length - cards.length) / (rows - row));
      for (let col = 0; col < n; col++) {
        const t = visible[cards.length];
        const card = document.createElement('button');
        card.className = 'panel probeCard';
        card.type = 'button';
        card.style.gridColumnStart = 1 + columns - n + 2 * col;
        card.innerHTML = contents(t);
        card.title =
          probeName(t) +
          ' · ' +
          t.target +
          ' · ' +
          t.probe_type.toUpperCase() +
          ' · ' +
          (t.stale ? 'Stale' : t.last_status);
        card.setAttribute('aria-haspopup', 'dialog');
        card.onclick = () => {
          inspected = t;
          el('selectedProbe').innerHTML = contents(t);
          dialog.showModal();
        };
        cards.push(card);
      }
    }
    grid.replaceChildren(...cards);
    if (focusIndex >= 0) cards[focusIndex]?.focus({ preventScroll: true });
  }
  dialog.onclose = () => {
    const index = filtered().findIndex(
      (t) => t.target === inspected?.target && t.probe_type === inspected?.probe_type,
    );
    const offset = page * Math.ceil(filtered().length / pageCount);
    grid.children[index - offset]?.focus({ preventScroll: true });
  };
  function changePage(step) {
    page = (page + step + pageCount) % pageCount;
    render();
  }
  previous.onclick = () => changePage(-1);
  next.onclick = () => changePage(1);
  dialog.onclick = (e) => {
    if (e.target === dialog) dialog.close();
  };
  addEventListener('keydown', (e) => {
    if (pageCount < 2 || dialog.open || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === 'ArrowRight') changePage(1);
    if (e.key === 'ArrowLeft') changePage(-1);
  });
  new ResizeObserver(render).observe(grid);
  addEventListener('probes', (e) => {
    data = e.detail;
    if (dialog.open && inspected) {
      const current = data.find(
        (t) => t.target === inspected.target && t.probe_type === inspected.probe_type,
      );
      if (current) el('selectedProbe').innerHTML = contents(current);
      else dialog.close();
    }
    render();
  });
  controls.forEach(
    (b) =>
      (b.onclick = () => {
        selected = b.dataset.proto;
        page = 0;
        controls.forEach((x) => x.setAttribute('aria-pressed', x === b));
        render();
      }),
  );
})();
