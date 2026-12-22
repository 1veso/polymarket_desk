#!/usr/bin/env bash
# Start the read-only dashboard (separate from the trading service; never starts or touches it).
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; mkdir -p "$ROOT/dashboard/run" "$ROOT/logs"
if ! flock -n "$ROOT/dashboard/run/dashboard-loop.lock" true 2>/dev/null; then echo "dashboard already running (pid $(cat "$ROOT/dashboard/run/dashboard.pid" 2>/dev/null))"; exit 0; fi
setsid nohup bash -c '
  exec 9>"'"$ROOT"'/dashboard/run/dashboard-loop.lock"; flock -n 9 || exit 0
  echo $$ > "'"$ROOT"'/dashboard/run/dashboard-loop.pid"
  trap "kill \$child 2>/dev/null; exit 0" TERM INT
  while true; do "'"$ROOT"'/.venv/bin/python" -u "'"$ROOT"'/dashboard/server.py" 9>&- & child=$!; wait $child; sleep 3; done
' >> "$ROOT/logs/dashboard.log" 2>&1 < /dev/null &
for i in $(seq 1 20); do curl -fsS -o /dev/null "http://127.0.0.1:${DASHBOARD_PORT:-8795}/healthz" 2>/dev/null && break; sleep 0.25; done
"$ROOT/bin/dashboard-status.sh"
