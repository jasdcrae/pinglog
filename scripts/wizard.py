"""Interactive setup on the host. Discovery never reads router credentials."""

import getpass
import ipaddress
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import monitoring as m


def discover_dns(iface, paths=None):
    """Prefer link-scoped resolvers, falling back to systemd or resolv.conf."""
    sources = []
    if paths is None:
        if iface and shutil.which("resolvectl"):
            try:
                raw = subprocess.check_output(
                    ["resolvectl", "dns", iface], text=True, timeout=4, stderr=subprocess.DEVNULL
                )
                sources.extend(raw.partition(":")[2].split())
            except (OSError, subprocess.SubprocessError):
                pass
        paths = [Path("/run/systemd/resolve/resolv.conf"), Path("/etc/resolv.conf")]
    for path in paths:
        try:
            sources.extend(re.findall(r"(?m)^\s*nameserver\s+(\S+)", path.read_text()))
        except OSError:
            pass
    valid = []
    for ip in sources:
        try:
            m.address(ip)
        except ValueError:
            continue
        if ip not in valid:
            valid.append(ip)
    return valid[:4]


def edge_candidate(public, gateway):
    if not shutil.which("traceroute"):
        return None
    try:
        route = subprocess.run(
            ["traceroute", "-n", "-q", "1", "-w", "1", "-m", "5", public],
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in route.stdout.splitlines():
        fields = line.split()
        if len(fields) < 2 or not fields[0].isdigit() or int(fields[0]) < 2:
            continue
        candidate = fields[1]
        if candidate == public:
            break
        if candidate in gateway:
            continue
        try:
            m.address(candidate)
        except ValueError:
            continue
        return candidate
    return None


def ask(prompt, default=""):
    raw = input(f"{prompt} [{default or 'none'}] ").strip()
    return "" if raw == "-" else raw or default


def yes(prompt, default=False):
    while True:
        answer = input(prompt + (" [Y/n] " if default else " [y/N] ")).strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes", "n", "no"):
            return answer.startswith("y")


def merge(current, extra):
    return ",".join(dict.fromkeys(x.strip() for x in (current + "," + extra).split(",") if x.strip()))


def wizard(env, detected):
    print("\nPinglog setup • Enter keeps the default. Type - to clear an optional field.")
    print("Use commas for multiple IPv4 addresses. Changes replace dashboard target overrides.")
    for key, label in (
        ("LAN_TARGETS", "Gateway"),
        ("PROBE_INTERFACE", "Network interface"),
        ("TZ", "Time zone"),
    ):
        env[key] = ask(label, detected[key] if env[key] == "auto" else env[key])
    print("\nInternet monitoring")
    env["PUBLIC_TARGETS"] = merge(ask("Internet targets", env["PUBLIC_TARGETS"]), ask("Extra public IPs"))
    public = m.items(env, "PUBLIC_TARGETS")
    tcp = ",".join(t for t in m.items(env, "TCP_TARGETS") if t.split(":")[0] in public)
    if env["TCP_TARGETS"] and not tcp and public:
        tcp = public[0] + ":443"
    env["TCP_TARGETS"] = ask("TCP checks (IP:port)", tcp)
    print("\nDNS monitoring")
    reference = ",".join(t for t in m.items(env, "DNS_RESOLVERS") if t in public)
    env["DNS_RESOLVERS"] = ask("Public reference resolvers (also listed as Internet targets)", reference)
    for ip in discover_dns(env["PROBE_INTERFACE"]):
        if ip in m.items(env, "DNS_RESOLVERS") + m.items(env, "PRIVATE_DNS"):
            continue
        if yes(f"Monitor detected resolver {ip}?"):
            if ipaddress.IPv4Address(ip).is_global and yes("Use as a public Internet reference too?"):
                env["PUBLIC_TARGETS"] = merge(env["PUBLIC_TARGETS"], ip)
                env["DNS_RESOLVERS"] = merge(env["DNS_RESOLVERS"], ip)
            else:
                env["PRIVATE_DNS"] = merge(env["PRIVATE_DNS"], ip)
    env["PRIVATE_DNS"] = ask("Independent DNS (Pi-hole, AdGuard Home or VPN)", env["PRIVATE_DNS"])
    env["DNS_QUERY"] = ask("DNS query name", env["DNS_QUERY"])
    print("\nNetwork paths")
    env["EDGE_TARGETS"] = ask("Known ISP edge IP", env["EDGE_TARGETS"])
    if (
        not env["EDGE_TARGETS"]
        and public
        and yes("Try traceroute to the first public target to suggest an ISP hop?")
    ):
        destination = m.address(public[0])
        if not destination.is_global:
            raise ValueError("Traceroute requires a public destination.")
        candidate = edge_candidate(public[0], m.items(env, "LAN_TARGETS"))
        if candidate and candidate not in public:
            if yes(f"Monitor {candidate} as an ISP edge? This hop may belong to another router."):
                env["EDGE_TARGETS"] = candidate
        else:
            print("No candidate found. Install traceroute or enter an address in Settings later.")
    env["LOCAL_TARGETS"] = ask("Other LAN devices to ping", env["LOCAL_TARGETS"])
    env["TAILSCALE_TARGETS"] = ask("VPN or Tailscale peers to ping", env["TAILSCALE_TARGETS"])
    names = m.from_env(env)["names"]
    hosts = sorted({ip.partition(":")[0] for key in m.LIMITS for ip in m.items(env, key)})
    names = {ip: names[ip] for ip in hosts if ip in names}
    if yes("Give devices friendly names?"):
        names = {ip: name for ip in hosts if (name := ask(ip, names.get(ip, "")))}
    env["DEVICE_NAMES"] = m.encode_names(names)
    print("\nAlerts and access")
    if yes("Enable ntfy outage alerts?", bool(env["NTFY_TOPIC"])):
        env["NTFY_URL"] = ask("HTTPS server", env["NTFY_URL"])
        env["NTFY_TOPIC"] = (
            getpass.getpass("Topic (blank keeps or generates a private topic): ").strip()
            or env["NTFY_TOPIC"]
            or secrets.token_urlsafe(24)
        )
    else:
        env["NTFY_TOPIC"] = ""
    env["WEB_PORT"] = ask("Dashboard port", env["WEB_PORT"])
    if yes("Allow LAN access over plain HTTP? Only use a trusted network.", env["WEB_BIND"] != "127.0.0.1"):
        env["WEB_BIND"] = ask(
            "Server's private IPv4 address", env["WEB_BIND"] if env["WEB_BIND"] != "127.0.0.1" else ""
        )
    else:
        env["WEB_BIND"] = "127.0.0.1"
    env["TARGET_SEED"] = secrets.token_hex(8)
    return env
