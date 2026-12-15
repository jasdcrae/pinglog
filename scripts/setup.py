"""Configure a Linux Docker Engine installation. No root privileges required."""

import argparse
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from base64 import b64encode
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def detect():
    routes = json.loads(command("ip", "-j", "-4", "route", "show", "default"))
    route = min(routes, key=lambda item: item.get("metric", 0), default={})
    tz = Path("/etc/localtime").resolve().as_posix().partition("/zoneinfo/")[2]
    if not tz and Path("/etc/timezone").exists():
        tz = Path("/etc/timezone").read_text().strip()
    return {
        "TZ": tz or "UTC",
        "LAN_TARGETS": route.get("gateway", ""),
        "PROBE_INTERFACE": route.get("dev", ""),
    }


def parse(path):
    env = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            key, sep, val = line.partition("=")
            if (
                not sep
                or key in env
                or not re.fullmatch("[A-Z_]+", key)
                or not re.fullmatch(r"[a-zA-Z0-9._:/,+@-]*", val)
            ):
                raise ValueError(f"Invalid or duplicate setting in {path.name}. Use simple KEY=value lines")
            env[key] = val
    return env


def configure(env, detected):
    for k, v in detected.items():
        if env[k] == "auto":
            env[k] = v
    if not env["WEB_PASSWORD"]:
        env["WEB_PASSWORD"] = secrets.token_urlsafe(27)
    if not re.fullmatch("[A-Za-z0-9_-]{20,128}", env["WEB_PASSWORD"]):
        raise ValueError("WEB_PASSWORD must contain 20–128 URL-safe letters, digits, underscores or hyphens")
    ZoneInfo(env["TZ"])
    for k, lo, hi in [
        ("WEB_PORT", 1024, 65535),
        ("INTERVAL_S", 10, 300),
        ("THRESHOLD_MS", 1, 60000),
        ("RETENTION_DAYS", 1, 3650),
    ]:
        if not lo <= int(env[k]) <= hi:
            raise ValueError(f"{k} must be {lo}–{hi}")
    bind = ipaddress.IPv4Address(env["WEB_BIND"])
    if not bind.is_private or bind.is_unspecified or bind.is_multicast or bind.is_reserved:
        raise ValueError("Use loopback or a specific private IPv4 address")
    if not env["PUBLIC_TARGETS"]:
        raise ValueError("Provide at least one public target")
    groups = {}
    for k in (
        "LAN_TARGETS",
        "EDGE_TARGETS",
        "PUBLIC_TARGETS",
        "TAILSCALE_TARGETS",
        "DNS_RESOLVERS",
        "TCP_TARGETS",
    ):
        values = env[k].split(",") if env[k] else []
        if len(set(values)) != len(values) or len(values) > (3 if k == "PUBLIC_TARGETS" else 2):
            raise ValueError(f"Too many or duplicate entries in {k}")
        groups[k] = set()
        for value in values:
            addr, sep, port = value.partition(":")
            if k == "TCP_TARGETS":
                if not sep or not 1 <= int(port) <= 65535:
                    raise ValueError("TCP entries require IPv4:port")
            elif sep:
                raise ValueError(f"Expected IPv4 addresses for {k}")
            ip = ipaddress.IPv4Address(addr)
            if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
                raise ValueError(f"Invalid target in {k}")
            groups[k].add(addr)
    seen = set()
    for k in ("LAN_TARGETS", "EDGE_TARGETS", "PUBLIC_TARGETS", "TAILSCALE_TARGETS"):
        if seen & groups[k]:
            raise ValueError("Each ICMP target must belong to only one group")
        seen.update(groups[k])
    if not (groups["TCP_TARGETS"] | groups["DNS_RESOLVERS"]) <= groups["PUBLIC_TARGETS"]:
        raise ValueError("Use hosts from PUBLIC_TARGETS for DNS and TCP checks")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,251}", env["DNS_QUERY"]):
        raise ValueError("Invalid DNS_QUERY")
    if env["NTFY_TOPIC"] and (
        not env["NTFY_URL"].startswith("https://")
        or not re.fullmatch("[A-Za-z0-9_-]{16,64}", env["NTFY_TOPIC"])
    ):
        raise ValueError("Use HTTPS and a private 16–64 character ntfy topic")
    if not re.fullmatch("[a-zA-Z0-9_.-]{0,15}", env["PROBE_INTERFACE"]):
        raise ValueError("Invalid interface")
    return env


def check_port(host, port):
    with socket.socket() as sock:
        try:
            sock.bind((host, int(port)))
        except OSError as exc:
            raise ValueError("Port busy or address unavailable. Set WEB_BIND and WEB_PORT in .env") from exc


def save(path, env):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        for k, v in env.items():
            out.write(f"{k}={v}\n")
    os.replace(out.name, path)


class NoRedirect(HTTPRedirectHandler):
    """Never forward dashboard credentials to another location."""

    def redirect_request(self, *args, **kwargs):
        return None


def wait_for_dashboard(base, password):
    client = build_opener(ProxyHandler({}), NoRedirect())
    token = b64encode(("pinglog:" + password).encode()).decode()
    request = Request(base + "/api/monitor", headers={"Authorization": "Basic " + token})
    for _ in range(60):
        try:
            with client.open(request, timeout=3) as response:
                result = json.load(response)
            if result["healthy"]:
                print("Dashboard", base)
                if result["unverified"]:
                    print("Waiting for successful probes:", ", ".join(result["unverified"]))
                return
        except HTTPError as exc:
            exc.close()
            if exc.code not in (502, 503, 504):
                raise ValueError(
                    f"Unexpected dashboard response (HTTP {exc.code}). Check WEB_PORT and .env"
                ) from exc
        except (URLError, ConnectionError, TimeoutError, IncompleteRead):
            # Docker can open the port before Waitress has started listening.
            pass
        time.sleep(3)
    raise ValueError("Monitoring did not become ready. Check docker compose logs")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure-only", action="store_true")
    parser.add_argument("--lan", help="Bind to a private LAN address. Use only on trusted networks.")
    args = parser.parse_args()
    path = Path(".env")
    env = parse(Path(".env.example"))
    if path.exists():
        overrides = parse(path)
        if overrides.keys() - env.keys():
            raise ValueError("Unknown keys in .env")
        env.update(overrides)
    if args.lan:
        env["WEB_BIND"] = args.lan
    env = configure(env, detect())
    iface = env["PROBE_INTERFACE"]
    if iface and not Path("/sys/class/net", iface).is_dir():
        raise ValueError("Unknown interface. Update PROBE_INTERFACE")
    low, high = map(int, Path("/proc/sys/net/ipv4/ping_group_range").read_text().split())
    if env["ICMP"] == "auto":
        env["ICMP"] = "on" if low <= 10001 <= high else "off"
    if env["ICMP"] not in ("on", "off"):
        raise ValueError("ICMP must be auto, on or off")
    if env["ICMP"] == "off":
        if not env["TCP_TARGETS"]:
            raise ValueError("TCP_TARGETS required with ICMP off")
        print("ICMP disabled. Monitoring TCP and DNS without changing host permissions.")
    elif not low <= 10001 <= high:
        raise ValueError("Host blocks unprivileged ping. Set ICMP=auto")
    if not args.configure_only:
        command("docker", "compose", "version")
        command("docker", "info", "--format", "{{.ServerVersion}}")
    save(path, env)
    print("Private configuration saved in .env. Login as pinglog with WEB_PASSWORD.")
    if args.configure_only:
        return
    for key in list(os.environ):
        if key.startswith("COMPOSE_") or key in env:
            del os.environ[key]
    compose = ["docker", "compose", "-f", "compose.yaml", "--env-file", ".env"]
    command(*compose, "config", "--quiet")
    if not command(*compose, "ps", "-q", "dashboard"):
        check_port(env["WEB_BIND"], env["WEB_PORT"])
    if env["IMAGE_PREFIX"] == "pinglog-local":
        subprocess.run([*compose, "up", "-d", "--build", "--pull", "never"], check=True)
    else:
        subprocess.run([*compose, "pull"], check=True)
        subprocess.run([*compose, "up", "-d", "--no-build"], check=True)
    base = "http://" + env["WEB_BIND"] + ":" + env["WEB_PORT"]
    wait_for_dashboard(base, env["WEB_PASSWORD"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed. {exc}")
