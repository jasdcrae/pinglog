"""Probe functions.

Every probe is a pure-ish function returning a dict with stable keys. Probes
NEVER raise on operational failure — they encode failure in `status='FAIL'`
and stash the error in `raw_extra['error']`. This is so the orchestration
loop in pinger.py can always insert a sample row regardless of probe outcome.

The parsers (`parse_ping_output`, `parse_dig_output`,
`parse_traceroute_output`, `parse_proc_net_dev`) are split out as the only
real test surface — they're fed fixture strings in tests/test_probes.py.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any

# ---- shared shape -----------------------------------------------------------

_EMPTY_SAMPLE: dict[str, Any] = {
    "status": "FAIL",
    "min_ms": None,
    "avg_ms": None,
    "max_ms": None,
    "mdev_ms": None,
    "loss_pct": 100.0,
    "raw_extra": None,
}


def _fail(error: str, **extra: Any) -> dict[str, Any]:
    out = dict(_EMPTY_SAMPLE)
    raw: dict[str, Any] = {"error": error}
    raw.update(extra)
    out["raw_extra"] = raw
    return out


# ---- ICMP -------------------------------------------------------------------

_RE_PING_STATS = re.compile(
    r"(\d+)\s+packets transmitted,\s+(\d+)\s+(?:packets\s+)?received,"
    r"(?:.*?)\s(\d+(?:\.\d+)?)%\s+packet loss",
    re.DOTALL,
)
_RE_PING_RTT = re.compile(
    r"rtt min/avg/max/(?:mdev|stddev)\s*=\s*"
    r"([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)\s*ms"
)


def parse_ping_output(stdout: str, threshold_ms: float) -> dict[str, Any]:
    """Parse `ping -c N` output. Threshold drives the SLOW classification."""
    stats = _RE_PING_STATS.search(stdout)
    if not stats:
        return _fail("ping output unparseable", raw=stdout[:200])
    sent = int(stats.group(1))
    received = int(stats.group(2))
    loss = float(stats.group(3))

    rtt = _RE_PING_RTT.search(stdout)
    if rtt:
        mn, avg, mx, md = (float(rtt.group(i)) for i in (1, 2, 3, 4))
    else:
        mn = avg = mx = md = None  # type: ignore[assignment]

    if loss >= 100.0:
        status = "FAIL"
    elif loss > 0.0 or (avg is not None and avg >= threshold_ms):
        status = "SLOW"
    else:
        status = "OK"

    return {
        "status": status,
        "min_ms": mn,
        "avg_ms": avg,
        "max_ms": mx,
        "mdev_ms": md,
        "loss_pct": loss,
        "raw_extra": {"sent": sent, "received": received},
    }


def icmp_probe(target: str, *, threshold_ms: float = 500.0) -> dict[str, Any]:
    """5 pings @ 200ms interval = ~1s, ~5pps (under the 10pps aggregate cap)."""
    try:
        proc = subprocess.run(
            ["ping", "-c", "5", "-i", "0.2", "-W", "3", "-n", target],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        return _fail(f"timeout: {exc}")
    except FileNotFoundError as exc:
        return _fail(f"binary missing: {exc}")
    except OSError as exc:
        return _fail(f"oserror: {exc}")

    # `ping` exits 1 on 100% loss but still prints stats — parse stdout regardless.
    return parse_ping_output(proc.stdout, threshold_ms=threshold_ms)


# ---- DNS --------------------------------------------------------------------

_RE_DIG_TIME = re.compile(r";; Query time:\s+(\d+)\s+msec")
_RE_DIG_ANSWER_HDR = re.compile(r";; ANSWER SECTION:")


def parse_dig_output(stdout: str, query: str) -> dict[str, Any]:
    """Count answer rows below `;; ANSWER SECTION:` and read Query time."""
    answers = 0
    in_answer = False
    for line in stdout.splitlines():
        if _RE_DIG_ANSWER_HDR.search(line):
            in_answer = True
            continue
        if in_answer:
            if not line.strip():
                in_answer = False
                continue
            if line.startswith(";"):
                in_answer = False
                continue
            answers += 1

    t = _RE_DIG_TIME.search(stdout)
    query_ms: float | None = float(t.group(1)) if t else None

    if answers <= 0:
        status = "FAIL"
    elif query_ms is not None and query_ms >= 1000:
        status = "SLOW"
    else:
        status = "OK"

    return {
        "status": status,
        "min_ms": None,
        "avg_ms": query_ms,
        "max_ms": None,
        "mdev_ms": None,
        "loss_pct": None,
        "raw_extra": {"query": query, "answers": answers},
    }


def dns_probe(resolver: str, query: str = "example.org") -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["dig", "+tries=1", "+time=3", f"@{resolver}", query],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired as exc:
        return _fail(f"timeout: {exc}")
    except FileNotFoundError as exc:
        return _fail(f"binary missing: {exc}")
    except OSError as exc:
        return _fail(f"oserror: {exc}")

    return parse_dig_output(proc.stdout, query)


# ---- TCP --------------------------------------------------------------------


def tcp_probe(host_port: str) -> dict[str, Any]:
    """Measure just the TCP handshake, independent of HTTP and TLS."""
    import socket
    import time

    host, _, port = host_port.rpartition(":")
    started = time.monotonic()
    try:
        with socket.create_connection((host, int(port)), timeout=4):
            elapsed = (time.monotonic() - started) * 1000
    except (OSError, ValueError, OverflowError):
        return _fail("TCP connection failed")
    return {
        **_EMPTY_SAMPLE,
        "status": "SLOW" if elapsed >= 1500 else "OK",
        "avg_ms": elapsed,
        "loss_pct": 0.0,
    }


# Example traceroute output
#   " 1  192.0.2.1  0.412 ms  0.380 ms  0.371 ms"
#   " 5  * * *"
#   " 7  10.0.0.1  12.3 ms  *  15.1 ms"
# We grab the leading hop number, then collect IPs and RTTs from the rest.
_RE_HOP_HEAD = re.compile(r"^\s+(\d+)\s+(.*)$")
_RE_IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_RE_IPV6 = re.compile(r"\b([0-9a-fA-F:]+:[0-9a-fA-F:]+)\b")
_RE_RTT = re.compile(r"([\d.]+)\s*ms")


def parse_traceroute_output(stdout: str) -> list[dict[str, Any]]:
    hops: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        m = _RE_HOP_HEAD.match(line)
        if not m:
            continue
        hop_n = int(m.group(1))
        rest = m.group(2)

        # First IP in the rest of the line — `-n` keeps these numeric.
        ip_match = _RE_IPV4.search(rest)
        if ip_match:
            ip: str | None = ip_match.group(1)
        else:
            ip6 = _RE_IPV6.search(rest)
            ip = ip6.group(1) if ip6 else None

        rtts = [float(x) for x in _RE_RTT.findall(rest)]

        hops.append({"hop": hop_n, "ip": ip, "rtt": rtts})
    return hops


def traceroute_probe(target: str) -> list[dict[str, Any]]:
    """Returns a list of hop dicts, or [] on probe failure."""
    try:
        proc = subprocess.run(
            ["traceroute", "-n", "-m", "15", "-w", "1", "-q", "1", target],
            capture_output=True,
            text=True,
            timeout=18,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return []

    return parse_traceroute_output(proc.stdout)


# ---- Interface stats --------------------------------------------------------

# /proc/net/dev columns after the iface name:
# rx_bytes rx_packets rx_errs rx_drop rx_fifo rx_frame rx_compressed rx_multicast
# tx_bytes tx_packets tx_errs tx_drop tx_fifo tx_colls tx_carrier tx_compressed
_IFACE_COLS = (
    "rx_bytes",
    "rx_packets",
    "rx_errors",
    "rx_dropped",
    "rx_fifo",
    "rx_frame",
    "rx_compressed",
    "rx_multicast",
    "tx_bytes",
    "tx_packets",
    "tx_errors",
    "tx_dropped",
    "tx_fifo",
    "tx_colls",
    "tx_carrier",
    "tx_compressed",
)


def parse_proc_net_dev(content: str, iface: str) -> dict[str, int] | None:
    """Return the 8 counters we care about for `iface`, or None if not found."""
    needle = f"{iface}:"
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line.startswith(needle):
            continue
        _, _, rest = line.partition(":")
        parts = rest.split()
        if len(parts) < 16:
            return None
        values = dict(zip(_IFACE_COLS, (int(p) for p in parts[:16]), strict=True))
        return {
            "rx_bytes": values["rx_bytes"],
            "tx_bytes": values["tx_bytes"],
            "rx_packets": values["rx_packets"],
            "tx_packets": values["tx_packets"],
            "rx_errors": values["rx_errors"],
            "tx_errors": values["tx_errors"],
            "rx_dropped": values["rx_dropped"],
            "tx_dropped": values["tx_dropped"],
        }
    return None


def read_iface_stats(iface: str) -> dict[str, int] | None:
    try:
        with open("/proc/net/dev") as f:
            return parse_proc_net_dev(f.read(), iface)
    except OSError:
        return None
