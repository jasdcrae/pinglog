"""Shared SQLite layer.

This file is COPYed into both the pinger and web containers so they speak the
same schema and helpers. Keep it stdlib-only — no third-party deps.

All timestamps stored as INTEGER unix seconds (UTC). Convert at the edges
(display = UTC). Latencies in ms (REAL).
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

DEFAULT_DB_PATH = os.environ.get("PINGLOG_DB", "/data/pinglog.db")

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS samples (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  target TEXT NOT NULL,
  probe_type TEXT NOT NULL,
  status TEXT NOT NULL,
  min_ms REAL,
  avg_ms REAL,
  max_ms REAL,
  mdev_ms REAL,
  loss_pct REAL,
  raw_extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples (ts);
CREATE INDEX IF NOT EXISTS idx_samples_target_ts ON samples (target, ts);
CREATE INDEX IF NOT EXISTS idx_samples_type_ts ON samples (probe_type, ts);

CREATE TABLE IF NOT EXISTS traceroutes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  target TEXT NOT NULL,
  trigger_reason TEXT NOT NULL,
  hops_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traceroutes_ts ON traceroutes (ts);
CREATE INDEX IF NOT EXISTS idx_traceroutes_target_ts ON traceroutes (target, ts);

CREATE TABLE IF NOT EXISTS outages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  start_ts INTEGER NOT NULL,
  end_ts INTEGER,
  duration_s INTEGER,
  kind TEXT NOT NULL,
  blame TEXT NOT NULL,
  max_latency_ms REAL,
  sample_count INTEGER,
  affected_targets TEXT,
  recovery_start_ts INTEGER,
  recovery_end_ts INTEGER,
  recovery_duration_s INTEGER,
  notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_outages_start ON outages (start_ts);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  kind TEXT NOT NULL,
  target TEXT,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events (kind);

CREATE TABLE IF NOT EXISTS interface_stats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  iface TEXT NOT NULL,
  rx_bytes INTEGER, tx_bytes INTEGER,
  rx_packets INTEGER, tx_packets INTEGER,
  rx_errors INTEGER, tx_errors INTEGER,
  rx_dropped INTEGER, tx_dropped INTEGER
);
CREATE INDEX IF NOT EXISTS idx_iface_ts ON interface_stats (ts);

CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,
  v TEXT
);
"""


def connect(db_path: str | Path = DEFAULT_DB_PATH, *, read_only: bool = False) -> sqlite3.Connection:
    """Open a connection. Initializes the schema if the DB is new.

    `read_only=True` opens with `?mode=ro` URI so the connection cannot mutate.
    """
    db_path = str(db_path)
    if read_only:
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
    else:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=5, isolation_level=None)
        conn.executescript(SCHEMA)
        set_meta(conn, "schema_version", str(SCHEMA_VERSION))
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Wrap a block in BEGIN…COMMIT. Rolls back on exception."""
    conn.execute("BEGIN")
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ---- meta -------------------------------------------------------------------


def set_meta(conn: sqlite3.Connection, k: str, v: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, v))


def get_meta(conn: sqlite3.Connection, k: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return row["v"] if row else default


# ---- samples ----------------------------------------------------------------


def insert_sample(
    conn: sqlite3.Connection,
    *,
    ts: int,
    target: str,
    probe_type: str,
    status: str,
    min_ms: float | None = None,
    avg_ms: float | None = None,
    max_ms: float | None = None,
    mdev_ms: float | None = None,
    loss_pct: float | None = None,
    raw_extra: dict[str, Any] | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO samples (ts, target, probe_type, status, min_ms, avg_ms, max_ms, mdev_ms, loss_pct, raw_extra) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ts,
            target,
            probe_type,
            status,
            min_ms,
            avg_ms,
            max_ms,
            mdev_ms,
            loss_pct,
            json.dumps(raw_extra) if raw_extra else None,
        ),
    )
    return cur.lastrowid or 0


def insert_samples_bulk(conn: sqlite3.Connection, rows: Iterable[Sequence[Any]]) -> int:
    """rows = iterable of (ts, target, probe_type, status, min_ms, avg_ms, max_ms, mdev_ms, loss_pct, raw_extra_json_str)."""
    cur = conn.executemany(
        "INSERT INTO samples (ts, target, probe_type, status, min_ms, avg_ms, max_ms, mdev_ms, loss_pct, raw_extra) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        list(rows),
    )
    return cur.rowcount


def fetch_samples(
    conn: sqlite3.Connection,
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
    target: str | None = None,
    probe_type: str | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM samples WHERE 1=1"
    args: list[Any] = []
    if since_ts is not None:
        sql += " AND ts >= ?"
        args.append(since_ts)
    if until_ts is not None:
        sql += " AND ts <= ?"
        args.append(until_ts)
    if target is not None:
        sql += " AND target = ?"
        args.append(target)
    if probe_type is not None:
        sql += " AND probe_type = ?"
        args.append(probe_type)
    sql += " ORDER BY ts ASC"
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, args).fetchall()


# ---- traceroutes ------------------------------------------------------------


def insert_traceroute(
    conn: sqlite3.Connection,
    *,
    ts: int,
    target: str,
    trigger_reason: str,
    hops: list[dict[str, Any]],
) -> int:
    cur = conn.execute(
        "INSERT INTO traceroutes (ts, target, trigger_reason, hops_json) VALUES (?, ?, ?, ?)",
        (ts, target, trigger_reason, json.dumps(hops)),
    )
    return cur.lastrowid or 0


def fetch_traceroutes(
    conn: sqlite3.Connection,
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
    target: str | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM traceroutes WHERE 1=1"
    args: list[Any] = []
    if since_ts is not None:
        sql += " AND ts >= ?"
        args.append(since_ts)
    if until_ts is not None:
        sql += " AND ts <= ?"
        args.append(until_ts)
    if target is not None:
        sql += " AND target = ?"
        args.append(target)
    sql += " ORDER BY ts ASC"
    return conn.execute(sql, args).fetchall()


def latest_baseline_traceroute(conn: sqlite3.Connection, target: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM traceroutes WHERE target = ? AND trigger_reason = 'baseline' ORDER BY ts DESC LIMIT 1",
        (target,),
    ).fetchone()


# ---- outages ----------------------------------------------------------------


def insert_outage(
    conn: sqlite3.Connection,
    *,
    start_ts: int,
    end_ts: int | None,
    kind: str,
    blame: str,
    max_latency_ms: float | None = None,
    sample_count: int = 0,
    affected_targets: list[str] | None = None,
    recovery_end_ts: int | None = None,
    notes: str | None = None,
) -> int:
    duration_s = (end_ts - start_ts) if end_ts else None
    recovery_duration_s = (recovery_end_ts - end_ts) if (end_ts and recovery_end_ts) else None
    cur = conn.execute(
        "INSERT INTO outages (start_ts, end_ts, duration_s, kind, blame, max_latency_ms, "
        "sample_count, affected_targets, recovery_start_ts, recovery_end_ts, recovery_duration_s, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            start_ts,
            end_ts,
            duration_s,
            kind,
            blame,
            max_latency_ms,
            sample_count,
            json.dumps(affected_targets) if affected_targets else None,
            end_ts,
            recovery_end_ts,
            recovery_duration_s,
            notes,
        ),
    )
    return cur.lastrowid or 0


def update_outage(conn: sqlite3.Connection, outage_id: int, **fields: Any) -> None:
    if not fields:
        return
    cols = []
    args: list[Any] = []
    for k, v in fields.items():
        if k == "affected_targets" and isinstance(v, list):
            v = json.dumps(v)
        cols.append(f"{k} = ?")
        args.append(v)
    args.append(outage_id)
    conn.execute(f"UPDATE outages SET {', '.join(cols)} WHERE id = ?", args)


def fetch_outages(
    conn: sqlite3.Connection,
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
    kind: str | None = None,
    blame: str | None = None,
    only_open: bool = False,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM outages WHERE 1=1"
    args: list[Any] = []
    if since_ts is not None:
        sql += " AND (end_ts IS NULL OR end_ts >= ?)"
        args.append(since_ts)
    if until_ts is not None:
        sql += " AND start_ts <= ?"
        args.append(until_ts)
    if kind is not None:
        sql += " AND kind = ?"
        args.append(kind)
    if blame is not None:
        sql += " AND blame = ?"
        args.append(blame)
    if only_open:
        sql += " AND end_ts IS NULL"
    sql += " ORDER BY start_ts DESC"
    return conn.execute(sql, args).fetchall()


def open_outage(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM outages WHERE end_ts IS NULL ORDER BY start_ts DESC LIMIT 1"
    ).fetchone()


# ---- events -----------------------------------------------------------------


def insert_event(
    conn: sqlite3.Connection,
    *,
    ts: int,
    kind: str,
    target: str | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO events (ts, kind, target, detail) VALUES (?, ?, ?, ?)",
        (ts, kind, target, json.dumps(detail) if detail else None),
    )
    return cur.lastrowid or 0


def fetch_events(
    conn: sqlite3.Connection,
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
    kind: str | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM events WHERE 1=1"
    args: list[Any] = []
    if since_ts is not None:
        sql += " AND ts >= ?"
        args.append(since_ts)
    if until_ts is not None:
        sql += " AND ts <= ?"
        args.append(until_ts)
    if kind is not None:
        sql += " AND kind = ?"
        args.append(kind)
    sql += " ORDER BY ts DESC"
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, args).fetchall()


# ---- interface stats --------------------------------------------------------


def insert_iface_stat(
    conn: sqlite3.Connection,
    *,
    ts: int,
    iface: str,
    rx_bytes: int,
    tx_bytes: int,
    rx_packets: int,
    tx_packets: int,
    rx_errors: int,
    tx_errors: int,
    rx_dropped: int,
    tx_dropped: int,
) -> int:
    cur = conn.execute(
        "INSERT INTO interface_stats (ts, iface, rx_bytes, tx_bytes, rx_packets, tx_packets, "
        "rx_errors, tx_errors, rx_dropped, tx_dropped) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (ts, iface, rx_bytes, tx_bytes, rx_packets, tx_packets, rx_errors, tx_errors, rx_dropped, tx_dropped),
    )
    return cur.lastrowid or 0


def fetch_iface_stats(
    conn: sqlite3.Connection,
    *,
    iface: str,
    since_ts: int | None = None,
    until_ts: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM interface_stats WHERE iface = ?"
    args: list[Any] = [iface]
    if since_ts is not None:
        sql += " AND ts >= ?"
        args.append(since_ts)
    if until_ts is not None:
        sql += " AND ts <= ?"
        args.append(until_ts)
    sql += " ORDER BY ts ASC"
    return conn.execute(sql, args).fetchall()


# ---- convenience ------------------------------------------------------------


def now_ts() -> int:
    return int(time.time())


def prune(conn, now, days):
    """Expire closed history in batches without removing ongoing incidents."""
    if not 1 <= days <= 3650:
        raise ValueError("RETENTION_DAYS must be between 1 and 3650")
    cutoff = now - days * 86400
    for table in ("samples", "traceroutes", "interface_stats", "events", "outages"):
        key = "end_ts" if table == "outages" else "ts"
        while (
            conn.execute(
                f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {key} < ? LIMIT 5000)",
                (cutoff,),
            ).rowcount
            == 5000
        ):
            pass


def finish_cycle(conn, ts):
    """Learn working probes across restarts. Keep failures visible in raw data."""
    rows = conn.execute("SELECT target,probe_type,status FROM samples WHERE ts=?", (ts,)).fetchall()
    if not rows:
        return
    learned = json.loads(get_meta(conn, "learned", "{}"))
    unverified = []
    for row in rows:
        key = row["probe_type"] + "/" + row["target"]
        if row["status"] in ("OK", "SLOW"):
            learned.setdefault(key, ts)
        if key not in learned:
            unverified.append(key)
    with transaction(conn):
        set_meta(conn, "learned", json.dumps(learned))
        set_meta(conn, "unverified", json.dumps(unverified))
        set_meta(conn, "cycle", str(ts))


def calibrated(conn, rows):
    learned = json.loads(get_meta(conn, "learned", "{}"))
    last = int(get_meta(conn, "cycle", "0"))
    return [r for r in rows if learned.get(r["probe_type"] + "/" + r["target"], last + 1) <= r["ts"] <= last]
