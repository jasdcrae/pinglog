"""CSV + PDF exports for the dashboard."""

from __future__ import annotations

import csv
import io
import math
import os
import sqlite3
from datetime import UTC, datetime

try:
    from zoneinfo import ZoneInfo

    _ZONE = ZoneInfo(os.getenv("TZ", "UTC"))
except Exception:  # pragma: no cover
    _ZONE = UTC  # type: ignore[assignment]

import pinglog_db as db

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _iso(ts: int | None) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(int(ts), tz=_ZONE).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


CSV_HEADER = [
    "id",
    "start_iso",
    "end_iso",
    "duration_s",
    "kind",
    "blame",
    "max_latency_ms",
    "sample_count",
    "affected_targets",
    "recovery_duration_s",
    "notes",
]


def outages_csv(conn: sqlite3.Connection, from_ts: int, to_ts: int) -> str:
    rows = db.fetch_outages(conn, since_ts=from_ts, until_ts=to_ts)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_HEADER)
    for r in rows:
        w.writerow(
            [
                r["id"],
                _iso(r["start_ts"]),
                _iso(r["end_ts"]),
                r["duration_s"] if r["duration_s"] is not None else "",
                r["kind"],
                r["blame"],
                r["max_latency_ms"] if r["max_latency_ms"] is not None else "",
                r["sample_count"] if r["sample_count"] is not None else "",
                "[redacted]",
                r["recovery_duration_s"] if r["recovery_duration_s"] is not None else "",
                "",
            ]
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Inline SVG chart
# ---------------------------------------------------------------------------


def _svg_chart(
    series: dict[str, list[tuple[int, float]]],
    *,
    width: int = 600,
    height: int = 200,
    from_ts: int,
    to_ts: int,
) -> str:
    """Render up to 4 target series as a tiny inline SVG. Y axis is log-scale ms."""
    series = {k: v for k, v in series.items() if v}
    series = dict(list(series.items())[:4])
    pad = 30
    plot_w = width - pad - 8
    plot_h = height - pad - 8

    span = max(1, to_ts - from_ts)

    all_y = [y for s in series.values() for _, y in s if y is not None and y > 0]
    if all_y:
        y_max = max(all_y)
        y_min = min(all_y)
    else:
        y_max, y_min = 1000.0, 1.0
    log_min = math.log10(max(y_min, 0.1))
    log_max = math.log10(max(y_max, log_min + 1))
    if log_max == log_min:
        log_max = log_min + 1

    def x_of(ts: int) -> float:
        return pad + (ts - from_ts) / span * plot_w

    def y_of(v: float) -> float:
        lv = math.log10(max(v, 0.1))
        return height - pad + 4 - (lv - log_min) / (log_max - log_min) * plot_h

    palette = ["#4f9cf9", "#f96d4f", "#5fc77a", "#c77adb"]

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="10">'
    )
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fff"/>')
    # grid
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = height - pad + 4 - frac * plot_h
        parts.append(
            f'<line x1="{pad}" y1="{y:.1f}" x2="{pad + plot_w}" y2="{y:.1f}" stroke="#eee" stroke-width="1"/>'
        )
        v = 10 ** (log_min + frac * (log_max - log_min))
        parts.append(f'<text x="2" y="{y:.1f}" fill="#666">{v:.0f}ms</text>')
    # axes
    parts.append(
        f'<line x1="{pad}" y1="{height - pad + 4}" x2="{pad + plot_w}" '
        f'y2="{height - pad + 4}" stroke="#999"/>'
    )

    for i, (label, points) in enumerate(series.items()):
        color = palette[i % len(palette)]
        d_parts = []
        for j, (ts, v) in enumerate(points):
            if v is None or v <= 0:
                continue
            cmd = "M" if j == 0 or not d_parts else "L"
            d_parts.append(f"{cmd}{x_of(ts):.1f},{y_of(v):.1f}")
        if d_parts:
            parts.append(f'<path d="{" ".join(d_parts)}" stroke="{color}" fill="none" stroke-width="1.5"/>')
        parts.append(
            f'<rect x="{pad + 4 + i * 110}" y="6" width="10" height="10" fill="{color}"/>'
            f'<text x="{pad + 18 + i * 110}" y="15" fill="#333">{label}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# PDF report
# ---------------------------------------------------------------------------


def _stats(conn: sqlite3.Connection, from_ts: int, to_ts: int) -> dict:
    outages = db.fetch_outages(conn, since_ts=from_ts, until_ts=to_ts)
    total_out = 0
    by_kind: dict[str, int] = {}
    for r in outages:
        if r["duration_s"]:
            total_out += int(r["duration_s"])
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    window = max(1, to_ts - from_ts)
    uptime_pct = max(0.0, 100 * (1 - total_out / window))
    return {
        "outages": outages,
        "total_outage_s": total_out,
        "by_kind": by_kind,
        "uptime_pct": uptime_pct,
        "window_s": window,
    }


def _latency_series(conn: sqlite3.Connection, from_ts: int, to_ts: int) -> dict:
    rows = conn.execute(
        "SELECT ts, target, avg_ms FROM samples "
        "WHERE probe_type = 'icmp' AND ts >= ? AND ts <= ? "
        "ORDER BY ts ASC",
        (from_ts, to_ts),
    ).fetchall()
    series: dict[str, list[tuple[int, float]]] = {}
    for r in rows:
        if r["avg_ms"] is None:
            continue
        series.setdefault(r["target"], []).append((int(r["ts"]), float(r["avg_ms"])))
    # decimate to <= 300 points/series
    for t, pts in list(series.items()):
        if len(pts) > 300:
            step = len(pts) // 300
            series[t] = pts[::step]
    return {f"Target {i}": points for i, points in enumerate(series.values(), 1)}


def report_pdf(conn: sqlite3.Connection, from_ts: int, to_ts: int) -> bytes:
    """Render an A4 portrait PDF using weasyprint."""
    from weasyprint import HTML  # imported lazily so tests can skip if missing

    s = _stats(conn, from_ts, to_ts)
    outages = list(s["outages"])
    truncated = len(outages) > 30
    visible_outages = outages[:30]

    svg = _svg_chart(
        _latency_series(conn, from_ts, to_ts),
        from_ts=from_ts,
        to_ts=to_ts,
    )

    def _td(v):
        return "" if v is None else str(v)

    rows_html = (
        "\n".join(
            f"<tr>"
            f"<td>{r['id']}</td>"
            f"<td>{_iso(r['start_ts'])}</td>"
            f"<td>{_iso(r['end_ts'])}</td>"
            f"<td>{_td(r['duration_s'])}</td>"
            f"<td>{r['kind']}</td>"
            f"<td>{r['blame']}</td>"
            f"<td>{_td(r['max_latency_ms'])}</td>"
            f"</tr>"
            for r in visible_outages
        )
        or "<tr><td colspan='7'>No outages in this window.</td></tr>"
    )

    kind_rows = (
        "\n".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in sorted(s["by_kind"].items()))
        or "<tr><td colspan='2'>None</td></tr>"
    )

    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>pinglog report</title>
<style>
  @page {{ size: A4 portrait; margin: 15mm; }}
  body {{ font-family: sans-serif; font-size: 10pt; color: #222; }}
  h1 {{ margin: 0 0 4pt 0; font-size: 18pt; }}
  h2 {{ margin: 14pt 0 4pt 0; font-size: 11pt; border-bottom: 1px solid #ccc; padding-bottom: 2pt; }}
  .meta {{ color: #666; }}
  .big {{ font-size: 28pt; font-weight: bold; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; padding: 2pt 4pt; border-bottom: 1px solid #eee; font-size: 8.5pt; }}
  th {{ background: #f5f5f5; }}
  .grid {{ display: flex; gap: 24pt; align-items: center; }}
  .grid > div {{ flex: 1; }}
</style></head>
<body>
  <h1>pinglog report</h1>
  <div class="meta">Range: {_iso(from_ts)} → {_iso(to_ts)} ({_ZONE})</div>

  <div class="grid">
    <div>
      <div>Uptime</div>
      <div class="big">{s["uptime_pct"]:.2f}%</div>
    </div>
    <div>
      <div>Total outage time</div>
      <div class="big">{s["total_outage_s"]}s</div>
    </div>
    <div>
      <div>Outage count</div>
      <div class="big">{len(outages)}</div>
    </div>
  </div>

  <h2>Latency (ICMP, log scale)</h2>
  {svg}

  <h2>Outage count by kind</h2>
  <table><thead><tr><th>kind</th><th>count</th></tr></thead>
  <tbody>{kind_rows}</tbody></table>

  <h2>Outages ({len(visible_outages)} of {len(outages)})</h2>
  <table><thead><tr>
    <th>id</th><th>start</th><th>end</th><th>dur s</th>
    <th>kind</th><th>blame</th><th>max ms</th>
  </tr></thead><tbody>
  {rows_html}
  </tbody></table>
  {"<div class='meta'>" + str(len(outages) - 30) + " more not shown</div>" if truncated else ""}
</body></html>"""

    return HTML(string=html).write_pdf()
