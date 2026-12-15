"""Shared target validation and versioned, local monitoring preferences."""

import base64
import hashlib
import ipaddress
import json
import os
import re

DEFAULTS = {
    "LAN_TARGETS": "",
    "EDGE_TARGETS": "",
    "PUBLIC_TARGETS": "1.1.1.1,8.8.8.8,9.9.9.9",
    "LOCAL_TARGETS": "",
    "TAILSCALE_TARGETS": "",
    "DNS_RESOLVERS": "1.1.1.1",
    "PRIVATE_DNS": "",
    "TCP_TARGETS": "1.1.1.1:443,8.8.8.8:443",
    "DNS_QUERY": "example.org",
}
LIMITS = {
    "LAN_TARGETS": 2,
    "EDGE_TARGETS": 2,
    "PUBLIC_TARGETS": 6,
    "LOCAL_TARGETS": 8,
    "TAILSCALE_TARGETS": 8,
    "DNS_RESOLVERS": 4,
    "PRIVATE_DNS": 4,
    "TCP_TARGETS": 4,
}
ROLES = {
    "LAN_TARGETS": "Gateway",
    "EDGE_TARGETS": "ISP edge",
    "PUBLIC_TARGETS": "Internet",
    "LOCAL_TARGETS": "LAN device",
    "TAILSCALE_TARGETS": "VPN",
    "DNS_RESOLVERS": "Public DNS",
    "PRIVATE_DNS": "Private DNS",
    "TCP_TARGETS": "TCP",
}
KEY = "monitoring_settings_v1"


def items(settings, key):
    return [v.strip() for v in settings[key].split(",") if v.strip()]


def encode_names(names):
    return base64.urlsafe_b64encode(json.dumps(names).encode()).decode().rstrip("=") if names else ""


def from_env(env=None):
    if env is None:
        env = os.environ
    values = {k: env.get(k, v) for k, v in DEFAULTS.items()}
    encoded = env.get("DEVICE_NAMES", "")
    try:
        values["names"] = json.loads(base64.urlsafe_b64decode(encoded + "===")) if encoded else {}
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid DEVICE_NAMES. Use the wizard to configure names.") from exc
    return values


def address(value):
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError as exc:
        raise ValueError("Enter IPv4 addresses in dotted decimal format.") from exc
    if (
        ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
        or ip.is_link_local
        or ip.is_loopback
        or value.startswith("0.")
    ):
        raise ValueError("Use a unicast IPv4 address outside loopback and link-local ranges.")
    return ip


def validate(data, icmp=True):
    if not isinstance(data, dict) or set(data) != set(DEFAULTS) | {"names"}:
        raise ValueError("Unexpected settings fields. Reload this page.")
    if not all(isinstance(data[k], str) and len(data[k]) <= 512 for k in DEFAULTS):
        raise ValueError("Invalid target list")
    result = {}
    groups = {}
    for key, limit in LIMITS.items():
        values = items(data, key)
        if len(set(values)) != len(values) or len(values) > limit:
            raise ValueError(f"{key} accepts up to {limit} distinct entries.")
        groups[key] = set()
        for value in values:
            addr, sep, port = value.partition(":")
            if key == "TCP_TARGETS":
                if not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
                    raise ValueError("TCP entries require IPv4:port")
            elif sep:
                raise ValueError(f"Expected IPv4 addresses for {key}")
            ip = address(addr)
            if key == "PUBLIC_TARGETS" and not ip.is_global:
                raise ValueError(
                    "Use a public IP for Internet targets. Put private addresses under LAN or VPN."
                )
            groups[key].add(addr)
        result[key] = ",".join(values)
    if not groups["PUBLIC_TARGETS"]:
        raise ValueError("Provide at least one Internet target.")
    if not icmp and not groups["TCP_TARGETS"]:
        raise ValueError("TCP targets are required when ping is disabled.")
    seen = set()
    for key in ("LAN_TARGETS", "EDGE_TARGETS", "PUBLIC_TARGETS", "LOCAL_TARGETS", "TAILSCALE_TARGETS"):
        if seen & groups[key]:
            raise ValueError("Each ping target must belong to only one group.")
        seen.update(groups[key])
    if not (groups["TCP_TARGETS"] | groups["DNS_RESOLVERS"]) <= groups["PUBLIC_TARGETS"]:
        raise ValueError("Add each public DNS and TCP host to Internet targets first.")
    if groups["PRIVATE_DNS"] & (groups["PUBLIC_TARGETS"] | groups["EDGE_TARGETS"]):
        raise ValueError("Private DNS must be separate from public and ISP targets.")
    query = data["DNS_QUERY"].strip()
    if len(query) > 253 or not all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label) for label in query.split(".")
    ):
        raise ValueError("Enter a valid DNS query name.")
    result["DNS_QUERY"] = query
    names = data["names"]
    if not isinstance(names, dict) or not set(names) <= seen | groups["PRIVATE_DNS"]:
        raise ValueError("Only active addresses can have names.")
    if not all(isinstance(v, str) and v.strip() and len(v) <= 48 and v.isprintable() for v in names.values()):
        raise ValueError("Names must be 1–48 printable characters.")
    result["names"] = {k: v.strip() for k, v in names.items()}
    return result


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def active(conn):
    initial = from_env()
    seed = fingerprint([initial, os.getenv("TARGET_SEED", "")])
    row = conn.execute("SELECT v FROM meta WHERE k=?", (KEY,)).fetchone()
    saved = json.loads(row[0]) if row else {}
    if saved.get("seed") == seed:
        return saved
    return {"seed": seed, "revision": seed, "values": initial}


def targets(values):
    edge = set(items(values, "EDGE_TARGETS"))
    return {
        "lan": set(items(values, "LAN_TARGETS")),
        "edge": edge,
        "external": edge | set(items(values, "PUBLIC_TARGETS")),
        "tailscale": set(items(values, "TAILSCALE_TARGETS")),
    }


def roles(values, icmp):
    by_probe = {}
    for key, role in ROLES.items():
        typ = "tcp" if key == "TCP_TARGETS" else "dns" if key in ("PRIVATE_DNS", "DNS_RESOLVERS") else "icmp"
        if typ == "icmp" and not icmp:
            continue
        for ip in items(values, key):
            by_probe[typ, ip] = role
    return by_probe
