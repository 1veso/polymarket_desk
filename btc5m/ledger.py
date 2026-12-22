"""Paper ledger. Cash, reserved cash, inventory (positions at cost), fees, realized and unrealized P&L are kept distinct.
All mutations are single SQLite transactions, so a crash never leaves half-applied state.
Invariant (checked continuously):  cash + reserved + sum(open cost + open fees) == start + sum(settled payout - cost - fees)
and reserved == sum(open orders' remaining reservation)."""
import sqlite3, time, datetime
from . import config as C

EPS = 1e-6
now_ms = lambda: int(time.time() * 1000)

class AccountingError(Exception): pass

class Ledger:
    def __init__(self, db): self.db = db

    def _acct(self):
        r = dict(self.db.execute("SELECT k,v FROM account").fetchall())
        return r["cash"], r["reserved"], r["start_balance"]

    def _set(self, cash, reserved, kind, amount, ref, ts):
        if cash < -EPS or reserved < -EPS: raise AccountingError(f"negative balance cash={cash} reserved={reserved} ({kind})")
        self.db.execute("UPDATE account SET v=? WHERE k='cash'", (round(cash, 8),))
        self.db.execute("UPDATE account SET v=? WHERE k='reserved'", (round(reserved, 8),))
        self.db.execute("INSERT INTO journal(ts_ms,kind,amount,cash_after,reserved_after,ref) VALUES(?,?,?,?,?,?)",
                        (ts, kind, amount, cash, reserved, ref))

    def cash(self): return self._acct()[0]
    def reserved(self): return self._acct()[1]

    # ---- orders
    def create_order(self, o, ts):
        """o: dict(play, market_start, token, outcome, kind, price, shares, pair_id, reason, fee_rate, fee_exp, reserve, live_ms)
        Reserves cash in the same transaction. Returns order id or None if duplicate."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            cash, res, _ = self._acct()
            if o["reserve"] > cash + EPS: raise AccountingError("insufficient cash for reservation")
            cur = db.execute("""INSERT INTO orders(play,market_start,token,outcome,kind,price,shares,status,created_ms,live_ms,reserved,
                pair_id,reason,fee_rate,fee_exp) VALUES(?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?)""",
                (o["play"], o["market_start"], o["token"], o["outcome"], o["kind"], o["price"], o["shares"], ts, o["live_ms"],
                 o["reserve"], o["pair_id"], o.get("reason", ""), o["fee_rate"], o["fee_exp"]))
            oid = cur.lastrowid
            self._set(cash - o["reserve"], res + o["reserve"], "reserve", -o["reserve"], f"order {oid}", ts)
            db.execute("COMMIT"); return oid
        except sqlite3.IntegrityError:
            db.execute("ROLLBACK"); return None
        except Exception:
            db.execute("ROLLBACK"); raise

    def apply_fill(self, oid, price, shares, fee, liquidity, evidence, evidence_key, ts):
        """Idempotent on (order, evidence_key). Returns True if applied."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            if o is None: raise AccountingError(f"fill for unknown order {oid}")
            if o["status"] in ("cancelled", "filled", "rejected", "expired"):
                db.execute("ROLLBACK"); return False
            if o["filled"] + shares > o["shares"] + EPS: raise AccountingError(f"overfill order {oid}")
            if price > o["price"] + EPS: raise AccountingError(f"fill price {price} worse than limit {o['price']}")
            cost = round(price * shares, 8); total = cost + fee
            if total > o["reserved"] + EPS: raise AccountingError(f"fill cost {total} exceeds reservation {o['reserved']}")
            db.execute("""INSERT INTO fills(order_id,play,market_start,token,outcome,price,shares,fee,liquidity,sim_ms,evidence,evidence_key)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (oid, o["play"], o["market_start"], o["token"], o["outcome"], price, shares,
                          fee, liquidity, ts, evidence, evidence_key))
            filled = o["filled"] + shares
            status = "filled" if filled >= o["shares"] - EPS else o["status"]
            db.execute("UPDATE orders SET filled=?, reserved=?, status=? WHERE id=?", (filled, o["reserved"] - total, status, oid))
            db.execute("""INSERT INTO positions(market_start,outcome,play,token,shares,cost,fees) VALUES(?,?,?,?,?,?,?)
                          ON CONFLICT(market_start,outcome,play) DO UPDATE SET shares=shares+excluded.shares, cost=cost+excluded.cost,
                          fees=fees+excluded.fees""", (o["market_start"], o["outcome"], o["play"], o["token"], shares, cost, fee))
            cash, res, _ = self._acct()
            self._set(cash, res - total, "fill", -total, f"order {oid} {shares}@{price} fee {fee}", ts)
            if status == "filled" and o["reserved"] - total > EPS:
                self._release_locked(oid, ts, "filled")
            db.execute("COMMIT"); return True
        except sqlite3.IntegrityError:
            db.execute("ROLLBACK"); return False
        except Exception:
            db.execute("ROLLBACK"); raise

    def _release_locked(self, oid, ts, why):
        o = self.db.execute("SELECT reserved FROM orders WHERE id=?", (oid,)).fetchone()
        amt = o["reserved"]
        if amt > EPS:
            cash, res, _ = self._acct()
            self.db.execute("UPDATE orders SET reserved=0 WHERE id=?", (oid,))
            self._set(cash + amt, res - amt, "release", amt, f"order {oid} {why}", ts)

    def close_order(self, oid, status, ts, reason=""):
        """cancelled / expired / rejected / filled: release any remaining reservation exactly once."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            o = db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()
            if o["status"] in ("cancelled", "expired", "rejected") or (o["status"] == "filled" and status == "filled"):
                self._release_locked(oid, ts, o["status"])
                db.execute("COMMIT"); return False
            if o["status"] == "filled": status = "filled"
            db.execute("UPDATE orders SET status=?, cancel_eff_ms=COALESCE(cancel_eff_ms, ?), reason=reason||? WHERE id=?",
                       (status, ts, (" | " + reason) if reason else "", oid))
            self._release_locked(oid, ts, status)
            db.execute("COMMIT"); return True
        except Exception:
            db.execute("ROLLBACK"); raise

    # ---- settlement
    def settle_market(self, market_start, outcome, ptb, final, ts):
        """Exactly once per market (settlements PK). Returns list of (play, outcome, shares, payout, pnl) or None if already settled."""
        if outcome not in ("Up", "Down"): raise AccountingError(f"bad outcome {outcome}")
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            open_orders = db.execute("SELECT COUNT(*) FROM orders WHERE market_start=? AND status IN ('pending','live','cancel_pending')",
                                     (market_start,)).fetchone()[0]
            if open_orders: raise AccountingError(f"settling market {market_start} with {open_orders} working orders")
            db.execute("INSERT INTO settlements VALUES(?,?,?,?,?)", (market_start, outcome, ptb, final, ts))
            out = []
            cash, res, _ = self._acct()
            for p in db.execute("SELECT * FROM positions WHERE market_start=? AND settled=0", (market_start,)).fetchall():
                payout = p["shares"] if p["outcome"] == outcome else 0.0
                db.execute("UPDATE positions SET settled=1, payout=?, settle_ms=? WHERE market_start=? AND outcome=? AND play=?",
                           (payout, ts, market_start, p["outcome"], p["play"]))
                cash += payout
                self._set(cash, res, "settle", payout, f"{market_start} {p['play']} {p['outcome']} -> {outcome}", ts)
                out.append((p["play"], p["outcome"], p["shares"], payout, payout - p["cost"] - p["fees"]))
            db.execute("COMMIT"); return out
        except sqlite3.IntegrityError:
            db.execute("ROLLBACK"); return None
        except Exception:
            db.execute("ROLLBACK"); raise

    # ---- views
    def open_positions(self):
        return self.db.execute("SELECT * FROM positions WHERE settled=0").fetchall()

    def open_commitment(self):
        """working-order reservations + cost basis (incl. fees) of unsettled positions = max loss of what's open."""
        _, res, _ = self._acct()
        pos = self.db.execute("SELECT COALESCE(SUM(cost+fees),0) FROM positions WHERE settled=0").fetchone()[0]
        return res + pos

    def realized_between(self, a_ms, b_ms):
        r = self.db.execute("SELECT COALESCE(SUM(payout-cost-fees),0) FROM positions WHERE settled=1 AND settle_ms>=? AND settle_ms<?",
                            (a_ms, b_ms)).fetchone()[0]
        return r

    def reconcile(self):
        cash, res, start = self._acct()
        open_cost = self.db.execute("SELECT COALESCE(SUM(cost+fees),0) FROM positions WHERE settled=0").fetchone()[0]
        realized = self.db.execute("SELECT COALESCE(SUM(payout-cost-fees),0) FROM positions WHERE settled=1").fetchone()[0]
        ord_res = self.db.execute("SELECT COALESCE(SUM(reserved),0) FROM orders").fetchone()[0]
        lhs = cash + res + open_cost; rhs = start + realized
        problems = []
        if abs(lhs - rhs) > 1e-4: problems.append(f"equity mismatch {lhs:.6f} != {rhs:.6f}")
        if abs(res - ord_res) > 1e-4: problems.append(f"reserved {res:.6f} != order reservations {ord_res:.6f}")
        if cash < -EPS: problems.append("negative cash")
        dup = self.db.execute("SELECT COUNT(*) FROM (SELECT market_start FROM positions WHERE settled=1 GROUP BY market_start) p "
                              "LEFT JOIN settlements s USING(market_start) WHERE s.market_start IS NULL").fetchone()[0]
        if dup: problems.append("settled positions without settlement record")
        return dict(cash=cash, reserved=res, open_cost=open_cost, realized=realized, start=start,
                    book_equity=lhs, problems=problems)

def berlin_day_bounds(ts_s=None):
    t = datetime.datetime.fromtimestamp(ts_s or time.time(), C.TZ)
    a = t.replace(hour=0, minute=0, second=0, microsecond=0)
    b = (a + datetime.timedelta(days=1)).replace(hour=0)
    b = datetime.datetime(b.year, b.month, b.day, tzinfo=C.TZ)
    return a, b

def berlin_week_bounds(ts_s=None):
    a, _ = berlin_day_bounds(ts_s)
    a = a - datetime.timedelta(days=a.weekday())
    a = datetime.datetime(a.year, a.month, a.day, tzinfo=C.TZ)
    b = a + datetime.timedelta(days=7); b = datetime.datetime(b.year, b.month, b.day, tzinfo=C.TZ)
    return a, b
