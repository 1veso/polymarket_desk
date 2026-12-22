"""30-day backtest of plays A/B/C on recorded public history (backtest/data/hist.db).

THIS IS AN ESTIMATE. Historical order books are not available, so execution is proxied by the public taker-trade tape
(data-api, 1-second timestamps, side = taker side):
  * Decision at integer second t uses only data < t: Binance close of bar t-1, official priceToBeat K (start of window),
    and the most recent taker-BUY trade price of the outcome in [t-5, t-1] as the "ask" estimate.
  * Taker (B, C) FAK fills only against taker-BUY trades of that outcome in seconds [t+1, t+2] (>= 1 s latency, harsher than
    the live 0.3 s model) at price <= our limit; filled shares <= their summed size; fill price = the WORST (highest) such
    trade price; remainder expires. Fee = market feeSchedule (rate * p * (1-p) per share, rounded up to 5 dp).
  * Resting (A) post-only bids fill only on STRICT trade-through (taker SELL of that outcome at a price < our bid), sized by
    those trades. Trades at exactly our price are NOT credited (queue position unknown). Live from second start+1.
    Cancel effective 1 s after the cancel decision (trades in that second still fill). One-leg fill -> cancel other leg.
  * Settlement from the official Gamma outcome. Positions assumed to stay open (reserving risk) until end + SETTLE_DELAY_S.
Risk: $10 per opportunity, $100 open, worst-case daily -$30 / weekly -$100 checks (Europe/Berlin calendar), daily halt
until next Berlin day, weekly halt until next Berlin week (live: until manual resume), no duplicates, no averaging down.
"""
import sqlite3, json, math, os, sys, datetime, hashlib, collections, bisect
from zoneinfo import ZoneInfo
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from btc5m import config as C
from btc5m.brain import p_up as model_p_up, fee_total, fee_per_share
from btc5m.plays import taker_plan

HERE = os.path.dirname(os.path.abspath(__file__)); DB = os.path.join(HERE, "data", "hist.db")
TZ = ZoneInfo("Europe/Berlin")
SETTLE_DELAY_S = 120            # ESTIMATE of Gamma resolution delay after window end (risk accounting only)
K_ARRIVAL_S = 5                 # ESTIMATE: live desk learns K from the RTDS TWAP stream ~1-7 s after start (resubscribe every 5 s)
MIN_WINDOW_TRADES = 50          # adequacy: taker trades inside the window
MIN_BN_COVERAGE = 0.95
DEV_DAYS = 20                   # first 20 Berlin days = development, last 10 = held-out

def berlin_day(ts): return datetime.datetime.fromtimestamp(ts, TZ).date()
def berlin_week(ts): d = berlin_day(ts); return d - datetime.timedelta(days=d.weekday())

class FakeBook:
    def __init__(self, ask): self.a = ask
    def best_ask(self): return self.a

def params_fingerprint():
    keys = ["WINDOW", "TWAP_LOOKBACK", "MIN_VOL_SAMPLES", "VOL_LOOKBACK_S", "VOL_FLOOR", "VOL_MULT", "A_END", "B_START", "B_END",
            "C_START", "C_END", "HANDS_OFF", "A_UP_BID", "A_DOWN_BID", "A_MAX_PAIR", "A_REPRICE_USD", "A_MAX_REPRICES", "B_MOVE_USD",
            "C_BAND_USD", "C_PRICE_LO", "C_PRICE_HI", "MIN_NET_EDGE", "SLIPPAGE_PER_SHARE", "BASE_COMMIT", "MAX_OPEN_COMMIT",
            "DAILY_LOSS", "WEEKLY_LOSS", "ORDER_LATENCY_MS", "CANCEL_LATENCY_MS"]
    d = {k: getattr(C, k) for k in keys}
    d.update(SETTLE_DELAY_S=SETTLE_DELAY_S, K_ARRIVAL_S=K_ARRIVAL_S, MIN_WINDOW_TRADES=MIN_WINDOW_TRADES, MIN_BN_COVERAGE=MIN_BN_COVERAGE, DEV_DAYS=DEV_DAYS,
             PARAMS_VERSION=C.PARAMS_VERSION)
    return d, hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]

class Data:
    def __init__(self):
        c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; self.c = c
        self.windows = [dict(r) for r in c.execute("SELECT * FROM windows ORDER BY start_ts")]
        rows = c.execute("SELECT sec, c FROM binance_1s ORDER BY sec").fetchall()
        secs = np.array([r[0] for r in rows], dtype=np.int64); px = np.array([r[1] for r in rows])
        self.t0 = int(secs[0]); n = int(secs[-1]) - self.t0 + 1
        raw = np.full(n, np.nan); raw[secs - self.t0] = px
        self.has = ~np.isnan(raw)
        ff = raw.copy(); last = np.nan; age = np.full(n, 10**9); a = 10**9
        for i in range(n):          # forward fill up to 5 s (same as live binance_close_at)
            if not np.isnan(raw[i]): last = raw[i]; a = 0
            else: a += 1
            ff[i] = last if a <= 5 else np.nan
        self.ff = ff
        d = np.diff(ff, prepend=np.nan); d2 = np.where(np.isnan(d), 0.0, d * d); ok = (~np.isnan(d)).astype(np.int64)
        self.cs_d2 = np.concatenate([[0.0], np.cumsum(d2)]); self.cs_ok = np.concatenate([[0], np.cumsum(ok)])
        vv = np.where(np.isnan(ff), 0.0, ff); self.cs_v = np.concatenate([[0.0], np.cumsum(vv)])
        self.cs_n = np.concatenate([[0], np.cumsum((~np.isnan(ff)).astype(np.int64))])

    def close(self, sec):
        i = sec - self.t0
        return None if i < 0 or i >= len(self.ff) or np.isnan(self.ff[i]) else float(self.ff[i])
    def mean(self, a, b):           # secs (a, b]
        i, j = a + 1 - self.t0, b + 1 - self.t0
        if i < 0 or j > len(self.ff): return None, 0
        n = int(self.cs_n[j] - self.cs_n[i])
        return ((self.cs_v[j] - self.cs_v[i]) / n if n else None), n
    def sigma(self, end_sec):
        i, j = end_sec - C.VOL_LOOKBACK_S + 1 - self.t0, end_sec + 1 - self.t0
        if i < 0 or j > len(self.ff): return None
        n = int(self.cs_ok[j] - self.cs_ok[i])
        if n < C.MIN_VOL_SAMPLES - 1: return None
        return max(C.VOL_FLOOR, math.sqrt((self.cs_d2[j] - self.cs_d2[i]) / n) * C.VOL_MULT)
    def coverage(self, a, b):
        i, j = max(0, a - self.t0), min(len(self.has), b - self.t0)
        return float(self.has[i:j].sum()) / max(1, b - a)

    def trades(self, cond):
        rows = self.c.execute("SELECT ts, asset, side, price, size FROM trades WHERE condition_id=? ORDER BY ts", (cond,)).fetchall()
        by = collections.defaultdict(list)
        for ts, asset, side, p, s in rows: by[(asset, side)].append((ts, p, s))
        return by, len(rows)

def eval_brain(D, w, K, basis, t):
    """Brain p_up at integer second t using data < t (bar t-1 close)."""
    bn = D.close(t - 1); sig = D.sigma(t - 1)
    if bn is None or sig is None: return None
    x = bn + basis; end = w["start_ts"] + C.WINDOW; ks = 0.0; kn = 0
    for s in range(end - C.TWAP_LOOKBACK + 1, min(t - 1, end) + 1):
        v = D.close(s)
        if v is not None: ks += v + basis; kn += 1
    pu = model_p_up(x, K, sig, t, end, ks if kn else None, kn)
    return dict(p_up=pu, p_down=1 - pu, x=x, sigma=sig, dist=x - K, bn=bn)

def secs_trades(lst, a, b):       # trades with a <= ts <= b
    ts = [x[0] for x in lst]; i = bisect.bisect_left(ts, a); j = bisect.bisect_right(ts, b)
    return lst[i:j]

class Sim:
    def __init__(self, D, start_balance=C.START_BALANCE if hasattr(C, "START_BALANCE") else 1000.0):
        self.D = D; self.cash = start_balance; self.start = start_balance
        self.open = []              # (settle_after_ts, cost)
        self.real_day = collections.defaultdict(float); self.real_week = collections.defaultdict(float)
        self.halt_day = None; self.halt_week = None
        self.plays = {"A", "B", "C"}; self.orders = []; self.windows = []; self.calib = []; self.rejects = collections.Counter()

    def open_commit(self, now):
        self.open = [(t, c) for t, c in self.open if t > now]
        return sum(c for _, c in self.open)

    def guard(self, now, new):
        if self.halt_week == berlin_week(now): return "weekly halt"
        if self.halt_day == berlin_day(now): return "daily halt"
        if new > C.BASE_COMMIT + 1e-9: return "per-opportunity cap"
        oc = self.open_commit(now)
        if oc + new > C.MAX_OPEN_COMMIT + 1e-9: return "open cap"
        if self.cash < new: return "cash"
        if self.real_day[berlin_day(now)] - oc - new < -C.DAILY_LOSS - 1e-9: return "worst case daily"
        if self.real_week[berlin_week(now)] - oc - new < -C.WEEKLY_LOSS - 1e-9: return "worst case weekly"
        return None

    def run_window(self, w):
        D = self.D; st = w["start_ts"]; end = st + C.WINDOW; K = w["ptb"]
        m = dict(fee_rate=w["fee_rate"], fee_exp=int(w["fee_exp"]), tick=w["tick"], min_size=w["min_size"], taker_only=w["taker_only"])
        bm, n = D.mean(st - C.TWAP_LOOKBACK, st)
        basis = K - bm
        by, ntr = D.trades(w["condition_id"])
        tok = {"Up": w["up_token"], "Down": w["down_token"]}
        win_orders = []; positions = collections.defaultdict(lambda: [0.0, 0.0])   # outcome -> [shares, cost]
        reserved_now = 0.0

        def last_buy_price(outcome, t):
            xs = secs_trades(by.get((tok[outcome], "BUY"), []), t - 5, t - 1)
            return xs[-1][1] if xs else None

        # calibration samples
        for el in (0, 60, 120, 180, 240, 270):
            ev = eval_brain(D, w, K, basis, st + el)
            if ev:
                mk = last_buy_price("Up", st + el); mkd = last_buy_price("Down", st + el)
                mkt = mk if mk is not None else (1 - mkd if mkd is not None else None)
                self.calib.append(dict(start=st, el=el, p=ev["p_up"], mkt=mkt, y=1 if w["outcome"] == "Up" else 0))

        # ---------------- Play A
        t = st + K_ARRIVAL_S; pairs = 0; filled_any = False; last = st + C.A_END - 1      # cancels at 59.7 s -> trades in second 59 count
        while "A" in self.plays and t <= last and pairs <= C.A_MAX_REPRICES and not filled_any:
            if t + 1 > st + C.A_END - 5: break
            ev = eval_brain(D, w, K, basis, t)
            if ev is None: self.rejects["A brain unavailable"] += 1; break
            if ev["p_up"] < C.A_UP_BID or ev["p_down"] < C.A_DOWN_BID:
                self.rejects["A fair value below bid"] += 1; t += 1; continue
            if any((lambda lb: lb is not None and lb <= px + 1e-9)(last_buy_price(oc, t)) for oc, px in (("Up", C.A_UP_BID), ("Down", C.A_DOWN_BID))):
                self.rejects["A post-only would cross (proxy)"] += 1; t += 1; continue
            shares = math.floor(C.BASE_COMMIT / (C.A_UP_BID + C.A_DOWN_BID)); new = shares * (C.A_UP_BID + C.A_DOWN_BID)
            why = self.guard(t, new)
            if why: self.rejects["A " + why] += 1; break
            legs = {"Up": [C.A_UP_BID, shares, 0.0, None], "Down": [C.A_DOWN_BID, shares, 0.0, None]}
            ref = ev["bn"]; pairs += 1; reprice = False; s_ = t + 1
            while s_ <= last:
                for oc, leg in legs.items():
                    if leg[3] is not None and s_ > leg[3]: continue
                    for _, p, sz in secs_trades(by.get((tok[oc], "SELL"), []), s_, s_):
                        if p < leg[0] - 1e-9 and leg[2] < leg[1] - 1e-9: leg[2] += min(sz, leg[1] - leg[2])
                if not filled_any and any(l[2] > 0 for l in legs.values()):
                    filled_any = True
                    for l in legs.values():
                        if l[2] <= 0 and l[3] is None: l[3] = s_ + 1
                bn = D.close(s_)
                if not filled_any and not reprice and bn is not None and abs(bn - ref) > C.A_REPRICE_USD:
                    reprice = True
                    for l in legs.values(): l[3] = s_ + 1
                if all(l[3] is not None for l in legs.values()) and s_ >= max(l[3] for l in legs.values()): break
                s_ += 1
            for oc, (px, sh, f, _) in legs.items():
                f = math.floor(f * 100 + 1e-9) / 100
                fee = 0.0 if m["taker_only"] else (fee_total(f, px, m["fee_rate"]) if f else 0.0)
                win_orders.append(dict(play="A", start=st, outcome=oc, kind="resting", limit=px, shares=sh, filled=f,
                                       price=px if f > 0 else None, fee=fee, p=ev["p_up"] if oc == "Up" else ev["p_down"],
                                       edge=None, el=t - st, pair=pairs - 1, win=w["outcome"] == oc))
                if f > 0:
                    self.cash -= f * px + fee; positions[oc][0] += f; positions[oc][1] += f * px
                    self.open.append((end + SETTLE_DELAY_S, f * px + fee))
            if not reprice: break
            t = s_ + 1

        # ---------------- Play B / C (takers)
        bn_open = D.close(st - 1)
        for play, a, b in (("B", C.B_START, C.B_END), ("C", C.C_START, C.C_END)):
            if play not in self.plays: continue
            for el in range(a, b):
                t = st + el
                ev = eval_brain(D, w, K, basis, t)
                if ev is None: self.rejects[f"{play} brain unavailable"] += 1; continue
                if play == "B":
                    if bn_open is None: break
                    mv = ev["bn"] - bn_open
                    if abs(mv) < C.B_MOVE_USD: continue
                    cands = ["Up" if mv > 0 else "Down"]; cap = None
                else:
                    if abs(ev["dist"]) > C.C_BAND_USD: continue
                    cands = []; cap = C.C_PRICE_HI
                    best = None
                    for oc in ("Up", "Down"):
                        ask = last_buy_price(oc, t)
                        if ask is None or not (C.C_PRICE_LO - 1e-9 <= ask <= C.C_PRICE_HI + 1e-9): continue
                        p = ev["p_up"] if oc == "Up" else ev["p_down"]
                        e = p - ask - fee_per_share(ask, m["fee_rate"], m["fee_exp"]) - C.SLIPPAGE_PER_SHARE
                        if best is None or e > best[1]: best = (oc, e)
                    if best is None: continue
                    cands = [best[0]]
                oc = cands[0]
                ask = last_buy_price(oc, t)
                if ask is None: self.rejects[f"{play} no recent ask evidence"] += 1; continue
                p = ev["p_up"] if oc == "Up" else ev["p_down"]
                plan = taker_plan(p, FakeBook(ask), m, cap)
                if isinstance(plan, str): self.rejects[f"{play} edge/size"] += 1; continue
                lim, shares, edge, _ = plan
                pos = positions[oc]
                if pos[0] > 0 and lim < pos[1] / pos[0] - 1e-9: self.rejects[f"{play} averaging down"] += 1; continue
                pmax = min(lim, 0.5); new = lim * shares + fee_total(shares, pmax, m["fee_rate"])
                why = self.guard(t, new)
                if why: self.rejects[f"{play} {why}"] += 1; break
                fills = [x for x in secs_trades(by.get((tok[oc], "BUY"), []), t + 1, t + 2) if x[1] <= lim + 1e-9]
                got = 0.0; worst = None
                for _, px, sz in fills:
                    if got >= shares - 1e-9: break
                    got += min(sz, shares - got); worst = px if worst is None else max(worst, px)
                got = math.floor(got * 100 + 1e-9) / 100
                o = dict(play=play, start=st, outcome=oc, kind="taker", limit=lim, shares=shares, filled=got, price=worst,
                         fee=fee_total(got, worst, m["fee_rate"]) if got > 0 else 0.0, p=p, edge=edge, ask_est=ask, el=el,
                         win=w["outcome"] == oc)
                if got > 0:
                    cost = got * worst + o["fee"]; self.cash -= cost
                    pos[0] += got; pos[1] += got * worst
                    self.open.append((end + SETTLE_DELAY_S, cost))
                win_orders.append(o)
                break   # one order per play per window (no duplicates)

        # ---------------- settle
        for o in win_orders:
            if o["filled"] > 0:
                payout = o["filled"] if o["win"] else 0.0
                o["pnl"] = payout - o["filled"] * o["price"] - o["fee"]
                self.cash += payout
            else: o["pnl"] = 0.0
        pnl = sum(o["pnl"] for o in win_orders)
        dkey, wkey = berlin_day(end), berlin_week(end)
        self.real_day[dkey] += pnl; self.real_week[wkey] += pnl
        if self.real_day[dkey] <= -C.DAILY_LOSS + 1e-9: self.halt_day = dkey
        if self.real_week[wkey] <= -C.WEEKLY_LOSS + 1e-9: self.halt_week = wkey
        self.orders += win_orders
        return win_orders


def adequacy(D, w):
    if w["closed"] != 1 or w["outcome"] not in ("Up", "Down"): return "not resolved / no official outcome"
    if w["ptb"] is None: return "missing opening reference (priceToBeat)"
    if w["fee_rate"] is None or w["fee_exp"] != 1: return "fee schedule missing/unsupported"
    if (w["crypto_cfg"] or "") not in ("btc-5m-twap-60", ""): return "unexpected resolution config"
    if w["trades_status"] != "ok": return f"trade tape {w['trades_status'] or 'not fetched'}"
    if (w["n_trades"] or 0) < MIN_WINDOW_TRADES: return "too few trades"
    if D.coverage(w["start_ts"] - C.VOL_LOOKBACK_S, w["start_ts"] + C.WINDOW) < MIN_BN_COVERAGE: return "binance coverage < 95%"
    return None
