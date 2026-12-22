"""Telegram notifier via a durable outbox. Sending failures never propagate; messages are retried with backoff.
Token is read from .env, falling back to the process environment; chat id from .env. Neither is ever logged.
If no chat id is configured, the chat is auto-discovered with getUpdates, and ONLY a private chat that has itself messaged
the bot is accepted (exactly one distinct such chat; otherwise nothing is sent). The discovered id is saved to .env (0600).
Unsent messages stay in the outbox until a chat is known."""
import os, time, asyncio, logging, requests
from . import config as C

log = logging.getLogger("notifier")
now_ms = lambda: int(time.time() * 1000)

def load_env(path=os.path.join(C.ROOT, ".env")):
    out = {}
    try:
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1); out[k.strip()] = v.strip()
    except FileNotFoundError: pass
    if not out.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_BOT_TOKEN"):
        out["TELEGRAM_BOT_TOKEN"] = os.environ["TELEGRAM_BOT_TOKEN"]
    return out

def discover_chat(tok, path=os.path.join(C.ROOT, ".env")):
    """Return (chat_id or None, note). Accepts only private chats whose user sent the bot a message."""
    try:
        j = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"limit": 100}, timeout=15).json()
    except Exception as e:
        return None, type(e).__name__
    if not j.get("ok"): return None, str(j.get("description"))[:200]
    chats = set()
    for u in j.get("result", []):
        m = u.get("message") or {}
        c, frm = m.get("chat") or {}, m.get("from") or {}
        if c.get("type") == "private" and frm.get("id") == c.get("id") and not frm.get("is_bot"):
            chats.add(c["id"])
    if len(chats) != 1:
        return None, ("no private chat has messaged the bot yet" if not chats else f"{len(chats)} different chats messaged the bot; set TELEGRAM_CHAT_ID manually")
    chat = str(chats.pop())
    try:
        lines = [l for l in (open(path).read().splitlines() if os.path.exists(path) else []) if not l.startswith("TELEGRAM_CHAT_ID=")]
        lines.append(f"TELEGRAM_CHAT_ID={chat}")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: f.write("\n".join(lines) + "\n")
        os.chmod(path, 0o600)
    except Exception as e:
        log.warning("could not persist discovered chat id: %s", type(e).__name__)
    return chat, "discovered via getUpdates"

def enqueue(db, kind, text, key=None):
    try:
        db.execute("INSERT OR IGNORE INTO outbox(created_ms,kind,text,dedupe_key) VALUES(?,?,?,?)", (now_ms(), kind, text[:4000], key))
    except Exception: log.exception("enqueue")

def send_now(text, env=None):
    env = env or load_env()
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not tok or not chat: return False, "telegram not configured"
    try:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", data={"chat_id": chat, "text": text,
                          "disable_web_page_preview": "true"}, timeout=15)
        j = r.json()
        return bool(j.get("ok")), ("" if j.get("ok") else str(j.get("description"))[:200])
    except Exception as e:
        return False, type(e).__name__   # no URL (contains token) in the error text

async def sender(db, state):
    while True:
        await asyncio.sleep(3)
        try:
            env = load_env()
            if not env.get("TELEGRAM_BOT_TOKEN"):
                state.set_feed("telegram", "not_configured", "no bot token"); continue
            if not env.get("TELEGRAM_CHAT_ID"):
                if time.time() - getattr(sender, "_last_discover", 0) < 60: continue
                sender._last_discover = time.time()
                chat, note = await asyncio.to_thread(discover_chat, env["TELEGRAM_BOT_TOKEN"])
                if not chat:
                    state.set_feed("telegram", "awaiting_chat", note); continue
                env["TELEGRAM_CHAT_ID"] = chat; state.set_feed("telegram", "chat_discovered")
            rows = db.execute("SELECT id,text,attempts,created_ms FROM outbox WHERE sent_ms IS NULL AND attempts<30 ORDER BY id LIMIT 5").fetchall()
            for r in rows:
                ok, err = await asyncio.to_thread(send_now, r["text"], env)
                if ok:
                    db.execute("UPDATE outbox SET sent_ms=?, attempts=attempts+1 WHERE id=?", (now_ms(), r["id"]))
                    state.set_feed("telegram", "ok")
                else:
                    db.execute("UPDATE outbox SET attempts=attempts+1, last_error=? WHERE id=?", (err, r["id"]))
                    state.set_feed("telegram", "error", err); await asyncio.sleep(min(60, 2 ** min(r["attempts"], 6))); break
                await asyncio.sleep(1.1)
        except Exception:
            log.exception("sender")


FAULT_TITLES = {"heartbeat_kill": "SUPERVISOR KILLED A HUNG SERVICE", "service_exit": "SERVICE EXITED UNEXPECTEDLY",
                "duplicate_blocked": "DUPLICATE SERVICE START BLOCKED"}

def flush_faults(db, run_dir, hour_bucket=None):
    """Turn supervisor fault records (run/faults/*.json) into 'service' incidents (btc5m/incidents.py): ONE alert per incident;
    further records while the incident is open are logged only; recovery sends one RECOVERED alert.
    Processed records are moved to run/faults/processed/. Returns list of (kind, enqueued_bool)."""
    import json, glob, datetime
    fd = os.path.join(run_dir, "faults"); done = os.path.join(fd, "processed"); os.makedirs(done, exist_ok=True)
    out = []
    for f in sorted(glob.glob(os.path.join(fd, "*.json"))):
        try: r = json.load(open(f))
        except Exception: r = {"kind": "unknown", "ts": int(time.time()), "detail": "unreadable fault record"}
        t = datetime.datetime.fromtimestamp(r.get("ts", time.time()), C.TZ)
        from . import incidents
        new = incidents.open_incident(db, "service", f"{FAULT_TITLES.get(r.get('kind'), r.get('kind'))} at {t:%H:%M:%S} Berlin",
                                      f"{r.get('detail','')}. Open orders were cancelled by restart recovery; halts unchanged.",
                                      int(r.get("ts", time.time()) * 1000))
        log.warning("fault record %s -> %s", os.path.basename(f), "alert queued" if new else "deduplicated (incident open)")
        os.replace(f, os.path.join(done, os.path.basename(f))); out.append((r.get("kind"), new))
    return out
