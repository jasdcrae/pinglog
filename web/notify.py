"""NTFY notification sender. No-op if NTFY_TOPIC is unset.

The caller (worker.py) is responsible for inserting NOTIFY_SENT events into
the DB once we report success; this module is just a thin HTTP client.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime

try:
    import requests  # type: ignore
except ImportError:  # pragma: no cover - requests is in requirements.txt
    requests = None  # type: ignore

from .analysis import Outage


def _topic_url() -> tuple[str, str] | None:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return None
    base = os.environ.get("NTFY_URL", "https://ntfy.sh").rstrip("/")
    return f"{base}/{topic}", topic


def _post(title: str, body: str, priority: str = "default") -> bool:
    url_topic = _topic_url()
    if url_topic is None:
        return False
    if requests is None:
        print("notify: requests not installed; skipping", file=sys.stderr)
        return False
    url, _ = url_topic
    try:
        r = requests.post(
            url,
            data=body.encode("utf-8"),
            headers={
                "Title": title[:200],
                "Priority": priority,
            },
            timeout=5,
            allow_redirects=False,
        )
        r.raise_for_status()
        return 200 <= r.status_code < 300
    except Exception:  # noqa: BLE001
        print("notify: delivery failed", file=sys.stderr)
        return False


def _fmt_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


def send_outage_opened(outage: Outage) -> bool:
    """Send 'outage opened' notification. Returns True on success, False on
    skip or failure (errors are logged, never raised).
    """
    title = f"[pinglog] {outage.kind} opened - {outage.blame}"
    body = f"Started: {_fmt_ts(outage.start_ts)}\nKind:    {outage.kind}\nBlame:   {outage.blame}\n"
    return _post(title, body, priority="high")


def send_outage_closed(outage: Outage) -> bool:
    """Send 'outage closed' notification."""
    duration = (outage.end_ts - outage.start_ts) if outage.end_ts else 0
    title = f"[pinglog] {outage.kind} cleared ({duration}s)"
    body = (
        f"Started:  {_fmt_ts(outage.start_ts)}\n"
        f"Ended:    {_fmt_ts(outage.end_ts) if outage.end_ts else 'open'}\n"
        f"Duration: {duration}s\n"
        f"Kind:     {outage.kind}\n"
        f"Blame:    {outage.blame}\n"
    )
    if outage.recovery_end_ts and outage.end_ts:
        body += f"Recovery: {outage.recovery_end_ts - outage.end_ts}s\n"
    return _post(title, body, priority="default")


def is_configured() -> bool:
    return _topic_url() is not None
