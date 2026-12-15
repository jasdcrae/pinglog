"""Unit tests for probe-output parsers.

No network. No subprocess. Each test feeds a fixture string straight to the
parser. Fixtures model output from Linux ping/dig/curl/traceroute.
"""

from __future__ import annotations

import os
import sys

import pytest

# Make `pinger` importable without depending on PYTHONPATH being set.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from pinger import probes  # noqa: E402

# ---------------------------------------------------------------------------
# ICMP
# ---------------------------------------------------------------------------


@pytest.fixture
def ping_ok_output() -> str:
    return (
        "PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.\n"
        "64 bytes from 1.1.1.1: icmp_seq=1 ttl=58 time=12.1 ms\n"
        "64 bytes from 1.1.1.1: icmp_seq=2 ttl=58 time=11.7 ms\n"
        "64 bytes from 1.1.1.1: icmp_seq=3 ttl=58 time=13.2 ms\n"
        "64 bytes from 1.1.1.1: icmp_seq=4 ttl=58 time=12.4 ms\n"
        "64 bytes from 1.1.1.1: icmp_seq=5 ttl=58 time=11.9 ms\n"
        "\n"
        "--- 1.1.1.1 ping statistics ---\n"
        "5 packets transmitted, 5 received, 0% packet loss, time 4006ms\n"
        "rtt min/avg/max/mdev = 11.700/12.260/13.200/0.520 ms\n"
    )


@pytest.fixture
def ping_full_loss_output() -> str:
    return (
        "PING 10.0.0.99 (10.0.0.99) 56(84) bytes of data.\n"
        "\n"
        "--- 10.0.0.99 ping statistics ---\n"
        "5 packets transmitted, 0 received, 100% packet loss, time 4083ms\n"
    )


@pytest.fixture
def ping_partial_loss_output() -> str:
    return (
        "PING 8.8.8.8 (8.8.8.8) 56(84) bytes of data.\n"
        "64 bytes from 8.8.8.8: icmp_seq=3 ttl=119 time=22.5 ms\n"
        "\n"
        "--- 8.8.8.8 ping statistics ---\n"
        "5 packets transmitted, 1 received, 80% packet loss, time 4080ms\n"
        "rtt min/avg/max/mdev = 22.500/22.500/22.500/0.000 ms\n"
    )


def test_parse_ping_ok(ping_ok_output: str) -> None:
    r = probes.parse_ping_output(ping_ok_output, threshold_ms=500)
    assert r["status"] == "OK"
    assert r["loss_pct"] == 0.0
    assert r["avg_ms"] == pytest.approx(12.260)
    assert r["min_ms"] == pytest.approx(11.700)
    assert r["max_ms"] == pytest.approx(13.200)
    assert r["mdev_ms"] == pytest.approx(0.520)
    assert r["raw_extra"] == {"sent": 5, "received": 5}


def test_parse_ping_full_loss(ping_full_loss_output: str) -> None:
    r = probes.parse_ping_output(ping_full_loss_output, threshold_ms=500)
    assert r["status"] == "FAIL"
    assert r["loss_pct"] == 100.0
    assert r["avg_ms"] is None
    assert r["raw_extra"] == {"sent": 5, "received": 0}


def test_parse_ping_partial_loss(ping_partial_loss_output: str) -> None:
    # Any non-zero loss → SLOW, even if avg under threshold.
    r = probes.parse_ping_output(ping_partial_loss_output, threshold_ms=500)
    assert r["status"] == "SLOW"
    assert r["loss_pct"] == 80.0
    assert r["avg_ms"] == pytest.approx(22.5)
    assert r["raw_extra"] == {"sent": 5, "received": 1}


def test_parse_ping_high_latency_no_loss() -> None:
    out = (
        "PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.\n"
        "--- 1.1.1.1 ping statistics ---\n"
        "5 packets transmitted, 5 received, 0% packet loss, time 4006ms\n"
        "rtt min/avg/max/mdev = 480.0/620.5/810.0/100.0 ms\n"
    )
    r = probes.parse_ping_output(out, threshold_ms=500)
    # No loss but avg > 500ms threshold → SLOW
    assert r["status"] == "SLOW"
    assert r["avg_ms"] == pytest.approx(620.5)


def test_parse_ping_unparseable() -> None:
    r = probes.parse_ping_output("ping: bind: Cannot assign requested address\n", threshold_ms=500)
    assert r["status"] == "FAIL"
    assert r["loss_pct"] == 100.0
    assert r["raw_extra"] is not None and "error" in r["raw_extra"]


# ---------------------------------------------------------------------------
# DNS
# ---------------------------------------------------------------------------


@pytest.fixture
def dig_ok_output() -> str:
    return (
        "\n"
        "; <<>> DiG 9.18.0 <<>> +tries=1 +time=3 @1.1.1.1 google.com\n"
        ";; global options: +cmd\n"
        ";; Got answer:\n"
        ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 12345\n"
        ";; flags: qr rd ra; QUERY: 1, ANSWER: 2, AUTHORITY: 0, ADDITIONAL: 1\n"
        "\n"
        ";; QUESTION SECTION:\n"
        ";google.com.\t\t\tIN\tA\n"
        "\n"
        ";; ANSWER SECTION:\n"
        "google.com.\t\t300\tIN\tA\t203.0.113.8\n"
        "google.com.\t\t300\tIN\tA\t203.0.113.9\n"
        "\n"
        ";; Query time: 12 msec\n"
        ";; SERVER: 1.1.1.1#53(1.1.1.1) (UDP)\n"
        ";; WHEN: Mon Jan 01 00:00:00 UTC 2024\n"
        ";; MSG SIZE  rcvd: 71\n"
    )


@pytest.fixture
def dig_no_answer_output() -> str:
    return (
        "\n"
        "; <<>> DiG 9.18.0 <<>> +tries=1 +time=3 @1.1.1.1 google.com\n"
        ";; global options: +cmd\n"
        ";; connection timed out; no servers could be reached\n"
    )


@pytest.fixture
def dig_slow_output() -> str:
    return (
        ";; Got answer:\n"
        ";; flags: qr rd ra; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1\n"
        "\n"
        ";; ANSWER SECTION:\n"
        "google.com.\t\t300\tIN\tA\t203.0.113.8\n"
        "\n"
        ";; Query time: 2500 msec\n"
        ";; SERVER: 1.1.1.1#53(1.1.1.1) (UDP)\n"
    )


def test_parse_dig_ok(dig_ok_output: str) -> None:
    r = probes.parse_dig_output(dig_ok_output, "google.com")
    assert r["status"] == "OK"
    assert r["avg_ms"] == pytest.approx(12.0)
    assert r["raw_extra"] == {"query": "google.com", "answers": 2}


def test_parse_dig_no_answer(dig_no_answer_output: str) -> None:
    r = probes.parse_dig_output(dig_no_answer_output, "google.com")
    assert r["status"] == "FAIL"
    assert r["raw_extra"] is not None and r["raw_extra"]["answers"] == 0


def test_parse_dig_slow(dig_slow_output: str) -> None:
    r = probes.parse_dig_output(dig_slow_output, "google.com")
    assert r["status"] == "SLOW"
    assert r["avg_ms"] == pytest.approx(2500.0)
    assert r["raw_extra"] is not None and r["raw_extra"]["answers"] == 1


# ---------------------------------------------------------------------------
def test_tcp_connect():
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        assert probes.tcp_probe(f"127.0.0.1:{sock.getsockname()[1]}")["status"] == "OK"
    assert probes.tcp_probe("bad")["status"] == "FAIL"


@pytest.fixture
def traceroute_output():
    return """ 1  192.0.2.1  0.412 ms  0.380 ms  0.371 ms
 2  10.0.0.1  5.211 ms  5.180 ms  5.150 ms
 3  * * *
 4  198.51.100.2  12.5 ms  12.6 ms  12.4 ms
 5  10.0.0.2  15.1 ms  *  16.2 ms
 6  1.1.1.1  14 ms  14 ms  14 ms
"""


def test_parse_traceroute_multi_hop(traceroute_output: str) -> None:
    hops = probes.parse_traceroute_output(traceroute_output)
    assert len(hops) == 6

    assert hops[0] == {"hop": 1, "ip": "192.0.2.1", "rtt": [0.412, 0.380, 0.371]}
    assert hops[1]["hop"] == 2
    assert hops[1]["ip"] == "10.0.0.1"

    # All-stars hop → no IP, no rtts
    assert hops[2] == {"hop": 3, "ip": None, "rtt": []}

    assert hops[3]["ip"] == "198.51.100.2"

    # Partial: 2 rtts (one star)
    assert hops[4]["hop"] == 5
    assert hops[4]["ip"] == "10.0.0.2"
    assert hops[4]["rtt"] == [15.1, 16.2]

    assert hops[5]["ip"] == "1.1.1.1"


def test_parse_traceroute_empty() -> None:
    assert probes.parse_traceroute_output("traceroute to nowhere, 15 hops max\n") == []


# ---------------------------------------------------------------------------
# /proc/net/dev
# ---------------------------------------------------------------------------


@pytest.fixture
def proc_net_dev() -> str:
    return (
        "Inter-|   Receive                                                |  Transmit\n"
        " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
        "    lo: 12345    67    0    0    0     0          0         0    12345    67    0    0    0     0       0          0\n"
        "eth0: 100000   500   3    1    0     0          0         0    200000   600   2    4    0     0       0          0\n"
    )


def test_parse_proc_net_dev_finds_iface(proc_net_dev: str) -> None:
    r = probes.parse_proc_net_dev(proc_net_dev, "eth0")
    assert r is not None
    assert r["rx_bytes"] == 100000
    assert r["rx_packets"] == 500
    assert r["rx_errors"] == 3
    assert r["rx_dropped"] == 1
    assert r["tx_bytes"] == 200000
    assert r["tx_packets"] == 600
    assert r["tx_errors"] == 2
    assert r["tx_dropped"] == 4


def test_parse_proc_net_dev_other_iface(proc_net_dev: str) -> None:
    r = probes.parse_proc_net_dev(proc_net_dev, "lo")
    assert r is not None
    assert r["rx_bytes"] == 12345
    assert r["tx_bytes"] == 12345
    assert r["rx_errors"] == 0


def test_parse_proc_net_dev_missing(proc_net_dev: str) -> None:
    assert probes.parse_proc_net_dev(proc_net_dev, "wlan0") is None
