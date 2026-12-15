"""Flask app factory + worker bootstrap.

`create_app()` exists so tests can spin up a Flask app pointed at a temp DB
without starting the background worker. Production main starts the app on
:3000 and the worker on a 30s tick.
"""

from __future__ import annotations

import hmac
import json
import os
from contextlib import closing

from flask import Flask, Response, request

import pinglog_db

from .api import api_bp
from .pages import pages_bp
from .worker import Worker, start_worker


def _envset(name: str, default: str) -> set[str]:
    raw = os.environ.get(name, default)
    return {t.strip() for t in raw.split(",") if t.strip()}


def create_app(config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    # ---- configuration -----------------------------------------------------
    db_path = os.environ.get("PINGLOG_DB", "/data/pinglog.db")
    threshold_ms = float(os.environ.get("THRESHOLD_MS", "500"))
    lan = _envset("LAN_TARGETS", "")
    edge = _envset("EDGE_TARGETS", "")
    public = _envset("PUBLIC_TARGETS", "1.1.1.1,8.8.8.8,9.9.9.9")
    tailscale = _envset("TAILSCALE_TARGETS", "")
    external = (edge | public) - tailscale
    default_iface = os.environ.get("PROBE_INTERFACE", "")

    app.config.update(
        {
            "DB_PATH": db_path,
            "THRESHOLD_MS": threshold_ms,
            "LAN_TARGETS": lan,
            "EDGE_TARGETS": edge,
            "PUBLIC_TARGETS": public,
            "TAILSCALE_TARGETS": tailscale,
            "EXTERNAL_TARGETS": external,
            "DEFAULT_IFACE": default_iface,
        }
    )
    if config:
        app.config.update(config)

    password = os.getenv("WEB_PASSWORD", "")
    if len(password) < 20 and not app.testing:
        raise RuntimeError("Run setup.sh to generate WEB_PASSWORD before starting")

    @app.before_request
    def authorize():
        if request.path == "/healthz" or (app.testing and not password):
            return None
        auth = request.authorization
        if not (
            auth
            and auth.type == "basic"
            and auth.username == "pinglog"
            and hmac.compare_digest((auth.password or "").encode(), password.encode())
        ):
            return Response("Sign in to Pinglog", 401, {"WWW-Authenticate": 'Basic realm="Pinglog"'})
        return None

    @app.after_request
    def protect(response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
            }
        )
        return response

    # Ensure the schema exists before any read-only API request runs. Without
    # this, a first-boot race lets Flask answer /api/summary before the worker
    # has had its first tick, returning 500 "no such table".
    pinglog_db.connect(app.config["DB_PATH"]).close()

    # ---- blueprints --------------------------------------------------------
    app.register_blueprint(api_bp)
    app.register_blueprint(pages_bp)

    # ---- worker ------------------------------------------------------------
    app.config.setdefault("WORKER", None)
    if not app.config.get("TESTING") and not app.config.get("DISABLE_WORKER"):
        worker: Worker = start_worker(
            app.config["DB_PATH"],
            lan_targets=app.config["LAN_TARGETS"],
            edge_targets=app.config["EDGE_TARGETS"],
            external_targets=app.config["EXTERNAL_TARGETS"],
            tailscale_targets=app.config["TAILSCALE_TARGETS"],
            threshold_ms=app.config["THRESHOLD_MS"],
        )
        app.config["WORKER"] = worker

    # ---- meta --------------------------------------------------------------
    @app.get("/healthz")
    def health():
        with closing(pinglog_db.connect(app.config["DB_PATH"], read_only=True)) as conn:
            now = pinglog_db.now_ts()
            cycle = int(pinglog_db.get_meta(conn, "cycle", "0"))
            checkpoint = int(pinglog_db.get_meta(conn, "worker_checkpoint_ts", "0"))
            ok = (
                0 <= now - cycle <= max(240, 3 * int(os.getenv("INTERVAL_S", "10")))
                and 0 <= now - checkpoint <= 150
            )
            return ({"status": "ok"}, 200) if ok else ({"status": "stale"}, 503)

    @app.get("/api/monitor")
    def monitor():
        with closing(pinglog_db.connect(app.config["DB_PATH"], read_only=True)) as conn:
            return {
                "icmp": os.getenv("ICMP", "on") == "on",
                "unverified": json.loads(pinglog_db.get_meta(conn, "unverified", "[]")),
                "healthy": health()[1] == 200,
            }

    return app


if __name__ == "__main__":
    from waitress import serve

    serve(create_app(), host="0.0.0.0", port=3000, threads=4, expose_tracebacks=False)
