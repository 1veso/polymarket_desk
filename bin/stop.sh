#!/usr/bin/env bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
P=$(cat "$ROOT/run/supervisor.pid" 2>/dev/null)
if [ -z "$P" ] || ! kill -0 "$P" 2>/dev/null; then echo "not running"; exit 0; fi
kill -TERM "$P"; for i in $(seq 1 30); do kill -0 "$P" 2>/dev/null || { echo "stopped"; exit 0; }; sleep 1; done
echo "supervisor did not exit in 30s"; exit 1
