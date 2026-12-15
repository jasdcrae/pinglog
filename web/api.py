"""JSON API blueprint.

Read-only dashboard data and reports.

All handlers open a fresh read-only SQLite connection per request. Writes are
the worker's job.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

from flask import Blueprint, Response, abort, current_app, jsonify, request

import monitoring
import pinglog_db as db

from . import analysis, exports

api_bp = Blueprint("api", __name__, url_prefix="/api")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _conn() -> sqlite3.Connection:
    path = current_app.config["DB_PATH"]
    return db.connect(path, read_only=True)


def _now() -> int:
    return int(datetime.now(tz=UTC).timestamp())


def _resolve_range(args) -> tuple[int, int, str]:
    """Resolve (from_ts, to_ts, range_label) from request args."""
    rng = (args.get("range") or "day").lower()
    if rng not in ("day", "week", "month", "custom"):
        rng = "day"
    now = _now()
    if rng == "custom":
        try:
            from_ts = int(args.get("from", "0"))
            to_ts = int(args.get("to", str(now)))
        except (TypeError, ValueError):
            from_ts, to_ts = now - 86400, now
            rng = "day"
        if from_ts >= to_ts:
            from_ts, to_ts = now - 86400, now
            rng = "day"
        to_ts = max(1, min(to_ts, now))
        return max(0, min(to_ts - 1, max(from_ts, to_ts - 31 * 86400))), to_ts, rng
    seconds = {"day": 86400, "week": 7 * 86400, "month": 30 * 86400}[rng]
    return now - seconds, now, rng


def _row_outage_to_dict(r: sqlite3.Row, *, include_notes: bool = False) -> dict:
    affected = json.loads(r["affected_targets"]) if r["affected_targets"] else []
    d = {
        "id": r["id"],
        "start_ts": r["start_ts"],
        "end_ts": r["end_ts"],
        "duration_s": r["duration_s"],
        "kind": r["kind"],
        "blame": r["blame"],
        "max_latency_ms": r["max_latency_ms"],
        "sample_count": r["sample_count"],
        "affected_targets": affected,
        "recovery_end_ts": r["recovery_end_ts"],
        "recovery_duration_s": r["recovery_duration_s"],
    }
    if include_notes:
        d["notes"] = r["notes"]
    return d


# ---------------------------------------------------------------------------
# /api/summary
# ---------------------------------------------------------------------------


_KIND_KEYS = ("FULL_OUTAGE", "TCP_OUTAGE", "DEGRADED", "INTERMITTENT", "DNS_ONLY", "ICMP_ONLY", "PARTIAL")
_BLAME_KEYS = ("LAN", "ISP_LAST_MILE", "ISP_BACKBONE", "UPSTREAM", "INCONCLUSIVE")


@api_bp.route("/summary")
def summary():
    from_ts, to_ts, rng = _resolve_range(request.args)
    conn = _conn()
    try:
        outages = db.fetch_outages(conn, since_ts=from_ts, until_ts=to_ts)

        total_out_s = 0
        compressed = []
        kind_counts: dict[str, int] = {k: 0 for k in _KIND_KEYS}
        blame_counts: dict[str, int] = {b: 0 for b in _BLAME_KEYS}
        for r in outages:
            start = max(int(r["start_ts"]), from_ts)
            end = min(int(r["end_ts"]) if r["end_ts"] else to_ts, to_ts)
            if end > start:
                total_out_s += end - start
            kind_counts[r["kind"]] = kind_counts.get(r["kind"], 0) + 1
            blame_counts[r["blame"]] = blame_counts.get(r["blame"], 0) + 1
            compressed.append(
                {
                    "id": r["id"],
                    "start_ts": int(r["start_ts"]),
                    "end_ts": int(r["end_ts"]) if r["end_ts"] is not None else None,
                    "kind": r["kind"],
                    "blame": r["blame"],
                    "duration_s": r["duration_s"],
                }
            )

        window = max(1, to_ts - from_ts)
        uptime_pct = round(max(0.0, 100 * (1 - total_out_s / window)), 4)

        return jsonify(
            {
                "range": rng,
                "from_ts": from_ts,
                "to_ts": to_ts,
                "uptime_pct": uptime_pct,
                "total_outage_seconds": total_out_s,
                "outage_count": len(outages),
                "outage_count_by_kind": kind_counts,
                "outage_count_by_blame": blame_counts,
                "compressed_timeline": compressed,
            }
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# /api/live
# ---------------------------------------------------------------------------


@api_bp.route("/live")
def live():
    now = _now()
    since = now - 30 * 60  # 30-minute rolling view
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM samples WHERE ts >= ? ORDER BY ts ASC",
            (since,),
        ).fetchall()

        grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for r in rows:
            grouped.setdefault((r["target"], r["probe_type"]), []).append(r)

        snapshot = monitoring.active(conn)
        values = snapshot["values"]
        active_roles = monitoring.roles(values, os.getenv("ICMP", "on") == "on")
        out_targets = []
        for (target, probe_type), samples in sorted(grouped.items()):
            if (probe_type, target) not in active_roles:
                continue
            samples.sort(key=lambda x: x["ts"])
            last = samples[-1]
            recent = samples[-60:]
            out_targets.append(
                {
                    "target": target,
                    "probe_type": probe_type,
                    "last_status": last["status"],
                    "name": values["names"].get(target.partition(":")[0], ""),
                    "role": active_roles[probe_type, target],
                    "last_avg_ms": last["avg_ms"],
                    "last_loss_pct": last["loss_pct"],
                    "last_ts": int(last["ts"]),
                    "recent": [
                        {
                            "ts": int(r["ts"]),
                            "status": r["status"],
                            "avg_ms": r["avg_ms"],
                            "loss_pct": r["loss_pct"],
                        }
                        for r in recent
                    ],
                }
            )
        return jsonify({"now_ts": now, "targets": out_targets})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# /api/outages, /api/outages/<id>
# ---------------------------------------------------------------------------


@api_bp.route("/outages")
def outages_list():
    from_ts, to_ts, _rng = _resolve_range(request.args)
    kind = request.args.get("kind") or None
    blame = request.args.get("blame") or None
    conn = _conn()
    try:
        rows = db.fetch_outages(
            conn,
            since_ts=from_ts,
            until_ts=to_ts,
            kind=kind,
            blame=blame,
        )
        return jsonify({"outages": [_row_outage_to_dict(r) for r in rows]})
    finally:
        conn.close()


@api_bp.route("/outages/<int:outage_id>")
def outage_detail(outage_id: int):
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM outages WHERE id = ?",
            (outage_id,),
        ).fetchone()
        if row is None:
            abort(404)

        start_ts = int(row["start_ts"])
        end_ts = int(row["end_ts"]) if row["end_ts"] else _now()

        # samples_by_target
        s_from = start_ts - 1800
        s_to = end_ts + 1800
        samples = conn.execute(
            "SELECT * FROM samples WHERE ts >= ? AND ts <= ? ORDER BY ts ASC",
            (s_from, s_to),
        ).fetchall()
        by_target: dict[str, list[dict]] = {}
        for r in samples:
            by_target.setdefault(r["target"], []).append(
                {
                    "ts": int(r["ts"]),
                    "status": r["status"],
                    "probe_type": r["probe_type"],
                    "avg_ms": r["avg_ms"],
                    "loss_pct": r["loss_pct"],
                }
            )

        # traceroutes
        tr_rows = db.fetch_traceroutes(conn, since_ts=start_ts - 60, until_ts=end_ts + 300)
        traceroutes = []
        for tr in tr_rows:
            try:
                hops = json.loads(tr["hops_json"])
            except Exception:
                hops = []
            traceroutes.append(
                {
                    "ts": int(tr["ts"]),
                    "target": tr["target"],
                    "trigger_reason": tr["trigger_reason"],
                    "hops": hops,
                }
            )

        # baseline_traceroutes per affected public target
        affected = json.loads(row["affected_targets"]) if row["affected_targets"] else []
        baseline_tr: dict[str, list[dict]] = {}
        for t in affected:
            b = db.latest_baseline_traceroute(conn, t)
            if b is not None:
                try:
                    baseline_tr[t] = json.loads(b["hops_json"])
                except Exception:
                    baseline_tr[t] = []

        # iface_stats
        iface = current_app.config.get("DEFAULT_IFACE", "")
        if_rows = db.fetch_iface_stats(conn, iface=iface, since_ts=s_from, until_ts=s_to)
        if len(if_rows) > 360:
            step = max(1, len(if_rows) // 360)
            if_rows = if_rows[::step]
        iface_stats = [
            {
                "ts": int(r["ts"]),
                "rx_errors": r["rx_errors"],
                "tx_errors": r["tx_errors"],
                "rx_dropped": r["rx_dropped"],
                "tx_dropped": r["tx_dropped"],
                "rx_packets": r["rx_packets"],
                "tx_packets": r["tx_packets"],
            }
            for r in if_rows
        ]

        outage_dict = _row_outage_to_dict(row, include_notes=True)
        cause = row["notes"]
        if not cause:
            # recompute from current data
            t = monitoring.targets(monitoring.active(conn)["values"])
            tmp = analysis.Outage(
                start_ts=start_ts,
                end_ts=row["end_ts"],
                kind=row["kind"],
                blame=row["blame"],
                max_latency_ms=row["max_latency_ms"],
                sample_count=row["sample_count"] or 0,
                affected_targets=affected,
            )
            cause = analysis.likely_cause(
                tmp,
                lan_targets=t["lan"],
                edge_targets=t["edge"],
                external_targets=t["external"],
                tailscale_targets=t["tailscale"],
            )

        return jsonify(
            {
                "outage": outage_dict,
                "samples_by_target": by_target,
                "traceroutes": traceroutes,
                "baseline_traceroutes": baseline_tr,
                "iface_stats": iface_stats,
                "likely_cause": cause,
            }
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# /api/diagnostics/...
# ---------------------------------------------------------------------------


_BUCKETS = [
    (0, 10),
    (10, 20),
    (20, 50),
    (50, 100),
    (100, 250),
    (250, 500),
    (500, 1000),
    (1000, 2500),
    (2500, None),
]


@api_bp.route("/diagnostics/histogram")
def histogram():
    target = request.args.get("target", "").strip()
    probe_type = request.args.get("probe_type", "icmp").strip() or "icmp"
    from_ts, to_ts, _ = _resolve_range(request.args)
    if not target:
        return jsonify({"target": "", "probe_type": probe_type, "buckets": []})

    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT avg_ms FROM samples WHERE target = ? AND probe_type = ? "
            "AND ts >= ? AND ts <= ? AND avg_ms IS NOT NULL",
            (target, probe_type, from_ts, to_ts),
        ).fetchall()
        counts = [0] * len(_BUCKETS)
        for r in rows:
            v = r["avg_ms"]
            for i, (lo, hi) in enumerate(_BUCKETS):
                if hi is None and v >= lo:
                    counts[i] += 1
                    break
                if hi is not None and lo <= v < hi:
                    counts[i] += 1
                    break
        return jsonify(
            {
                "target": target,
                "probe_type": probe_type,
                "buckets": [{"bucket_ms": _BUCKETS[i][0], "count": counts[i]} for i in range(len(_BUCKETS))],
            }
        )
    finally:
        conn.close()


def _hops_to_ip_list(hops_json: Any) -> list[str | None]:
    try:
        hops = json.loads(hops_json) if isinstance(hops_json, str) else hops_json
    except Exception:
        return []
    out: list[str | None] = []
    for h in hops or []:
        out.append(h.get("ip"))
    return out


@api_bp.route("/diagnostics/path_compare")
def path_compare():
    target = request.args.get("target", "").strip()
    if not target:
        return jsonify({"target": "", "baseline": None, "current": None, "diff_hops": []})
    conn = _conn()
    try:
        baseline = db.latest_baseline_traceroute(conn, target)
        current = conn.execute(
            "SELECT * FROM traceroutes WHERE target = ? ORDER BY ts DESC LIMIT 1",
            (target,),
        ).fetchone()

        def _pack(row):
            if row is None:
                return None
            try:
                hops = json.loads(row["hops_json"])
            except Exception:
                hops = []
            return {"ts": int(row["ts"]), "hops": hops}

        b_ips = _hops_to_ip_list(baseline["hops_json"]) if baseline else []
        c_ips = _hops_to_ip_list(current["hops_json"]) if current else []
        diff: list[int] = []
        for i in range(max(len(b_ips), len(c_ips))):
            b = b_ips[i] if i < len(b_ips) else None
            c = c_ips[i] if i < len(c_ips) else None
            if b != c:
                diff.append(i + 1)
        return jsonify(
            {
                "target": target,
                "baseline": _pack(baseline),
                "current": _pack(current),
                "diff_hops": diff,
            }
        )
    finally:
        conn.close()


@api_bp.route("/diagnostics/uptime_ladder")
def uptime_ladder():
    from_ts, to_ts, rng = _resolve_range(request.args)
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT target, probe_type, status FROM samples WHERE ts >= ? AND ts <= ?",
            (from_ts, to_ts),
        ).fetchall()
        totals: dict[tuple[str, str], list[int]] = {}
        for r in rows:
            key = (r["target"], r["probe_type"])
            t = totals.setdefault(key, [0, 0])
            t[0] += 1
            if r["status"] == "OK":
                t[1] += 1

        per_target: dict[str, dict] = {}
        for (target, probe_type), (tot, ok) in totals.items():
            entry = per_target.setdefault(
                target, {"target": target, "by_probe_type": {}, "_tot": 0, "_ok": 0}
            )
            entry["by_probe_type"][probe_type] = round(100 * ok / tot, 2) if tot else 0.0
            entry["_tot"] += tot
            entry["_ok"] += ok

        out = []
        for t in sorted(per_target.keys()):
            e = per_target[t]
            out.append(
                {
                    "target": t,
                    "uptime_pct": round(100 * e["_ok"] / e["_tot"], 2) if e["_tot"] else 0.0,
                    "by_probe_type": e["by_probe_type"],
                }
            )

        return jsonify({"range": rng, "targets": out})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# /api/logs
# ---------------------------------------------------------------------------


@api_bp.route("/logs")
def logs():
    from_ts, to_ts, _rng = _resolve_range(request.args)
    kind = request.args.get("kind") or None
    try:
        limit = int(request.args.get("limit", "500"))
    except ValueError:
        limit = 500
    limit = max(1, min(limit, 5000))
    conn = _conn()
    try:
        rows = db.fetch_events(
            conn,
            since_ts=from_ts,
            until_ts=to_ts,
            kind=kind,
            limit=limit,
        )
        events = []
        for r in rows:
            try:
                detail = json.loads(r["detail"]) if r["detail"] else None
            except Exception:
                detail = None
            events.append(
                {
                    "ts": int(r["ts"]),
                    "kind": r["kind"],
                    "target": None if r["kind"] == "NOTIFY_SENT" else r["target"],
                    "detail": detail,
                }
            )
        return jsonify({"events": events})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


@api_bp.route("/export/outages.csv")
def export_outages_csv():
    from_ts, to_ts, _ = _resolve_range(request.args)
    conn = _conn()
    try:
        text = exports.outages_csv(conn, from_ts, to_ts)
        return Response(
            text,
            mimetype="text/csv",
            headers={
                "Content-Disposition": (f'attachment; filename="outages-{from_ts}-{to_ts}.csv"'),
            },
        )
    finally:
        conn.close()


@api_bp.route("/export/report.pdf")
def export_report_pdf():
    from_ts, to_ts, _ = _resolve_range(request.args)
    conn = _conn()
    try:
        pdf = exports.report_pdf(conn, from_ts, to_ts)
        return Response(
            pdf,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": (f'attachment; filename="pinglog-{from_ts}-{to_ts}.pdf"'),
            },
        )
    finally:
        conn.close()


@api_bp.get("/settings")
def get_settings():
    with closing(_conn()) as conn:
        snap = monitoring.active(conn)
        return {
            "values": snap["values"],
            "revision": snap["revision"],
            "icmp": os.getenv("ICMP", "on") == "on",
            "applied": db.get_meta(conn, "applied_revision") == snap["revision"],
        }


@api_bp.put("/settings")
def put_settings():
    if request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin" or not request.headers.get(
        "X-Pinglog-Revision"
    ):
        abort(403)
    if not request.is_json:
        abort(415)
    if request.content_length is None or request.content_length > 16384:
        abort(413)
    try:
        values = monitoring.validate(request.get_json(), os.getenv("ICMP", "on") == "on")
    except ValueError as exc:
        return {"error": str(exc)}, 400
    with closing(db.connect(current_app.config["DB_PATH"])) as conn:
        conn.execute("BEGIN IMMEDIATE")
        snap = monitoring.active(conn)
        if request.headers["X-Pinglog-Revision"] != snap["revision"]:
            return {"error": "Settings changed in another session. Reload before editing."}, 409
        snap.update(values=values, revision=secrets.token_hex(16))
        db.set_meta(conn, monitoring.KEY, json.dumps(snap))
        conn.commit()
        return {"values": values, "revision": snap["revision"], "applied": False}


@api_bp.route("/trend")
def trend():
    """Aggregate public probe measurements into fixed time buckets."""
    start, end, _ = _resolve_range(request.args)
    with closing(_conn()) as conn:
        values = monitoring.active(conn)["values"]
        clauses = []
        params = [start, end - start + 1, start, end]
        for protocol, key in (("icmp", "PUBLIC_TARGETS"), ("dns", "DNS_RESOLVERS"), ("tcp", "TCP_TARGETS")):
            targets = monitoring.items(values, key)
            if targets:
                slots = ",".join("?" for _ in targets)
                clauses.append(f"(probe_type = ? AND target IN ({slots}))")
                params.extend([protocol, *targets])
        rows = conn.execute(
            "SELECT (ts - ?) * 144 / ? AS slot, probe_type AS proto, "
            "AVG(avg_ms) AS ms, MAX(avg_ms) AS peak, COUNT(avg_ms) AS n, AVG(loss_pct) AS loss "
            # Bound the scan by time before applying the per-protocol target filters.
            "FROM samples INDEXED BY idx_samples_ts WHERE ts BETWEEN ? AND ? AND ("
            + " OR ".join(clauses or ["0"])
            + ") GROUP BY slot, probe_type ORDER BY slot",
            params,
        )
        return jsonify(from_ts=start, to_ts=end, buckets=[dict(row) for row in rows])
