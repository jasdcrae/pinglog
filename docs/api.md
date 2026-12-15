# Read-only API

All endpoints use GET. The dashboard and API require HTTP Basic credentials. The only anonymous endpoint is /healthz. Use HTTPS or a tunnel. Never embed credentials in URLs.

| Route | Result |
|---|---|
| /healthz | 200 with ok or 503 with stale for collector and worker freshness |
| /api/monitor | Health, ICMP mode and probes awaiting calibration |
| /api/summary | Uptime estimate, incident totals and timeline |
| /api/live | Per-target last measurements and recent samples |
| /api/outages | Recorded incidents |
| /api/outages/{id} | Context, samples, likely cause, route and interface evidence |
| /api/diagnostics/histogram | Latency buckets for a target and probe_type |
| /api/diagnostics/path_compare | Route comparison for a target |
| /api/diagnostics/uptime_ladder | Availability grouped by probe |
| /api/logs | Events with optional kind and limit |
| /api/export/outages.csv | Redacted incident table |
| /api/export/report.pdf | Printable report |

Time ranges support range=day, week, month or custom. Custom ranges use from and to in Unix seconds and are capped at 31 days. The live view uses its own rolling window. See tests/test_api.py for synthetic requests and response fields.
