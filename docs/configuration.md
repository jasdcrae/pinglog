# Configuration reference

Use plain KEY=value lines in .env without quotes, spaces or inline comments. Run `sh setup.sh` after edits. The installer preserves existing values and resolves auto at setup time. Set detected fields back to auto before moving networks. Run Compose from a shell without conflicting exported settings.

| Setting | Meaning |
|---|---|
| TZ | IANA timezone from the server, or UTC. Chronological plots may use the browser timezone. |
| PROBE_INTERFACE | Default route interface for error counters. Leave empty to disable. |
| LAN_TARGETS | IPv4 gateway detected by iproute2. Empty disables LAN tests. |
| EDGE_TARGETS | Optional ISP edge addresses. Only configure known, responsive endpoints. |
| PUBLIC_TARGETS | One to three public IPv4 targets. Defaults to Cloudflare, Google and Quad9. |
| DNS_RESOLVERS, DNS_QUERY | Public resolver addresses and query name. Defaults to 1.1.1.1 and example.org. |
| TCP_TARGETS | IPv4:port pairs. TCP handshake only. No HTTP request. |
| TAILSCALE_TARGETS | Optional reachable peer addresses. No login or DNS service assumed. |
| ICMP | auto checks the host ping group range. off skips ping and route collection. on requires group 10001 to be permitted. |
| INTERVAL_S | Target cycle interval in seconds, 10–300. Probes run sequentially and timeouts can lengthen the cycle. |
| THRESHOLD_MS | Slow ping threshold, 1–60000 ms. |
| RETENTION_DAYS | 1–3650 days, default 90. Old raw records and closed incidents expire hourly. SQLite reuses freed pages. Open incidents and calibration metadata persist. |
| WEB_BIND, WEB_PORT | Loopback or specific private IPv4 address and port 1024–65535. |
| WEB_PASSWORD | Random local credential. Clear the value and rerun setup to rotate. |
| NTFY_TOPIC, NTFY_URL | Blank topic disables alerts. Use a private, random 16–64 character topic and an HTTPS endpoint. |
| IMAGE_PREFIX, VERSION | Keep pinglog-local and local for source builds. Only after publication, select a trusted registry prefix and exact reviewed tag to pull prebuilt images. |

Separate addresses with commas. DNS and TCP hosts must also appear in PUBLIC_TARGETS. Clear DNS_RESOLVERS or TCP_TARGETS to disable the protocol. TCP is required if ICMP is off. Each group except PUBLIC_TARGETS accepts at most two entries. Use disjoint LAN, ISP edge, public and overlay groups.

A blocked protocol is excluded until it responds. Raw failures remain visible. If every probe is blocked, no outage can be inferred. Verify a known healthy baseline before interpreting availability.
