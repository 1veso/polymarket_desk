#!/usr/bin/env python3
"""btc5m paper desk CLI.
  desk.py run                  run the service in the foreground (the supervisor calls this)
  desk.py record               recorder only (no trading logic)
  desk.py status [--json]      service + desk status
  desk.py report daily|weekly [YYYY-MM-DD] [--send]
  desk.py halt "reason" | resume [manual|weekly|daily|accounting|reference]
  desk.py versions             run epochs (simulator/model/strategy/config versions) and per-epoch forward counters
  desk.py reconcile            full cash / position / fee / realized / unrealized reconciliation (JSON)
  desk.py fault-flush [--send]  queue (and optionally send) supervisor fault alerts, deduplicated per kind per hour
  desk.py telegram-test        send one test message to the configured chat
"""
import sys, os, json, time, datetime, sqlite3, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from btc5m import config as C

def status(as_json=False):
    out = {}
    pidf = os.path.join(C.RUN_DIR, "supervisor.pid")
    sup = None
    if os.path.exists(pidf):
        try:
            p = int(open(pidf).read().strip()); os.kill(p, 0); sup = p
        except Exception: sup = None
    out["supervisor_pid"] = sup
    hb = None
    try: hb = json.load(open(C.HEARTBEAT))
    except Exception: pass
    now = int(time.time() * 1000)
    if hb:
        age = (now - hb["ts_ms"]) / 1000
        alive = age < 15
        out.update(service="running" if alive else f"NOT RUNNING (last heartbeat {age:.0f}s ago)", status=hb["status"] if alive else "stopped",
                   reason=hb["reason"], pid=hb["pid"], since=datetime.datetime.fromtimestamp(hb["started_ms"] / 1000, C.TZ).isoformat(timespec="seconds"),
                   bn_price=hb["bn_price"], bn_age_ms=hb["bn_age_ms"], twap_age_ms=hb["twap_age_ms"], feeds=hb["feeds"],
                   halts=hb["halts"], working_orders=hb["working_orders"], open_positions=hb["open_positions"], account=hb["account"],
                   counters=hb["counters"])
    else:
        out.update(service="NOT RUNNING (no heartbeat)", status="stopped")
    try:
        db = sqlite3.connect(f"file:{C.DESK_DB}?mode=ro", uri=True)
        w = db.execute("SELECT COUNT(*), COALESCE(SUM(observed),0), COALESCE(SUM(eligible),0), COALESCE(SUM(ref_status='missing'),0) FROM windows WHERE settled=1").fetchone()
        try: w2 = db.execute("SELECT COALESCE(SUM(observed_v2),0), COALESCE(SUM(eligible_v2),0) FROM windows WHERE settled=1").fetchone()
        except Exception: w2 = (None, None)
        try: w3 = db.execute("""SELECT COALESCE(SUM(observed_v3),0), COALESCE(SUM(eligible_v3),0),
                                COALESCE(SUM(cov_v3_status LIKE 'undeterminable%'),0) FROM windows WHERE settled=1""").fetchone()
        except Exception: w3 = (None, None, None)
        out["windows"] = dict(settled=w[0], adequately_observed_v1_strict=w[1], eligible_v1_strict=w[2],
                              adequately_observed_v2=w2[0], eligible_v2=w2[1],
                              adequately_observed_v3=w3[0], eligible_v3=w3[1], v3_coverage_undeterminable=w3[2],
                              coverage_rule_current="cov-v3-healthy-fresh-nogap (adopted 2026-11-02 21:34 Berlin)",
                              skipped_no_ref=w[3], target=C.PAPER_TARGET_WINDOWS)
        out["orders"] = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        out["fills"] = db.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        out["settlements"] = db.execute("SELECT COUNT(*) FROM settlements").fetchone()[0]
        out["outbox_unsent"] = db.execute("SELECT COUNT(*) FROM outbox WHERE sent_ms IS NULL").fetchone()[0]
    except Exception as e: out["db_error"] = str(e)
    if as_json: print(json.dumps(out, indent=1, default=str)); return
    print(f"service: {out['service']}  supervisor pid: {sup}")
    print(f"status:  {out.get('status')} — {out.get('reason','')}")
    if hb:
        a = out["account"]
        print(f"since:   {out['since']}  pid {out['pid']}  BTC(binance) {out['bn_price']}  binance age {out['bn_age_ms']} ms  twap age {out['twap_age_ms']} ms")
        print(f"account: cash ${a['cash']:.2f} reserved ${a['reserved']:.2f} open-cost ${a['open_cost']:.2f} equity(book) ${a['book_equity']:.2f} realized ${a['realized']:+.2f} recon {'OK' if not a['problems'] else a['problems']}")
        print(f"halts:   {out['halts'] or 'none'}   working orders {out['working_orders']}  open positions {out['open_positions']}")
        print("feeds:   " + ", ".join(f"{k}={v[0]}" for k, v in out["feeds"].items()))
    if "windows" in out:
        print(f"windows: {out['windows']}  orders {out['orders']} fills {out['fills']} settlements {out['settlements']} telegram-unsent {out['outbox_unsent']}")

def main():
    a = sys.argv[1:] or ["status"]
    cmd = a[0]
    if cmd == "run":
        from btc5m.app import run; run(False)
    elif cmd == "record":
        from btc5m.app import run; run(True)
    elif cmd == "status": status("--json" in a)
    elif cmd == "report":
        from btc5m import reports, notifier
        kind = a[1] if len(a) > 1 else "daily"
        day = next((x for x in a[2:] if not x.startswith("--")), None)
        txt, path = reports.build(kind, day)
        print(txt); print(f"\n[written to {path}]")
        if "--send" in a:
            ok, err = notifier.send_now("[btc5m PAPER] " + txt); print("telegram:", "sent" if ok else f"not sent ({err})")
    elif cmd in ("halt", "resume"):
        from btc5m.db import init_desk
        db = init_desk(C.DESK_DB, C.START_BALANCE)
        if cmd == "halt":
            db.execute("INSERT OR REPLACE INTO risk_state VALUES('manual_halt',?,?)", (a[1] if len(a) > 1 else "operator", int(time.time() * 1000)))
            print("manual halt set")
        else:
            k = {"manual": "manual_halt", "weekly": "weekly_halt", "daily": "daily_halt", "accounting": "accounting_fault",
                 "reference": "reference_fault"}[a[1] if len(a) > 1 else "manual"]
            db.execute("DELETE FROM risk_state WHERE k=?", (k,)); print(f"cleared {k}")
    elif cmd in ("versions", "reconcile"):
        from btc5m import versions
        db = sqlite3.connect(f"file:{C.DESK_DB}?mode=ro", uri=True)
        out = dict(epochs=versions.epochs(db), counters=versions.counters(db)) if cmd == "versions" else versions.reconcile_full(db)
        print(json.dumps(out, indent=1, default=str))
    elif cmd == "fault-flush":
        # used by the supervisor in a crash loop; dedupes against the outbox; sends only fault rows, marks them sent
        from btc5m.db import init_desk
        from btc5m import notifier
        db = init_desk(C.DESK_DB, C.START_BALANCE)
        print("fault records:", notifier.flush_faults(db, C.RUN_DIR))
        if "--send" in a:
            for r in db.execute("SELECT id,text FROM outbox WHERE sent_ms IS NULL AND kind='fault' ORDER BY id LIMIT 5").fetchall():
                ok, err = notifier.send_now(r[1])
                db.execute("UPDATE outbox SET attempts=attempts+1, sent_ms=?, last_error=? WHERE id=?",
                           (int(time.time() * 1000) if ok else None, None if ok else err, r[0]))
                print("fault alert", r[0], "sent" if ok else f"not sent ({err})")
    elif cmd == "telegram-test":
        from btc5m import notifier
        ok, err = notifier.send_now("[btc5m PAPER] test notification: the paper desk can reach this chat. No real trading is enabled.")
        print("sent" if ok else f"failed: {err}")
    else:
        print(__doc__)

if __name__ == "__main__": main()
