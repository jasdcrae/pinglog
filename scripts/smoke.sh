#!/bin/sh
set -eu
[ ! -e .env ] || { echo "Use a fresh CI checkout"; exit 1; }
# Validate the opt-in wizard separately, then test the unattended defaults.
(
    mkdir -p wizard-check
    cp .env.example wizard-check/
    cd wizard-check
    yes '' | python3 ../scripts/setup.py --wizard --configure-only >/dev/null
    test -s .env
)
sh setup.sh --non-interactive
docker compose exec -T dashboard python - <<'PY'
import os, sqlite3, requests
base = "http://127.0.0.1:3000"
auth = ("pinglog", os.environ["WEB_PASSWORD"])
assert requests.get(base,timeout=10).status_code == 401
assert requests.get(base+"/api/live",auth=auth,timeout=10).json()["targets"]
assert requests.get(base+"/api/export/report.pdf",auth=auth,timeout=40).content.startswith(b"%PDF")
conn = sqlite3.connect(os.environ["PINGLOG_DB"])
import time
endpoint=base+"/api/settings"
assert requests.get(base+"/settings",auth=auth,timeout=10).ok
assert requests.get(endpoint,timeout=10).status_code==401
snapshot=requests.get(endpoint,auth=auth,timeout=10).json()
values=snapshot["values"]
values["names"]={"1.1.1.1":"Reference"}
values["DNS_QUERY"]="example.com"
headers={"X-Pinglog-Revision":snapshot["revision"]}
updated=requests.put(endpoint,json=values,headers=headers,auth=auth,timeout=10)
updated.raise_for_status()
for _ in range(90):
    status=requests.get(endpoint,auth=auth,timeout=10).json()
    if status["applied"]:
        break
    time.sleep(2)
else:
    raise AssertionError("Collector did not apply settings")
assert status["revision"]==updated.json()["revision"]
assert any(t["name"]=="Reference" for t in requests.get(base+"/api/live",auth=auth,timeout=10).json()["targets"])
print("Settings applied by the running collector")
conn.execute("INSERT INTO meta VALUES('restart_test','ok')")
conn.commit()
PY
docker compose restart
# Validate the opt-in wizard separately, then test the unattended defaults.
(
    mkdir -p wizard-check
    cp .env.example wizard-check/
    cd wizard-check
    yes '' | python3 ../scripts/setup.py --wizard --configure-only >/dev/null
    test -s .env
)
sh setup.sh --non-interactive
docker compose exec -T dashboard python - <<'PY'
import os, sqlite3
conn = sqlite3.connect(os.environ["PINGLOG_DB"])
assert conn.execute("SELECT v FROM meta WHERE k='restart_test'").fetchone()==("ok",)
PY

docker compose exec -T dashboard python - <<'PY'
import os, requests
auth=("pinglog",os.environ["WEB_PASSWORD"])
settings=requests.get("http://127.0.0.1:3000/api/settings",auth=auth,timeout=10).json()
assert settings["values"]["DNS_QUERY"]=="example.com"
assert settings["values"]["names"]["1.1.1.1"]=="Reference"
print("Settings preserved after restart")
PY
# Exercise real Linux ping in an isolated disposable namespace without modifying host permissions.
docker run --rm --network none --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges --sysctl net.ipv4.ping_group_range="10001 10001" pinglog-local-collector:local python -c 'from pinger.probes import icmp_probe; assert icmp_probe("127.0.0.1")["status"]=="OK"; print("Unprivileged ICMP loopback passed")'
