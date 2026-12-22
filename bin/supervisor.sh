#!/usr/bin/env bash
# Respawn-loop supervisor (box has no systemd/cron). Single instance via flock on run/supervisor.lock.
# Restarts the service 3s after exit; kills it if its heartbeat is older than HB_STALE_S (hung).
# Every heartbeat kill or abnormal exit writes a fault record to run/faults/ that the next service start turns into ONE
# Telegram alert per fault kind per hour (dedupe key in the outbox). In a crash loop (service never reaches recovery)
# the supervisor flushes the faults directly with `desk.py fault-flush --send`; faults become incidents (btc5m/incidents.py): one alert per incident, one on recovery.
# TERM/INT stop the service and exit.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="$ROOT/run"; LOG="$ROOT/logs"; mkdir -p "$RUN" "$LOG" "$RUN/faults"
HB_STALE_S="${BTC5M_HB_STALE_S:-60}"; GRACE_S="${BTC5M_GRACE_S:-90}"
exec 9>"$RUN/supervisor.lock"
flock -n 9 || { echo "$(date -Is) supervisor already running (lock held) -> exit"; exit 1; }
echo $$ > "$RUN/supervisor.pid"
CHILD=""; STOP=0; EXITS=()
fault() { # kind detail
  printf '{"kind":"%s","ts":%s,"detail":"%s"}\n' "$1" "$(date +%s)" "$2" > "$RUN/faults/$(date +%s%N)-$1.json"
  echo "$(date -Is) supervisor: FAULT $1: $2" >> "$LOG/supervisor.log"
}
trap 'STOP=1; [ -n "$CHILD" ] && kill -TERM "$CHILD" 2>/dev/null; wait "$CHILD" 2>/dev/null; rm -f "$RUN/supervisor.pid" "$RUN/service.pid"; exit 0' TERM INT
while [ $STOP -eq 0 ]; do
  if [ -f "$LOG/service.log" ] && [ $(stat -c %s "$LOG/service.log") -gt 209715200 ]; then mv "$LOG/service.log" "$LOG/service.log.1"; fi
  echo "$(date -Is) supervisor: starting service" >> "$LOG/supervisor.log"
  "$ROOT/.venv/bin/python" -u "$ROOT/desk.py" run 9>&- >> "$LOG/service.log" 2>&1 &
  CHILD=$!; echo $CHILD > "$RUN/service.pid"
  START=$(date +%s); KILLED=0
  while kill -0 "$CHILD" 2>/dev/null; do
    sleep 5 9>&- & wait $!
    NOW=$(date +%s)
    if [ $((NOW-START)) -gt "$GRACE_S" ]; then
      HB=$(stat -c %Y "$RUN/heartbeat.json" 2>/dev/null || echo 0)
      if [ $((NOW-HB)) -gt "$HB_STALE_S" ]; then
        echo "$(date -Is) supervisor: heartbeat stale $((NOW-HB))s -> killing $CHILD" >> "$LOG/supervisor.log"
        fault heartbeat_kill "service pid $CHILD heartbeat stale $((NOW-HB))s; killed and restarted by supervisor"
        KILLED=1; touch "$RUN/supervisor_killed"
        kill -TERM "$CHILD" 2>/dev/null; for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$CHILD" 2>/dev/null || break; sleep 1; done
        kill -KILL "$CHILD" 2>/dev/null; break      # (a killed child stays a zombie until wait -> never re-detect)
      fi
    fi
  done
  wait "$CHILD"; RC=$?
  echo "$(date -Is) supervisor: service exited rc=$RC" >> "$LOG/supervisor.log"
  if [ $STOP -eq 0 ] && [ $KILLED -eq 0 ]; then
    if [ "$RC" -eq 3 ]; then fault duplicate_blocked "service refused to start: another service holds run/service.lock"
    else fault service_exit "service pid $CHILD exited unexpectedly rc=$RC"; fi
  fi
  if [ $STOP -eq 0 ]; then
    NOW=$(date +%s); EXITS+=("$NOW"); RECENT=0
    for t in "${EXITS[@]}"; do [ $((NOW-t)) -lt 600 ] && RECENT=$((RECENT+1)); done
    if [ $RECENT -ge 3 ]; then
      echo "$(date -Is) supervisor: crash loop ($RECENT exits/10min) -> direct fault flush, backoff 60s" >> "$LOG/supervisor.log"
      timeout 40 "$ROOT/.venv/bin/python" "$ROOT/desk.py" fault-flush --send 9>&- >> "$LOG/supervisor.log" 2>&1
      sleep 60 9>&- & wait $!
    else sleep 3 9>&- & wait $!; fi
  fi
done
