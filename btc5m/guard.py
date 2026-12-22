"""Guard: every new paper order must pass every check here. Halts persist in desk.db (risk_state) across restarts.
Calendar resets use Europe/Berlin."""
import json, time, datetime, math
from . import config as C
from .ledger import berlin_day_bounds, berlin_week_bounds, EPS

now_ms = lambda: int(time.time() * 1000)

class Guard:
    def __init__(self, db, ledger, state):
        self.db = db; self.L = ledger; self.s = state

    # ---- persistent halts
    def get(self, k):
        r = self.db.execute("SELECT v FROM risk_state WHERE k=?", (k,)).fetchone(); return r[0] if r else None
    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO risk_state VALUES(?,?,?)", (k, v, now_ms()))
    def clear(self, k): self.db.execute("DELETE FROM risk_state WHERE k=?", (k,))

    def halts(self, ts_s=None):
        """returns list of active halt reasons (daily halt auto-expires at Berlin midnight)."""
        out = []
        if self.get("manual_halt"): out.append("manual halt: " + self.get("manual_halt"))
        if self.get("accounting_fault"): out.append("ACCOUNTING FAULT (manual clear required): " + self.get("accounting_fault"))
        if self.get("weekly_halt"): out.append("weekly loss limit hit (manual resume required): " + self.get("weekly_halt"))
        if self.get("reference_fault"): out.append("reference fault (manual clear required): " + self.get("reference_fault"))
        d = self.get("daily_halt")
        today = datetime.datetime.fromtimestamp(ts_s or time.time(), C.TZ).date().isoformat()
        if d and d.split("|")[0] == today: out.append("daily loss limit hit, resets at 00:00 Europe/Berlin: " + d)
        return out

    def check_loss_limits(self, ts_s=None):
        """called after every settlement; sets halts. returns list of newly-set halts."""
        new = []
        ts_s = ts_s or time.time()
        a, b = berlin_day_bounds(ts_s); wa, wb = berlin_week_bounds(ts_s)
        day = self.L.realized_between(int(a.timestamp() * 1000), int(b.timestamp() * 1000))
        week = self.L.realized_between(int(wa.timestamp() * 1000), int(wb.timestamp() * 1000))
        today = a.date().isoformat()
        if day <= -C.DAILY_LOSS + EPS:
            cur = self.get("daily_halt")
            if not cur or cur.split("|")[0] != today:
                self.set("daily_halt", f"{today}|realized {day:.2f}"); new.append(f"daily loss halt ({day:.2f})")
        if week <= -C.WEEKLY_LOSS + EPS and not self.get("weekly_halt"):
            self.set("weekly_halt", f"week of {wa.date()} realized {week:.2f}"); new.append(f"weekly loss halt ({week:.2f})")
        return new

    # ---- market/fee validation
    def market_ok(self, m, ts_ms):
        if m is None: return "market not discovered"
        if m.get("crypto_cfg") != C.EXPECTED_CRYPTO_CONFIG: return f"unexpected resolution config {m.get('crypto_cfg')}"
        if m.get("twap_lookback") != C.TWAP_LOOKBACK:
            return f"unexpected twap lookback {m.get('twap_lookback')}"
        r, e = m.get("fee_rate"), m.get("fee_exp")
        if not isinstance(r, (int, float)) or isinstance(r, bool) or not (0 <= r < 0.5): return f"fee rate invalid {r!r}"
        if e != 1: return f"fee exponent unsupported {e!r}"
        if m.get("gamma_fee_rate") is not None and abs(float(m["gamma_fee_rate"]) - r) > 1e-12:
            return f"fee rate disagreement clob {r} vs gamma {m['gamma_fee_rate']}"
        if ts_ms - m.get("fee_fetched_ms", 0) > C.MAX_FEE_AGE_S * 1000: return "fee parameters stale"
        if not m.get("tick") or m["tick"] <= 0: return "tick size unknown"
        if not m.get("min_size"): return "min size unknown"
        return None

    def data_ok(self, tokens, ts_ms):
        s = self.s
        if s.bn_price is None or ts_ms - s.bn_recv_ms > C.MAX_BINANCE_AGE_MS: return "binance stale"
        if ts_ms - s.bn_src_ms > C.MAX_BINANCE_AGE_MS + 1000: return "binance source timestamp stale"
        if not s.twap_recv_ms or ts_ms - s.twap_recv_ms > 30000: return "chainlink twap feed stale"
        if hasattr(s, "clob_lag_ms"):
            if not s.clob_continuous_since: return "clob feed disconnected"
            if s.clob_lag_at and ts_ms - s.clob_lag_at < 5000 and s.clob_lag_ms > C.MAX_CLOB_LAG_MS:
                return f"clob feed lagging {s.clob_lag_ms}ms behind exchange"
            if s.loop_lag_ms > C.MAX_LOOP_LAG_MS: return f"event loop lagging {int(s.loop_lag_ms)}ms"
        for t in tokens:
            b = s.books.get(t)
            if b is None or not b.synced: return "book not synced"
            if ts_ms - b.recv_ms > C.MAX_BOOK_AGE_MS: return "book stale"
            if b.mismatch: return "book inconsistent with exchange BBO"
        return None

    def on_tick(self, price, tick):
        return abs(price / tick - round(price / tick)) < 1e-6

    # ---- the main pre-trade check
    def check_new(self, play, m, legs, ts_ms, K):
        """legs: list of dict(outcome, token, price, shares, reserve, worst_loss). Returns None (ok) or reason."""
        if play not in C.ENABLED_PLAYS: return f"play {play} dropped by frozen backtest rule (shadow decision, no order)"
        h = self.halts(ts_ms / 1000)
        if h: return "halted: " + h[0]
        if C.MODE != "paper": return "only paper mode is supported"
        if K is None: return "opening reference not established"
        r = self.market_ok(m, ts_ms)
        if r: return r
        r = self.data_ok([l["token"] for l in legs], ts_ms)
        if r: return r
        for l in legs:
            if not self.on_tick(l["price"], m["tick"]): return f"price {l['price']} not on tick {m['tick']}"
            if l["shares"] < m["min_size"] - EPS: return f"size {l['shares']} below min {m['min_size']}"
            if not (0 < l["price"] < 1): return "price out of range"
        new_commit = sum(l["reserve"] for l in legs)
        if new_commit > C.BASE_COMMIT + EPS: return f"commit {new_commit:.4f} > per-opportunity cap {C.BASE_COMMIT}"
        if self.L.open_commitment() + new_commit > C.MAX_OPEN_COMMIT + EPS: return "max open commitment would be exceeded"
        if self.L.cash() < new_commit - EPS: return "insufficient simulated cash"
        # duplicates / averaging down / martingale
        prior = self.db.execute("SELECT COUNT(*) FROM orders WHERE market_start=? AND play=? AND status!='rejected'",
                                (m["start_ts"], play)).fetchone()[0]
        if play != "A" and prior: return "duplicate: play already acted in this window"
        for l in legs:
            p = self.db.execute("SELECT shares,cost FROM positions WHERE market_start=? AND outcome=? AND settled=0",
                                (m["start_ts"], l["outcome"])).fetchall()
            sh = sum(x[0] for x in p); co = sum(x[1] for x in p)
            if sh > EPS and l["price"] < co / sh - EPS: return "averaging down forbidden"
        # worst-case loss vs remaining allowances
        a, b = berlin_day_bounds(ts_ms / 1000); wa, wb = berlin_week_bounds(ts_ms / 1000)
        day = self.L.realized_between(int(a.timestamp() * 1000), int(b.timestamp() * 1000))
        week = self.L.realized_between(int(wa.timestamp() * 1000), int(wb.timestamp() * 1000))
        worst_open = self.L.open_commitment()
        worst_new = sum(l["worst_loss"] for l in legs)
        if day - worst_open - worst_new < -C.DAILY_LOSS - EPS: return "worst case would breach daily loss allowance"
        if week - worst_open - worst_new < -C.WEEKLY_LOSS - EPS: return "worst case would breach weekly loss allowance"
        return None
