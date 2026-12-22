#!/usr/bin/env bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; PORT=${DASHBOARD_PORT:-8795}
if flock -n "$ROOT/dashboard/run/dashboard.lock" true 2>/dev/null; then echo "dashboard: NOT running"; exit 1; fi
H=$(curl -fsS "http://127.0.0.1:$PORT/healthz" 2>/dev/null || echo "no response")
echo "dashboard: running · server pid $(cat "$ROOT/dashboard/run/dashboard.pid" 2>/dev/null) · loop pid $(cat "$ROOT/dashboard/run/dashboard-loop.pid" 2>/dev/null) · http://127.0.0.1:$PORT/ · healthz=$H"
echo "access: open http://127.0.0.1:$PORT/?t=<DASHBOARD_TOKEN from .env> once; the token is then kept in an HttpOnly cookie"
