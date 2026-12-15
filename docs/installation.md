# Installation and maintenance

Target native Linux on amd64 or arm64, including a 64-bit Raspberry Pi OS installation. ARM64 and NAS compatibility require device testing. Docker Desktop, rootless networking and managed NAS interfaces can report a virtual gateway instead of the host route. Start with a local filesystem for SQLite. Use a user with permission to run Docker.

## First boot

1. Download the source ZIP from the reviewed release or clone its repository. Check the release checksum when available. Unpack on the server.
2. In the directory containing compose.yaml, run `sh setup.sh --configure-only` for a configuration preview. This creates a random password and records detected settings without starting services.
3. Review .env. Leave WEB_BIND at 127.0.0.1 for the SSH instructions in the README. If a port is occupied, set WEB_PORT to a free port and adjust the tunnel.
4. Run `sh setup.sh`. A named Docker volume holds /state/db, initialized for UID and GID 10001. The folder should remain writable by this account alone.
5. Check `docker compose ps`, sign in, and verify that Live changes over two cycles. A green health check confirms recent collection and worker activity. Check the warning strip for probes excluded from classification.

For direct access from a **trusted private network**, you can run `sh setup.sh --lan 192.168.50.10` with the server's own private IPv4 address. This setting persists. HTTP Basic authentication sends reusable credentials over unencrypted HTTP. Prefer an SSH tunnel or an authenticated HTTPS reverse proxy. Restrict access at the network boundary. Never forward the dashboard port on your router.

## Backup

From the checkout on the Linux host, keep credentials and snapshots private. Allow enough disk space for another copy of the database.

```sh
umask 077
mkdir -p backups
docker compose exec -T dashboard python backup.py backup > "backups/$(date -u +%Y%m%dT%H%M%SZ).db"
```

Copy the successful snapshot and .env separately to protected storage. Test restoration before relying on backups. Never publish them.

## Update or roll back

Back up first. Check out the reviewed version, leave .env in place and run `sh setup.sh`. For ZIP installs copy .env securely into the replacement source directory on the same host. The Compose project name stays pinglog-community. Confirm earlier history and new samples. The initial public schema creates tables on startup. A future incompatible schema must include explicit migration instructions.

For a rollback, stop the services and return to the last compatible source version. Run the installer again. Avoid using older code with an incompatible database.

## Restore to a new volume

Use only a trusted snapshot. Stop the old project with `docker compose down` without the volume deletion flag. To preserve its volume, choose a new project name in compose.yaml and keep it for subsequent operations. Make sure a private .env exists and images are built.

```sh
docker compose build
docker compose run --rm --no-deps -T dashboard python backup.py restore < backups/snapshot.db
sh setup.sh
```

Replace the example filename. Restore verifies SQLite integrity and refuses to overwrite an existing database. To uninstall, use `docker compose down`. The named volume and .env remain for recovery.

## Guided setup

Run `sh setup.sh --wizard --configure-only` to preview and save the guided configuration without starting services. Omit --configure-only for a full install. Enter accepts a default, a dash clears an optional field, and declining the final confirmation cancels before saving. Without --wizard there are no prompts.

The wizard reads resolver addresses for the selected interface using resolvectl when available and checks system resolver files. It skips loopback stubs and asks before adding detected addresses. DNS forwarding can hide the actual upstream provider. It cannot reliably identify the product behind an address. Pi-hole and AdGuard Home can also be added manually.

If requested, the host traceroute utility checks up to five hops toward the first public target. An address beyond the gateway is only a suggestion. The wizard asks before adding it. VPNs, nested routers and carrier NAT can make the suggestion inaccurate. Leaving this blank is fine. Add only devices and destinations you are permitted to monitor.
