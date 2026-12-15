"""Pinger orchestration loop.

Reads config from env, opens one WAL'd SQLite connection, then loops:
ICMP → DNS → TCP → conditional traceroute → hourly baseline traceroute →
interface stats. Everything sequential; that bounds aggregate probe load
and so satisfies the rate caps without needing locks or token buckets.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass, field

# Allow running as `python3 /app/pinger/pinger.py` (script) AND as a module.
# In-container layout puts /app on PYTHONPATH so `pinglog_db` resolves.
sys.path.insert(0, "/app")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitoring  # noqa: E402
import pinglog_db  # noqa: E402
from pinger import probes  # noqa: E402
from pinger.ratelimit import rate_ok  # noqa: E402

log = logging.getLogger("pinger")

# --- config ------------------------------------------------------------------


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


@dataclass
class Config:
    interval_s: int
    threshold_ms: float
    db_path: str
    lan_targets: list[str]
    edge_targets: list[str]
    public_targets: list[str]
    tailscale_targets: list[str]
    tcp_targets: list[str]
    dns_resolvers: list[str]
    dns_query: str
    probe_interface: str | None
    baseline_tracert_interval_s: int
    fail_streak_trigger: int

    local_targets: list[str] = field(default_factory=list)
    private_dns: list[str] = field(default_factory=list)

    def all_icmp_targets(self) -> list[str]:
        # LAN first because it's the fastest probe — gets us a quick LAN-health
        # signal before we spend time on the public-internet bursts.
        out: list[str] = []
        for group in (
            self.lan_targets,
            self.edge_targets,
            self.public_targets,
            self.tailscale_targets,
            self.local_targets,
        ):
            for t in group:
                if t not in out:
                    out.append(t)
        return out


def load_config(values=None) -> Config:
    values = values or monitoring.from_env()
    probe_iface = os.environ.get("PROBE_INTERFACE", "").strip() or None

    return Config(
        interval_s=_int("INTERVAL_S", 10),
        threshold_ms=float(_int("THRESHOLD_MS", 500)),
        db_path=os.environ.get("PINGLOG_DB", pinglog_db.DEFAULT_DB_PATH),
        lan_targets=monitoring.items(values, "LAN_TARGETS"),
        edge_targets=monitoring.items(values, "EDGE_TARGETS"),
        public_targets=monitoring.items(values, "PUBLIC_TARGETS"),
        tailscale_targets=monitoring.items(values, "TAILSCALE_TARGETS"),
        local_targets=monitoring.items(values, "LOCAL_TARGETS"),
        private_dns=monitoring.items(values, "PRIVATE_DNS"),
        tcp_targets=monitoring.items(values, "TCP_TARGETS"),
        dns_resolvers=monitoring.items(values, "DNS_RESOLVERS"),
        dns_query=values["DNS_QUERY"],
        probe_interface=probe_iface,
        baseline_tracert_interval_s=_int("BASELINE_TRACEROUTE_INTERVAL_S", 3600),
        fail_streak_trigger=_int("FAIL_STREAK_TRIGGER", 2),
    )


# --- state -------------------------------------------------------------------


@dataclass
class State:
    fail_streaks: dict[str, int] = field(default_factory=dict)
    last_tracert: dict[str, int] = field(default_factory=dict)
    last_baseline_tracert: dict[str, int] = field(default_factory=dict)
    last_iface: dict[str, int] | None = None
    iface_missing_logged: bool = False


def track_streak(state: State, target: str, status: str) -> None:
    if status in ("FAIL", "SLOW"):
        state.fail_streaks[target] = state.fail_streaks.get(target, 0) + 1
    else:
        state.fail_streaks[target] = 0


# --- cycle -------------------------------------------------------------------


def run_cycle(conn, cfg: Config, state: State, ts: int) -> None:
    # 1. ICMP — one target at a time, 5pps each (under 10pps aggregate cap)
    icmp_enabled = os.getenv("ICMP", "on") == "on"
    for t in cfg.all_icmp_targets() if icmp_enabled else []:
        try:
            r = probes.icmp_probe(t, threshold_ms=cfg.threshold_ms)
            pinglog_db.insert_sample(conn, ts=ts, target=t, probe_type="icmp", **r)
            track_streak(state, t, r["status"])
        except Exception:
            log.exception("icmp probe failed unexpectedly target=%s", t)

    # 2. Private resolvers are observed independently of public DNS.
    for resolver in cfg.dns_resolvers + cfg.private_dns:
        try:
            r = probes.dns_probe(resolver, cfg.dns_query)
            pinglog_db.insert_sample(conn, ts=ts, target=resolver, probe_type="dns", **r)
            if r["avg_ms"] is not None and r["avg_ms"] > 2000:
                pinglog_db.insert_event(
                    conn, ts=ts, kind="DNS_SPIKE", target=resolver, detail={"ms": r["avg_ms"]}
                )
        except Exception:
            log.exception("dns probe failed unexpectedly resolver=%s", resolver)

    # 3. TCP — separates ICMP-blocked from total-loss outages
    for hp in cfg.tcp_targets:
        try:
            r = probes.tcp_probe(hp)
            pinglog_db.insert_sample(conn, ts=ts, target=hp, probe_type="tcp", **r)
            if r["status"] == "FAIL":
                pinglog_db.insert_event(conn, ts=ts, kind="TCP_TIMEOUT", target=hp, detail={})
        except Exception:
            log.exception("tcp probe failed unexpectedly hp=%s", hp)

    # 4. Conditional traceroute — only public targets, only on fail streak,
    #    and at most once per 5 min per target.
    for t in cfg.public_targets if icmp_enabled else []:
        if state.fail_streaks.get(t, 0) >= cfg.fail_streak_trigger:
            if rate_ok(state.last_tracert, t, ts, min_gap_s=300):
                try:
                    hops = probes.traceroute_probe(t)
                    pinglog_db.insert_traceroute(
                        conn, ts=ts, target=t, trigger_reason="fail_streak", hops=hops
                    )
                    pinglog_db.insert_event(
                        conn,
                        ts=ts,
                        kind="TRACEROUTE_FIRED",
                        target=t,
                        detail={"reason": "fail_streak"},
                    )
                    state.last_tracert[t] = ts
                except Exception:
                    log.exception("conditional traceroute failed target=%s", t)

    # 5. Hourly baseline traceroute — gives us a "known good" path to diff
    for t in cfg.public_targets if icmp_enabled else []:
        last = state.last_baseline_tracert.get(t, 0)
        if ts - last >= cfg.baseline_tracert_interval_s:
            try:
                hops = probes.traceroute_probe(t)
                pinglog_db.insert_traceroute(conn, ts=ts, target=t, trigger_reason="baseline", hops=hops)
                state.last_baseline_tracert[t] = ts
            except Exception:
                log.exception("baseline traceroute failed target=%s", t)

    # 6. Interface stats + NIC error burst detection
    if cfg.probe_interface:
        try:
            cur = probes.read_iface_stats(cfg.probe_interface)
        except Exception:
            log.exception("iface read failed iface=%s", cfg.probe_interface)
            cur = None

        if cur is None:
            if not state.iface_missing_logged:
                log.warning(
                    "interface %r not found in /proc/net/dev; skipping iface stats", cfg.probe_interface
                )
                state.iface_missing_logged = True
        else:
            pinglog_db.insert_iface_stat(conn, ts=ts, iface=cfg.probe_interface, **cur)
            if state.last_iface is not None:
                delta_errs = (cur["rx_errors"] + cur["tx_errors"] + cur["rx_dropped"] + cur["tx_dropped"]) - (
                    state.last_iface["rx_errors"]
                    + state.last_iface["tx_errors"]
                    + state.last_iface["rx_dropped"]
                    + state.last_iface["tx_dropped"]
                )
                if delta_errs >= 10:
                    pinglog_db.insert_event(
                        conn,
                        ts=ts,
                        kind="NIC_ERROR_BURST",
                        target=cfg.probe_interface,
                        detail={"delta": delta_errs},
                    )
            state.last_iface = cur


# --- main --------------------------------------------------------------------


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    cfg = load_config()
    log.info(
        "pinger starting db=%s interval=%ss targets_icmp=%d resolvers=%d tcp=%d iface=%s",
        cfg.db_path,
        cfg.interval_s,
        len(cfg.all_icmp_targets()),
        len(cfg.dns_resolvers),
        len(cfg.tcp_targets),
        cfg.probe_interface,
    )

    conn = pinglog_db.connect(cfg.db_path)
    state = State()

    last_cleanup = 0
    while True:
        cycle_start = pinglog_db.now_ts()
        try:
            if cycle_start - last_cleanup >= 3600:
                pinglog_db.prune(conn, cycle_start, int(os.getenv("RETENTION_DAYS", "90")))
                last_cleanup = cycle_start
            snapshot = monitoring.active(conn)
            cfg = load_config(snapshot["values"])
            run_cycle(conn, cfg, state, cycle_start)
            pinglog_db.finish_cycle(conn, cycle_start)
            pinglog_db.set_meta(conn, "applied_revision", snapshot["revision"])
        except Exception:
            # Catastrophic loop error: log + sleep, never crash the container.
            log.exception("run_cycle crashed; continuing")

        elapsed = pinglog_db.now_ts() - cycle_start
        time.sleep(max(0, cfg.interval_s - elapsed))


if __name__ == "__main__":
    raise SystemExit(main())
