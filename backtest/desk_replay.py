"""B+C historical replay THROUGH THE REAL DESK CODE (btc5m.app.Desk: Plays -> Guard -> PaperExecutor exec-v2 -> Ledger).

Nothing in btc5m/ is modified. This driver only (1) feeds historical data into the desk's State object the way the
live Watcher would, (2) advances a simulated clock, and (3) settles from the official Gamma outcome.

  python backtest/desk_replay.py run dev|heldout [--out DIR]      one $1,000 account per split, chronological
  python backtest/desk_replay.py lookahead                        perturbation test (future data scrambled)

Data fed to State at simulated time ts (sec = floor(ts/1000)):
  * Binance: 1 s kline closes for seconds <= sec-1 only (live gets trades in real time, so this is 0.25-1.25 s staler).
  * Opening reference K: the official Gamma priceToBeat, made available at start + K_ARRIVAL_S (5 s), as the live
    RTDS TWAP-60 stream would deliver it (verified live: 50/50 boundary points equal to the official value).
    Intra-window TWAP points are NOT available historically -> basis = K - mean(Binance over the 60 s before start).
  * Order book PROXY (no historical books exist): the ask side the STRATEGY sees at second sec = taker-BUY prints of
    that outcome in seconds [sec-5, sec-1], aggregated by price (size = printed size). No future data.
    The ask side the EXECUTOR sees when an order arrives (live_ms) = taker-BUY prints in seconds [a+1, a+2],
    a = floor(live_ms/1000) (strictly after the arrival second). exec-v2 fills only min(pre-arrival, at-arrival)
    size per level, minus liquidity we already consumed. This is execution simulation, never visible to the signal.
  * CLOB/RTDS/loop health: assumed connected and fresh (historical feed health is unknown).
Risk/limits: the desk's own Guard (per-opportunity $10, open $100, worst-case daily -$30 / weekly -$100, duplicates,
averaging down, tick/min size, fee checks). Settlement at window end + SETTLE_DELAY_S (120 s, estimate) via
Ledger.settle_market and Guard.check_loss_limits at that simulated time. A weekly halt needs a manual resume live;
here an operator resume is ASSUMED at the next Berlin Monday 00:00 (counted and reported).
Plays.step is called once per simulated second (at +250 ms); the executor every 250 ms."""
import os, sys, json, math, time as _rt, collections, datetime, heapq, tempfile, shutil, argparse, random
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import numpy as np
from btc5m import config as C

class Clock:
    t = 0.0
    @staticmethod
    def time(): return Clock.t
    monotonic = staticmethod(_rt.monotonic); sleep = staticmethod(_rt.sleep); perf_counter = staticmethod(_rt.perf_counter)

def make_desk(tmp):
    C.DATA_DB = os.path.join(tmp, "data.db"); C.DESK_DB = os.path.join(tmp, "desk.db")
    C.RUN_DIR = os.path.join(tmp, "run"); C.HEARTBEAT = os.path.join(tmp, "run", "hb.json")
    assert C.ENABLED_PLAYS == {"B", "C"}, C.ENABLED_PLAYS      # same as the forward desk (frozen rule minus hard-disabled A)
    from btc5m import guard, ledger, app, executor, plays
    for mod in (guard, ledger, app, executor, plays): mod.time = Clock
    d = app.Desk(); d.started_ms = 0
    d.db.execute("PRAGMA synchronous=OFF")
    return d

def agg(lst, a, b, tick):
    """prints (ts, price, size) with a <= ts <= b aggregated by price. data-api prints can carry a size-weighted average
    of several levels (e.g. 0.261538); asks are rounded UP to the market tick (conservative: never a better price)."""
    import bisect
    ts = [x[0] for x in lst]; i = bisect.bisect_left(ts, a); j = bisect.bisect_right(ts, b)
    out = collections.defaultdict(float)
    for _, p, s in lst[i:j]: out[round(math.ceil(p / tick - 1e-9) * tick, 6)] += s
    return dict(out)

class Replay:
    def __init__(self, D, windows, tmp, scramble_after=None):
        self.D = D; self.windows = windows; self.d = make_desk(tmp); self.s = self.d.s
        self.scramble_after = scramble_after
        self.last_bn = None; self.settle_q = []; self.calib = []; self.equity = []; self.weekly_resumes = []
        self.cur_week = None; self.lookahead_violations = 0; self.ticks = 0
        from btc5m.watcher import Book; self.Book = Book

    # ---- feeding State (only data strictly before the current second)
    def bn(self, sec):
        v = self.D.close(sec)
        if v is not None and self.scramble_after and sec >= self.scramble_after: v += 5000.0 * ((sec * 7919) % 3 - 1)
        return v

    def set_time(self, ts):
        Clock.t = ts / 1000; s = self.s; sec = ts // 1000
        start = sec - 2 * 3600 if self.last_bn is None else self.last_bn + 1
        for t in range(start, sec):             # seconds <= sec-1 only
            i = t - self.D.t0
            if 0 <= i < len(self.D.has) and self.D.has[i]: s.bn_closes[t] = self.bn(t)
        self.last_bn = sec - 1
        while s.bn_closes and next(iter(s.bn_closes)) < sec - 2 * 3600: s.bn_closes.popitem(last=False)
        s.bn_price = self.bn(sec - 1); s.bn_src_ms = sec * 1000; s.bn_recv_ms = ts
        s.twap_recv_ms = ts; s.clob_continuous_since = 1; s.clob_lag_ms = 0; s.loop_lag_ms = 0
        if s.bn_closes and max(s.bn_closes) >= sec: self.lookahead_violations += 1
        # risk calendar: assumed operator resume of a weekly halt at the next Berlin Monday
        wk = datetime.datetime.fromtimestamp(sec, C.TZ).date(); wk = wk - datetime.timedelta(days=wk.weekday())
        if self.cur_week is not None and wk != self.cur_week and self.d.guard.get("weekly_halt"):
            self.weekly_resumes.append((str(wk), self.d.guard.get("weekly_halt"))); self.d.guard.clear("weekly_halt")
        self.cur_week = wk
        while self.settle_q and self.settle_q[0][0] <= ts: self.settle(*heapq.heappop(self.settle_q)[1:])

    def prints(self, tok, side):
        lst = self.by.get((tok, side), [])
        if self.scramble_after: lst = [x for x in lst if x[0] < self.scramble_after] + \
                [(x[0], round(min(0.99, max(0.01, 1 - x[1])), 2), x[2] * 3) for x in lst if x[0] >= self.scramble_after]
        return lst

    def books(self, ts, exec_tokens=()):
        sec = ts // 1000
        for oc, tok in (("Up", self.m["up_token"]), ("Down", self.m["down_token"])):
            b = self.s.books.get(tok) or self.Book(tok); self.s.books[tok] = b
            if tok in exec_tokens:
                a = exec_tokens[tok]; asks = agg(self.pr[tok], a + 1, a + 2, self.m["tick"])
            else:
                asks = agg(self.pr[tok], sec - 5, sec - 1, self.m["tick"])
            b.asks = asks; b.bids = {}; b.synced = True; b.mismatch = 0; b.recv_ms = ts; b.src_ms = ts

    def settle(self, st, w):
        d = self.d; ts = int(Clock.t * 1000)
        for o in d.ex.working(st): d.L.close_order(o["id"], "cancelled", ts, "market resolved")
        d.L.settle_market(st, w["outcome"], w["ptb"], w["final"], ts)
        halts = d.guard.check_loss_limits(ts / 1000)
        r = d.L.reconcile()
        if r["problems"]: raise SystemExit(f"ACCOUNTING PROBLEM at {st}: {r['problems']}")
        self.equity.append((ts, r["book_equity"], r["cash"], r["reserved"], r["open_cost"], halts))

    def tick(self, ts, step=False):
        self.set_time(ts); d = self.d
        work = d.ex.working(self.st)
        ex_tok = {o["token"]: o["live_ms"] // 1000 for o in work if o["status"] == "pending" and o["kind"] == "taker" and ts >= o["live_ms"]}
        if step:
            self.books(ts)
            K = d.window(self.m, ts); d.plays.step(self.m, K, ts)
            work = d.ex.working(self.st)
        if work:
            ex_tok = {o["token"]: o["live_ms"] // 1000 for o in work if o["status"] == "pending" and o["kind"] == "taker" and ts >= o["live_ms"]}
            self.books(ts, ex_tok); d.ex.process(ts)
        self.ticks += 1

    def calib_sample(self, el):
        st = self.st; ev = self.d.brain.evaluate(st, self.K, st + el)
        if ev is None: return
        last = lambda tok: (lambda xs: xs[-1][1] if xs else None)([x for x in self.pr[tok] if st + el - 5 <= x[0] <= st + el - 1])
        mu, md = last(self.m["up_token"]), last(self.m["down_token"])
        mkt = mu if mu is not None else (1 - md if md is not None else None)
        self.calib.append(dict(start=st, el=el, p=ev["p_up"], sigma=ev["sigma"], mkt=mkt, y=1 if self.w["outcome"] == "Up" else 0))

    def run_window(self, w):
        from sim import K_ARRIVAL_S, SETTLE_DELAY_S
        self.w = w; st = self.st = w["start_ts"]; self.K = w["ptb"]
        self.by, _ = self.D.trades(w["condition_id"])
        self.m = m = dict(start_ts=st, up_token=w["up_token"], down_token=w["down_token"], fee_rate=w["fee_rate"], fee_exp=int(w["fee_exp"]),
                          tick=w["tick"], min_size=w["min_size"], taker_only=w["taker_only"], crypto_cfg=C.EXPECTED_CRYPTO_CONFIG,
                          twap_lookback=C.TWAP_LOOKBACK, gamma_fee_rate=None, fee_fetched_ms=0)
        self.pr = {tok: self.prints(tok, "BUY") for tok in (m["up_token"], m["down_token"])}
        self.s.twap.clear()
        m["fee_fetched_ms"] = st * 1000
        self.set_time(st * 1000 + 250); self.d.window(m, st * 1000 + 250)           # binance_open = close of st-1
        self.set_time((st + K_ARRIVAL_S) * 1000)
        self.s.twap[st * 1000] = w["ptb"]                                            # opening TWAP-60 point arrives
        self.tick((st + K_ARRIVAL_S) * 1000 + 250, step=False); self.d.window(m, (st + K_ARRIVAL_S) * 1000 + 250)
        for sec in range(st + C.B_START, st + C.HANDS_OFF + 2):
            m["fee_fetched_ms"] = sec * 1000
            for k in (0, 250, 500, 750):
                self.tick(sec * 1000 + k, step=(k == 250))
            if sec - st in (60, 120, 180, 240): self.calib_sample(sec - st)
        self.set_time((st + 270) * 1000); self.calib_sample(270)
        heapq.heappush(self.settle_q, ((st + C.WINDOW + SETTLE_DELAY_S) * 1000, st, w))

    def run(self, progress=True):
        t0 = _rt.time()
        for i, w in enumerate(self.windows):
            self.run_window(w)
            if progress and i % 250 == 0:
                r = self.d.L.reconcile()
                print(f"[{i}/{len(self.windows)}] {datetime.datetime.fromtimestamp(w['start_ts'], C.TZ):%m-%d %H:%M} equity {r['book_equity']:.2f} "
                      f"wall {_rt.time() - t0:.0f}s", flush=True)
        while self.settle_q:
            ts, st, w = heapq.heappop(self.settle_q); Clock.t = ts / 1000; self.settle(st, w)

def load(split):
    import run as R
    from sim import Data
    D = Data(); cls = R.classify(D)
    wins = [w for st, sp, w, why in cls if why is None and (split == "all" or sp == split)]
    return D, wins, cls

def export(rp, out, split, wins):
    d = rp.d; db = d.db
    rows = lambda q, *a: [dict(r) for r in db.execute(q, a).fetchall()]
    res = dict(split=split, windows=len(wins), first_start=wins[0]["start_ts"], last_start=wins[-1]["start_ts"],
               orders=rows("SELECT id,play,market_start,outcome,kind,price,shares,filled,status,created_ms,live_ms,reserved,reason,sim_version FROM orders"),
               fills=rows("SELECT * FROM fills"), positions=rows("SELECT * FROM positions"),
               decisions_by_reason=rows("SELECT play, action, reason, COUNT(*) n FROM decisions GROUP BY play, action, reason ORDER BY n DESC LIMIT 60"),
               reconcile=d.L.reconcile(), equity=rp.equity, weekly_resumes=rp.weekly_resumes, calib=rp.calib,
               lookahead_violations=rp.lookahead_violations, ticks=rp.ticks,
               risk_state=rows("SELECT * FROM risk_state"), epoch=__import__("btc5m.versions", fromlist=["x"]).fingerprint())
    json.dump(res, open(out, "w"), default=str)
    shutil.copy(C.DESK_DB, out.replace(".json", ".desk.db"))

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("split", nargs="?", default="dev")
    ap.add_argument("--out", default=os.path.join(HERE, "results", "replay")); ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    if a.cmd == "run":
        D, wins, _ = load(a.split)
        if a.limit: wins = wins[:a.limit]
        tmp = tempfile.mkdtemp(prefix=f"replay-{a.split}-")
        rp = Replay(D, wins, tmp); rp.run()
        export(rp, os.path.join(a.out, f"{a.split}.json"), a.split, wins); print("done", a.split, rp.d.L.reconcile())
    elif a.cmd == "lookahead":
        D, wins, _ = load("dev"); wins = wins[:a.limit or 96]
        cut = wins[len(wins) // 2]["start_ts"] + 150          # mid-window cut (inside play B's period)
        outs = []
        for scr in (None, cut):
            tmp = tempfile.mkdtemp(prefix="lookahead-"); rp = Replay(D, wins, tmp, scramble_after=scr); rp.run(progress=False)
            db = rp.d.db
            dec = [tuple(r) for r in db.execute("SELECT ts_ms,market_start,play,elapsed,action,reason,inputs FROM decisions WHERE ts_ms<? ORDER BY id", (cut * 1000,))]
            od = [tuple(r) for r in db.execute("SELECT play,market_start,outcome,price,shares,created_ms FROM orders WHERE created_ms<? ORDER BY id", (cut * 1000,))]
            after = db.execute("SELECT COUNT(*) FROM decisions WHERE ts_ms>=?", (cut * 1000,)).fetchone()[0]
            outs.append((dec, od, after, rp.lookahead_violations))
        same_dec = outs[0][0] == outs[1][0]; same_ord = outs[0][1] == outs[1][1]
        diff_after = outs[0][2] != outs[1][2] or True
        txt = (f"LOOK-AHEAD PERTURBATION TEST ({datetime.datetime.now(C.TZ).isoformat(timespec='seconds')} Berlin)\n"
               f"windows replayed: {len(wins)} (dev, from {datetime.datetime.fromtimestamp(wins[0]['start_ts'], datetime.timezone.utc):%Y-%m-%dT%H:%MZ})\n"
               f"cut: {datetime.datetime.fromtimestamp(cut, datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}; run 2 replaces every Binance close and every trade print at/after the cut with garbage\n"
               f"decisions before cut: run1 {len(outs[0][0])}, run2 {len(outs[1][0])}, identical={same_dec}\n"
               f"orders created before cut: run1 {len(outs[0][1])}, run2 {len(outs[1][1])}, identical={same_ord}\n"
               f"decision rows at/after cut: run1 {outs[0][2]}, run2 {outs[1][2]} (expected to differ: garbage changes later decisions)\n"
               f"State look-ahead assertion violations (a Binance second >= current second visible): {outs[0][3]} / {outs[1][3]}\n"
               f"RESULT: {'PASS' if same_dec and same_ord and not outs[0][3] and not outs[1][3] and outs[0][2] != outs[1][2] else 'FAIL'}\n")
        print(txt); open(os.path.join(ROOT, "docs", "verification", "backtest_lookahead_test.txt"), "w").write(txt)

if __name__ == "__main__":
    main()
