"""Versioned forward evaluation.

Every forward window is attributed to exactly one run epoch (by market_start). An epoch is a frozen combination of
simulator, model-parameter, strategy and configuration versions. Results from different epochs are NEVER summed into one
performance figure. Epoch 'exec-v1-provisional' = everything before the 2026-11-02 fill-simulator repair (unvalidated).
A new epoch is opened automatically, at the next 5-minute boundary, when the service starts with a different fingerprint."""
import hashlib, json, os, time, sqlite3
from . import config as C

V1_END = 1793646300          # 2026-11-02 20:05:00 Berlin: first window that opened with exec-v2 code AND entries enabled

def _h(path):
    try: return hashlib.sha256(open(path, "rb").read()).hexdigest()[:12]
    except Exception: return None

def fingerprint():
    code = hashlib.sha256()
    for f in ("executor.py", "plays.py", "brain.py", "guard.py", "ledger.py"):
        code.update(open(os.path.join(C.ROOT, "btc5m", f), "rb").read())
    return dict(sim=C.SIM_VERSION, params=C.PARAMS_VERSION, strategy=C.STRATEGY_VERSION, plays=sorted(C.ENABLED_PLAYS),
                frozen=_h(os.path.join(C.ROOT, "backtest", "results", "frozen.json")),
                risk=dict(base=C.BASE_COMMIT, max_open=C.MAX_OPEN_COMMIT, daily=C.DAILY_LOSS, weekly=C.WEEKLY_LOSS, edge=C.MIN_NET_EDGE, slip=C.SLIPPAGE_PER_SHARE),
                latency=dict(order=C.ORDER_LATENCY_MS, cancel=C.CANCEL_LATENCY_MS), code=code.hexdigest()[:12])

def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS run_epochs(id INTEGER PRIMARY KEY, label TEXT UNIQUE, from_market INTEGER,
                  to_market INTEGER, fingerprint TEXT, opened_ms INTEGER, note TEXT)""")
    if not db.execute("SELECT 1 FROM run_epochs").fetchone():
        db.execute("INSERT INTO run_epochs(label,from_market,to_market,fingerprint,opened_ms,note) VALUES(?,?,?,?,?,?)",
                   ("exec-v1-provisional", 0, V1_END, json.dumps(dict(sim="exec-v1", params=C.PARAMS_VERSION)), int(time.time() * 1000),
                    "pre-repair simulator; fills audited in fill_audit; results unvalidated"))

def register(db, now_s=None):
    """Called at service start. Returns the active epoch label."""
    ensure(db)
    fp = json.dumps(fingerprint(), sort_keys=True)
    last = db.execute("SELECT * FROM run_epochs ORDER BY from_market DESC LIMIT 1").fetchone()
    if last and last[4] == fp: return last[1]
    now_s = now_s or time.time()
    if last and last[1] == "exec-v1-provisional" and f_sim_is_first(fp) and now_s >= V1_END:
        start = V1_END        # exec-v2 code has been running with entries enabled since the 20:05 Berlin window
    else:
        start = max(V1_END, (int(now_s) // C.WINDOW + 1) * C.WINDOW) if last else 0
    f = json.loads(fp)
    n = db.execute("SELECT COUNT(*) FROM run_epochs WHERE label LIKE ?", (f["sim"] + "%",)).fetchone()[0]
    label = f["sim"] + (f".{n}" if n else "")
    if last: db.execute("UPDATE run_epochs SET to_market=? WHERE id=? AND (to_market IS NULL OR to_market>?)", (start, last[0], start))
    db.execute("INSERT INTO run_epochs(label,from_market,to_market,fingerprint,opened_ms,note) VALUES(?,?,NULL,?,?,?)",
               (label, start, fp, int(time.time() * 1000), "opened automatically at service start"))
    return label

def f_sim_is_first(fp):
    return json.loads(fp).get("sim") == "exec-v2-2026-11-02"

def epochs(db):
    ensure(db)
    return [dict(id=r[0], label=r[1], from_market=r[2], to_market=r[3], fingerprint=json.loads(r[4] or "{}"), note=r[6])
            for r in db.execute("SELECT * FROM run_epochs ORDER BY from_market")]

def counters(db):
    out = []
    for e in epochs(db):
        a, b = e["from_market"], e["to_market"] or 10 ** 12
        q = lambda sql: db.execute(sql, (a, b)).fetchone()
        w = q("""SELECT COUNT(*), COALESCE(SUM(observed),0), COALESCE(SUM(eligible),0), COALESCE(SUM(ref_status='missing'),0),
                 COALESCE(SUM(observed_v2),0), COALESCE(SUM(eligible_v2),0), COALESCE(SUM(binance_cov_v2 IS NULL),0),
                 COALESCE(SUM(observed_v3),0), COALESCE(SUM(eligible_v3),0), COALESCE(SUM(cov_v3_status LIKE 'undeterminable%'),0),
                 COALESCE(SUM(cov_v3_status IS NULL),0), COALESCE(SUM(cov_v3_status IS NOT NULL AND cov_v3_status NOT LIKE 'undeterminable%'),0)
                 FROM windows WHERE settled=1 AND market_start>=? AND market_start<?""")
        o = q("SELECT COUNT(*), COALESCE(SUM(filled>0),0) FROM orders WHERE market_start>=? AND market_start<?")
        f = q("SELECT COUNT(*), COALESCE(SUM(fee),0) FROM fills WHERE market_start>=? AND market_start<?")
        p = q("""SELECT COUNT(*), COALESCE(SUM(settled),0), COALESCE(SUM(CASE WHEN settled=1 THEN payout-cost-fees END),0),
                 COALESCE(SUM(settled=1 AND payout>cost+fees),0), COALESCE(SUM(CASE WHEN settled=0 THEN cost+fees END),0)
                 FROM positions WHERE market_start>=? AND market_start<?""")
        out.append(dict(epoch=e["label"], from_market=a, to_market=e["to_market"], windows_settled=w[0], adequately_observed=w[1],
                        eligible=w[2], adequately_observed_v2=w[4], eligible_v2=w[5], v2_not_computed=w[6],
                        adequately_observed_v3=w[7], eligible_v3=w[8], v3_determinable=w[11], v3_undeterminable=w[9], v3_not_computed=w[10],
                        coverage_rules={"adequately_observed/eligible": "cov-v1-strict", "*_v2": "cov-v2-connected-age5s (adopted 2026-11-02 21:10 Berlin)",
                                        "*_v3": "cov-v3-healthy-fresh-nogap (adopted 2026-11-02 21:34 Berlin; current)"}, skipped_no_ref=w[3], orders=o[0], orders_with_fills=o[1], fills=f[0], fees_paid=round(f[1], 6),
                        positions=p[0], positions_settled=p[1], wins=p[3], realized_pnl=round(p[2], 6), open_cost_incl_fees=round(p[4], 6)))
    return out

def reconcile_full(db, data_db_path=None):
    """Full cash/position reconciliation. Open positions are marked at the latest recorded best BID (what a sale would get,
    before fees) and at mid; settled-market value uses the payout."""
    from .ledger import Ledger
    r = Ledger(db).reconcile()
    dd = None
    try: dd = sqlite3.connect(f"file:{data_db_path or C.DATA_DB}?mode=ro", uri=True)
    except Exception: pass
    pos = []; val_bid = val_mid = 0.0
    for p in db.execute("SELECT market_start,outcome,play,token,shares,cost,fees FROM positions WHERE settled=0"):
        bid = mid = None; asof = None
        if dd:
            row = dd.execute("SELECT sec,bids,asks FROM book_1s WHERE token=? ORDER BY sec DESC LIMIT 1", (p[3],)).fetchone()
            if row:
                bids, asks = json.loads(row[1] or "[]"), json.loads(row[2] or "[]")
                bid = max((x[0] for x in bids), default=0.0); ask = min((x[0] for x in asks), default=None)
                mid = (bid + ask) / 2 if ask is not None else bid; asof = row[0]
        vb = (bid or 0.0) * p[4]; vm = (mid or 0.0) * p[4]; val_bid += vb; val_mid += vm
        pos.append(dict(market_start=p[0], outcome=p[1], play=p[2], shares=p[4], cost=round(p[5], 6), entry_fees=round(p[6], 6),
                        cost_basis_incl_fees=round(p[5] + p[6], 6), best_bid=bid, mid=mid, book_sec=asof,
                        value_at_bid=round(vb, 4), value_at_mid=round(vm, 4), unrealized_at_bid=round(vb - p[5] - p[6], 4)))
    fees_all = db.execute("SELECT COALESCE(SUM(fee),0) FROM fills").fetchone()[0]
    fees_settled = db.execute("SELECT COALESCE(SUM(fees),0) FROM positions WHERE settled=1").fetchone()[0]
    total_cash = r["cash"] + r["reserved"]
    out = dict(start_balance=r["start"], free_cash=round(r["cash"], 6), reserved_cash=round(r["reserved"], 6), total_cash=round(total_cash, 6),
               open_position_cost_incl_fees=round(r["open_cost"], 6), open_position_value_at_bid=round(val_bid, 4),
               open_position_value_at_mid=round(val_mid, 4), unrealized_pnl_at_bid=round(val_bid - r["open_cost"], 4),
               realized_pnl=round(r["realized"], 6), fees_paid_total=round(fees_all, 6), fees_in_settled_positions=round(fees_settled, 6),
               book_equity_cost_basis=round(r["book_equity"], 6), equity_marked_at_bid=round(total_cash + val_bid, 4),
               identity_check="free + reserved + open cost(incl fees) == start + realized",
               identity_ok=not r["problems"], problems=r["problems"], open_positions=pos)
    return out
