"""Pure-function analysis for pinglog samples.

No Flask, no DB writes. Everything in here is deterministic and easy to test:
feed it samples + target-set membership, get back classified outages.

Time is in unix seconds. Latencies in ms.
"""

from __future__ import annotations

import os
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class Sample:
    ts: int
    target: str
    probe_type: str  # 'icmp' | 'dns' | 'tcp'
    status: str  # 'OK' | 'SLOW' | 'FAIL'
    avg_ms: float | None
    loss_pct: float | None


@dataclass
class Outage:
    start_ts: int
    end_ts: int | None
    kind: str
    blame: str
    max_latency_ms: float | None
    sample_count: int
    affected_targets: list[str] = field(default_factory=list)
    recovery_end_ts: int | None = None
    notes: str | None = None


# Outage kind constants -----------------------------------------------------

KIND_FULL_OUTAGE = "FULL_OUTAGE"
KIND_TCP_OUTAGE = "TCP_OUTAGE"
KIND_ICMP_ONLY = "ICMP_ONLY"
KIND_DNS_ONLY = "DNS_ONLY"
KIND_PARTIAL = "PARTIAL"
KIND_DEGRADED = "DEGRADED"
KIND_INTERMITTENT = "INTERMITTENT"

ALL_KINDS = (
    KIND_FULL_OUTAGE,
    KIND_TCP_OUTAGE,
    KIND_DEGRADED,
    KIND_INTERMITTENT,
    KIND_DNS_ONLY,
    KIND_ICMP_ONLY,
    KIND_PARTIAL,
)

# Blame constants -----------------------------------------------------------

BLAME_LAN = "LAN"
BLAME_ISP_LAST_MILE = "ISP_LAST_MILE"
BLAME_ISP_BACKBONE = "ISP_BACKBONE"
BLAME_UPSTREAM = "UPSTREAM"
BLAME_INCONCLUSIVE = "INCONCLUSIVE"

ALL_BLAMES = (
    BLAME_LAN,
    BLAME_ISP_LAST_MILE,
    BLAME_ISP_BACKBONE,
    BLAME_UPSTREAM,
    BLAME_INCONCLUSIVE,
)


# Noise floor: how many distinct cycle timestamps must show bad state before
# we accept a window as a real outage. At the default 10s probe interval, 3
# cycles ≈ 30s of degraded behavior. Below that we're firmly in single-sample-
# blip territory (one missed ping, one transient route hiccup) — those aren't
# what the user is hunting. Bumping this higher trades sensitivity for noise:
# 5 = the floor most people would prefer; 3 is a balanced default.
MIN_OUTAGE_CYCLES = 3

# An "intermittent" window needs more than one OK→FAIL→OK transition; a single
# missed ping always produces 2 flips against an otherwise-OK background.
# Real intermittent flapping shows at least 3 distinct FAIL events.
MIN_INTERMITTENT_FAILS = 3
MIN_INTERMITTENT_FLIPS = 4

# Recovery scan ceiling. Empirically, the typical degraded-recovery
# tail (the thing this project was built to capture) resolves within 5-15
# minutes after a full outage clears. 30 minutes gives us comfortable headroom
# while staying well clear of "this is just the next outage" territory. The
# previous 7200s (2h) ceiling caused two bugs: (a) `recovery_inconclusive`
# values stored literally as `end_ts + 7200` showing 2h recovery on any outage
# where the worker reconciled before post-outage data existed, and (b) the
# worker stopped re-evaluating outages whose start_ts fell outside its 60-
# second look-back, freezing those bogus values forever.
RECOVERY_MAX_LOOKFORWARD_S = 1800


# ---------------------------------------------------------------------------
# Rolling baseline
# ---------------------------------------------------------------------------


def rolling_baseline(
    samples: Iterable[Sample],
    target: str,
    probe_type: str,
    window_s: int = 86400,
) -> float | None:
    """Median latency of OK samples for (target, probe_type) in the last
    `window_s` seconds. Returns None when fewer than 30 OK samples are
    available — the caller should fall back to a hard threshold.
    """
    samples = list(samples)
    if not samples:
        return None
    end_ts = max(s.ts for s in samples)
    start_ts = end_ts - window_s
    bag: list[float] = []
    for s in samples:
        if s.target != target or s.probe_type != probe_type:
            continue
        if s.status != "OK":
            continue
        if s.avg_ms is None:
            continue
        if s.ts < start_ts:
            continue
        bag.append(s.avg_ms)
    if len(bag) < 30:
        return None
    return float(statistics.median(bag))


def _build_baseline_map(
    samples: list[Sample],
    targets: Iterable[str],
    probe_types: Iterable[str] = ("icmp", "dns", "tcp"),
    window_s: int = 86400,
) -> dict[tuple[str, str], float | None]:
    out: dict[tuple[str, str], float | None] = {}
    for t in targets:
        for p in probe_types:
            out[(t, p)] = rolling_baseline(samples, t, p, window_s=window_s)
    return out


# ---------------------------------------------------------------------------
# Per-cycle classification
# ---------------------------------------------------------------------------


def _cycle_index(samples: list[Sample]) -> dict[int, list[Sample]]:
    """Group samples by their cycle ts (the exact ts they share)."""
    by_ts: dict[int, list[Sample]] = defaultdict(list)
    for s in samples:
        by_ts[s.ts].append(s)
    return by_ts


def _target_host(target: str) -> str:
    """For TCP probes, target is 'host:port'. Strip the port for set-membership tests."""
    if ":" in target and not target.startswith("["):
        host, _, port = target.rpartition(":")
        # Don't strip when the port doesn't look like an int (e.g. an IPv6 literal).
        if port.isdigit():
            return host
    return target


def _filter(cycle: list[Sample], probe_type: str, targets: set[str]) -> list[Sample]:
    return [s for s in cycle if s.probe_type == probe_type and _target_host(s.target) in targets]


# Maximum gap in seconds for which a temporary healthy blip does not split an outage
BRIDGE_MAX_GAP_S = max(60, 2 * int(os.getenv("INTERVAL_S", "10")))


def kind_for_cycle(
    cycle_samples: list[Sample],
    baselines: dict[tuple[str, str], float | None],
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str] = frozenset(),
    threshold_ms: float = 500.0,
) -> str | None:
    """Classify a single cycle. Returns one of the kind constants or None."""
    # Public reference targets exclude LAN, Edge, and Tailscale targets
    public_targets = external_targets - edge_targets - tailscale_targets
    if not public_targets:
        public_targets = external_targets - tailscale_targets

    pub_icmp = _filter(cycle_samples, "icmp", public_targets)
    pub_dns = _filter(cycle_samples, "dns", public_targets)
    pub_tcp = _filter(cycle_samples, "tcp", public_targets)
    edge_icmp = _filter(cycle_samples, "icmp", edge_targets)

    if not pub_icmp and not pub_dns and not pub_tcp:
        # No external public visibility this cycle — treat as healthy.
        return None

    icmp_fail = [s for s in pub_icmp if s.status == "FAIL"]
    icmp_ok = [s for s in pub_icmp if s.status == "OK"]
    tcp_ok = [s for s in pub_tcp if s.status == "OK"]
    tcp_fail = [s for s in pub_tcp if s.status == "FAIL"]
    dns_ok = [s for s in pub_dns if s.status == "OK"]
    dns_fail = [s for s in pub_dns if s.status == "FAIL"]
    edge_fail = [s for s in edge_icmp if s.status == "FAIL"]

    # 1. FULL_OUTAGE — all public ICMP FAIL, and if TCP is present, all TCP FAIL.
    if pub_icmp and not icmp_ok and all(s.status == "FAIL" for s in pub_icmp):
        if not pub_tcp or (tcp_fail and not tcp_ok):
            return KIND_FULL_OUTAGE
        if tcp_ok:
            return KIND_ICMP_ONLY

    # 2. TCP_OUTAGE — all public TCP FAIL (port 443 web transport unreachable), but ICMP responds.
    if pub_tcp and not tcp_ok and all(s.status == "FAIL" for s in pub_tcp):
        return KIND_TCP_OUTAGE

    # 3. DNS_ONLY — Public DNS resolver failing or timing out (>=2000ms), while ICMP and TCP healthy.
    # Note: Private/Tailscale resolvers are ignored for ISP outage classification.
    if pub_dns:
        dns_degraded = bool(dns_fail) and not dns_ok
        if not dns_degraded:
            for s in pub_dns:
                if s.avg_ms is not None and s.avg_ms >= 2000.0:
                    dns_degraded = True
                    break
        icmp_healthy = (bool(pub_icmp) or bool(tcp_ok)) and not icmp_fail
        tcp_healthy = not pub_tcp or (bool(pub_tcp) and not tcp_fail)
        if dns_degraded and icmp_healthy and tcp_healthy:
            return KIND_DNS_ONLY

    # 4. PARTIAL — some public targets fail while others succeed.
    if (icmp_fail and icmp_ok) or (tcp_fail and tcp_ok):
        return KIND_PARTIAL
    # Edge failure counts as PARTIAL only if at least one public target also fails.
    if edge_fail and (icmp_fail or tcp_fail):
        return KIND_PARTIAL

    # 5. DEGRADED — no FAILs, but majority of public targets are >= 400ms or >= 5x baseline.
    if pub_icmp and not icmp_fail:
        slow_count = 0
        for s in pub_icmp:
            if s.avg_ms is None:
                continue
            base = baselines.get((s.target, "icmp"))
            limit = max((base * 5) if base else 400.0, 400.0)
            if s.avg_ms >= limit or s.avg_ms >= (threshold_ms * 1.5):
                slow_count += 1
        if slow_count >= max(1, (len(pub_icmp) + 1) // 2):
            return KIND_DEGRADED

    return None


# ---------------------------------------------------------------------------
# Blame attribution
# ---------------------------------------------------------------------------


def attribute_blame(
    outage_samples: list[Sample],
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str],
    traceroute_diffs: dict | None = None,
) -> str:
    """Decide a single blame label for the outage window."""
    lan_icmp = [s for s in outage_samples if s.probe_type == "icmp" and s.target in lan_targets]
    edge_icmp = [s for s in outage_samples if s.probe_type == "icmp" and s.target in edge_targets]
    public_targets = external_targets - edge_targets - tailscale_targets
    if not public_targets:
        public_targets = external_targets - tailscale_targets
    pub_samples = [s for s in outage_samples if _target_host(s.target) in public_targets]
    ts_samples = [s for s in outage_samples if _target_host(s.target) in tailscale_targets]

    pub_tcp = [s for s in pub_samples if s.probe_type == "tcp"]
    pub_icmp = [s for s in pub_samples if s.probe_type == "icmp"]
    tcp_all_fail = bool(pub_tcp) and all(s.status == "FAIL" for s in pub_tcp)
    icmp_all_fail = bool(pub_icmp) and all(s.status == "FAIL" for s in pub_icmp)
    all_pub_transport_fail = icmp_all_fail or tcp_all_fail
    pub_any_fail = bool(pub_samples) and any(s.status == "FAIL" for s in pub_samples)
    lan_fail = bool(lan_icmp) and any(s.status == "FAIL" for s in lan_icmp)
    edge_ok = bool(edge_icmp) and any(s.status == "OK" for s in edge_icmp)
    ts_ok = bool(ts_samples) and any(s.status == "OK" for s in ts_samples)

    if lan_fail:
        return BLAME_LAN
    if not lan_icmp or not edge_icmp:
        return BLAME_INCONCLUSIVE
    if all_pub_transport_fail:
        if edge_ok:
            return BLAME_ISP_BACKBONE
        return BLAME_ISP_LAST_MILE
    if ts_ok and pub_any_fail:
        # Tailscale works, but specific public IP(s) failing -> specific upstream route problem
        return BLAME_UPSTREAM
    if pub_any_fail and not lan_fail:
        return BLAME_ISP_LAST_MILE
    return BLAME_INCONCLUSIVE


# ---------------------------------------------------------------------------
# Cycle stitching → outage list
# ---------------------------------------------------------------------------


def _alternation_score(statuses: list[str]) -> int:
    """Count OK/FAIL flips in a sequence. Used to detect intermittent flapping."""
    flips = 0
    last = None
    for s in statuses:
        if s in ("OK", "FAIL"):
            if last is not None and s != last:
                flips += 1
            last = s
    return flips


def _detect_intermittent_window(
    samples: list[Sample],
    *,
    external_targets: set[str],
    window_s: int = 300,
) -> list[tuple[int, int]]:
    """Return [(start, end)] ranges where a single external target alternates
    OK/FAIL within a `window_s` (default 5 min) sliding view.
    """
    if not samples:
        return []
    by_target: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        if s.probe_type == "icmp" and s.target in external_targets:
            by_target[s.target].append(s)

    ranges: list[tuple[int, int]] = []
    for _t, ss in by_target.items():
        ss.sort(key=lambda x: x.ts)
        n = len(ss)
        i = 0
        while i < n:
            j = i
            while j < n and ss[j].ts - ss[i].ts <= window_s:
                j += 1
            window = ss[i:j]
            flips = _alternation_score([s.status for s in window])
            fail_count = sum(1 for s in window if s.status == "FAIL")
            ok_count = sum(1 for s in window if s.status == "OK")
            # Real flapping needs both multiple transitions AND multiple FAIL
            # events. A single bad sample in an OK sea produces flips=2,
            # fail_count=1 — that's noise, not intermittent.
            if flips >= MIN_INTERMITTENT_FLIPS and fail_count >= MIN_INTERMITTENT_FAILS and ok_count >= 1:
                ranges.append((window[0].ts, window[-1].ts))
            i += 1
    # Merge overlapping ranges.
    if not ranges:
        return []
    ranges.sort()
    merged = [ranges[0]]
    for a, b in ranges[1:]:
        last_a, last_b = merged[-1]
        if a <= last_b:
            merged[-1] = (last_a, max(last_b, b))
        else:
            merged.append((a, b))
    return merged


def _recovery_end(
    samples: list[Sample],
    outage_end_ts: int,
    *,
    external_targets: set[str],
    baselines: dict[tuple[str, str], float | None],
    threshold_ms: float,
    max_lookforward: int = RECOVERY_MAX_LOOKFORWARD_S,
    now_ts: int | None = None,
) -> tuple[int | None, str | None]:
    """Locate the recovery end ts after `outage_end_ts`.

    Returns `(recovery_end_ts, note)`. Three outcomes:
      * `(end_ts, None)` — found 3 consecutive clean cycles. The recovery
        completed within the lookforward window.
      * `(None, "recovery_pending")` — ran out of post-outage *data* (not
        time). The caller (worker) should retry on a later tick when more
        samples have arrived. Without this case, the previous behavior was
        to write `end_ts + max_lookforward` as a fake "inconclusive" value
        right after the outage closed, freezing a bogus 2h recovery into
        the row before any post-outage data even existed.
      * `(end_ts + max_lookforward, "recovery_inconclusive")` — genuinely
        could not find a clean window in the full lookforward period.

    `now_ts` is required to distinguish (b) from (c). If omitted (only the
    tests in pure-classifier mode do that), the function falls back to the
    legacy behavior: treat any empty scan as inconclusive.
    """
    if not external_targets:
        return None, None
    horizon = outage_end_ts + max_lookforward
    by_ts: dict[int, list[Sample]] = defaultdict(list)
    for s in samples:
        if _target_host(s.target) not in external_targets:
            continue
        if s.ts <= outage_end_ts:
            continue
        if s.ts > horizon:
            continue
        by_ts[s.ts].append(s)

    def _pending_or_inconclusive() -> tuple[int | None, str | None]:
        # We have no clean streak. Decide: pending (still time) vs inconclusive.
        if now_ts is not None and now_ts < horizon:
            return None, "recovery_pending"
        return horizon, "recovery_inconclusive"

    if not by_ts:
        return _pending_or_inconclusive()

    cycles = sorted(by_ts.keys())
    streak: list[int] = []
    for ts in cycles:
        cs = by_ts[ts]
        clean = True
        for s in cs:
            base = baselines.get((s.target, s.probe_type))
            limit = max((base or 0) * 3, threshold_ms * 1.5) if base else threshold_ms * 1.5
            if s.status == "FAIL" or (s.avg_ms is not None and s.avg_ms >= limit):
                clean = False
                break
        if clean:
            streak.append(ts)
            if len(streak) >= 3:
                return streak[-1], None
        else:
            streak = []
    return _pending_or_inconclusive()


def classify_window(
    samples: list[Sample],
    baselines: dict[tuple[str, str], float | None] | None = None,
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str] = frozenset(),
    threshold_ms: float = 500.0,
    now_ts: int | None = None,
    min_cycles: int = MIN_OUTAGE_CYCLES,
) -> list[Outage]:
    """Walk a chronologically-sorted list of samples and produce a list of
    detected outages.
    """
    if not samples:
        return []
    samples = sorted(samples, key=lambda s: s.ts)
    if baselines is None:
        all_targets = lan_targets | edge_targets | external_targets | tailscale_targets
        baselines = _build_baseline_map(samples, all_targets)

    pub_targets = external_targets - edge_targets - tailscale_targets
    intermittent_ranges = _detect_intermittent_window(
        samples, external_targets=pub_targets if pub_targets else (external_targets - tailscale_targets)
    )

    by_ts = _cycle_index(samples)
    cycles = sorted(by_ts.keys())

    outages: list[dict] = []
    current: dict | None = None

    for ts in cycles:
        cycle = by_ts[ts]
        kind = kind_for_cycle(
            cycle,
            baselines,
            lan_targets=lan_targets,
            edge_targets=edge_targets,
            external_targets=external_targets,
            tailscale_targets=tailscale_targets,
            threshold_ms=threshold_ms,
        )

        if kind is None:
            # Bridging: do not split outage on brief <= 60s recovery
            if current is not None and (ts - current["last_bad_ts"] > BRIDGE_MAX_GAP_S):
                current["end_ts"] = current["last_bad_ts"]
                outages.append(current)
                current = None
            continue

        ext_samples = [s for s in cycle if _target_host(s.target) in (external_targets - tailscale_targets)]
        affected = [s.target for s in ext_samples if s.status != "OK"]
        latencies = [s.avg_ms for s in ext_samples if s.avg_ms is not None]
        max_lat = max(latencies) if latencies else None

        if current is None:
            current = {
                "start_ts": ts,
                "end_ts": ts,
                "last_bad_ts": ts,
                "kinds": {kind},
                "max_latency_ms": max_lat,
                "sample_count": len(cycle),
                "affected": set(affected),
                "samples": list(cycle),
            }
        else:
            current["end_ts"] = ts
            current["last_bad_ts"] = ts
            current["kinds"].add(kind)
            if max_lat is not None:
                if current["max_latency_ms"] is None or max_lat > current["max_latency_ms"]:
                    current["max_latency_ms"] = max_lat
            current["sample_count"] += len(cycle)
            current["affected"].update(affected)
            current["samples"].extend(cycle)

    if current is not None:
        current["end_ts"] = current["last_bad_ts"]
        outages.append(current)

    # Pass 2: fold raw outages that fall inside an intermittent range into a
    # single merged outage covering the full range.
    intermittent_merged: dict[tuple[int, int], dict] = {}
    remaining: list[dict] = []
    for o in outages:
        match = None
        for a, b in intermittent_ranges:
            if not (o["end_ts"] < a or o["start_ts"] > b):
                match = (a, b)
                break
        if match is None:
            remaining.append(o)
            continue
        m = intermittent_merged.get(match)
        if m is None:
            intermittent_merged[match] = {
                "start_ts": match[0],
                "end_ts": match[1],
                "kinds": {KIND_INTERMITTENT},
                "max_latency_ms": o["max_latency_ms"],
                "sample_count": o["sample_count"],
                "affected": set(o["affected"]),
                "samples": list(o["samples"]),
            }
        else:
            if o["max_latency_ms"] is not None and (
                m["max_latency_ms"] is None or o["max_latency_ms"] > m["max_latency_ms"]
            ):
                m["max_latency_ms"] = o["max_latency_ms"]
            m["sample_count"] += o["sample_count"]
            m["affected"].update(o["affected"])
            m["samples"].extend(o["samples"])

    finished: list[Outage] = []
    for o in list(intermittent_merged.values()) + remaining:
        # Noise gate: drop windows that didn't span the minimum number of distinct probe cycles.
        distinct_cycles = len({s.ts for s in o["samples"]})
        if distinct_cycles < min_cycles:
            continue

        k = _pick_kind(o["kinds"])

        blame = attribute_blame(
            o["samples"],
            lan_targets=lan_targets,
            edge_targets=edge_targets,
            external_targets=external_targets,
            tailscale_targets=tailscale_targets,
        )

        rec_end, rec_note = _recovery_end(
            samples,
            o["end_ts"],
            external_targets=external_targets - tailscale_targets,
            baselines=baselines,
            threshold_ms=threshold_ms,
            now_ts=now_ts,
        )

        out = Outage(
            start_ts=o["start_ts"],
            end_ts=o["end_ts"],
            kind=k,
            blame=blame,
            max_latency_ms=o["max_latency_ms"],
            sample_count=o["sample_count"],
            affected_targets=sorted(o["affected"]),
            recovery_end_ts=rec_end,
            notes=rec_note,
        )
        out.notes = likely_cause(
            out,
            lan_targets=lan_targets,
            edge_targets=edge_targets,
            external_targets=external_targets,
            tailscale_targets=tailscale_targets,
            existing_note=rec_note,
        )
        finished.append(out)
    return finished


def _pick_kind(kinds: set[str]) -> str:
    """Pick the most severe kind from the set."""
    priority = [
        KIND_FULL_OUTAGE,
        KIND_TCP_OUTAGE,
        KIND_PARTIAL,
        KIND_ICMP_ONLY,
        KIND_DNS_ONLY,
        KIND_DEGRADED,
        KIND_INTERMITTENT,
    ]
    for k in priority:
        if k in kinds:
            return k
    return next(iter(kinds))


# ---------------------------------------------------------------------------
# Human-readable narrative
# ---------------------------------------------------------------------------


def likely_cause(
    outage: Outage,
    *,
    lan_targets: set[str],
    edge_targets: set[str],
    external_targets: set[str],
    tailscale_targets: set[str] = frozenset(),
    existing_note: str | None = None,
) -> str:
    """Single-sentence human explanation, prefixed by the recovery note if any."""
    prefix = f"[{existing_note}] " if existing_note else ""
    k = outage.kind
    b = outage.blame
    if k == KIND_FULL_OUTAGE and b == BLAME_ISP_LAST_MILE:
        return prefix + (
            "ISP last-mile failure — all external paths failed simultaneously while LAN remained healthy."
        )
    if k == KIND_FULL_OUTAGE and b == BLAME_ISP_BACKBONE:
        return prefix + (
            "ISP backbone outage — edge router reachable but every public destination is unreachable."
        )
    if k == KIND_FULL_OUTAGE and b == BLAME_LAN:
        return prefix + "LAN failure — the local network or edge link is down."
    if k == KIND_TCP_OUTAGE:
        return prefix + (
            "TCP connections to all calibrated destinations failed. Check network and filtering policies."
        )
    if k == KIND_ICMP_ONLY:
        return prefix + (
            "ICMP-only degradation — TCP and DNS healthy. Possible carrier ICMP deprioritization under load."
        )
    if k == KIND_DNS_ONLY:
        return prefix + (
            "DNS-only degradation — name resolution is slow/failing while raw connectivity is intact."
        )
    if k == KIND_PARTIAL:
        return prefix + (
            "Partial outage — some destinations unreachable while others stay "
            "online; likely a route or peering issue."
        )
    if k == KIND_DEGRADED:
        return prefix + (
            "Degraded latency — external paths respond but at multiples of the rolling baseline."
        )
    if k == KIND_INTERMITTENT:
        return prefix + (
            "Intermittent connectivity — external targets are flapping between OK and FAIL within minutes."
        )
    return prefix + f"{k} ({b}) — see samples for details."


# ---------------------------------------------------------------------------
# sqlite3.Row → Sample helpers (used by worker + api)
# ---------------------------------------------------------------------------


def row_to_sample(row) -> Sample:
    return Sample(
        ts=int(row["ts"]),
        target=row["target"],
        probe_type=row["probe_type"],
        status=row["status"],
        avg_ms=row["avg_ms"],
        loss_pct=row["loss_pct"],
    )
