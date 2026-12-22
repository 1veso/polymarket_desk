#!/usr/bin/env python3
"""POLYMARKET DESK dashboard server (read-only presentation layer).

* stdlib ThreadingHTTPServer bound to 127.0.0.1 only; own flock lock (dashboard/run/dashboard.lock)
* GET /api/snapshot -> one consistent, timestamped JSON snapshot, rebuilt at most once per second (bounded reads, mode=ro)
* GET /api/stream   -> Server-Sent Events, one snapshot per second
* Auth: long random DASHBOARD_TOKEN from .env. `/?t=<token>` sets an HttpOnly cookie and redirects to a clean URL; every other
  request needs the cookie (or `Authorization: Bearer`). Tokens are never logged (query strings are stripped from logs).
* The only file it writes is dashboard/data/presentation.db (equity snapshots for the chart) — not trading state.
Never starts or signals the trading process."""
import fcntl, hmac, json, os, signal, sqlite3, sys, threading, time, traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
from dashboard import snapshot as S

HERE = os.path.join(ROOT, "dashboard"); STATIC = os.path.join(HERE, "static")
PRES_DB = os.path.join(HERE, "data", "presentation.db")
PORT = int(os.environ.get("DASHBOARD_PORT", "8795")); HOST = "127.0.0.1"
SNAP_EVERY_S = 15
# verification only: DASHBOARD_FIXTURE=<dir> serves copies (desk.db, market_data.db, heartbeat.json) instead of the live desk files
_FX = os.environ.get("DASHBOARD_FIXTURE")
FIX = dict(desk=f"{_FX}/desk.db", data=f"{_FX}/market_data.db", hb=f"{_FX}/heartbeat.json") if _FX else {}
if _FX: PRES_DB = f"{_FX}/presentation.db"
RUNDIR = os.path.join(HERE, "run") if not _FX else _FX

def load_token():
    for line in open(os.path.join(ROOT, ".env")):
        if line.startswith("DASHBOARD_TOKEN="): return line.split("=", 1)[1].strip()
    raise SystemExit("DASHBOARD_TOKEN missing from .env")

TOKEN = load_token(); COOKIE = "pmdesk"
BOOT_ID = f"{int(time.time()*1000):x}"
_cache = {"t": 0.0, "body": b"{}", "obj": None}; _lock = threading.Lock()

def log(msg): print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)

def snapshot():
    with _lock:
        if time.time() - _cache["t"] >= 0.9:
            try:
                o = S.build(desk_db=FIX.get("desk"), data_db=FIX.get("data"), heartbeat=FIX.get("hb"), pres_db=PRES_DB); o["boot_id"] = BOOT_ID; o["dashboard_ok"] = True
            except Exception as e:
                log("snapshot error: " + "".join(traceback.format_exception_only(type(e), e)).strip())
                prev = _cache["obj"] or {}
                o = dict(prev, server_ms=int(time.time()*1000), build_error=f"{type(e).__name__}: {e}"[:200], boot_id=BOOT_ID, dashboard_ok=True)
            _cache.update(t=time.time(), obj=o, body=json.dumps(o, separators=(",", ":"), default=str).encode())
        return _cache["body"], _cache["obj"]

def recorder():
    """Equity presentation snapshots every SNAP_EVERY_S seconds, only while the engine heartbeat is fresh."""
    c = sqlite3.connect(PRES_DB, timeout=5); c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS equity_snapshots(ts_ms INTEGER PRIMARY KEY, equity_bid REAL, book_equity REAL, cash REAL, reserved REAL,
                 open_value REAL, realized REAL, unrealized REAL, epoch TEXT, marks_stale INTEGER, heartbeat_ms INTEGER)"""); c.commit()
    while True:
        try:
            _, o = snapshot(); a = (o or {}).get("account")
            if o and a and o.get("engine", {}).get("available") and not o.get("build_error"):
                c.execute("INSERT OR IGNORE INTO equity_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (o["server_ms"], a["equity_marked_at_bid"], a["book_equity"], a["free_cash"], a["reserved_cash"], a["open_value_at_bid"],
                           a["realized"], a["unrealized_at_bid"], a["current_epoch"]["label"], a["marks_stale"], o["engine"]["heartbeat_ms"]))
                c.execute("DELETE FROM equity_snapshots WHERE ts_ms < ?", (o["server_ms"] - 30 * 86400 * 1000,)); c.commit()
        except Exception as e: log(f"recorder error: {type(e).__name__}: {e}")
        time.sleep(SNAP_EVERY_S)

TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}

class H(BaseHTTPRequestHandler):
    server_version = "pmdesk"; sys_version = ""
    def log_message(self, fmt, *args):
        pass  # request logging disabled: URLs may carry the token
    def _authed(self, q):
        ck = self.headers.get("Cookie", "")
        for part in ck.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, TOKEN): return True
        auth = self.headers.get("Authorization", "")
        return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:], TOKEN)
    def _send(self, code, body, ctype="text/plain; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer"); self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        u = urlsplit(self.path); q = parse_qs(u.query)
        if "t" in q:
            if hmac.compare_digest(q["t"][0], TOKEN):
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self._send(303, b"", extra={"Location": "/", "Set-Cookie": f"{COOKIE}={TOKEN}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}"})
            return self._send(401, b"unauthorized")
        if u.path == "/healthz": return self._send(200, b"ok")
        if not self._authed(q): return self._send(401, b"unauthorized - open the dashboard with its access link")
        if u.path == "/api/snapshot":
            body, _ = snapshot(); return self._send(200, body, "application/json")
        if u.path == "/api/stream":
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no"); self.end_headers()
            try:
                for _ in range(1800):   # bounded: client reconnects after ~30 min
                    body, _o = snapshot(); self.wfile.write(b"data: " + body + b"\n\n"); self.wfile.flush(); time.sleep(1)
            except (BrokenPipeError, ConnectionResetError): pass
            return
        name = "index.html" if u.path in ("/", "/index.html") else u.path.lstrip("/")
        fp = os.path.realpath(os.path.join(STATIC, name))
        if not fp.startswith(STATIC + os.sep) or not os.path.isfile(fp): return self._send(404, b"not found")
        return self._send(200, open(fp, "rb").read(), TYPES.get(os.path.splitext(fp)[1], "application/octet-stream"))

def main():
    os.makedirs(os.path.join(HERE, "run"), exist_ok=True); os.makedirs(os.path.dirname(PRES_DB), exist_ok=True)
    lk = open(os.path.join(RUNDIR, "dashboard.lock"), "w")
    try: fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: log("another dashboard server holds the lock; exiting"); sys.exit(0)
    open(os.path.join(RUNDIR, "dashboard.pid"), "w").write(str(os.getpid()))
    threading.Thread(target=recorder, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), H); srv.daemon_threads = True
    signal.signal(signal.SIGTERM, lambda *a: (log("SIGTERM, stopping"), os._exit(0)))
    log(f"dashboard listening on http://{HOST}:{PORT}/ (read-only; token auth)")
    srv.serve_forever()

if __name__ == "__main__": main()
