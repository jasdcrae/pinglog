"""Background worker that materializes outages from raw samples.

Runs in a daemon thread spawned by `web.app.create_app()` (unless TESTING).
The thread loops on a small interval, walks new samples since the last
checkpoint, calls `analysis.classify_window`, and writes/updates outage rows
in SQLite. It also fires NTFY notifications on OPEN/CLOSE.

The worker owns a single read-write SQLite connection. Web request handlers
should use read-only connections.
"""

from __future__ import annotations

import json
import sys
import threading

import pinglog_db as db

from . import analysis, notify
from .analysis import RECOVERY_MAX_LOOKFORWARD_S, Outage, Sample

CHECKPOINT_KEY = "worker_checkpoint_ts"
DEFAULT_TICK_S = 30
HISTORY_S = 24 * 3600  # always look back at least this much on first run


def _sample_from_row(row) -> Sample:
    return analysis.row_to_sample(row)


def _load_outage_row(conn, outage_id: int):
    return conn.execute("SELECT * FROM outages WHERE id = ?", (outage_id,)).fetchone()


def _row_to_outage(row) -> Outage:
    affected = json.loads(row["affected_targets"]) if row["affected_targets"] else []
    return Outage(
        start_ts=row["start_ts"],
        end_ts=row["end_ts"],
        kind=row["kind"],
        blame=row["blame"],
        max_latency_ms=row["max_latency_ms"],
        sample_count=row["sample_count"] or 0,
        affected_targets=affected,
        recovery_end_ts=row["recovery_end_ts"],
        notes=row["notes"],
    )


def _record_event(conn, *, ts: int, kind: str, target: str | None = None, detail: dict | None = None) -> None:
    with db.transaction(conn):
        db.insert_event(conn, ts=ts, kind=kind, target=target, detail=detail)


def reconcile_once(
    conn,
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str],
    threshold_ms: float,
    notify_enabled: bool = True,
    now_ts: int | None = None,
    history_s: int = HISTORY_S,
) -> dict:
    """One reconciliation pass. Inserts/updates outage rows, fires notifies.
    Returns a small summary dict (handy for tests).
    """
    now = now_ts if now_ts is not None else db.now_ts()

    checkpoint_raw = db.get_meta(conn, "last_processed")
    try:
        checkpoint = int(checkpoint_raw) if checkpoint_raw else now - history_s
    except ValueError:
        checkpoint = now - history_s

    # Always look at the open outage's start, if any, to keep updating it.
    open_row = db.open_outage(conn)
    look_from = checkpoint - 2 * analysis.BRIDGE_MAX_GAP_S
    if open_row is not None:
        look_from = min(look_from, open_row["start_ts"] - 60)

    # Recovery-pending outages also need a wider look_from so classify_window
    # re-sees them along with their (now-extant) post-outage samples. Without
    # this, the worker permanently freezes any recovery_end_ts written before
    # post-outage data existed. Tracking them here also lets us age out genuine
    # inconclusives (no clean window after the full lookforward).
    pending_rows = conn.execute(
        "SELECT * FROM outages WHERE end_ts IS NOT NULL "
        "AND (recovery_end_ts IS NULL OR notes LIKE '[recovery_pending]%') "
        "AND end_ts >= ?",
        (now - RECOVERY_MAX_LOOKFORWARD_S * 2,),
    ).fetchall()
    for r in pending_rows:
        look_from = min(look_from, r["start_ts"] - 60)

    look_from = max(look_from, now - history_s * 7)  # safety cap

    # A sliding window can cut through a previously closed incident.
    # Exclude that partial tail to avoid re-inserting it with a new start.
    boundary = conn.execute(
        "SELECT MAX(end_ts) FROM outages WHERE start_ts < ? AND end_ts >= ?", (look_from, look_from)
    ).fetchone()[0]
    if boundary is not None:
        look_from = boundary + 1

    latest = int(db.get_meta(conn, "cycle", "0"))
    rows = db.fetch_samples(conn, since_ts=look_from, until_ts=min(now, latest))
    samples = [_sample_from_row(r) for r in db.calibrated(conn, rows)]

    detected = analysis.classify_window(
        samples,
        lan_targets=lan_targets,
        edge_targets=edge_targets,
        external_targets=external_targets,
        tailscale_targets=tailscale_targets,
        threshold_ms=threshold_ms,
        now_ts=now,
    )

    opened = 0
    closed = 0
    updated = 0

    # Existing outages we might need to update — those whose start_ts >= look_from.
    existing = db.fetch_outages(conn, since_ts=look_from)
    by_start = {r["start_ts"]: r for r in existing}

    seen_starts: set[int] = set()
    for out in detected:
        # Keep the trailing incident open through the recovery grace period.
        if out.end_ts is not None and latest - out.end_ts <= analysis.BRIDGE_MAX_GAP_S:
            out.end_ts = None
            out.recovery_end_ts = None
            out.notes = analysis.likely_cause(
                out,
                lan_targets=lan_targets,
                edge_targets=edge_targets,
                external_targets=external_targets,
                tailscale_targets=tailscale_targets,
            )
        seen_starts.add(out.start_ts)
        existing_row = by_start.get(out.start_ts)
        if existing_row is None:
            # New outage — insert.
            duration_s = (out.end_ts - out.start_ts) if out.end_ts else None
            rec_dur = (out.recovery_end_ts - out.end_ts) if (out.end_ts and out.recovery_end_ts) else None
            with db.transaction(conn):
                new_id = db.insert_outage(
                    conn,
                    start_ts=out.start_ts,
                    end_ts=out.end_ts,
                    kind=out.kind,
                    blame=out.blame,
                    max_latency_ms=out.max_latency_ms,
                    sample_count=out.sample_count,
                    affected_targets=out.affected_targets,
                    recovery_end_ts=out.recovery_end_ts,
                    notes=out.notes,
                )
                db.update_outage(
                    conn,
                    new_id,
                    duration_s=duration_s,
                    recovery_duration_s=rec_dur,
                )
            _record_event(
                conn,
                ts=out.start_ts,
                kind="OUTAGE_OPENED",
                target=None,
                detail={"outage_id": new_id, "kind": out.kind, "blame": out.blame},
            )
            opened += 1
            if notify_enabled:
                if notify.send_outage_opened(out):
                    _record_event(
                        conn,
                        ts=now,
                        kind="NOTIFY_SENT",
                        target=None,
                        detail={"event": "OUTAGE_OPENED", "outage_id": new_id},
                    )
            if out.end_ts is not None:
                _record_event(
                    conn,
                    ts=out.end_ts,
                    kind="OUTAGE_CLOSED",
                    target=None,
                    detail={"outage_id": new_id, "kind": out.kind, "blame": out.blame},
                )
                closed += 1
                if notify_enabled:
                    if notify.send_outage_closed(out):
                        _record_event(
                            conn,
                            ts=now,
                            kind="NOTIFY_SENT",
                            target=None,
                            detail={"event": "OUTAGE_CLOSED", "outage_id": new_id},
                        )
        else:
            # Possibly update fields if anything changed.
            row_was_open = existing_row["end_ts"] is None
            fields: dict = {}
            if existing_row["end_ts"] != out.end_ts:
                fields["end_ts"] = out.end_ts
                fields["recovery_start_ts"] = out.end_ts
            if existing_row["kind"] != out.kind:
                fields["kind"] = out.kind
            if existing_row["blame"] != out.blame:
                fields["blame"] = out.blame
            if existing_row["max_latency_ms"] != out.max_latency_ms:
                fields["max_latency_ms"] = out.max_latency_ms
            if (existing_row["sample_count"] or 0) != out.sample_count:
                fields["sample_count"] = out.sample_count
            if existing_row["recovery_end_ts"] != out.recovery_end_ts:
                fields["recovery_end_ts"] = out.recovery_end_ts
            if existing_row["notes"] != out.notes:
                fields["notes"] = out.notes
            existing_affected = (
                json.loads(existing_row["affected_targets"]) if existing_row["affected_targets"] else []
            )
            if existing_affected != out.affected_targets:
                fields["affected_targets"] = out.affected_targets
            if out.end_ts and existing_row["duration_s"] != (out.end_ts - out.start_ts):
                fields["duration_s"] = out.end_ts - out.start_ts
            if (
                out.end_ts
                and out.recovery_end_ts
                and existing_row["recovery_duration_s"] != (out.recovery_end_ts - out.end_ts)
            ):
                fields["recovery_duration_s"] = out.recovery_end_ts - out.end_ts
            if fields:
                with db.transaction(conn):
                    db.update_outage(conn, existing_row["id"], **fields)
                updated += 1
            if row_was_open and out.end_ts is not None:
                _record_event(
                    conn,
                    ts=out.end_ts,
                    kind="OUTAGE_CLOSED",
                    target=None,
                    detail={"outage_id": existing_row["id"], "kind": out.kind, "blame": out.blame},
                )
                closed += 1
                if notify_enabled:
                    if notify.send_outage_closed(out):
                        _record_event(
                            conn,
                            ts=now,
                            kind="NOTIFY_SENT",
                            target=None,
                            detail={"event": "OUTAGE_CLOSED", "outage_id": existing_row["id"]},
                        )

    # An open outage that no longer appears means it has resolved with no
    # bad cycles in current window. Close it at the last known cycle ts.
    if open_row is not None and open_row["start_ts"] not in seen_starts:
        with db.transaction(conn):
            db.update_outage(
                conn,
                open_row["id"],
                end_ts=now,
                duration_s=now - open_row["start_ts"],
            )
        _record_event(
            conn,
            ts=now,
            kind="OUTAGE_CLOSED",
            target=None,
            detail={"outage_id": open_row["id"], "kind": open_row["kind"]},
        )
        closed += 1

    db.set_meta(conn, "last_processed", str(min(latest, now)))
    db.set_meta(conn, CHECKPOINT_KEY, str(now))
    return {"opened": opened, "closed": closed, "updated": updated, "now_ts": now}


# ---------------------------------------------------------------------------
# Daemon thread
# ---------------------------------------------------------------------------


class Worker:
    def __init__(
        self,
        db_path: str,
        *,
        lan_targets: set[str],
        edge_targets: set[str],
        external_targets: set[str],
        tailscale_targets: set[str],
        threshold_ms: float,
        tick_s: int = DEFAULT_TICK_S,
        notify_enabled: bool = True,
    ):
        self.db_path = db_path
        self.lan_targets = lan_targets
        self.edge_targets = edge_targets
        self.external_targets = external_targets
        self.tailscale_targets = tailscale_targets
        self.threshold_ms = threshold_ms
        self.tick_s = tick_s
        self.notify_enabled = notify_enabled
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        conn = db.connect(self.db_path)
        while not self._stop.is_set():
            try:
                reconcile_once(
                    conn,
                    lan_targets=self.lan_targets,
                    edge_targets=self.edge_targets,
                    external_targets=self.external_targets,
                    tailscale_targets=self.tailscale_targets,
                    threshold_ms=self.threshold_ms,
                    notify_enabled=self.notify_enabled,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"worker: reconcile failed: {exc!r}", file=sys.stderr)
            self._stop.wait(self.tick_s)
        try:
            conn.close()
        except Exception:  # pragma: no cover
            pass

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="pinglog-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)


def start_worker(
    db_path: str,
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str],
    threshold_ms: float,
    tick_s: int = DEFAULT_TICK_S,
    notify_enabled: bool = True,
) -> Worker:
    w = Worker(
        db_path,
        lan_targets=lan_targets,
        edge_targets=edge_targets,
        external_targets=external_targets,
        tailscale_targets=tailscale_targets,
        threshold_ms=threshold_ms,
        tick_s=tick_s,
        notify_enabled=notify_enabled,
    )
    w.start()
    return w
