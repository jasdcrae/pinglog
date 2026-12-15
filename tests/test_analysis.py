"""Tests for web.analysis — pure-function classification + blame + recovery."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from web.analysis import (  # noqa: E402
    BLAME_INCONCLUSIVE,
    BLAME_ISP_BACKBONE,
    BLAME_ISP_LAST_MILE,
    BLAME_LAN,
    BLAME_UPSTREAM,
    KIND_DEGRADED,
    KIND_DNS_ONLY,
    KIND_FULL_OUTAGE,
    KIND_ICMP_ONLY,
    KIND_INTERMITTENT,
    KIND_PARTIAL,
    KIND_TCP_OUTAGE,
    Sample,
    attribute_blame,
    classify_window,
    rolling_baseline,
)

LAN = {"192.0.2.1"}
EDGE = {"198.51.100.2"}
PUBLIC = {"1.1.1.1", "8.8.8.8", "9.9.9.9"}
TS = {"100.64.0.1"}
EXTERNAL = EDGE | PUBLIC


# ---------------------------------------------------------------------------
# Sample builders
# ---------------------------------------------------------------------------


def s_ok(ts, target, probe="icmp", avg=20.0):
    return Sample(ts=ts, target=target, probe_type=probe, status="OK", avg_ms=avg, loss_pct=0.0)


def s_fail(ts, target, probe="icmp"):
    return Sample(ts=ts, target=target, probe_type=probe, status="FAIL", avg_ms=None, loss_pct=100.0)


def s_slow(ts, target, probe="icmp", avg=900.0):
    return Sample(ts=ts, target=target, probe_type=probe, status="OK", avg_ms=avg, loss_pct=0.0)


def _full_outage_samples(n=30, step=10, start=1000):
    out = []
    for i in range(n):
        ts = start + i * step
        out.append(s_ok(ts, "192.0.2.1"))
        out.append(s_fail(ts, "198.51.100.2"))
        for p in PUBLIC:
            out.append(s_fail(ts, p, "icmp"))
            out.append(s_fail(ts, p, "dns"))
            out.append(s_fail(ts, f"{p}:443", "tcp"))
    return out


# ---------------------------------------------------------------------------
# Kind classification
# ---------------------------------------------------------------------------


def test_classify_full_outage():
    samples = _full_outage_samples()
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert len(res) == 1
    out = res[0]
    assert out.kind == KIND_FULL_OUTAGE
    assert out.blame == BLAME_ISP_LAST_MILE
    assert set(out.affected_targets) >= PUBLIC


def test_classify_icmp_only():
    samples = []
    for i in range(20):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        for p in PUBLIC:
            samples.append(s_fail(ts, p, "icmp"))
            samples.append(s_ok(ts, p, "dns", avg=30.0))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res, "expected at least one outage"
    assert any(o.kind == KIND_ICMP_ONLY for o in res)


def test_classify_dns_only():
    samples = []
    for i in range(20):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_fail(ts, p, "dns"))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    assert any(o.kind == KIND_DNS_ONLY for o in res)


def test_classify_partial():
    samples = []
    for i in range(15):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        samples.append(s_fail(ts, "1.1.1.1"))
        samples.append(s_ok(ts, "8.8.8.8", avg=20.0))
        samples.append(s_ok(ts, "9.9.9.9", avg=20.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    assert any(o.kind == KIND_PARTIAL for o in res)


def test_classify_degraded():
    samples = []
    for i in range(15):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        for p in PUBLIC:
            samples.append(s_slow(ts, p, avg=1500.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    assert any(o.kind == KIND_DEGRADED for o in res)


def test_classify_intermittent_overrides():
    samples = []
    for i in range(30):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        status_fail = i % 2 == 0
        for p in PUBLIC:
            if status_fail:
                samples.append(s_fail(ts, p))
            else:
                samples.append(s_ok(ts, p, avg=20.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    assert any(o.kind == KIND_INTERMITTENT for o in res)


def test_clean_baseline_yields_no_outage():
    samples = []
    for i in range(60):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_ok(ts, p, "dns", avg=30.0))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == []


# ---------------------------------------------------------------------------
# Blame attribution
# ---------------------------------------------------------------------------


def _samples_at(ts, recipe):
    """Helper: recipe is a list of (target, probe, status) tuples."""
    out = []
    for target, probe, status in recipe:
        if status == "OK":
            out.append(s_ok(ts, target, probe))
        else:
            out.append(s_fail(ts, target, probe))
    return out


def test_blame_lan():
    samples = _samples_at(
        100,
        [
            ("192.0.2.1", "icmp", "FAIL"),
            ("198.51.100.2", "icmp", "FAIL"),
            ("1.1.1.1", "icmp", "FAIL"),
        ],
    )
    assert (
        attribute_blame(
            samples,
            lan_targets=LAN,
            edge_targets=EDGE,
            external_targets=EXTERNAL,
            tailscale_targets=TS,
        )
        == BLAME_LAN
    )


def test_blame_isp_last_mile():
    samples = _samples_at(
        100,
        [
            ("192.0.2.1", "icmp", "OK"),
            ("198.51.100.2", "icmp", "FAIL"),
            ("1.1.1.1", "icmp", "FAIL"),
            ("8.8.8.8", "icmp", "FAIL"),
            ("9.9.9.9", "icmp", "FAIL"),
        ],
    )
    assert (
        attribute_blame(
            samples,
            lan_targets=LAN,
            edge_targets=EDGE,
            external_targets=EXTERNAL,
            tailscale_targets=TS,
        )
        == BLAME_ISP_LAST_MILE
    )


def test_blame_isp_backbone():
    samples = _samples_at(
        100,
        [
            ("192.0.2.1", "icmp", "OK"),
            ("198.51.100.2", "icmp", "OK"),
            ("1.1.1.1", "icmp", "FAIL"),
            ("8.8.8.8", "icmp", "FAIL"),
            ("9.9.9.9", "icmp", "FAIL"),
        ],
    )
    assert (
        attribute_blame(
            samples,
            lan_targets=LAN,
            edge_targets=EDGE,
            external_targets=EXTERNAL,
            tailscale_targets=TS,
        )
        == BLAME_ISP_BACKBONE
    )


def test_blame_upstream():
    samples = _samples_at(
        100,
        [
            ("192.0.2.1", "icmp", "OK"),
            ("198.51.100.2", "icmp", "OK"),
            ("100.64.0.1", "icmp", "OK"),  # tailscale peer
            ("1.1.1.1", "icmp", "FAIL"),
            ("8.8.8.8", "icmp", "OK"),
            ("9.9.9.9", "icmp", "OK"),
        ],
    )
    assert (
        attribute_blame(
            samples,
            lan_targets=LAN,
            edge_targets=EDGE,
            external_targets=EXTERNAL | TS,
            tailscale_targets=TS,
        )
        == BLAME_UPSTREAM
    )


def test_blame_inconclusive():
    # Only LAN OK and edge OK, no fails.
    samples = _samples_at(
        100,
        [
            ("192.0.2.1", "icmp", "OK"),
            ("198.51.100.2", "icmp", "OK"),
        ],
    )
    assert (
        attribute_blame(
            samples,
            lan_targets=LAN,
            edge_targets=EDGE,
            external_targets=EXTERNAL,
            tailscale_targets=TS,
        )
        == BLAME_INCONCLUSIVE
    )


# ---------------------------------------------------------------------------
# Rolling baseline
# ---------------------------------------------------------------------------


def test_rolling_baseline_returns_none_below_threshold():
    # Only 10 OK samples — below the 30 needed.
    samples = [s_ok(1000 + i, "1.1.1.1", avg=15.0) for i in range(10)]
    assert rolling_baseline(samples, "1.1.1.1", "icmp") is None


def test_rolling_baseline_returns_median_with_enough_data():
    samples = [s_ok(1000 + i, "1.1.1.1", avg=20.0) for i in range(40)]
    samples += [s_ok(1000 + i, "1.1.1.1", avg=40.0) for i in range(40)]
    base = rolling_baseline(samples, "1.1.1.1", "icmp")
    assert base is not None
    assert 19 <= base <= 41


def test_rolling_baseline_ignores_other_target():
    samples = [s_ok(1000 + i, "1.1.1.1", avg=20.0) for i in range(40)]
    assert rolling_baseline(samples, "8.8.8.8", "icmp") is None


# ---------------------------------------------------------------------------
# Recovery detection
# ---------------------------------------------------------------------------


def test_recovery_clean_after_full_outage():
    samples = _full_outage_samples(n=20, step=10, start=1000)
    # Then add 10 clean cycles after the outage ends.
    last_bad = 1000 + 19 * 10
    for i in range(1, 11):
        ts = last_bad + i * 10
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_ok(ts, p, "dns", avg=30.0))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
        samples.append(s_ok(ts, "198.51.100.2"))
        samples.append(s_ok(ts, "192.0.2.1"))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    out = res[0]
    assert out.recovery_end_ts is not None
    assert out.recovery_end_ts <= last_bad + 11 * 10
    # The recovery note should NOT be inconclusive.
    assert "recovery_inconclusive" not in (out.notes or "")


def test_recovery_inconclusive_when_no_clean_window():
    # Outage extends + no recovery samples at all afterwards.
    samples = _full_outage_samples(n=10, step=10, start=1000)
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res
    out = res[0]
    # No samples after outage AND no `now_ts` supplied → legacy "inconclusive"
    # behavior: cap recovery at end_ts + RECOVERY_MAX_LOOKFORWARD_S (1800s).
    # Worker-driven calls pass `now_ts` and instead receive a `recovery_pending`
    # signal — exercised by the new test below.
    from web.analysis import RECOVERY_MAX_LOOKFORWARD_S

    assert out.recovery_end_ts == out.end_ts + RECOVERY_MAX_LOOKFORWARD_S
    assert "recovery_inconclusive" in (out.notes or "")


# ---------------------------------------------------------------------------
# Classifier regressions: single-sample noise + pending recovery
# ---------------------------------------------------------------------------


def _good_cycle(ts):
    out = [s_ok(ts, "192.0.2.1"), s_ok(ts, "198.51.100.2")]
    for p in PUBLIC:
        out.append(s_ok(ts, p, "icmp", avg=18.0))
    return out


def _bad_cycle(ts):
    out = [s_ok(ts, "192.0.2.1"), s_fail(ts, "198.51.100.2")]
    for p in PUBLIC:
        out.append(s_fail(ts, p))
    return out


def _partial_cycle(ts, bad_target="1.1.1.1"):
    """One external target FAILs while the rest are OK — the classic shape that
    produced 0-second INTERMITTENT outages."""
    out = [s_ok(ts, "192.0.2.1"), s_ok(ts, "198.51.100.2")]
    for p in PUBLIC:
        if p == bad_target:
            out.append(s_fail(ts, p))
        else:
            out.append(s_ok(ts, p, "icmp", avg=18.0))
    return out


def test_single_bad_sample_does_not_create_outage():
    """one isolated bad cycle between OK cycles must NOT produce
    an outage. This is the exact false-positive pattern that produced 4
    zero-second INTERMITTENT outages in production."""
    samples: list[Sample] = []
    for i in range(20):
        ts = 1000 + i * 10
        if i == 10:
            samples.extend(_partial_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == [], f"expected no outage from a single bad cycle, got {res}"


def test_two_consecutive_bad_cycles_does_not_create_outage():
    """Below MIN_OUTAGE_CYCLES — still noise."""
    samples: list[Sample] = []
    for i in range(20):
        ts = 1000 + i * 10
        if i in (10, 11):
            samples.extend(_partial_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == []


def test_three_consecutive_bad_cycles_creates_outage():
    """≥ MIN_OUTAGE_CYCLES — must produce an outage."""
    samples: list[Sample] = []
    for i in range(20):
        ts = 1000 + i * 10
        if i in (10, 11, 12):
            samples.extend(_bad_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert len(res) == 1
    out = res[0]
    assert out.kind == KIND_FULL_OUTAGE
    assert out.end_ts - out.start_ts == 20  # 3 cycles at 10s = 20s span (1100-1120)


def test_two_isolated_blips_do_not_become_intermittent():
    """two isolated FAILs (8 minutes apart, surrounded by OKs)
    each produced a 0-second outage that the intermittent detector then
    relabeled. Real flapping needs ≥3 distinct FAIL events inside a single
    5-minute window."""
    samples: list[Sample] = []
    for i in range(60):
        ts = 1000 + i * 10
        if i in (5, 55):  # two blips far apart
            samples.extend(_partial_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == [], f"expected no outage; got {res}"


def test_real_flapping_within_5min_is_intermittent():
    """3+ FAIL events in a 5-minute window with OKs in between → INTERMITTENT
    that spans the whole flapping range (not 3 single-cycle outages)."""
    samples: list[Sample] = []
    for i in range(60):
        ts = 1000 + i * 10
        # FAIL on cycles 10, 13, 16, 19 — well within 5 min, 4 distinct FAILs
        if i in (10, 13, 16, 19):
            samples.extend(_partial_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert len(res) == 1
    out = res[0]
    assert out.kind == KIND_INTERMITTENT
    # Range starts at first FAIL, ends at last FAIL — should span the whole
    # flapping interval, not be 0-second.
    assert out.end_ts - out.start_ts >= 90


def test_recovery_pending_when_no_post_outage_data_yet():
    """The 2h-recovery bug: recovery scan called immediately after outage
    close has no post-outage data. Must return pending, NOT a hard
    +max_lookforward value."""
    samples: list[Sample] = []
    for i in range(20):
        ts = 1000 + i * 10
        if i >= 10:
            samples.extend(_bad_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    end_of_data = 1000 + 19 * 10  # = 1190
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
        now_ts=end_of_data + 5,  # < end_ts + max_lookforward → still time
    )
    assert len(res) == 1
    out = res[0]
    assert out.recovery_end_ts is None
    assert "recovery_pending" in (out.notes or "")


def test_recovery_resolves_once_post_outage_data_arrives():
    """As post-outage cycles accumulate, the next classify_window pass
    must produce a real recovery_end_ts. This is what the worker's
    second-pass re-evaluation relies on."""
    samples: list[Sample] = []
    # Outage from i=10..12, then 30 good cycles after
    for i in range(43):
        ts = 1000 + i * 10
        if i in (10, 11, 12):
            samples.extend(_bad_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    now_ts = 1000 + 42 * 10 + 5
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
        now_ts=now_ts,
    )
    assert len(res) == 1
    out = res[0]
    assert out.recovery_end_ts is not None
    assert "recovery_pending" not in (out.notes or "")
    assert "recovery_inconclusive" not in (out.notes or "")
    # Three clean cycles after outage close at 1120 = 1130, 1140, 1150
    assert out.recovery_end_ts == 1150


def test_recovery_inconclusive_after_lookforward_expires():
    """If max_lookforward genuinely elapses without 3 clean cycles, the row
    gets the +max_lookforward cap (the legacy behavior, but now firing only
    when it actually means something)."""
    samples: list[Sample] = []
    for i in range(20):
        ts = 1000 + i * 10
        if i >= 10:
            samples.extend(_bad_cycle(ts))
        else:
            samples.extend(_good_cycle(ts))
    end_outage = 1000 + 19 * 10  # = 1190; outage runs to here
    from web.analysis import RECOVERY_MAX_LOOKFORWARD_S as MAX

    # now_ts is well past end_outage + MAX → caller knows no further data is coming.
    now_ts = end_outage + MAX + 1
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
        now_ts=now_ts,
    )
    assert len(res) == 1
    out = res[0]
    assert out.recovery_end_ts == end_outage + MAX
    assert "recovery_inconclusive" in (out.notes or "")


def test_classify_tcp_outage():
    """All public TCP (port 443) probes fail while ICMP pings succeed."""
    samples = []
    for i in range(15):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_ok(ts, p, "dns", avg=25.0))
            samples.append(s_fail(ts, f"{p}:443", "tcp"))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res, "expected an outage"
    assert any(o.kind == KIND_TCP_OUTAGE for o in res)
    assert any(o.blame == BLAME_ISP_BACKBONE for o in res)


def test_bridge_short_recovery_under_60s():
    """A brief recovery of <= 60s does not split an outage into two."""
    samples = []
    # 5 bad cycles (1000 - 1040)
    for i in range(5):
        ts = 1000 + i * 10
        samples.extend(_bad_cycle(ts))
    # 2 good cycles (1050, 1060) = 20s recovery (< 60s)
    for i in range(2):
        ts = 1050 + i * 10
        samples.extend(_good_cycle(ts))
    # 5 bad cycles (1070 - 1110)
    for i in range(5):
        ts = 1070 + i * 10
        samples.extend(_bad_cycle(ts))
    # 4 good cycles at the end
    for i in range(4):
        ts = 1120 + i * 10
        samples.extend(_good_cycle(ts))

    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    # The outage should be bridged into a single outage spanning 1000 to 1110
    assert len(res) == 1
    out = res[0]
    assert out.start_ts == 1000
    assert out.end_ts == 1110


def test_edge_failure_alone_does_not_trigger_outage():
    """If edge target (e.g. decommissioned 198.51.100.2) fails while all public targets succeed,
    no outage is triggered."""
    samples = []
    for i in range(30):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_fail(ts, "198.51.100.2"))  # edge fails
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_ok(ts, p, "dns", avg=25.0))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == [], "isolated edge failure should not trigger an outage"


def test_tailscale_dns_failure_ignored_for_isp_outage():
    """If a Tailscale private resolver fails while public DNS and ICMP/TCP succeed,
    no ISP outage is triggered."""
    samples = []
    for i in range(20):
        ts = 1000 + i * 10
        samples.append(s_ok(ts, "192.0.2.1"))
        samples.append(s_ok(ts, "198.51.100.2"))
        samples.append(s_fail(ts, "100.64.0.1", "dns"))  # tailscale/pihole fails
        for p in PUBLIC:
            samples.append(s_ok(ts, p, "icmp", avg=20.0))
            samples.append(s_ok(ts, p, "dns", avg=25.0))
            samples.append(s_ok(ts, f"{p}:443", "tcp", avg=25.0))
    res = classify_window(
        samples,
        lan_targets=LAN,
        edge_targets=EDGE,
        external_targets=EXTERNAL,
        tailscale_targets=TS,
    )
    assert res == [], "private tailscale resolver failure should not trigger an ISP outage"
