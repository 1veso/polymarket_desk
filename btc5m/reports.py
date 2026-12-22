"""Daily / weekly paper reports (Europe/Berlin calendar). Idempotent: same period -> same file, overwritten.
All P&L is SIMULATED. Unrealized P&L is an ESTIMATE marked at the best bid recorded most recently."""
import datetime, json, os, sqlite3, time
from . import config as C
from .presentation_stats import strategy_stats
from .ledger import berlin_day_bounds, berlin_week_bounds, Ledger

DISCREPANCY_SCALES = {"entries_per_window": 0.02, "fill_rate": 0.05, "pnl_per_window": 0.05, "pnl_per_entry": 0.10}

def discrepancy(paper, backtest, scale):
    """D = |paper - backtest| / max(|backtest|, scale). The scale floor keeps D finite and meaningful near zero.
    Flag when D > 0.20 (20%)."""
    if paper is None or backtest is None: return None
    return abs(paper - backtest) / max(abs(backtest), scale)

def _ro(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30); c.row_factory = sqlite3.Row; return c

def build(kind, day_iso=None, write=True):
    db = _ro(C.DESK_DB)
    db.execute("BEGIN")
    generated_ms = int(time.time() * 1000)
    day = datetime.date.fromisoformat(day_iso) if day_iso else datetime.datetime.now(C.TZ).date()
    noon = datetime.datetime(day.year, day.month, day.day, 12, tzinfo=C.TZ).timestamp()
    a, b = berlin_day_bounds(noon) if kind == "daily" else berlin_week_bounds(noon)
    am, bm = int(a.timestamp() * 1000), int(b.timestamp() * 1000)
    bm = min(bm, generated_ms)
    acct = dict(db.execute("SELECT k,v FROM account").fetchall())
    L = Ledger(db); rec = L.reconcile()
    q = lambda sql, *p: db.execute(sql, p).fetchall()
    lines = [f"btc5m PAPER desk — {kind} report {a:%Y-%m-%d}" + ("" if kind == "daily" else f" .. {(b - datetime.timedelta(seconds=1)):%Y-%m-%d}") + " (Europe/Berlin)",
             "All figures are SIMULATED paper results (fills are model estimates). Live execution is disabled.",
             f"Generated / query cutoff: {datetime.datetime.fromtimestamp(generated_ms / 1000, C.TZ).isoformat(timespec='milliseconds')} (Europe/Berlin). Desk and feed reads each use a read transaction; not a cross-database atomic snapshot.",
             "Account reconciliation includes ALL trades, regardless of coverage. Net P&L = payout - cost - fees; fees below are informational (already included).", ""]
    # Strategy performance is never pooled across executor versions; account total is reconciliation only.
    stats = strategy_stats(db, am, bm)
    lines.append("Account realized net P&L (settled in period, reconciliation only): $" + f"{sum(x['net_pnl'] for x in stats):+.2f}")
    for epoch in dict.fromkeys(x['epoch'] for x in stats):
        er = [x for x in stats if x['epoch'] == epoch]
        lines.append(f"Executor {epoch}" + (" [PROVISIONAL / unvalidated]" if er[0]['provisional'] else "") + f": net ${sum(x['net_pnl'] for x in er):+.2f}")
        for x in er:
            lines.append(f"  {x['play']}: {x['settled']} settled ({x['wins']}W/{x['losses']}L), net ${x['net_pnl']:+.2f}, settled fees ${x['settled_fees']:.4f}; orders {x['orders']}, filled orders {x['orders_with_fills']}, go-live rejected {x['rejected']}; fills {x['fills']}, fees paid ${x['fees_paid']:.4f}")
    # windows
    w = q("""SELECT COUNT(*) n, COALESCE(SUM(observed),0) obs, COALESCE(SUM(eligible),0) el, COALESCE(SUM(ref_status='missing'),0) miss,
             COALESCE(SUM(observed_v2),0) obs2, COALESCE(SUM(eligible_v2),0) el2,
             COALESCE(SUM(observed_v3),0) obs3, COALESCE(SUM(eligible_v3),0) el3, COALESCE(SUM(cov_v3_status LIKE 'undeterminable%'),0) und3
             FROM windows WHERE settled=1 AND market_start>=? AND market_start<?""", am // 1000, bm // 1000)[0]
    allw = q("SELECT COUNT(*) n, COALESCE(SUM(observed),0) obs, COALESCE(SUM(eligible),0) el, COALESCE(SUM(observed_v2),0) obs2, COALESCE(SUM(eligible_v2),0) el2, COALESCE(SUM(observed_v3),0) obs3, COALESCE(SUM(eligible_v3),0) el3, COALESCE(SUM(cov_v3_status LIKE 'undeterminable%'),0) und3 FROM windows WHERE settled=1")[0]
    lines += ["", f"Windows settled in period: {w['n']} | adequately observed v3 {w['obs3']} (coverage undeterminable {w['und3']}) | v2 {w['obs2']} | strict v1 {w['obs']} | "
                  f"eligible v3 {w['el3']} / v2 {w['el2']} / strict {w['el']} | skipped (no opening ref) {w['miss']}",
              f"Progress toward {C.PAPER_TARGET_WINDOWS} adequately observed windows (current rule cov-v3-healthy-fresh-nogap, adopted 2026-11-02 21:34 Berlin): "
              f"{allw['obs3']} observed, {allw['el3']} eligible, {allw['und3']} coverage undeterminable (not counted); "
              f"cov-v2: {allw['obs2']} observed / {allw['el2']} eligible; strict cov-v1: {allw['obs']} / {allw['el']} (all time)"]
    try:
        from . import versions
        lines.append("All-time forward counters by run epoch (never pooled as strategy performance):")
        for e in versions.counters(db):
            lines.append(f"  {e['epoch']}: windows {e['windows_settled']} | observed v3 {e['adequately_observed_v3']} (undeterminable {e['v3_undeterminable']}) / v2 {e['adequately_observed_v2']} / strict {e['adequately_observed']} | eligible v3 {e['eligible_v3']} / v2 {e['eligible_v2']} / strict {e['eligible']} | "
                         f"fills {e['fills']} | settled positions {e['positions_settled']} ({e['wins']} won) | realized ${e['realized_pnl']:+.2f}")
    except Exception as ex: lines.append(f"  (epoch counters unavailable: {type(ex).__name__})")
    dec = q("SELECT play, action, COUNT(*) n FROM decisions WHERE ts_ms>=? AND ts_ms<? AND action IN ('enter','skip') GROUP BY play, action", am, bm)
    if dec: lines.append("Decisions: " + ", ".join(f"{r['play']}/{r['action']}={r['n']}" for r in dec))
    top = q("SELECT reason, COUNT(*) n FROM decisions WHERE ts_ms>=? AND ts_ms<? AND action='reject' GROUP BY reason ORDER BY n DESC LIMIT 5", am, bm)
    if top: lines.append("Top reject reasons: " + "; ".join(f"{r['reason']} ({r['n']})" for r in top))
    # account
    lines += ["", f"Account: cash ${rec['cash']:.2f} | reserved ${rec['reserved']:.2f} | open positions at cost ${rec['open_cost']:.2f} | "
              f"book equity ${rec['book_equity']:.2f} (start ${rec['start']:.2f}, realized all-time ${rec['realized']:+.2f})",
              "Reconciliation: " + ("OK" if not rec["problems"] else "FAULT " + "; ".join(rec["problems"]))]
    halts = q("SELECT k, v FROM risk_state")
    lines.append("Halts: " + (", ".join(f"{r['k']}={r['v']}" for r in halts) if halts else "none"))
    # discrepancy vs frozen backtest expectations
    exp_path = os.path.join(C.ROOT, "backtest", "results", "frozen_expectations.json")
    if os.path.exists(exp_path):
        exp = json.load(open(exp_path))
        lines.append(""); lines.append("Paper vs backtest (D = |paper-bt| / max(|bt|, floor); flag D>0.20; needs >=30 paper entries):")
        lines.append("All-time strategy metrics grouped by executor. Denominator: ALL finalized windows in that epoch (not only coverage-qualified windows); every trade remains included. Qualified windows reported separately. Backtest is an unvalidated print proxy.")
        for x in strategy_stats(db, 0, generated_ms):
            play = x['play']; e = exp.get("plays", {}).get(play)
            if not e: continue
            nwin = x['completed_windows']; n = x['orders']; k = x['settled']; pnl = x['net_pnl']
            paper = {"entries_per_window": n / nwin if nwin else None, "fill_rate": x['orders_with_fills'] / n if n else None,
                     "pnl_per_window": pnl / nwin if nwin else None, "pnl_per_entry": pnl / k if k else None}
            parts = []
            for metric, sc in DISCREPANCY_SCALES.items():
                if metric in e:
                    dd = discrepancy(paper[metric], e[metric], sc)
                    if dd is not None:
                        flag = "FLAG" if dd > .2 and n >= 30 else ("n<30" if n < 30 else "ok")
                        parts.append(f"{metric} paper {paper[metric]:.4f} vs bt {e[metric]:.4f} D={dd:.2f} {flag}")
            lines.append(f"  {x['epoch']} / {play}: " + ("; ".join(parts) if parts else "no comparable metrics") + f" | windows {nwin}, qualified {x['qualified_windows']}")
    # feeds
    try:
        dd = _ro(C.DATA_DB)
        dd.execute("BEGIN")
        ev = dd.execute("SELECT feed, kind, COUNT(*) n FROM feed_events WHERE ts_ms>=? AND ts_ms<? GROUP BY feed, kind", (am, bm)).fetchall()
        lines.append(""); lines.append("Feed events: " + (", ".join(f"{r['feed']}:{r['kind']}={r['n']}" for r in ev) or "none"))
        lat = dd.execute("SELECT feed, SUM(n) n, p50_ms, p95_ms, max_ms FROM latency WHERE minute>=? AND minute<? GROUP BY feed", (am // 60000, bm // 60000)).fetchall()
        if lat:
            lines.append("Feed latency (source ts -> receive; per-minute p50/p95 summarised as median of minutes, max of max):")
            for r in lat:
                rows = dd.execute("SELECT p50_ms, p95_ms, max_ms FROM latency WHERE feed=? AND minute>=? AND minute<?", (r["feed"], am // 60000, bm // 60000)).fetchall()
                med = lambda xs: sorted(xs)[len(xs) // 2]
                lines.append(f"  {r['feed']}: n={r['n']} p50~{med([x[0] for x in rows]):.0f} ms p95~{med([x[1] for x in rows]):.0f} ms max {max(x[2] for x in rows):.0f} ms over {len(rows)} min")
        dd.close()
    except Exception as e:
        lines.append(f"feed stats unavailable: {e}")
    txt = "\n".join(lines)
    path = os.path.join(C.ROOT, "reports", f"{kind}-{a:%Y-%m-%d}.md")
    if write:
        os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w").write(txt + "\n")
    db.close()
    return txt, path
