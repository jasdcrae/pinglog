import json
import sys
import time
from pathlib import Path

import pytest

import monitoring as m
import pinglog_db as db
from pinger import pinger
from scripts import setup, wizard
from web.app import create_app
from web.worker import reconcile_once


def put(client, values, revision, **headers):
    return client.put("/api/settings", json=values, headers={"X-Pinglog-Revision": revision, **headers})


def test_wizard_discovery(monkeypatch, tmp_path):
    source = tmp_path / "resolv.conf"
    source.write_text("nameserver 127.0.0.53\nnameserver 10.1.1.2\nnameserver ::1\nnameserver 10.1.1.2\n")
    assert wizard.discover_dns("eth0", [source]) == ["10.1.1.2"]
    monkeypatch.setattr(wizard.shutil, "which", lambda key: key)

    class Route:
        stdout = " 1  10.1.1.1  1 ms\n 2  *\n 3  198.51.100.10  5 ms\n 4  1.1.1.1  6 ms"

    monkeypatch.setattr(wizard.subprocess, "run", lambda *a, **kw: Route())
    assert wizard.edge_candidate("1.1.1.1", ["10.1.1.1"]) == "198.51.100.10"
    monkeypatch.setattr(wizard, "discover_dns", lambda iface: ["10.1.1.2"])
    answers = {
        "Monitor detected": "y",
        "Try traceroute": "y",
        "Monitor 198": "y",
        "Give devices": "y",
        "10.1.1.2": "AdGuard Home",
        "Extra public": "8.8.4.4",
        "Other LAN": "10.1.1.3",
        "VPN or": "100.64.0.8",
    }
    monkeypatch.setattr(
        "builtins.input", lambda q: next((v for k, v in answers.items() if q.startswith(k)), "")
    )
    result = wizard.wizard(
        setup.parse(Path(".env.example")), {"TZ": "UTC", "LAN_TARGETS": "10.1.1.1", "PROBE_INTERFACE": "eth0"}
    )
    setup.configure(result, {})
    assert result["PRIVATE_DNS"] == "10.1.1.2"
    assert result["EDGE_TARGETS"] == "198.51.100.10"
    assert "8.8.4.4" in result["PUBLIC_TARGETS"]
    assert m.from_env(result)["names"] == {"10.1.1.2": "AdGuard Home"}
    assert result["TAILSCALE_TARGETS"] == "100.64.0.8"
    assert result["LOCAL_TARGETS"] == "10.1.1.3"
    assert result["NTFY_TOPIC"] == ""
    assert result["WEB_BIND"] == "127.0.0.1"
    monkeypatch.setattr("builtins.input", lambda q: "y" if q.startswith("Try traceroute") else "")
    initial = setup.parse(Path(".env.example"))
    assert not wizard.wizard(initial, {"TZ": "UTC", "LAN_TARGETS": "", "PROBE_INTERFACE": ""})["EDGE_TARGETS"]


@pytest.mark.parametrize("cancel", [False, True])
def test_wizard_enter_and_cancel(monkeypatch, tmp_path, cancel):
    (tmp_path / ".env.example").write_bytes(Path(".env.example").read_bytes())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["setup.py", "--wizard", "--configure-only"])
    monkeypatch.setattr(setup, "detect", lambda: {"TZ": "UTC", "PROBE_INTERFACE": "", "LAN_TARGETS": ""})
    monkeypatch.setattr(wizard, "discover_dns", lambda iface: [])
    monkeypatch.setattr("builtins.input", lambda q: "n" if cancel and q.startswith("Save") else "")
    original = Path.read_text
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda p, *a, **kw: "0 65535" if p.name == "ping_group_range" else original(p, *a, **kw),
    )
    setup.main()
    assert Path(".env").exists() != cancel
    if not cancel:
        saved = setup.parse(Path(".env"))
        assert saved["PUBLIC_TARGETS"] == m.DEFAULTS["PUBLIC_TARGETS"]
        assert len(saved["WEB_PASSWORD"]) >= 20


def test_settings_api(client, tmp_db, monkeypatch):
    path, conn = tmp_db
    assert client.get("/settings").status_code == 200
    s = client.get("/api/settings").json
    v = s["values"]
    assert "WEB_PASSWORD" not in v and "NTFY_TOPIC" not in v
    v.update(
        PRIVATE_DNS="100.64.0.8",
        TAILSCALE_TARGETS="100.64.0.8",
        LOCAL_TARGETS="10.1.1.9",
        names={"100.64.0.8": "Pi-hole"},
    )
    assert client.put("/api/settings", json=v).status_code == 403
    assert put(client, v, s["revision"], **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert put(client, {**v, "WEB_PASSWORD": "override"}, s["revision"]).status_code == 400
    result = put(client, v, s["revision"])
    assert result.status_code == 200 and result.json["applied"] is False
    assert put(client, v, s["revision"]).status_code == 409
    assert client.get("/api/settings").json["values"] == v
    cfg = pinger.load_config(m.active(conn)["values"])
    assert "100.64.0.8" in cfg.all_icmp_targets()
    assert "10.1.1.9" in cfg.all_icmp_targets()
    assert cfg.private_dns == ["100.64.0.8"]
    assert cfg.dns_resolvers == ["1.1.1.1"]
    db.insert_sample(conn, ts=int(time.time()), target="100.64.0.8", probe_type="dns", status="FAIL")
    assert client.get("/api/live").json["targets"][0]["role"] == "Private DNS"
    assert client.get("/api/live").json["targets"][0]["name"] == "Pi-hole"
    db.set_meta(conn, "applied_revision", result.json["revision"])
    again = create_app({"TESTING": True, "DB_PATH": path}).test_client()
    assert again.get("/api/settings").json["applied"]
    monkeypatch.setenv("TARGET_SEED", "new-install")
    assert again.get("/api/settings").json["values"]["names"] == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"PUBLIC_TARGETS": "10.1.1.3"},
        {"PRIVATE_DNS": "1.1.1.1"},
        {"PRIVATE_DNS": "http://test"},
        {"PUBLIC_TARGETS": "1.1.1.1,1.1.1.1"},
        {"LOCAL_TARGETS": "127.0.0.1"},
        {"LOCAL_TARGETS": "169.254.169.254"},
        {"DNS_QUERY": "-bad.example"},
        {"PRIVATE_DNS": "224.0.0.1"},
        {"TAILSCALE_TARGETS": "10.1.1.3", "LOCAL_TARGETS": "10.1.1.3"},
        {"names": {"1.1.1.1": "x" * 49}},
    ],
)
def test_bad_settings(changes):
    with pytest.raises(ValueError):
        m.validate({**m.from_env({}), **changes})


def test_private_probes_never_create_isp_incidents(monkeypatch, tmp_db):
    _, conn = tmp_db
    monkeypatch.setenv("ICMP", "on")
    v = m.validate(
        {
            **m.from_env({}),
            "LOCAL_TARGETS": "10.1.1.2",
            "TAILSCALE_TARGETS": "100.64.0.8",
            "PRIVATE_DNS": "100.64.0.8",
        }
    )
    cfg = pinger.load_config(v)
    cfg.probe_interface = None
    state = pinger.State()

    def probe(ip, *args, **kwargs):
        fail = ts > 1000 and ip in {"10.1.1.2", "100.64.0.8"}
        return {"status": "FAIL" if fail else "OK", "avg_ms": None if fail else 2}

    for key in ["tcp_probe", "icmp_probe", "dns_probe"]:
        monkeypatch.setattr(pinger.probes, key, probe)
    for ts in range(1000, 1110, 10):
        pinger.run_cycle(conn, cfg, state, ts)
        db.finish_cycle(conn, ts)
    assert conn.execute("SELECT COUNT(*) FROM samples WHERE status='FAIL'").fetchone()[0] == 30
    groups = m.targets(v)
    reconcile_once(
        conn,
        lan_targets=groups["lan"],
        edge_targets=groups["edge"],
        external_targets=groups["external"],
        tailscale_targets=groups["tailscale"],
        threshold_ms=500,
        notify_enabled=False,
        now_ts=1100,
    )
    assert not db.fetch_outages(conn)
    assert not json.loads(db.get_meta(conn, "unverified"))


def test_settings_authentication(tmp_db, monkeypatch):
    path, _ = tmp_db
    monkeypatch.setenv("WEB_PASSWORD", "a" * 24)
    client = create_app({"DISABLE_WORKER": True, "DB_PATH": path}).test_client()
    assert client.get("/settings").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.put("/api/settings", json={}).status_code == 401
