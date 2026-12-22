"""Executor. PaperExecutor simulates fills; LiveExecutorStub refuses everything (live trading is disabled by design:
no keys are loaded, nothing is signed, no order endpoint is ever called).

Fill model (all fills are SIMULATED ESTIMATES):
 * taker (FAK limit buy): becomes live ORDER_LATENCY_MS after the decision; then walks the CURRENT recorded book asks
   at or below the limit, minus depth this desk already consumed at that level in this window. Unfilled rest is cancelled.
   Taker fee = shares * rate * p * (1-p), per level, rounded up to 1e-5.
 * resting (post-only limit buy): becomes live after latency; rejected if it would cross the ask at that moment.
   Queue ahead = full displayed bid size at our price when we join (no credit for cancellations ahead of us).
   Fills only from recorded trades on OUR token after we are live:
     - any taker SELL print at or below our price consumes the queue ahead first; only the overflow can fill us,
       and never more than the print's own size (exec-v2: the v1 "trade-through fills our whole remainder" rule
       let a 0.01-share print fill 10 shares behind 734 queued shares; that was unsupported by evidence);
     - each print's size is shared across all of our resting orders on that token (consumed at most once);
     - prints older than live_ms, stale prints (recv-src > MAX_PRINT_AGE_MS) and prints seen while the CLOB
       feed was not continuously synced are not fill evidence; a CLOB gap cancels working resting orders.
   BUY-side trades and complementary (mint) matches are ignored -> conservative.
 * taker (exec-v2): executable depth = per-level MIN of the last book state received at/before arrival (live_ms)
   and the book at processing time (v1 used only the processing-time book, which could be up to ~250 ms
   AFTER arrival = look-ahead). Depth consumed by our own earlier taker fills is subtracted (persisted).
 * cancels take effect CANCEL_LATENCY_MS after the request; trades in between can still fill us.
"""
import json, time, logging
from . import config as C
from .brain import fee_total

log = logging.getLogger("executor")

class LiveExecutorStub:
    enabled = False
    def place(self, *a, **k): raise PermissionError("LIVE EXECUTION DISABLED: paper desk only (Germany restricted; no approval)")
    cancel = place

class PaperExecutor:
    def __init__(self, db, ledger, state, notify=None):
        self.db = db; self.L = ledger; self.s = state; self.notify = notify or (lambda *a, **k: None)
        self.consumed = {}      # (token, price) -> shares consumed by our taker orders (per window token, so naturally scoped)
        for r in db.execute("SELECT token, price, SUM(shares) FROM fills WHERE liquidity='taker' GROUP BY token, price").fetchall():
            self.consumed[(r[0], r[1])] = r[2]          # survive restarts: never re-use liquidity we already took
        self.print_left = {}    # print key -> shares of that print not yet attributed to any of our resting orders
        self.pre_book = {}      # order id -> (recv_ms, asks dict) last book state at/before arrival
        state.trade_listeners.append(self.on_trade)
        if hasattr(state, "gap_listeners"): state.gap_listeners.append(self.on_clob_gap)
        self.pending_trades = []

    @staticmethod
    def reserve_for(kind, price, shares, fee_rate, taker_only):
        """cash to set aside: notional + worst-case fee (max of p(1-p) over prices <= limit) for takers."""
        notional = price * shares
        if kind == "taker" or not taker_only:
            pmax = min(price, 0.5)
            return round(notional + fee_total(shares, pmax, fee_rate), 8)
        return round(notional, 8)

    def submit(self, play, m, outcome, kind, price, shares, ts_ms, pair_id, reason):
        token = m["up_token"] if outcome == "Up" else m["down_token"]
        reserve = self.reserve_for(kind, price, shares, m["fee_rate"], m["taker_only"])
        o = dict(play=play, market_start=m["start_ts"], token=token, outcome=outcome, kind=kind, price=price, shares=shares,
                 pair_id=pair_id, reason=reason, fee_rate=m["fee_rate"], fee_exp=m["fee_exp"], reserve=reserve,
                 live_ms=ts_ms + C.ORDER_LATENCY_MS)
        oid = self.L.create_order(o, ts_ms)
        if oid: self.db.execute("UPDATE orders SET sim_version=? WHERE id=?", (C.SIM_VERSION, oid))
        if oid and kind == "taker": self._snap(oid, token, ts_ms)
        return oid

    def _snap(self, oid, token, ts_ms):
        b = self.s.books.get(token)
        if b is not None and b.synced and b.recv_ms <= ts_ms: self.pre_book[oid] = (b.recv_ms, dict(b.asks))

    def cancel(self, oid, ts_ms, why):
        self.db.execute("UPDATE orders SET status='cancel_pending', cancel_req_ms=?, reason=reason||? WHERE id=? AND status IN ('pending','live')",
                        (ts_ms, " | cancel: " + why, oid))

    def working(self, market_start=None):
        q = "SELECT * FROM orders WHERE status IN ('pending','live','cancel_pending')"
        return self.db.execute(q + (" AND market_start=?" if market_start else ""), ((market_start,) if market_start else ())).fetchall()

    # ------------- time-driven processing
    def process(self, ts_ms):
        # 1) trades received since last call (resting fills) — processed before cancels take effect
        trades, self.pending_trades = self.pending_trades, []
        for tr in trades: self._resting_fill(tr)
        for o in self.working():
            if o["status"] == "pending" and o["kind"] == "taker" and ts_ms < o["live_ms"]:
                self._snap(o["id"], o["token"], ts_ms)      # keep the latest pre-arrival state
            if o["status"] == "pending" and ts_ms >= o["live_ms"]:
                self._go_live(o, ts_ms)
            elif o["status"] == "cancel_pending" and ts_ms >= o["cancel_req_ms"] + C.CANCEL_LATENCY_MS:
                self.L.close_order(o["id"], "cancelled", ts_ms, "cancel effective")

    def _go_live(self, o, ts_ms):
        b = self.s.books.get(o["token"])
        if b is None or not b.synced or ts_ms - b.recv_ms > C.MAX_BOOK_AGE_MS:
            self.L.close_order(o["id"], "rejected", ts_ms, "no fresh book at live time"); return
        if o["kind"] == "taker":
            pre = self.pre_book.pop(o["id"], None)
            if b.recv_ms <= o["live_ms"]: pre = (b.recv_ms, dict(b.asks))   # processing-time book is itself pre-arrival
            if pre is None:
                self.L.close_order(o["id"], "expired", ts_ms, "no book state observed at/before arrival (exec-v2)"); return
            remaining = o["shares"]; fills = []
            for px, sz in sorted(b.asks.items()):
                if px > o["price"] + 1e-9 or remaining <= 1e-9: break
                sz = min(sz, pre[1].get(px, 0.0))          # liquidity must exist at arrival AND still be there
                avail = sz - self.consumed.get((o["token"], px), 0.0)
                if avail <= 1e-9: continue
                q = min(avail, remaining)
                q = int(q * 100) / 100.0           # 0.01 share granularity
                if q <= 0: continue
                fills.append((px, q)); remaining -= q
            for i, (px, q) in enumerate(fills):
                fee = fee_total(q, px, o["fee_rate"], o["fee_exp"])
                ev = json.dumps(dict(model="taker_walk_v2", sim_version=C.SIM_VERSION, live_ms=o["live_ms"], book_src_ms=b.src_ms, book_recv_ms=b.recv_ms,
                                     pre_arrival_recv_ms=pre[0], level=px, level_size_now=b.asks.get(px), level_size_pre=pre[1].get(px)))
                if self.L.apply_fill(o["id"], px, q, fee, "taker", ev, f"walk{i}@{px}", ts_ms):
                    self.consumed[(o["token"], px)] = self.consumed.get((o["token"], px), 0.0) + q
                    self.notify("fill", o, px, q, fee)
            self.L.close_order(o["id"], "filled" if remaining <= 1e-9 else "expired", ts_ms,
                               "FAK remainder cancelled" if remaining > 1e-9 else "")
        else:
            ba = b.best_ask()
            if ba is not None and o["price"] >= ba - 1e-9:
                self.L.close_order(o["id"], "rejected", ts_ms, f"post-only would cross ask {ba}"); return
            qa = b.bids.get(o["price"], 0.0)
            self.db.execute("UPDATE orders SET status='live', queue_ahead=? WHERE id=? AND status='pending'", (qa, o["id"]))

    def on_trade(self, tr):
        self.pending_trades.append(tr)

    def on_clob_gap(self, ts_ms):
        """CLOB feed lost/resynced: queue positions and prints during the gap are unknown -> cancel resting orders."""
        for o in self.working():
            if o["kind"] == "resting" and o["status"] in ("pending", "live"):
                self.cancel(o["id"], ts_ms, "CLOB feed gap: queue position unknown")

    def _resting_fill(self, tr):
        if tr.get("side") != "SELL": return
        if tr["recv_ms"] - tr["src_ms"] > C.MAX_PRINT_AGE_MS: return          # stale / replayed print: not executable evidence
        if not self.s.clob_continuous_since or tr["src_ms"] < self.s.clob_continuous_since: return
        key = f"{tr['tx_hash']}|{tr['src_ms']}|{tr['price']}|{tr['size']}"
        left = self.print_left.setdefault(key, tr["size"])
        # best-priced (highest) bids are matched first by a SELL taker; ties by time (id)
        for o in self.db.execute("""SELECT * FROM orders WHERE token=? AND kind='resting' AND status IN ('live','cancel_pending')
                                    AND live_ms<=? AND queue_ahead IS NOT NULL ORDER BY price DESC, id""", (tr["token"], tr["src_ms"])).fetchall():
            if left <= 1e-9: break
            if o["status"] == "cancel_pending" and tr["src_ms"] >= o["cancel_req_ms"] + C.CANCEL_LATENCY_MS: continue
            if tr["price"] > o["price"] + 1e-9: continue                        # print above our bid cannot reach us
            rem = o["shares"] - o["filled"]
            if rem <= 1e-9: continue
            qa = o["queue_ahead"] or 0.0
            used_q = min(qa, left); left -= used_q
            self.db.execute("UPDATE orders SET queue_ahead=? WHERE id=?", (qa - used_q, o["id"]))
            q = int(min(rem, left) * 100 + 1e-9) / 100.0
            if q <= 0: continue
            left -= q
            px = o["price"]; why = "queue_consumed" if abs(tr["price"] - px) < 1e-9 else "trade_through_capped"
            fee = 0.0 if self._maker_free(o) else fee_total(q, px, o["fee_rate"], o["fee_exp"])
            ev = json.dumps(dict(model=why, sim_version=C.SIM_VERSION, queue_ahead_before=qa, print_left_after=left, trade=tr))
            if self.L.apply_fill(o["id"], px, q, fee, "maker", ev, key, tr["recv_ms"]):
                self.notify("fill", o, px, q, fee)
                if o["filled"] + q >= o["shares"] - 1e-9:
                    self.L.close_order(o["id"], "filled", tr["recv_ms"])
        self.print_left[key] = left
        if len(self.print_left) > 50000: self.print_left.clear()

    def _maker_free(self, o):
        m = self.s.markets.get(o["market_start"])
        return bool(m["taker_only"]) if m else False   # unknown -> charge the fee (conservative)
