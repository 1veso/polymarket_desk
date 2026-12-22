"""Incident-based alert dedupe (2026-11-02): one fault -> exactly ONE fault alert, its recovery -> exactly ONE recovery alert.

An incident has a class:
  service   supervisor heartbeat kill, unexpected exit, crash loop, duplicate refused, unclean restart
  feed      Binance or Chainlink TWAP (RTDS) stale for >= OPEN_AFTER_S (entries already blocked by the Guard)
  loop      main-loop exceptions
While an incident of a class is open, further faults of that class only update its counters (logged, never re-alerted).
It closes once the condition has been healthy for CLOSE_AFTER_S. That sends one RECOVERED alert.
Alerts go through the outbox, with unique dedupe keys inc-<id>-open and inc-<id>-close, so a
restart cannot resend them. Halts (manual / loss limit / accounting / reference fault) are NOT incidents. They keep their own
halt alert and are never cleared by recovery."""
import time, logging
from . import notifier

log = logging.getLogger("incidents")
OPEN_AFTER_S = {"feed": 60}
CLOSE_AFTER_S = {"service": 60, "feed": 60, "loop": 300}

def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY AUTOINCREMENT, cls TEXT, opened_ms INTEGER,
                  last_ms INTEGER, closed_ms INTEGER, n INTEGER DEFAULT 1, first_detail TEXT, last_detail TEXT)""")

def open_incident(db, cls, title, detail="", ts_ms=None):
    """Returns True if this opened a NEW incident (and queued its single alert)."""
    ensure(db); ts = ts_ms or int(time.time() * 1000)
    row = db.execute("SELECT id FROM incidents WHERE cls=? AND closed_ms IS NULL ORDER BY id LIMIT 1", (cls,)).fetchone()
    if row:
        db.execute("UPDATE incidents SET n=n+1, last_ms=?, last_detail=? WHERE id=?", (ts, f"{title}: {detail}"[:500], row[0]))
        log.warning("incident %s #%s continues (not re-alerted): %s %s", cls, row[0], title, detail[:200]); return False
    cur = db.execute("INSERT INTO incidents(cls,opened_ms,last_ms,first_detail,last_detail) VALUES(?,?,?,?,?)",
                     (cls, ts, ts, f"{title}: {detail}"[:500], f"{title}: {detail}"[:500]))
    iid = cur.lastrowid
    notifier.enqueue(db, "fault", f"[btc5m PAPER] FAULT ({cls} incident #{iid}): {title}. {detail} "
                     f"(one alert per incident; further {cls} faults are logged until recovery)", f"inc-{iid}-open")
    log.warning("incident %s #%s OPENED: %s %s", cls, iid, title, detail[:200]); return True

def close_incidents(db, cls, summary="", ts_ms=None):
    ensure(db); ts = ts_ms or int(time.time() * 1000); n = 0
    for iid, opened, cnt in db.execute("SELECT id, opened_ms, n FROM incidents WHERE cls=? AND closed_ms IS NULL", (cls,)).fetchall():
        db.execute("UPDATE incidents SET closed_ms=? WHERE id=?", (ts, iid))
        notifier.enqueue(db, "recovery", f"[btc5m PAPER] RECOVERED ({cls} incident #{iid}) after {(ts - opened) / 60000:.1f} min, "
                         f"{cnt} fault event(s). {summary}".strip(), f"inc-{iid}-close")
        log.info("incident %s #%s CLOSED", cls, iid); n += 1
    return n

def open_classes(db):
    ensure(db); return {r[0] for r in db.execute("SELECT DISTINCT cls FROM incidents WHERE closed_ms IS NULL")}

class Tracker:
    """Debounces a boolean condition per class: bad for >= OPEN_AFTER_S opens; good for >= CLOSE_AFTER_S closes."""
    def __init__(self, db): self.db = db; self.bad_since = {}; self.good_since = {}
    def observe(self, cls, bad, title="", detail="", now_s=None):
        t = now_s if now_s is not None else time.time()
        if bad:
            self.good_since.pop(cls, None); self.bad_since.setdefault(cls, t)
            if t - self.bad_since[cls] >= OPEN_AFTER_S.get(cls, 0) and cls not in open_classes(self.db):
                open_incident(self.db, cls, title, detail, int(t * 1000))
        else:
            self.bad_since.pop(cls, None); self.good_since.setdefault(cls, t)
            if t - self.good_since[cls] >= CLOSE_AFTER_S.get(cls, 60) and cls in open_classes(self.db):
                close_incidents(self.db, cls, detail, int(t * 1000))
