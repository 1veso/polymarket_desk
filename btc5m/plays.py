"""Play logic (Brain decisions -> Guard -> paper Executor). Elapsed = seconds since eventStartTime.
 A [0,60): post-only pair bids Up 0.47 / Down 0.48 (sum 0.95), equal shares, both legs <= $10 combined.
    Quote only if Brain fair value of each leg >= its bid. If |Binance - quote reference| > $20 while neither leg
    has filled: cancel both; when cancels are effective re-bid at the same prices (back of queue, new reference) if
    still allowed; max A_MAX_REPRICES. Any fill on one leg -> cancel the other leg. All A orders cancelled by 60s.
 B [60,180): |Binance - Binance at open| >= $60 -> buy the move's side (FAK) if net edge >= 0.03/share.
 C [180,240): |X - K| <= $15 and an outcome's ask in [0.25,0.35] and net edge >= 0.03/share -> buy it (FAK).
 Hands-off [240,300]: no entries, cancel working orders, keep monitoring, settle from the official outcome.
Net edge = p_model - limit - fee_per_share(limit) - SLIPPAGE_PER_SHARE, evaluated at the WORST allowed fill price."""
import json, math, time
from . import config as C
from .brain import fee_per_share

def floor_tick(p, tick): return math.floor(p / tick + 1e-9) * tick

def taker_plan(p_model, book, m, cap_price=None):
    """Return (limit, shares, edge_at_limit, best_ask) or reason string."""
    ba = book.best_ask()
    if ba is None: return "no ask"
    r, tick = m["fee_rate"], m["tick"]
    # highest limit with edge >= MIN_NET_EDGE (fee is evaluated at the limit; p(1-p) changes slowly so check per tick)
    lim = None; p = ba
    while p <= min(ba + 2 * tick, cap_price or 1.0) + 1e-9 and p < 1:
        e = p_model - p - fee_per_share(p, r, m["fee_exp"]) - C.SLIPPAGE_PER_SHARE
        if e >= C.MIN_NET_EDGE: lim = round(p, 6)
        else: break
        p = round(p + tick, 6)
    edge_ba = p_model - ba - fee_per_share(ba, r, m["fee_exp"]) - C.SLIPPAGE_PER_SHARE
    if lim is None: return f"edge {edge_ba:.4f} < {C.MIN_NET_EDGE} at ask {ba}"
    pmax = min(lim, 0.5); fps = r * pmax * (1 - pmax)
    shares = math.floor(C.BASE_COMMIT / (lim + fps) * 100) / 100.0
    if shares < m["min_size"]: return "size below minimum"
    edge_lim = p_model - lim - fee_per_share(lim, r, m["fee_exp"]) - C.SLIPPAGE_PER_SHARE
    return (lim, shares, edge_lim, ba)

class Plays:
    def __init__(self, desk): self.d = desk; self.a_ref = {}; self.last_reason = {}

    def log(self, ms, start, play, el, action, reason, inputs=None, force=False):
        key = (start, play)
        if not force and action == "reject" and self.last_reason.get(key) == reason: return
        self.last_reason[key] = reason
        self.d.db.execute("INSERT INTO decisions(ts_ms,market_start,play,elapsed,action,reason,inputs) VALUES(?,?,?,?,?,?,?)",
                          (ms, start, play, round(el, 3), action, reason, json.dumps(inputs or {}, default=str)[:4000]))

    def step(self, m, K, ts_ms):
        d = self.d; start = m["start_ts"]; el = ts_ms / 1000 - start
        if el < 0 or el > C.WINDOW: return
        ex = d.ex
        working = ex.working(start)
        if el >= C.HANDS_OFF:
            for o in working:
                if o["status"] in ("pending", "live"): ex.cancel(o["id"], ts_ms, "hands-off period")
            return
        if K is None: return
        ev = d.brain.evaluate(start, K, ts_ms / 1000)
        if el < C.A_END: self.play_a(m, K, ev, el, ts_ms, working)
        else:
            for o in working:
                if o["play"] == "A" and o["status"] in ("pending", "live"): ex.cancel(o["id"], ts_ms, "play A window over")
        if C.B_START <= el < C.B_END: self.play_b(m, K, ev, el, ts_ms)
        if C.C_START <= el < C.C_END: self.play_c(m, K, ev, el, ts_ms)

    # ---------------- A
    def play_a(self, m, K, ev, el, ts_ms, working):
        d = self.d; start = m["start_ts"]; s = d.s
        a_orders = d.db.execute("SELECT * FROM orders WHERE market_start=? AND play='A'", (start,)).fetchall()
        a_work = [o for o in working if o["play"] == "A"]
        any_fill = any(o["filled"] > 0 for o in a_orders)
        if el >= C.A_END - C.CANCEL_LATENCY_MS / 1000:
            for o in a_work:
                if o["status"] in ("pending", "live"): d.ex.cancel(o["id"], ts_ms, "play A window ending")
            return
        if any_fill:
            for o in a_work:
                if o["filled"] <= 0 and o["status"] in ("pending", "live"):
                    d.ex.cancel(o["id"], ts_ms, "other leg filled"); self.log(ts_ms, start, "A", el, "cancel", "other leg filled", {"order": o["id"]}, True)
            return
        if a_work:
            ref = self.a_ref.get(start)
            if ref is None: self.a_ref[start] = ref = s.bn_price
            if s.bn_price is not None and abs(s.bn_price - ref) > C.A_REPRICE_USD:
                live = [o for o in a_work if o["status"] in ("pending", "live")]
                for o in live: d.ex.cancel(o["id"], ts_ms, f"binance moved {s.bn_price - ref:+.2f} from quote ref")
                if live: self.log(ts_ms, start, "A", el, "reprice_cancel", f"move {s.bn_price - ref:+.2f}", {"ref": ref, "bn": s.bn_price}, True)
            return
        n_pairs = len({o["pair_id"] for o in a_orders})
        if n_pairs > C.A_MAX_REPRICES: return self.log(ts_ms, start, "A", el, "reject", "max reprices reached")
        if el + C.ORDER_LATENCY_MS / 1000 > C.A_END - 5: return self.log(ts_ms, start, "A", el, "reject", "too late in play A window")
        if ev is None: return self.log(ts_ms, start, "A", el, "reject", "brain unavailable (insufficient data)")
        if ev["p_up"] < C.A_UP_BID or ev["p_down"] < C.A_DOWN_BID:
            return self.log(ts_ms, start, "A", el, "reject", "leg fair value below bid", {"p_up": round(ev["p_up"], 4)})
        if C.A_UP_BID + C.A_DOWN_BID > C.A_MAX_PAIR + 1e-9: return self.log(ts_ms, start, "A", el, "reject", "pair sum above max")
        shares = math.floor(C.BASE_COMMIT / (C.A_UP_BID + C.A_DOWN_BID))
        bu, bd = s.books.get(m["up_token"]), s.books.get(m["down_token"])
        for b, px in ((bu, C.A_UP_BID), (bd, C.A_DOWN_BID)):
            if b and b.best_ask() is not None and px >= b.best_ask() - 1e-9:
                return self.log(ts_ms, start, "A", el, "reject", "post-only bid would cross the ask")
        legs = []
        for outcome, px, tok in (("Up", C.A_UP_BID, m["up_token"]), ("Down", C.A_DOWN_BID, m["down_token"])):
            res = d.ex.reserve_for("resting", px, shares, m["fee_rate"], m["taker_only"])
            legs.append(dict(outcome=outcome, token=tok, price=px, shares=shares, reserve=res, worst_loss=res))
        # worst case for a pair: only one leg fills and loses -> max single leg; but Guard uses the sum (more conservative)
        why = d.guard.check_new("A", m, legs, ts_ms, K)
        if why: return self.log(ts_ms, start, "A", el, "reject", why)
        pid = f"A{n_pairs}"
        ids = [d.ex.submit("A", m, l["outcome"], "resting", l["price"], l["shares"], ts_ms, pid, "pair bid") for l in legs]
        if None in ids:
            for i in ids:
                if i: d.ex.cancel(i, ts_ms, "pair incomplete")
            return self.log(ts_ms, start, "A", el, "reject", "duplicate pair id", force=True)
        self.a_ref[start] = s.bn_price
        self.log(ts_ms, start, "A", el, "enter", f"pair {pid} {shares}x Up@{C.A_UP_BID} Down@{C.A_DOWN_BID}",
                 {"orders": ids, "ref": s.bn_price, "p_up": ev["p_up"], "sigma": ev["sigma"]}, True)

    # ---------------- B / C
    def _taker(self, play, m, K, ev, el, ts_ms, outcome, cap=None, extra=None):
        d = self.d; start = m["start_ts"]
        tok = m["up_token"] if outcome == "Up" else m["down_token"]
        b = d.s.books.get(tok)
        if b is None: return self.log(ts_ms, start, play, el, "reject", "no book")
        p = ev["p_up"] if outcome == "Up" else ev["p_down"]
        plan = taker_plan(p, b, m, cap)
        if isinstance(plan, str): return self.log(ts_ms, start, play, el, "reject", plan, {"p": round(p, 4), "side": outcome})
        lim, shares, edge, ba = plan
        res = d.ex.reserve_for("taker", lim, shares, m["fee_rate"], m["taker_only"])
        legs = [dict(outcome=outcome, token=tok, price=lim, shares=shares, reserve=res, worst_loss=res)]
        why = d.guard.check_new(play, m, legs, ts_ms, K)
        if why: return self.log(ts_ms, start, play, el, "reject", why)
        oid = d.ex.submit(play, m, outcome, "taker", lim, shares, ts_ms, play, f"edge {edge:.4f}")
        info = dict(order=oid, p=p, limit=lim, best_ask=ba, edge_at_limit=edge, shares=shares, **(extra or {}),
                    sigma=ev["sigma"], x=ev["x"], K=K, basis=ev["basis"])
        self.log(ts_ms, start, play, el, "enter" if oid else "reject", f"buy {outcome} {shares}@<= {lim}" if oid else "duplicate", info, True)

    def play_b(self, m, K, ev, el, ts_ms):
        d = self.d; s = d.s; start = m["start_ts"]
        if d.db.execute("SELECT 1 FROM orders WHERE market_start=? AND play='B'", (start,)).fetchone(): return
        if ev is None: return self.log(ts_ms, start, "B", el, "reject", "brain unavailable")
        bo = d.windows.get(start, {}).get("binance_open")
        if bo is None: return self.log(ts_ms, start, "B", el, "reject", "no binance opening price")
        move = s.bn_price - bo
        if abs(move) < C.B_MOVE_USD: return self.log(ts_ms, start, "B", el, "reject", f"move below ${C.B_MOVE_USD:.0f}")
        self._taker("B", m, K, ev, el, ts_ms, "Up" if move > 0 else "Down", extra={"move": move})

    def play_c(self, m, K, ev, el, ts_ms):
        d = self.d; s = d.s; start = m["start_ts"]
        if d.db.execute("SELECT 1 FROM orders WHERE market_start=? AND play='C'", (start,)).fetchone(): return
        if ev is None: return self.log(ts_ms, start, "C", el, "reject", "brain unavailable")
        if abs(ev["dist"]) > C.C_BAND_USD: return self.log(ts_ms, start, "C", el, "reject", f"price not within ${C.C_BAND_USD:.0f} of reference")
        best = None
        for outcome, tok in (("Up", m["up_token"]), ("Down", m["down_token"])):
            b = s.books.get(tok); ba = b.best_ask() if b else None
            if ba is None or not (C.C_PRICE_LO - 1e-9 <= ba <= C.C_PRICE_HI + 1e-9): continue
            p = ev["p_up"] if outcome == "Up" else ev["p_down"]
            e = p - ba - fee_per_share(ba, m["fee_rate"], m["fee_exp"]) - C.SLIPPAGE_PER_SHARE
            if best is None or e > best[1]: best = (outcome, e)
        if best is None: return self.log(ts_ms, start, "C", el, "reject", "no outcome priced 0.25-0.35")
        self._taker("C", m, K, ev, el, ts_ms, best[0], cap=C.C_PRICE_HI, extra={"dist": ev["dist"]})
