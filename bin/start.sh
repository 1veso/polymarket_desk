#!/usr/bin/env bash
# Idempotent, race-safe start. Safe to call from routines/boot hooks any number of times, concurrently.
# Liveness is decided by the supervisor's flock (not a pid file, which can be stale or reused).
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; mkdir -p "$ROOT/run" "$ROOT/logs"
exec 8>"$ROOT/run/start.lock"; flock -w 20 8 || { echo "another start.sh is in progress"; exit 0; }
if ! flock -n "$ROOT/run/supervisor.lock" true 2>/dev/null; then
  echo "already running (supervisor pid $(cat "$ROOT/run/supervisor.pid" 2>/dev/null))"; exit 0; fi
if ! flock -n "$ROOT/run/service.lock" true 2>/dev/null; then
  echo "WARNING: a service process holds run/service.lock without a supervisor (orphan); not starting another"; exit 2; fi
setsid nohup "$ROOT/bin/supervisor.sh" 8>&- >> "$ROOT/logs/supervisor.log" 2>&1 < /dev/null &
for i in $(seq 1 20); do flock -n "$ROOT/run/supervisor.lock" true 2>/dev/null || break; sleep 0.25; done
echo "started supervisor pid $(cat "$ROOT/run/supervisor.pid" 2>/dev/null)"
