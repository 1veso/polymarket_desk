#!/usr/bin/env bash
# Stop only the dashboard loop + server. Never signals the trading service.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
L=$(cat "$ROOT/dashboard/run/dashboard-loop.pid" 2>/dev/null); P=$(cat "$ROOT/dashboard/run/dashboard.pid" 2>/dev/null)
[ -n "$L" ] && grep -q "dashboard" /proc/$L/cmdline 2>/dev/null && kill "$L" 2>/dev/null
[ -n "$P" ] && grep -q "dashboard/server.py" /proc/$P/cmdline 2>/dev/null && kill "$P" 2>/dev/null
for i in $(seq 1 20); do flock -n "$ROOT/dashboard/run/dashboard.lock" true 2>/dev/null && break; sleep 0.25; done
echo "dashboard stopped"
