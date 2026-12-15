"""Server-rendered HTML page routes.

Each handler is a thin shell that renders a template and passes a shared
context (active tab, current time, version). All real data is loaded by the
frontend through `/api/...` endpoints.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from flask import Blueprint, abort, render_template

try:
    from zoneinfo import ZoneInfo

    _ZONE = ZoneInfo(os.getenv("TZ", "UTC"))
except Exception:  # pragma: no cover
    _ZONE = None  # type: ignore[assignment]


pages_bp = Blueprint("pages", __name__)


TABS = [
    {"key": "summary", "label": "Overview", "href": "/"},
    {"key": "live", "label": "Live", "href": "/live"},
    {"key": "outages", "label": "Outages", "href": "/outages"},
    {"key": "diagnostics", "label": "Diagnostics", "href": "/diagnostics"},
    {"key": "logs", "label": "Logs", "href": "/logs"},
    {"key": "settings", "label": "Settings", "href": "/settings"},
]


def _now_local_iso() -> str:
    now = datetime.now(_ZONE) if _ZONE else datetime.utcnow()
    return now.isoformat(timespec="seconds")


def _ctx(active_key: str, **extra: Any) -> dict[str, Any]:
    ctx = {
        "tabs": [{**t, "active": t["key"] == active_key} for t in TABS],
        "active_tab": active_key,
        "now_iso": _now_local_iso(),
        "version": "1.0.0-rc.1",
        "timezone": str(_ZONE or "UTC"),
        "interval": int(os.getenv("INTERVAL_S", "10")),
    }
    ctx.update(extra)
    return ctx


def _render_or_json(template: str, ctx: dict) -> Any:
    return render_template(template, **ctx)


@pages_bp.route("/")
def summary():
    return _render_or_json("summary.html", _ctx("summary"))


@pages_bp.route("/live")
def live():
    return _render_or_json("live.html", _ctx("live"))


@pages_bp.route("/outages")
def outages():
    return _render_or_json("outages.html", _ctx("outages"))


@pages_bp.route("/outages/<int:outage_id>")
def outage_detail(outage_id: int):
    if outage_id <= 0:
        abort(404)
    return _render_or_json(
        "outage_detail.html",
        _ctx("outages", outage_id=outage_id),
    )


@pages_bp.route("/diagnostics")
def diagnostics():
    return _render_or_json("diagnostics.html", _ctx("diagnostics"))


@pages_bp.route("/logs")
def logs():
    return _render_or_json("logs.html", _ctx("logs"))


@pages_bp.route("/settings")
def settings():
    return render_template("settings.html", **_ctx("settings"))
