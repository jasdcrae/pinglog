#!/bin/sh
set -eu
[ ! -e .env ] || { echo "Use a fresh CI checkout"; exit 1; }
sh setup.sh
docker compose exec -T dashboard python - <<'PY'
import os, sqlite3, requests
base = "http://127.0.0.1:3000"
auth = ("pinglog", os.environ["WEB_PASSWORD"])
assert requests.get(base,timeout=10).status_code == 401
assert requests.get(base+"/api/live",auth=auth,timeout=10).json()["targets"]
assert requests.get(base+"/api/export/report.pdf",auth=auth,timeout=40).content.startswith(b"%PDF")
conn = sqlite3.connect(os.environ["PINGLOG_DB"])
conn.execute("INSERT INTO meta VALUES('restart_test','ok')")
conn.commit()
PY
docker compose restart
sh setup.sh
docker compose exec -T dashboard python - <<'PY'
import os, sqlite3
conn = sqlite3.connect(os.environ["PINGLOG_DB"])
assert conn.execute("SELECT v FROM meta WHERE k='restart_test'").fetchone()==("ok",)
PY
