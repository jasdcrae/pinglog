"""Shared pytest fixtures for the web test suite.

Provides:
  * tmp_db        — temp SQLite DB initialized with the real schema.
  * seed_samples  — helper that synthesizes scenarios used by tests.
  * app, client   — Flask app + test client wired against tmp_db, TESTING=True.

The `tests/conftest.py` here is alongside `tests/test_migration.py` and
`tests/test_probes.py` (which import their own helpers explicitly); these
fixtures only show up for tests that reference them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pinglog_db as db  # noqa: E402

# ---------------------------------------------------------------------------
# Scenario builders
# ---------------------------------------------------------------------------

LAN = "192.0.2.1"
EDGE = "198.51.100.2"
PUBLIC = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
TS_PEER = "100.64.0.1"


def _insert(conn, ts, target, probe_type, status, avg_ms=None, loss_pct=None):
    db.insert_sample(
        conn,
        ts=ts,
        target=target,
        probe_type=probe_type,
        status=status,
        avg_ms=avg_ms,
        loss_pct=loss_pct,
    )


def _baseline_cycles(conn, *, start_ts: int, cycles: int = 120, step: int = 10):
    """Insert N healthy cycles of icmp/dns/tcp samples for all targets."""
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0, loss_pct=0.0)
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "OK", avg_ms=20.0, loss_pct=0.0)
            _insert(conn, ts, p, "dns", "OK", avg_ms=30.0, loss_pct=0.0)
            _insert(conn, ts, f"{p}:443", "tcp", "OK", avg_ms=25.0, loss_pct=0.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0, loss_pct=0.0)


def _full_outage(
    conn, *, start_ts: int, cycles: int = 30, step: int = 10, lan_ok: bool = True, edge_ok: bool = False
):
    for i in range(cycles):
        ts = start_ts + i * step
        if lan_ok:
            _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0, loss_pct=0.0)
        _insert(
            conn,
            ts,
            EDGE,
            "icmp",
            "OK" if edge_ok else "FAIL",
            avg_ms=5.0 if edge_ok else None,
            loss_pct=0.0 if edge_ok else 100.0,
        )
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
            _insert(conn, ts, p, "dns", "FAIL", avg_ms=None, loss_pct=100.0)
            _insert(conn, ts, f"{p}:443", "tcp", "FAIL", avg_ms=None, loss_pct=100.0)


def _dns_only(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "OK", avg_ms=20.0)
            _insert(conn, ts, p, "dns", "FAIL", avg_ms=None, loss_pct=100.0)
            _insert(conn, ts, f"{p}:443", "tcp", "OK", avg_ms=25.0)


def _icmp_only(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
            _insert(conn, ts, p, "dns", "OK", avg_ms=30.0)
            _insert(conn, ts, f"{p}:443", "tcp", "OK", avg_ms=25.0)


def _partial(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        # First public target FAILs, others OK.
        _insert(conn, ts, PUBLIC[0], "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
        for p in PUBLIC[1:]:
            _insert(conn, ts, p, "icmp", "OK", avg_ms=20.0)


def _degraded(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        for p in PUBLIC:
            # 20ms baseline * 10 = 200ms — well over 5x and > 1.5 * threshold(500)?
            # 750 ms is well above 1.5 * 500 = 750 boundary; use 900ms to be safe.
            _insert(conn, ts, p, "icmp", "OK", avg_ms=900.0)


def _intermittent(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        status = "FAIL" if (i % 2 == 0) else "OK"
        for p in PUBLIC:
            _insert(
                conn,
                ts,
                p,
                "icmp",
                status,
                avg_ms=None if status == "FAIL" else 20.0,
                loss_pct=100.0 if status == "FAIL" else 0.0,
            )


def _lan_down(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
        _insert(conn, ts, EDGE, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)


def _upstream(conn, *, start_ts: int, cycles: int = 30, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        _insert(conn, ts, TS_PEER, "icmp", "OK", avg_ms=10.0)
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "FAIL", avg_ms=None, loss_pct=100.0)


def _recovery_clean(conn, *, start_ts: int, cycles: int = 20, step: int = 10):
    for i in range(cycles):
        ts = start_ts + i * step
        for p in PUBLIC:
            _insert(conn, ts, p, "icmp", "OK", avg_ms=20.0)
        _insert(conn, ts, EDGE, "icmp", "OK", avg_ms=5.0)
        _insert(conn, ts, LAN, "icmp", "OK", avg_ms=1.0)


SCENARIO_BUILDERS = {
    "baseline_clean": _baseline_cycles,
    "full_outage_30min": _full_outage,
    "dns_only": _dns_only,
    "icmp_only": _icmp_only,
    "partial": _partial,
    "degraded": _degraded,
    "intermittent": _intermittent,
    "lan_down": _lan_down,
    "upstream": _upstream,
    "recovery_clean": _recovery_clean,
}


def seed_samples(conn, scenario: str, **kw) -> None:
    """Insert a named scenario into the given DB connection."""
    if scenario not in SCENARIO_BUILDERS:
        raise KeyError(f"unknown scenario {scenario!r}")
    SCENARIO_BUILDERS[scenario](conn, **kw)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_db(tmp_path):
    path = tmp_path / "pinglog.db"
    conn = db.connect(str(path))
    yield str(path), conn
    conn.close()


@pytest.fixture
def seed():
    """Returns the scenario seeder so tests can `seed(conn, 'scenario')`."""
    return seed_samples


@pytest.fixture
def app(tmp_db, monkeypatch):
    db_path, _conn = tmp_db
    monkeypatch.setenv("PINGLOG_DB", db_path)
    monkeypatch.setenv("THRESHOLD_MS", "500")
    monkeypatch.setenv("LAN_TARGETS", LAN)
    monkeypatch.setenv("EDGE_TARGETS", EDGE)
    monkeypatch.setenv("PUBLIC_TARGETS", ",".join(PUBLIC))
    monkeypatch.setenv("TAILSCALE_TARGETS", "")

    # Import inside the fixture so the env vars apply.
    from web.app import create_app

    flask_app = create_app({"TESTING": True, "DB_PATH": db_path})
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


# Make the SCENARIO_BUILDERS / constants importable by test files.
__all__ = [
    "seed_samples",
    "tmp_db",
    "app",
    "client",
    "LAN",
    "EDGE",
    "PUBLIC",
    "TS_PEER",
]
