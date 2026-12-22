#!/bin/bash
# sandbox incident-dedupe test: copy of current code, fresh sandbox DBs, no Telegram creds (alerts stay in the sandbox outbox)
set -u
S=/tmp/btc5m-ctest; R=/workspace/btc5m-desk
echo "=== $(date -Iseconds) sandbox $S (copy of code at this time, fresh DBs, no .env)"
(cd $S && bin/stop.sh >/dev/null 2>&1)
rm -rf $S/btc5m $S/bin $S/desk.py $S/data $S/run $S/logs; cp -r $R/btc5m $R/bin $R/desk.py $S/; mkdir -p $S/data $S/run $S/logs
ln -sfn $R/.venv $S/.venv 2>/dev/null
cd $S; export BTC5M_HB_STALE_S=10 BTC5M_GRACE_S=15
bin/start.sh; sleep 25
svc() { pgrep -f "$S/desk.py run" | head -1; }
P=$(svc); echo "SIGSTOP service $P (hang #1)"; kill -STOP $P; sleep 30
P=$(svc); echo "new service $P; SIGSTOP (hang #2)"; kill -STOP $P; sleep 30
P=$(svc); echo "new service $P; SIGKILL (crash)"; kill -KILL $P; sleep 10
sleep 60; P=$(svc); echo "after crash-loop backoff: service $P; waiting 100 s healthy"; sleep 100
echo "-- supervisor log"; grep -h "FAULT\|crash loop" logs/supervisor.log
echo "-- incidents"; .venv/bin/python - <<'PY'
import sqlite3; d=sqlite3.connect("file:/tmp/btc5m-ctest/data/desk.db?mode=ro",uri=True)
for r in d.execute("SELECT id,cls,n,closed_ms IS NOT NULL,substr(first_detail,1,90) FROM incidents"): print(r)
print("-- outbox (fault/recovery/status/halt rows)")
for r in d.execute("SELECT id,kind,dedupe_key,substr(text,1,150) FROM outbox WHERE kind IN ('fault','recovery','status','halt') ORDER BY id"): print(r)
PY
bin/stop.sh
