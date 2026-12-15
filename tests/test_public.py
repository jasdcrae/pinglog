import socket
import time
from base64 import b64encode
from pathlib import Path

import pytest

import pinglog_db as db
from scripts import setup
from web import analysis, exports, notify, worker
from web.app import create_app


def config():
    return setup.configure(
        setup.parse(Path(".env.example")),
        {"TZ": "UTC", "LAN_TARGETS": "192.0.2.1", "PROBE_INTERFACE": "eth0"},
    )


def test_installer(tmp_path):
    a = config()
    b = config()
    assert a["WEB_PASSWORD"] != b["WEB_PASSWORD"]
    path = tmp_path / ".env"
    setup.save(path, a)
    assert setup.configure(setup.parse(path), {}) == a
    assert a["LAN_TARGETS"] == "192.0.2.1"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        with pytest.raises(ValueError):
            setup.check_port("127.0.0.1", sock.getsockname()[1])


@pytest.mark.parametrize(
    "key,value",
    [
        ("WEB_BIND", "0.0.0.0"),
        ("WEB_BIND", "8.8.8.8"),
        ("RETENTION_DAYS", "0"),
        ("PUBLIC_TARGETS", ""),
        ("TCP_TARGETS", "1.1.1.1:99999"),
        ("DNS_RESOLVERS", "192.0.2.42"),
        ("PROBE_INTERFACE", "../test"),
        ("WEB_PASSWORD", "short"),
    ],
)
def test_bad_options(key, value):
    a = config()
    a[key] = value
    with pytest.raises(ValueError):
        setup.configure(a, {})


def test_auth(tmp_db, monkeypatch):
    path, conn = tmp_db
    monkeypatch.delenv("WEB_PASSWORD", raising=False)
    with pytest.raises(RuntimeError):
        create_app({"DB_PATH": path, "DISABLE_WORKER": True})
    password = config()["WEB_PASSWORD"]
    monkeypatch.setenv("WEB_PASSWORD", password)
    client = create_app({"DB_PATH": path, "DISABLE_WORKER": True}).test_client()
    for page in ["/", "/api/logs", "/api/export/report.pdf", "/api/live", "/static/vendor/charts.js"]:
        assert client.get(page).status_code == 401
    assert client.get("/healthz").status_code == 503
    headers = {"Authorization": "Basic " + b64encode(("pinglog:" + password).encode()).decode()}
    page = client.get("/", headers=headers)
    assert page.status_code == 200 and "cdn.jsdelivr" not in page.text
    assert "Content-Security-Policy" in page.headers
    now = int(time.time())
    db.set_meta(conn, "cycle", str(now))
    db.set_meta(conn, "worker_checkpoint_ts", str(now))
    assert client.get("/healthz").json == {"status": "ok"}
    db.set_meta(conn, "cycle", str(now - 3600))
    assert client.get("/healthz").status_code == 503


def test_learn_and_retain(tmp_db):
    path, conn = tmp_db
    for ts, status in [(1, "FAIL"), (2, "OK"), (3, "FAIL")]:
        db.insert_sample(conn, ts=ts, target="192.0.2.7", probe_type="icmp", status=status)
        db.finish_cycle(conn, ts)
    other = db.connect(path)
    assert [r["ts"] for r in db.calibrated(other, db.fetch_samples(other))] == [2, 3]
    other.close()
    for end in (None, 2):
        db.insert_outage(conn, start_ts=1, end_ts=end, kind="PARTIAL", blame="LAN")
    db.prune(conn, 86403, 1)
    assert len(db.fetch_samples(conn)) == 1
    assert len(db.fetch_outages(conn)) == 1
    assert db.open_outage(conn)


def test_private_events_and_reports(client, tmp_db):
    _, conn = tmp_db
    now = int(time.time())
    db.insert_event(conn, ts=now - 20, kind="NOTIFY_SENT", target="hidden-topic")
    db.insert_outage(
        conn,
        start_ts=now - 40,
        end_ts=now - 20,
        kind="PARTIAL",
        blame="LAN",
        affected_targets=["hidden-target"],
        notes="hidden-note",
    )
    assert "hidden-" not in client.get("/api/logs").text
    assert "hidden-" not in client.get("/api/export/outages.csv").text
    assert "hidden-" not in str(exports._latency_series(conn, 0, now))


def test_delivery(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "topic-for-test")
    captured = {}

    def capture(url, **kwargs):
        captured.update(kwargs)
        return type("Response", (), {"status_code": 200, "raise_for_status": lambda self: None})()

    monkeypatch.setattr(notify.requests, "post", capture)
    out = analysis.Outage(100, None, "PARTIAL", "LAN", None, 2, ["hidden-target"], notes="hidden-note")
    assert notify.send_outage_opened(out)
    assert not captured["allow_redirects"] and b"hidden" not in captured["data"]
    assert captured["headers"]["Title"].isascii()


def test_worker_outage_recovery(tmp_db):
    _, conn = tmp_db

    def tick(ts, status):
        for proto, target in [("tcp", "1.1.1.1:443"), ("dns", "1.1.1.1")]:
            db.insert_sample(
                conn,
                ts=ts,
                target=target,
                probe_type=proto,
                status=status,
                avg_ms=10 if status == "OK" else None,
            )
        db.finish_cycle(conn, ts)
        worker.reconcile_once(
            conn,
            lan_targets=set(),
            edge_targets=set(),
            tailscale_targets=set(),
            external_targets={"1.1.1.1"},
            threshold_ms=500,
            notify_enabled=False,
            now_ts=ts,
        )

    for t in range(1000, 1100, 10):
        tick(t, "FAIL")
    assert not db.fetch_outages(conn)
    tick(1100, "OK")
    for t in range(1110, 1190, 10):
        tick(t, "FAIL")
    assert db.open_outage(conn)["kind"] == "TCP_OUTAGE"
    for t in range(1190, 1320, 10):
        tick(t, "OK")
    assert not db.open_outage(conn)
    assert len(db.fetch_outages(conn)) == 1


def test_backup_restore(tmp_db, tmp_path, monkeypatch):
    import subprocess
    import sys

    path, conn = tmp_db
    db.set_meta(conn, "check", "persisted")
    monkeypatch.setenv("PINGLOG_DB", path)
    data = subprocess.check_output([sys.executable, "scripts/backup.py", "backup"])
    restore = [sys.executable, "scripts/backup.py", "restore"]
    assert subprocess.run(restore, input=data, capture_output=True).returncode != 0
    restored = tmp_path / "restored.db"
    monkeypatch.setenv("PINGLOG_DB", str(restored))
    subprocess.run(restore, input=data, check=True)
    reopened = db.connect(restored, read_only=True)
    assert db.get_meta(reopened, "check") == "persisted"
    reopened.close()


def test_startup_retries_reset_and_waits_for_measurements(monkeypatch):
    from io import BytesIO
    from unittest.mock import Mock

    client = Mock()
    client.open.side_effect = [
        ConnectionResetError(104, "reset"),
        BytesIO(b'{"healthy":false}'),
        BytesIO(b'{"healthy":true,"unverified":[]}'),
    ]
    monkeypatch.setattr(setup, "build_opener", lambda *a: client)
    monkeypatch.setattr(setup.time, "sleep", lambda delay: None)
    setup.wait_for_dashboard("http://127.0.0.1:32769", config()["WEB_PASSWORD"])
    assert client.open.call_count == 3
