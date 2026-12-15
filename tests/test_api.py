"""Tests for the Flask JSON API + exports.

Use Flask's test client. The `app` fixture in `conftest.py` wires the app
against a temporary SQLite DB and sets TESTING=True so the worker doesn't
start. Tests that need outage rows seed them via `pinglog_db` directly or
by invoking the worker's reconciliation pass.
"""

from __future__ import annotations

import csv
import io
import time

import pytest

import pinglog_db as db
from tests.conftest import PUBLIC, seed_samples

# ---------------------------------------------------------------------------
# /api/summary
# ---------------------------------------------------------------------------


def test_summary_clean_baseline(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    seed_samples(conn, "baseline_clean", start_ts=now - 600)

    resp = client.get("/api/summary?range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["range"] == "day"
    assert "uptime_pct" in data
    assert "total_outage_seconds" in data
    assert data["outage_count"] == 0
    assert set(data["outage_count_by_kind"].keys()) >= {
        "FULL_OUTAGE",
        "DEGRADED",
        "INTERMITTENT",
        "DNS_ONLY",
        "ICMP_ONLY",
        "PARTIAL",
    }
    assert set(data["outage_count_by_blame"].keys()) >= {
        "LAN",
        "ISP_LAST_MILE",
        "ISP_BACKBONE",
        "UPSTREAM",
        "INCONCLUSIVE",
    }
    assert data["compressed_timeline"] == []


def test_summary_with_outage(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_outage(
        conn,
        start_ts=now - 3600,
        end_ts=now - 1800,
        kind="FULL_OUTAGE",
        blame="ISP_LAST_MILE",
        max_latency_ms=2500.0,
        sample_count=180,
        affected_targets=list(PUBLIC),
        recovery_end_ts=now - 1500,
        notes="ISP last-mile failure",
    )
    resp = client.get("/api/summary?range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["outage_count"] == 1
    assert data["outage_count_by_kind"]["FULL_OUTAGE"] == 1
    assert data["outage_count_by_blame"]["ISP_LAST_MILE"] == 1
    assert data["total_outage_seconds"] == 1800
    assert data["uptime_pct"] < 100.0


# ---------------------------------------------------------------------------
# /api/live
# ---------------------------------------------------------------------------


def test_live_shape(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    seed_samples(conn, "baseline_clean", start_ts=now - 60, cycles=6)

    resp = client.get("/api/live")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "now_ts" in data
    assert isinstance(data["targets"], list)
    assert data["targets"], "expected at least one (target, probe_type) entry"
    sample = data["targets"][0]
    for k in ("target", "probe_type", "last_status", "last_avg_ms", "last_loss_pct", "last_ts", "recent"):
        assert k in sample, f"missing {k}"
    assert isinstance(sample["recent"], list)
    assert len(sample["recent"]) <= 60


# ---------------------------------------------------------------------------
# /api/outages
# ---------------------------------------------------------------------------


def test_outages_list(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_outage(
        conn,
        start_ts=now - 3600,
        end_ts=now - 1800,
        kind="DEGRADED",
        blame="ISP_BACKBONE",
        max_latency_ms=900.0,
        sample_count=120,
        affected_targets=["1.1.1.1"],
    )
    resp = client.get("/api/outages?range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "outages" in data
    assert len(data["outages"]) == 1
    item = data["outages"][0]
    for k in (
        "id",
        "start_ts",
        "end_ts",
        "duration_s",
        "kind",
        "blame",
        "max_latency_ms",
        "sample_count",
        "affected_targets",
        "recovery_end_ts",
        "recovery_duration_s",
    ):
        assert k in item
    assert item["kind"] == "DEGRADED"
    assert item["affected_targets"] == ["1.1.1.1"]


def test_outages_filtered(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_outage(
        conn,
        start_ts=now - 600,
        end_ts=now - 300,
        kind="FULL_OUTAGE",
        blame="ISP_LAST_MILE",
        affected_targets=list(PUBLIC),
    )
    db.insert_outage(
        conn,
        start_ts=now - 5000,
        end_ts=now - 4900,
        kind="DEGRADED",
        blame="INCONCLUSIVE",
        affected_targets=["1.1.1.1"],
    )
    resp = client.get("/api/outages?range=day&kind=DEGRADED")
    data = resp.get_json()
    assert all(o["kind"] == "DEGRADED" for o in data["outages"])


# ---------------------------------------------------------------------------
# /api/outages/<id>
# ---------------------------------------------------------------------------


def test_outage_detail(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    out_id = db.insert_outage(
        conn,
        start_ts=now - 600,
        end_ts=now - 300,
        kind="FULL_OUTAGE",
        blame="ISP_LAST_MILE",
        affected_targets=list(PUBLIC),
        notes="ISP last-mile failure — synthetic.",
    )
    # Inject one matching sample so samples_by_target is non-empty.
    db.insert_sample(conn, ts=now - 500, target="1.1.1.1", probe_type="icmp", status="FAIL", loss_pct=100.0)
    db.insert_traceroute(
        conn,
        ts=now - 450,
        target="1.1.1.1",
        trigger_reason="fail_streak",
        hops=[{"hop": 1, "ip": "192.0.2.1", "rtt": [1.0]}],
    )

    resp = client.get(f"/api/outages/{out_id}")
    assert resp.status_code == 200
    data = resp.get_json()
    for k in (
        "outage",
        "samples_by_target",
        "traceroutes",
        "baseline_traceroutes",
        "iface_stats",
        "likely_cause",
    ):
        assert k in data
    assert data["outage"]["id"] == out_id
    assert data["outage"]["notes"] == "ISP last-mile failure — synthetic."
    assert "1.1.1.1" in data["samples_by_target"]
    assert len(data["traceroutes"]) == 1
    assert data["likely_cause"] == "ISP last-mile failure — synthetic."


def test_outage_detail_404(app, client):
    resp = client.get("/api/outages/99999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# /api/diagnostics/...
# ---------------------------------------------------------------------------


def test_histogram(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    for i in range(20):
        db.insert_sample(
            conn, ts=now - 100 + i, target="1.1.1.1", probe_type="icmp", status="OK", avg_ms=15.0
        )
    for i in range(10):
        db.insert_sample(
            conn, ts=now - 100 + i, target="1.1.1.1", probe_type="icmp", status="OK", avg_ms=120.0
        )

    resp = client.get("/api/diagnostics/histogram?target=1.1.1.1&probe_type=icmp&range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["target"] == "1.1.1.1"
    assert data["probe_type"] == "icmp"
    assert len(data["buckets"]) == 9
    # 20 samples in 10-20 bucket, 10 in 100-250
    by_lo = {b["bucket_ms"]: b["count"] for b in data["buckets"]}
    assert by_lo[10] == 20
    assert by_lo[100] == 10


def test_path_compare(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_traceroute(
        conn,
        ts=now - 1000,
        target="1.1.1.1",
        trigger_reason="baseline",
        hops=[{"hop": 1, "ip": "192.0.2.1"}, {"hop": 2, "ip": "10.0.0.1"}, {"hop": 3, "ip": "1.1.1.1"}],
    )
    db.insert_traceroute(
        conn,
        ts=now - 100,
        target="1.1.1.1",
        trigger_reason="fail_streak",
        hops=[{"hop": 1, "ip": "192.0.2.1"}, {"hop": 2, "ip": "10.0.99.1"}, {"hop": 3, "ip": "1.1.1.1"}],
    )
    resp = client.get("/api/diagnostics/path_compare?target=1.1.1.1")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["diff_hops"] == [2]


def test_uptime_ladder(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    for i in range(40):
        db.insert_sample(conn, ts=now - i, target="1.1.1.1", probe_type="icmp", status="OK", avg_ms=20.0)
    db.insert_sample(conn, ts=now, target="1.1.1.1", probe_type="icmp", status="FAIL")
    resp = client.get("/api/diagnostics/uptime_ladder?range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "targets" in data
    t = [x for x in data["targets"] if x["target"] == "1.1.1.1"][0]
    assert t["uptime_pct"] >= 95
    assert "icmp" in t["by_probe_type"]


# ---------------------------------------------------------------------------
# /api/logs
# ---------------------------------------------------------------------------


def test_logs(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_event(conn, ts=now - 100, kind="OUTAGE_OPENED", detail={"outage_id": 1, "kind": "FULL_OUTAGE"})
    db.insert_event(conn, ts=now - 80, kind="OUTAGE_CLOSED", detail={"outage_id": 1, "kind": "FULL_OUTAGE"})
    resp = client.get("/api/logs?range=day")
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["events"]) == 2
    kinds = {e["kind"] for e in data["events"]}
    assert kinds == {"OUTAGE_OPENED", "OUTAGE_CLOSED"}


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


def test_export_outages_csv(app, client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_outage(
        conn,
        start_ts=now - 600,
        end_ts=now - 300,
        kind="FULL_OUTAGE",
        blame="ISP_LAST_MILE",
        max_latency_ms=2500.0,
        sample_count=120,
        affected_targets=["1.1.1.1"],
        notes="x",
    )
    resp = client.get("/api/export/outages.csv?range=day")
    assert resp.status_code == 200
    assert resp.mimetype == "text/csv"
    text = resp.data.decode("utf-8")
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    assert header == [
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
    rows = list(reader)
    assert len(rows) == 1
    assert rows[0][4] == "FULL_OUTAGE"
    assert rows[0][5] == "ISP_LAST_MILE"


# ---------------------------------------------------------------------------
# Page routes (smoke; templates may be missing — accept JSON fallback too)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/live", "/outages", "/diagnostics", "/logs"])
def test_pages_render_or_fallback(app, client, path):
    resp = client.get(path)
    # Either the real template renders (200), or we fall back to JSON (also 200).
    assert resp.status_code == 200


def test_outage_detail_page(app, client, tmp_db):
    _, conn = tmp_db
    out_id = db.insert_outage(
        conn,
        start_ts=int(time.time()) - 600,
        end_ts=int(time.time()) - 300,
        kind="DEGRADED",
        blame="ISP_BACKBONE",
        affected_targets=["1.1.1.1"],
    )
    resp = client.get(f"/outages/{out_id}")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def test_empty_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 503
    assert resp.get_json()["status"] == "stale"
