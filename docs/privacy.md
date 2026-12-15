# Privacy

There is no analytics or account registration. Runtime monitoring deliberately generates network traffic. By default the collector pings the local gateway and 1.1.1.1, 8.8.8.8 and 9.9.9.9, requests example.org from 1.1.1.1, opens TCP connections to port 443 on the first two public hosts, and runs periodic and failure-triggered traceroutes to public targets. Operators can observe your source IP and timing. Use only appropriate destinations. Installation contacts package and image providers.

The collector uses the host network for route and interface measurements. It runs without added Linux capabilities. The dashboard uses a separate bridge and requires a password except for a simple health response. Both services need write access to one SQLite volume. Anyone with Docker administration rights can read configuration and history.

Measurements include target addresses, route hops, time, status, latency, interface counters and diagnostic details. The database, configuration, logs and browser screenshots can identify a household. Calibration metadata retains target names across restarts. CSV suppresses notes and addresses. PDF plots use numbered targets. Reports still show timestamps, incident patterns and timezone. Inspect them before sharing.

Optional ntfy alerts send timing, kind, attribution and duration to the selected service. Topics can function as credentials. Restrict access at the provider. The collector receives neither the dashboard password nor the notification settings. A complete connection outage can prevent immediate delivery. There is no guaranteed delivery queue.

Keep .env private. Never include a real database, packet capture, router export, HAR, VPN hostname, health trace or unredacted command output in a public issue.

Guided DNS discovery reads local resolver configuration. Optional ISP discovery sends traceroute probes only after consent. Device names, addresses and monitoring preferences are private to the installation and its backups. Settings allows authenticated users to change outbound monitoring destinations. Give dashboard access only to trusted administrators.
