"""Fail closed on accidental private files, credentials and personal commit addresses."""

import re
import subprocess
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    bad = set()
    rules = re.compile(
        rb"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY|x-csrf-token:\s*[a-f0-9]{20,}|\.ts\.net\b|(?:WEB_PASSWORD|NTFY_TOPIC)=[A-Za-z0-9_-]{12,}|[\w.+-]+@(?:gmail|hotmail|outlook|yahoo)\.[a-z]+|(?:[A-Z]:\\Users\\|/home/)[\w.-]+)"
    )
    for f in git("ls-files", "-z").decode().split("\0"):
        if not f:
            continue
        p = PurePosixPath(f)
        if (
            p.name.startswith(".env")
            and p.name != ".env.example"
            or p.suffix.lower()
            in {".db", ".log", ".har", ".pem", ".key", ".pcap", ".zip", ".pdf", ".csv", ".json"}
            or set(p.parts) & {".review", "outage-evidence", "data", "backups"}
        ):
            bad.add(f)
    for email in git("log", "--all", "--format=%ae%n%ce").decode().splitlines():
        if not email.lower().endswith(("@users.noreply.github.com", "@example.invalid")):
            bad.add("commit identity")
    history = subprocess.Popen(["git", "log", "--all", "-p", "--format=%B"], stdout=subprocess.PIPE)
    assert history.stdout
    if any(rules.search(line) for line in history.stdout):
        bad.add("history contains possible private data")
    history.stdout.close()
    if history.wait():
        bad.add("history check incomplete")
    if bad:
        raise SystemExit("Check before sharing: " + ", ".join(sorted(bad)))
    print("Repository privacy rules passed")


if __name__ == "__main__":
    main()
