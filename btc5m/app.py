"""The single persistent service: Watcher + Brain + paper Executor + Guard + settlement + notifier + scheduled reports."""
import hashlib, asyncio, json, os, time, logging, datetime, signal
from . import config as C
from .db import init_data, init_desk
from .watcher import State, Watcher
from .brain import Brain
from .ledger import Ledger, AccountingError
from .guard import Guard
from .executor import PaperExecutor, LiveExecutorStub
from .plays import Plays
from . import notifier, reports, incidents, coverage

log = logging.getLogger("app")
now_ms = lambda: int(time.time() * 1000)

class Desk:
    def __init__(self, record_only=False):
        os.makedirs(C.RUN_DIR, exist_ok=True)
        self.record_only = record_only
        self.s = State()
        self.ddb = init_data(C.DATA_DB)
        self.db = init_desk(C.DESK_DB, C.START_BALANCE)
        self.w = Watcher(self.s, self.ddb)
        self.brain = Brain(self.s)
        self.L = Ledger(self.db)
        self.guard = Guard(self.db, self.L, self.s)
        self.ex = PaperExecutor(self.db, self.L, self.s, notify=self.on_fill)
        self.live = LiveExecutorStub()          # never used; exists so the interface is explicit
        self.plays = Plays(self)
        self.windows = {}
        for r in self.db.execute("SELECT * FROM windows WHERE settled=0 OR market_start>?", (int(time.time()) - 3600,)).fetchall():
            self.windows[r["market_start"]] = dict(r)
        from . import versions
        self.epoch = versions.register(self.db) if not record_only else None
        self.started_ms = now_ms(); self.status = ("starting", ""); self.last_reconcile = 0
        self.settle_attempts = {}

    # ---------- notifications
    def notify(self, kind, text, key=None): notifier.enqueue(self.db, kind, f"[btc5m PAPER] {text}", key)

    def on_fill(self, _kind, o, px, q, fee):
        self.notify("fill", f"SIMULATED fill (estimate): play {o['play']} BUY {o['outcome']} {q:g} sh @ {px:.3f}, fee ${fee:.5f} "
                    f"| window {datetime.datetime.fromtimestamp(o['market_start'], C.TZ):%H:%M} Berlin | order {o['id']}")

    # ---------- startup recovery
    def recover(self):
        ts = now_ms(); n = 0
        for o in self.ex.working():
            # conservative: queue position and fill evidence during downtime are unknown -> cancel every working order
            self.L.close_order(o["id"], "cancelled", ts, "restart recovery: order state during downtime unknown"); n += 1
        rec = self.L.reconcile()
        if rec["problems"]:
            self.guard.set("accounting_fault", "; ".join(rec["problems"]))
            log.error("ACCOUNTING FAULT at startup: %s", "; ".join(rec["problems"]))   # alerted once via its halt incident
        marker = os.path.join(C.RUN_DIR, "clean_stop")
        first_run = not os.path.exists(C.HEARTBEAT)   # fresh install: no previous heartbeat -> nothing was interrupted
        clean = os.path.exists(marker) or first_run
        if os.path.exists(marker): os.remove(marker)
        killed = os.path.join(C.RUN_DIR, "supervisor_killed")
        if os.path.exists(killed): clean = True; os.remove(killed)    # alerted via its fault record below, not twice
        notifier.flush_faults(self.db, C.RUN_DIR)
        try: log.info("coverage v2 backfill: %d settled window(s) recomputed", self.backfill_coverage_v2())
        except Exception: log.exception("coverage v2 backfill")
        try: log.info("coverage v3 backfill: %d settled window(s) evaluated from saved evidence", self.backfill_coverage_v3())
        except Exception: log.exception("coverage v3 backfill")
        (log.info if clean else (lambda t: (log.warning(t), incidents.open_incident(self.db, "service", "service restarted after an UNCLEAN stop (crash/kill/box restart)", t))))(f"service started (pid {os.getpid()}); restart recovery cancelled {n} order(s); "
                    f"cash ${rec['cash']:.2f} reserved ${rec['reserved']:.2f} open cost ${rec['open_cost']:.2f}; "
                    f"halts: {', '.join(self.guard.halts()) or 'none'}")
        return n

    # ---------- per-window bookkeeping
    def window(self, m, ts_ms):
        st = m["start_ts"]; w = self.windows.get(st)
        if w is None:
            w = dict(market_start=st, ref_twap=None, ref_status="pending", binance_open=None, settled=0, notes="")
            fee_bad = self.guard.market_ok(m, ts_ms)
            if fee_bad: w["notes"] = "market check at discovery: " + fee_bad
            self.windows[st] = w
            self.db.execute("INSERT OR IGNORE INTO windows(market_start,ref_status,settled,notes) VALUES(?,?,0,?)", (st, "pending", w["notes"]))
        el = ts_ms / 1000 - st
        if el >= 0 and w["ref_twap"] is None:
            k = self.s.twap_at(st * 1000)
            if k is not None:
                w["ref_twap"], w["ref_status"] = k, "ok"
                self.db.execute("UPDATE windows SET ref_twap=?, ref_status='ok' WHERE market_start=?", (k, st))
            elif el > 30 and w["ref_status"] == "pending":
                w["ref_status"] = "missing"
                self.db.execute("UPDATE windows SET ref_status='missing' WHERE market_start=?", (st,))
                self.plays.log(ts_ms, st, "*", el, "skip", "opening reference (TWAP60 at start) not established -> window skipped", force=True)
        if el >= 0 and w["binance_open"] is None and (ts_ms - self.started_ms) / 1000 > (ts_ms / 1000 - st) + 1:
            bo = self.s.bn_closes.get(st - 1) or self.s.binance_close_at(st - 1)
            if bo is not None:
                w["binance_open"] = bo
                self.db.execute("UPDATE windows SET binance_open=? WHERE market_start=?", (bo, st))
        return w["ref_twap"] if w["ref_status"] == "ok" else None

    # ---------- main loop
    async def loop(self):
        while True:
            await asyncio.sleep(0.25)
            ts = now_ms()
            try:
                if not self.record_only:
                    for st, m in sorted(self.s.markets.items()):
                        if st - 5 <= ts / 1000 <= st + C.WINDOW + 5:
                            K = self.window(m, ts)
                            self.plays.step(m, K, ts)
                    self.ex.process(ts)
                if ts - self.last_reconcile > 5000:
                    self.last_reconcile = ts
                    rec = self.L.reconcile()
                    if rec["problems"] and not self.guard.get("accounting_fault"):
                        self.guard.set("accounting_fault", "; ".join(rec["problems"]))
                        log.error("ACCOUNTING FAULT: %s -> all new entries halted", "; ".join(rec["problems"]))   # alert: halt incident
            except AccountingError as e:
                self.guard.set("accounting_fault", str(e)[:300])   # alert: halt incident (once)
                log.exception("accounting")
            except Exception as e:
                self.s.counters["loop_errors"] += 1; log.exception("loop")
                incidents.open_incident(self.db, "loop", "main loop error", f"{type(e).__name__}: {str(e)[:200]}")

    # ---------- settlement
    async def settler(self):
        while True:
            await asyncio.sleep(10)
            try:
                tnow = time.time()
                cands = [r[0] for r in self.db.execute("SELECT market_start FROM windows WHERE settled=0 AND market_start+300<?", (tnow - 20,))]
                cands += [r[0] for r in self.db.execute("SELECT DISTINCT market_start FROM positions WHERE settled=0 AND market_start+300<?", (tnow - 20,))]
                for st in sorted(set(cands)):
                    last = self.settle_attempts.get(st, 0); age = tnow - (st + 300)
                    if tnow - last < (20 if age < 1800 else 300): continue
                    self.settle_attempts[st] = tnow
                    res = await asyncio.to_thread(self.w.fetch_resolution, st)
                    if res is None:
                        if age > 7200: self.db.execute("UPDATE windows SET notes=COALESCE(notes,'')||' settlement delayed>2h' WHERE market_start=? AND notes NOT LIKE '%delayed%'", (st,))
                        continue
                    self.on_resolution(st, res)
            except Exception as e:
                self.s.counters["settler_errors"] += 1; log.exception("settler")

    def on_resolution(self, st, res, ts=None):
        ts = ts or now_ms()
        # working orders must be closed before settlement (hands-off guarantees this; force-cancel defensively)
        for o in self.ex.working(st): self.L.close_order(o["id"], "cancelled", ts, "market resolved")
        out = self.L.settle_market(st, res["outcome"], res["ptb"], res["final"], ts)
        self.ddb.execute("UPDATE markets SET official_ptb=?, official_final=?, outcome=?, settle_seen_ms=? WHERE start_ts=?",
                         (res["ptb"], res["final"], res["outcome"], ts, st))
        m = self.s.markets.get(st)
        if m: m["settled_seen"] = True
        self.finalize_window(st, res)
        if out:
            pnl = sum(x[4] for x in out)
            lines = "; ".join(f"{p} {o} {sh:g}sh payout ${pay:.2f} pnl ${pl:+.2f}" for p, o, sh, pay, pl in out)
            self.notify("settlement", f"SETTLED window {datetime.datetime.fromtimestamp(st, C.TZ):%Y-%m-%d %H:%M} Berlin -> {res['outcome']} "
                        f"(ptb {res['ptb']:.2f}, final {res['final']:.2f}). {lines}. Window P&L ${pnl:+.2f} (simulated)", f"settle-{st}")
        for h in self.guard.check_loss_limits():
            log.warning("RISK HALT set: %s (alerted once via its halt incident)", h)

    def backfill_coverage_v2(self):
        """One-time recompute of coverage rule v2 for settled windows finalized before the rule existed. v1 columns untouched."""
        n = 0
        for r in self.db.execute("SELECT market_start, ref_twap, ref_status, book_cov, notes FROM windows WHERE settled=1 AND binance_cov_v2 IS NULL").fetchall():
            st = r[0]; bn2 = coverage.binance_cov_v2(self.ddb, st, st + C.HANDS_OFF); bk = r[3] or 0.0
            o2 = int(r[1] is not None and r[2] == "ok" and bn2 >= coverage.THRESH and bk >= coverage.THRESH)
            self.db.execute("UPDATE windows SET binance_cov_v2=?, observed_v2=?, eligible_v2=?, cov_rule=? WHERE market_start=?",
                            (round(bn2, 4), o2, int(o2 and "market check" not in (r[4] or "")), coverage.RULE_V1 + "+" + coverage.RULE_V2 + " (backfilled)", st))
            n += 1
        return n

    def coverage_v3_row(self, st, ref, ref_status, bk, notes):
        """cov-v3 (user decision 2026-11-02 21:34 Berlin). Returns (binance_cov_v3, observed_v3, eligible_v3, status).
        Undeterminable windows get NULLs and are not counted. Reporting only."""
        r = coverage.binance_cov_v3(self.ddb, st, st + C.HANDS_OFF)
        if r["status"] != "ok": return None, None, None, "undeterminable: " + r["reason"]
        o3 = int(ref is not None and ref_status == "ok" and r["cov"] >= coverage.THRESH and (bk or 0.0) >= coverage.THRESH)
        why = "ok" if o3 else ("excluded: opening Chainlink reference missing" if (ref is None or ref_status != "ok") else
                               f"not observed: binance v3 {r['covered']}/{r['n']} s, book {bk or 0:.3f}")
        return round(r["cov"], 4), o3, int(o3 and "market check" not in (notes or "")), why

    def backfill_coverage_v3(self):
        """Recompute cov-v3 for settled windows that have none yet, only from saved evidence; v1/v2 columns untouched."""
        n = 0
        for r in self.db.execute("SELECT market_start, ref_twap, ref_status, book_cov, notes FROM windows WHERE settled=1 AND cov_v3_status IS NULL").fetchall():
            v = self.coverage_v3_row(r[0], r[1], r[2], r[3], r[4])
            self.db.execute("UPDATE windows SET binance_cov_v3=?, observed_v3=?, eligible_v3=?, cov_v3_status=? WHERE market_start=?", (*v, r[0]))
            n += 1
        return n

    def finalize_window(self, st, res):
        w = self.windows.get(st) or dict(self.db.execute("SELECT * FROM windows WHERE market_start=?", (st,)).fetchone() or {})
        a, b = st, st + C.HANDS_OFF
        bn = self.ddb.execute("SELECT COUNT(*) FROM binance_1s WHERE sec>=? AND sec<?", (a, b)).fetchone()[0] / C.HANDS_OFF
        mk = self.ddb.execute("SELECT up_token, down_token FROM markets WHERE start_ts=?", (st,)).fetchone()
        bk = 0.0
        if mk:
            bk = self.ddb.execute("""SELECT COUNT(*) FROM (SELECT sec FROM book_1s WHERE token IN (?,?) AND sec>=? AND sec<?
                                     GROUP BY sec HAVING COUNT(DISTINCT token)=2)""", (mk[0], mk[1], a, b)).fetchone()[0] / C.HANDS_OFF
        ref = w.get("ref_twap"); notes = w.get("notes") or ""
        if ref is not None:
            diff = ref - res["ptb"]
            notes += f" ref-ptb={diff:+.4f}"
            if abs(diff) <= 0.5: incidents.close_incidents(self.db, "reference", f"window {st} reference matched official ptb ({diff:+.4f})")
            if abs(diff) > 0.5:
                self.s.counters["ref_mismatch"] += 1
                incidents.open_incident(self.db, "reference", f"reference mismatch window {st}", f"recorded {ref:.4f} vs official {res['ptb']:.4f}")
                recent = self.db.execute("SELECT notes FROM windows WHERE ref_twap IS NOT NULL AND settled=1 ORDER BY market_start DESC LIMIT 2").fetchall()
                bad = sum(1 for r in recent if "REFMISMATCH" in (r[0] or ""))
                notes += " REFMISMATCH"
                if bad >= 2: self.guard.set("reference_fault", f"3 consecutive reference mismatches up to {st}")
        observed = int(ref is not None and w.get("ref_status") == "ok" and bn >= 0.95 and bk >= 0.95)
        eligible = int(observed and "market check" not in notes)
        # coverage rule v2 (user-adopted 2026-11-02 21:10 Berlin; reporting only, the v1 columns above are kept unchanged)
        bn2 = coverage.binance_cov_v2(self.ddb, a, b)
        observed2 = int(ref is not None and w.get("ref_status") == "ok" and bn2 >= coverage.THRESH and bk >= coverage.THRESH)
        eligible2 = int(observed2 and "market check" not in notes)
        v3 = self.coverage_v3_row(st, ref, w.get("ref_status"), bk, notes)
        self.db.execute("""INSERT INTO windows(market_start,settled) VALUES(?,1) ON CONFLICT(market_start) DO UPDATE SET settled=1""", (st,))
        self.db.execute("UPDATE windows SET binance_cov_v3=?, observed_v3=?, eligible_v3=?, cov_v3_status=? WHERE market_start=?", (*v3, st))
        self.db.execute("""UPDATE windows SET binance_cov=?, book_cov=?, observed=?, eligible=?, binance_cov_v2=?, observed_v2=?, eligible_v2=?,
                           cov_rule=?, settled=1, notes=?, finalized_ms=? WHERE market_start=?""",
                        (round(bn, 4), round(bk, 4), observed, eligible, round(bn2, 4), observed2, eligible2,
                         coverage.RULE_V1 + "+" + coverage.RULE_V2 + "+" + coverage.RULE_V3, notes.strip(), now_ms(), st))
        self.windows.pop(st, None)

    # ---------- status / heartbeat
    def compute_status(self, ts):
        h = self.guard.halts(ts / 1000)
        if h: return "halted", h[0]
        s = self.s
        if s.bn_price is None or ts - s.bn_recv_ms > C.MAX_BINANCE_AGE_MS: return "waiting_for_data", "binance feed stale/absent"
        if not s.twap_recv_ms or ts - s.twap_recv_ms > 30000: return "waiting_for_data", "chainlink TWAP (RTDS) stale/absent"
        cur = int(ts / 1000) // C.WINDOW * C.WINDOW
        m = s.markets.get(cur)
        if m is None: return "waiting_for_data", "current market not discovered"
        bad = self.guard.market_ok(m, ts)
        if bad: return "rejecting", bad
        for t in (m["up_token"], m["down_token"]):
            b = s.books.get(t)
            if b is None or not b.synced: return "waiting_for_data", "order book not synced"
        w = self.windows.get(cur)
        if w and w.get("ref_status") == "missing": return "rejecting", "opening reference missing for current window"
        if self.ex.working() or self.L.open_positions(): return "holding", "working orders/open positions"
        if ts / 1000 - cur >= C.HANDS_OFF: return "running", "hands-off period of current window"
        return "running", "scanning"

    def incident_tick(self, ts):
        """One alert per fault, one per recovery (btc5m/incidents.py). Halts are persistent state: a halt opens a
        'halt:<type>' incident (one alert); its manual clear / daily expiry closes it (one alert). Nothing here clears a halt."""
        if not hasattr(self, "inc"): self.inc = incidents.Tracker(self.db); self.loop_err_seen = (0, ts)
        s = self.s; t = ts / 1000
        bn_bad = s.bn_price is None or ts - s.bn_recv_ms > C.MAX_BINANCE_AGE_MS
        tw_bad = not s.twap_recv_ms or ts - s.twap_recv_ms > 30000
        what = ", ".join(x for x, b in (("Binance", bn_bad), ("Chainlink TWAP (RTDS)", tw_bad)) if b)
        self.inc.observe("feed", bn_bad or tw_bad, "market data feed stale/absent", (what + " stale; new entries blocked") if what else "Binance and Chainlink TWAP fresh again", t)
        self.inc.observe("service", False, "", f"service pid {os.getpid()} running and heartbeating for 60 s", t)
        n = s.counters["loop_errors"]
        if n != self.loop_err_seen[0]: self.loop_err_seen = (n, ts)
        if ts - self.loop_err_seen[1] >= incidents.CLOSE_AFTER_S["loop"] * 1000:
            if "loop" in incidents.open_classes(self.db): incidents.close_incidents(self.db, "loop", f"no main-loop errors for 5 min (total {n})", ts)
        cur = {}
        for h in self.guard.halts(t): cur["halt:" + h.split(":")[0][:40]] = h
        openc = incidents.open_classes(self.db)
        for c, h in cur.items():
            if c not in openc: incidents.open_incident(self.db, c, "RISK HALT - new entries stopped", h, ts)
        for c in openc:
            if c.startswith("halt:") and c not in cur: incidents.close_incidents(self.db, c, "halt no longer active (cleared by the operator or expired); entries may resume", ts)

    async def heartbeat(self):
        while True:
            await asyncio.sleep(1)
            try:
                ts = now_ms(); st, why = self.compute_status(ts)
                if self.record_only: st, why = "recording", "record-only mode"
                rec = self.L.reconcile()
                hb = dict(ts_ms=ts, pid=os.getpid(), started_ms=self.started_ms, status=st, reason=why, mode=C.MODE,
                          params=C.PARAMS_VERSION, sim=C.SIM_VERSION, epoch=self.epoch, bn_price=self.s.bn_price, bn_age_ms=ts - self.s.bn_recv_ms if self.s.bn_recv_ms else None,
                          twap_age_ms=ts - self.s.twap_recv_ms if self.s.twap_recv_ms else None,
                          markets=sorted(self.s.markets), feeds={k: list(v) for k, v in self.s.feed_status.items()},
                          counters=dict(self.s.counters), account=rec, halts=self.guard.halts(),
                          clob_lag_ms=self.s.clob_lag_ms, loop_lag_ms=int(self.s.loop_lag_ms),
                          working_orders=len(self.ex.working()), open_positions=len(self.L.open_positions()))
                tmp = C.HEARTBEAT + ".tmp"; json.dump(hb, open(tmp, "w"), default=str); os.replace(tmp, C.HEARTBEAT)
                if (st, why) != self.status:
                    log.info("status %s -> %s: %s", self.status[0], st, why); self.status = (st, why)
                self.incident_tick(ts)
            except Exception:
                log.exception("heartbeat")

    async def report_scheduler(self):
        while True:
            await asyncio.sleep(30)
            try:
                t = datetime.datetime.now(C.TZ)
                if t.hour == C.DAILY_REPORT_HOUR:
                    d = t.date().isoformat()
                    if not self.db.execute("SELECT 1 FROM outbox WHERE dedupe_key=?", (f"daily-{d}",)).fetchone():
                        txt, path = await asyncio.to_thread(reports.build, "daily", d)
                        notifier.enqueue(self.db, "report", txt, f"daily-{d}")
                    if t.weekday() == C.WEEKLY_REPORT_WEEKDAY and not self.db.execute("SELECT 1 FROM outbox WHERE dedupe_key=?", (f"weekly-{d}",)).fetchone():
                        txt, path = await asyncio.to_thread(reports.build, "weekly", d)
                        notifier.enqueue(self.db, "report", txt, f"weekly-{d}")
            except Exception:
                log.exception("reports")

    async def main(self):
        if not self.record_only: self.recover()
        tasks = [self.w.binance(), self.w.rtds(), self.w.discovery(), self.w.clob(), self.w.writer(), self.w.loop_monitor(), self.loop(),
                 self.heartbeat(), notifier.sender(self.db, self.s)]
        if not self.record_only: tasks += [self.settler(), self.report_scheduler()]
        await asyncio.gather(*tasks)

def run(record_only=False):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    import fcntl
    os.makedirs(C.RUN_DIR, exist_ok=True)
    lockf = open(os.path.join(C.RUN_DIR, "service.lock"), "w")
    try: fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.error("another desk service holds run/service.lock -> refusing to start a duplicate"); raise SystemExit(3)
    lockf.write(str(os.getpid())); lockf.flush()
    d = Desk(record_only)
    loop = asyncio.new_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: [t.cancel() for t in asyncio.all_tasks(loop)])
    try: loop.run_until_complete(d.main())
    except asyncio.CancelledError: pass
    finally:
        try:
            log.info("service stopping (signal)"); os.makedirs(C.RUN_DIR, exist_ok=True); open(os.path.join(C.RUN_DIR, "clean_stop"), "w").write(str(now_ms()))
            d.db.close(); d.ddb.close()
        except Exception: pass
