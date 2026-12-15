"""Regression checks for the private overview."""

import pinglog_db as db


def test_trend_public_only(client, tmp_db):
    _, conn = tmp_db
    with db.transaction(conn):
        for ts, target, proto, value in [
            (1000, "1.1.1.1", "icmp", 10),
            (1000, "8.8.8.8", "icmp", 20),
            (1000, "192.0.2.1", "icmp", 500),
            (1000, "100.64.0.8", "dns", 300),
            (1000, "1.1.1.1:443", "tcp", 25),
            (2439, "1.1.1.1", "dns", None),
            (2440, "1.1.1.1", "dns", 8),
        ]:
            db.insert_sample(
                conn,
                ts=ts,
                target=target,
                probe_type=proto,
                status="OK" if value else "FAIL",
                avg_ms=value,
                loss_pct=0 if value else 100,
            )
    response = client.get("/api/trend?range=custom&from=1000&to=2439")
    assert response.status_code == 200
    rows = {r["proto"]: r for r in response.json["buckets"]}
    assert len(response.json["buckets"]) == 3
    assert rows["icmp"]["slot"] == 0
    assert rows["icmp"]["ms"] == 15
    assert rows["icmp"]["peak"] == 20
    assert rows["tcp"]["ms"] == 25
    assert rows["dns"]["ms"] is None
    assert rows["dns"]["loss"] == 100
    assert rows["dns"]["slot"] == 143


def test_trend_empty(client):
    assert client.get("/api/trend").json["buckets"] == []
