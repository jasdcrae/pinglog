# Pinglog

Self-hosted internet diagnostics for a home Linux server. Find out whether an interruption affected DNS, TCP connections, ping responses, or several paths at once. Compare latency, packet loss and route history before contacting your provider.

![Synthetic outage summary](docs/screenshots/summary.png)

**Local release candidate · 1.0.0-rc.1**

Two containers share one SQLite volume. The collector uses the Linux host network. The dashboard serves its own JavaScript, charts and styles so you can open it during an internet outage.

## Install from source

Use a native Linux host with Python 3.10+, iproute2, timezone data, Docker Engine and the Docker Compose v2 plugin. Start with a trusted source ZIP or Git checkout. Extract the archive and open its top-level folder.

```sh
sh setup.sh
```

The installer detects the default IPv4 route and timezone, creates a private .env file, builds both images and checks for recent measurements. No router login, cloud account or port forwarding is required. The initial build requires internet access.

Sign in as **pinglog** with the generated WEB_PASSWORD in .env. Keep that file private. The default address is **http://127.0.0.1:32769** on the server.

For a headless server, run this from your computer, replacing user and server with your SSH login and hostname.

```sh
ssh -N -L 32769:127.0.0.1:32769 user@server
```

Keep the tunnel open and visit [the dashboard](http://127.0.0.1:32769) on your computer. See [installation and updates](docs/installation.md) for private LAN access, backups and recovery.

## Read the results

- **Summary** shows recorded incidents and exports CSV or PDF reports. Uptime estimates use the selected window. Gaps without measurements can overstate uptime.
- **Live** shows individual results. A probe only participates in incident detection after its first successful or slow response. A never-working probe stays visible for diagnosis.
- **Outages** groups at least three bad measurement cycles. A recovery grace period avoids splitting one event at a brief improvement.
- **Diagnostics** compares routes and latency distributions. **Logs** records transitions.

![Synthetic latency and incident detail](docs/screenshots/detail.png)

An incident label is an inference. A failed ping alone cannot prove that a provider caused an outage. Without a calibrated gateway and edge, attribution is deliberately conservative. All examples above use synthetic data.

## Operating guide

[Configuration](docs/configuration.md) · [Troubleshooting](docs/troubleshooting.md) · [Privacy and outbound requests](docs/privacy.md) · [API](docs/api.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Release checklist](docs/release.md)

MIT licensed. See [LICENSE](LICENSE) and [third-party notices](docs/third-party.md).
