# Troubleshooting

| Symptom | Check |
|---|---|
| Docker unavailable | Confirm the local Linux daemon is running and docker compose version works for this user. |
| Address in use | Change WEB_PORT or use an address actually assigned to this server. Update the SSH tunnel too. |
| Sign-in fails | Username is pinglog. Check WEB_PASSWORD privately. Refresh browser credentials after rotation. |
| No charts | Inspect Live for measurements. Chart code ships locally. Try a hard reload after an upgrade. |
| TCP and DNS only | The host may exclude GID 10001 from the ping group range. The installer falls back without changing kernel settings. |
| No gateway evidence | Some routers suppress ICMP. Check LAN_TARGETS and PROBE_INTERFACE against ip -4 route. Never configure a random ISP address. |
| Waiting for data | Allow time for sequential timeouts. Check docker compose ps and docker compose logs --tail=40 locally. Inspect /healthz for stale status. |
| Database permission error | Use the managed local volume. Verify its db directory belongs to 10001:10001. Back up before repairing ownership. Avoid world-writable folders. |
| Alerts absent | Confirm an HTTPS endpoint, topic permissions and internet availability. Alert delivery failures omit the topic in logs. |
| Growing database | Reduce RETENTION_DAYS, watch free space and allow for hourly pruning. Older pages are reused. |
| Wrong network after a move | Set LAN_TARGETS, PROBE_INTERFACE, ICMP and TZ to auto, review other targets and rerun setup. |

Check the configured dashboard port from the server itself. For the default port use `curl -fsS http://127.0.0.1:32769/healthz`. A 503 indicates missing or stale monitoring. A 200 does not guarantee working internet.
