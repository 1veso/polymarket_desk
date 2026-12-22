"""Read-only snapshot builder for the POLYMARKET DESK dashboard.

Presentation layer only. Opens desk.db and market_data.db with SQLite mode=ro URIs; never imports or starts the trading
service (btc5m.app / desk.py run), never writes trading state. Reuses the desk's own read functions (Ledger.reconcile,
versions.reconcile_full / counters, Guard.halts) so figures agree with `desk.py status` and Guard. All reads are bounded."""
import json, os, re, sqlite3, time, datetime
from btc5m import config as C
from btc5m import versions
from btc5m.presentation_stats import strategy_stats
from btc5m.ledger import Ledger, berlin_day_bounds, berlin_week_bounds
from btc5m.guard import Guard

EVENT_LIMIT = 160          # events sent to the browser
LIVE_BADGE_MS = dict(binance=5000, twap=30000, book=C.MAX_BOOK_AGE_MS)   # "LIVE MARKET DATA" badge: data actually flowing
DECISION_SCAN = 600        # newest decision rows scanned for the stream (bounded)

def ro(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2, isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA query_only=1")
    return c

def _book_top(dd, token):
    r = dd.execute("SELECT sec, src_ms, recv_ms, bids, asks FROM book_1s WHERE token=? ORDER BY sec DESC LIMIT 1", (token,)).fetchone()
    if not r: return None
    bids, asks = json.loads(r[3] or "[]"), json.loads(r[4] or "[]")
    bb = max((x[0] for x in bids), default=None); ba = min((x[0] for x in asks), default=None)
    return dict(bid=bb, ask=ba, sec=r[0], src_ms=r[1], recv_ms=r[2])

REASON_CATS = [
    (r"^edge .*<|fair value below|insufficient edge", "Insufficient net edge"),
    (r"reference|twap|chainlink", "Opening / Chainlink reference missing or stale"),
    (r"depth|no ask|no bid|would cross|book", "Book: depth / price unavailable"),
    (r"daily loss|weekly loss|allowance|max open|commit", "Risk allowance"),
    (r"too late|hands.off|final minute|window", "Outside play time window"),
    (r"move below|not within|no outcome priced", "Signal condition not met"),
    (r"brain unavailable", "Brain unavailable (insufficient data)"),
    (r"dropped by frozen backtest|play A", "Play A disabled (shadow decision)"),
    (r"stale|lag|feed", "Feed stale / lagging"),
]
def reason_cat(reason):
    s = (reason or "").lower()
    if "play a dropped" in s: return "Play A disabled (shadow decision)"
    for pat, name in REASON_CATS:
        if re.search(pat, s): return name
    return "Other: " + re.sub(r"[-+]?\d+(\.\d+)?", "#", reason or "")[:60]

def phase_of(elapsed):
    """Phase boundaries straight from btc5m/config.py (A_END, B_START.., HANDS_OFF)."""
    if elapsed < C.A_END: return "A"
    if C.B_START <= elapsed < C.B_END: return "B"
    if C.C_START <= elapsed < C.C_END: return "C"
    if elapsed >= C.HANDS_OFF: return "HANDS_OFF"
    return "between"

def proc_trading_count():
    n = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit(): continue
        try: cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
        except Exception: continue
        if any(x.endswith(b"btc5m-desk/desk.py") for x in cmd) and b"run" in cmd: n.append(int(pid))
    return n

def build(desk_db=None, data_db=None, heartbeat=None, pres_db=None, now_ms=None, check_procs=True):
    t0 = time.time()
    now_ms = now_ms or int(time.time() * 1000); now_s = now_ms / 1000
    desk_db = desk_db or C.DESK_DB; data_db = data_db or C.DATA_DB; heartbeat = heartbeat or C.HEARTBEAT
    out = dict(server_ms=now_ms, tz="Europe/Berlin", mode=C.MODE, errors=[])
    # ---- engine heartbeat
    hb = None
    try: hb = json.load(open(heartbeat))
    except Exception as e: out["errors"].append(f"heartbeat unreadable: {type(e).__name__}")
    pids = proc_trading_count() if check_procs else None
    hb_age = (now_ms - hb["ts_ms"]) if hb else None
    out["engine"] = dict(available=bool(hb and hb_age is not None and hb_age < 5000), heartbeat_ms=hb and hb["ts_ms"], heartbeat_age_ms=hb_age,
                         pid=hb and hb.get("pid"), started_ms=hb and hb.get("started_ms"), status=hb and hb.get("status"), reason=hb and hb.get("reason"),
                         epoch=hb and hb.get("epoch"), sim=hb and hb.get("sim"), params=hb and hb.get("params"),
                         feeds=hb and hb.get("feeds"), counters=hb and hb.get("counters"), halts=hb and hb.get("halts"),
                         bn_price=hb and hb.get("bn_price"), bn_age_ms=hb and hb.get("bn_age_ms"), twap_age_ms=hb and hb.get("twap_age_ms"),
                         clob_lag_ms=hb and hb.get("clob_lag_ms"), loop_lag_ms=hb and hb.get("loop_lag_ms"),
                         trading_processes=pids, trading_process_count=None if pids is None else len(pids))
    db = ro(desk_db); dd = ro(data_db)
    try:
        db.execute("BEGIN")       # one consistent WAL read snapshot of the ledger for this whole build
        dd.execute("BEGIN")
        L = Ledger(db)
        rec = versions.reconcile_full(db, data_db)
        cnt = versions.counters(db)
        eps = versions.epochs(db)
        cur_ep = eps[-1] if eps else None
        # v2 baseline: actual account book equity carried into the current epoch = start + realized of earlier epochs
        prior = sum(e["realized_pnl"] for e in cnt[:-1]) if len(cnt) > 1 else 0.0
        base = rec["start_balance"] + prior
        cur_c = cnt[-1] if cnt else {}
        cur_unrl = sum(p["unrealized_at_bid"] for p in rec["open_positions"] if cur_ep and p["market_start"] >= cur_ep["from_market"] and p["best_bid"] is not None)
        stale_marks = [p for p in rec["open_positions"] if p["best_bid"] is None or (p["book_sec"] and now_s - p["book_sec"] > 30)]
        out["account"] = dict(
            equity_marked_at_bid=rec["equity_marked_at_bid"], book_equity=rec["book_equity_cost_basis"], start_balance=rec["start_balance"],
            free_cash=rec["free_cash"], reserved_cash=rec["reserved_cash"], open_value_at_bid=rec["open_position_value_at_bid"],
            open_cost=rec["open_position_cost_incl_fees"], realized=rec["realized_pnl"], unrealized_at_bid=rec["unrealized_pnl_at_bid"],
            fees_total=rec["fees_paid_total"], identity_ok=rec["identity_ok"], problems=rec["problems"], marks_stale=len(stale_marks),
            current_epoch=dict(label=cur_ep and cur_ep["label"], from_market=cur_ep and cur_ep["from_market"], baseline=round(base, 6),
                               baseline_definition="start balance + realized P&L of earlier epochs (actual account book equity when this epoch began)",
                               realized=cur_c.get("realized_pnl"), unrealized_at_bid=round(cur_unrl, 4),
                               net=round((cur_c.get("realized_pnl") or 0) + cur_unrl, 4),
                               net_pct=round(((cur_c.get("realized_pnl") or 0) + cur_unrl) / base * 100, 3) if base else None),
            epochs=[dict(label=e["epoch"], from_market=e["from_market"], to_market=e["to_market"], realized=e["realized_pnl"], fees=e["fees_paid"],
                         wins=e["wins"], settled=e["positions_settled"], losses=e["positions_settled"] - e["wins"], positions=e["positions"],
                         orders=e["orders"], fills=e["fills"], windows_settled=e["windows_settled"],
                         observed_v1=e["adequately_observed"], observed_v2=e["adequately_observed_v2"], observed_v3=e.get("adequately_observed_v3"),
                         eligible_v3=e.get("eligible_v3"), v3_undeterminable=e.get("v3_undeterminable"), skipped_no_ref=e["skipped_no_ref"],
                         provisional=e["epoch"].startswith("exec-v1")) for e in cnt])
        out["account"]["strategies"] = strategy_stats(db, 0, now_ms)
        # scopes: today (Berlin)
        a, b = berlin_day_bounds(now_s); am, bm = int(a.timestamp() * 1000), int(b.timestamp() * 1000)
        wa, wb = berlin_week_bounds(now_s)
        r = db.execute("""SELECT COUNT(*), COALESCE(SUM(payout>cost+fees),0), COALESCE(SUM(payout-cost-fees),0), COALESCE(SUM(fees),0)
                          FROM positions WHERE settled=1 AND settle_ms>=? AND settle_ms<?""", (am, bm)).fetchone()
        out["account"]["today"] = dict(settled=r[0], wins=r[1], losses=r[0] - r[1], realized=round(r[2], 6), fees=round(r[3], 6))
        # ---- risk (Guard's own basis; no new calculations beyond limit + realized)
        g = Guard(db, L, None)
        day = L.realized_between(am, bm); week = L.realized_between(int(wa.timestamp() * 1000), int(wb.timestamp() * 1000))
        out["risk"] = dict(base_commit=C.BASE_COMMIT, max_open_commit=C.MAX_OPEN_COMMIT, open_commitment=round(L.open_commitment(), 6),
                           reserved=rec["reserved_cash"], daily_loss_limit=C.DAILY_LOSS, weekly_loss_limit=C.WEEKLY_LOSS,
                           realized_today=round(day, 6), realized_week=round(week, 6),
                           daily_remaining=round(C.DAILY_LOSS + day, 6), weekly_remaining=round(C.WEEKLY_LOSS + week, 6),
                           remaining_definition="limit + realized P&L in the Berlin day/week (Guard's realized basis; Guard also subtracts worst case of open + new positions per order)",
                           min_net_edge=C.MIN_NET_EDGE, halts=g.halts(now_s))
        # ---- current market
        cur = int(now_s) // C.WINDOW * C.WINDOW; el = now_s - cur
        m = dd.execute("SELECT start_ts, slug, question, up_token, down_token, end_ts, official_ptb FROM markets WHERE start_ts=?", (cur,)).fetchone()
        w = db.execute("SELECT ref_twap, ref_status, binance_open FROM windows WHERE market_start=?", (cur,)).fetchone()
        mk = dict(start_s=cur, end_s=cur + C.WINDOW, elapsed_s=round(el, 3), remaining_s=round(C.WINDOW - el, 3), discovered=bool(m),
                  phase=phase_of(el), phases=dict(A=[0, C.A_END], B=[C.B_START, C.B_END], C=[C.C_START, C.C_END], HANDS_OFF=[C.HANDS_OFF, C.WINDOW]),
                  enabled_plays=sorted(C.ENABLED_PLAYS), ptb=w and w[0], ptb_status=w and w[1], binance_open=w and w[2])
        if m:
            mk.update(slug=m[1], question=m[2], url=f"https://polymarket.com/event/{m[1]}", official_ptb=m[6])
            mk["up"] = _book_top(dd, m[3]); mk["down"] = _book_top(dd, m[4])
        tw = dd.execute("SELECT ts_ms, value, recv_ms FROM cl_twap ORDER BY ts_ms DESC LIMIT 1").fetchone()
        mk["twap"] = dict(value=tw[1], src_ms=tw[0], recv_ms=tw[2], source="Polymarket RTDS · Chainlink BTC/USD", method="TWAP-60 (60 s time-weighted average)") if tw else None
        bn = dd.execute("SELECT sec, close, last_src_ms, last_recv_ms FROM binance_1s ORDER BY sec DESC LIMIT 1").fetchone()
        mk["binance_bar"] = dict(close=bn[1], src_ms=bn[2], recv_ms=bn[3]) if bn else None
        latest = {}
        for row in db.execute("""SELECT id, ts_ms, play, elapsed, action, reason, inputs FROM decisions WHERE market_start=? ORDER BY id DESC LIMIT 200""", (cur,)):
            if row[2] not in latest: latest[row[2]] = row
        plays = {}
        for p in ("A", "B", "C"):
            rng = mk["phases"][p]; row = latest.get(p); inp = {}
            try: inp = json.loads(row[6]) if row and row[6] else {}
            except Exception: pass
            if p not in C.ENABLED_PLAYS: st = "disabled"
            elif el >= C.HANDS_OFF: st = "hands_off"
            elif el < rng[0]: st = "waiting"
            elif el >= rng[1]: st = "entered" if row and row[4] == "enter" else "outside_window"
            elif row and row[4] == "enter": st = "entered"
            elif row and row[4] == "reject": st = "rejected"
            else: st = "evaluating"
            plays[p] = dict(state=st, window=rng, last_action=row and row[4], last_reason=row and row[5], last_ms=row and row[1],
                            p=inp.get("p"), edge=inp.get("edge_at_limit", inp.get("edge")), side=None if not row else (row[5].split()[1] if row[4] == "enter" and len(row[5].split()) > 1 else None))
        mk["plays"] = plays
        out["market"] = mk
        # ---- open orders / positions
        orders = []
        for o in db.execute("""SELECT id, play, market_start, outcome, kind, price, shares, filled, status, created_ms, cancel_eff_ms, reserved, reason
                               FROM orders WHERE status NOT IN ('filled','cancelled','expired','rejected') ORDER BY id DESC LIMIT 20"""):
            fees = db.execute("SELECT COALESCE(SUM(fee),0), COALESCE(SUM(price*shares),0) FROM fills WHERE order_id=?", (o[0],)).fetchone()
            orders.append(dict(id=o[0], play=o[1], market_start=o[2], outcome=o[3], kind=o[4], price=o[5], shares=o[6], filled=o[7], status=o[8],
                               created_ms=o[9], reserved=o[11], fees=fees[0], fill_cost=fees[1], reason=o[12]))
        out["open_orders"] = orders
        out["open_positions"] = [dict(p, end_s=p["market_start"] + C.WINDOW) for p in rec["open_positions"]]
        # ---- rejection breakdown (persisted decision rows; polling cannot inflate)
        scopes = dict(epoch=int((cur_ep["from_market"] if cur_ep else 0)) * 1000, today=am, all=0)
        rej = {}
        for k, since in scopes.items():
            agg = {}
            ph = ",".join("?" * len(C.ENABLED_PLAYS))
            for reason, n in db.execute(f"SELECT reason, COUNT(*) FROM decisions WHERE action='reject' AND ts_ms>=? AND play IN ({ph}) GROUP BY reason", (since, *sorted(C.ENABLED_PLAYS))):
                cat = reason_cat(reason); agg[cat] = agg.get(cat, 0) + n
            rej[k] = sorted(([c, n] for c, n in agg.items()), key=lambda x: -x[1])
            rej[k + "_shadowA"] = db.execute("SELECT COUNT(*) FROM decisions WHERE action='reject' AND ts_ms>=? AND play='A'", (since,)).fetchone()[0]
        out["rejections"] = dict(scopes=rej, definition="rejected evaluations of the enabled plays (B, C) recorded in the desk's decisions log — persisted rows, so refreshing or polling never changes a count; disabled play A shadow evaluations are counted separately")
        # ---- events
        out["events"] = events(db, dd, now_ms)
        # ---- components
        ev = out["events"]
        def last_of(kinds): return next((e for e in ev if e["kind"] in kinds), None)
        d_last = db.execute("SELECT id, ts_ms, market_start, play, action, reason, inputs FROM decisions WHERE play IN ('B','C') ORDER BY id DESC LIMIT 1").fetchone()
        inp = {}
        try: inp = json.loads(d_last[6]) if d_last and d_last[6] else {}
        except Exception: pass
        n_today = db.execute("SELECT COUNT(*) FROM decisions WHERE ts_ms>=?", (am,)).fetchone()[0]
        n_mk = dd.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
        n_orders = db.execute("SELECT COUNT(*), COALESCE(SUM(status='filled'),0), COALESCE(SUM(status IN ('cancelled','expired')),0) FROM orders").fetchone()
        n_fills = db.execute("SELECT COUNT(*) FROM fills").fetchone()[0]; n_set = db.execute("SELECT COUNT(*) FROM positions WHERE settled=1").fetchone()[0]
        g_last = db.execute("SELECT ts_ms, play, action, reason FROM decisions WHERE action IN ('reject','enter') AND play IN ('B','C') ORDER BY id DESC LIMIT 1").fetchone()
        out["components"] = dict(
            watcher=dict(markets_discovered=n_mk, current_discovered=bool(m), feeds=hb and hb.get("feeds"), trades=hb and hb.get("counters", {}).get("trades"),
                         twap_points=hb and hb.get("counters", {}).get("twap_points")),
            brain=dict(last_ms=d_last and d_last[1], play=d_last and d_last[3], action=d_last and d_last[4], reason=d_last and d_last[5],
                       market_start=d_last and d_last[2], p=inp.get("p"), edge=inp.get("edge_at_limit"), sigma=inp.get("sigma"), evaluations_today=n_today),
            guard=dict(last_ms=g_last and g_last[0], play=g_last and g_last[1], verdict=None if not g_last else ("approved" if g_last[2] == "enter" else "rejected"),
                       reason=g_last and g_last[3], open_commitment=out["risk"]["open_commitment"], daily_remaining=out["risk"]["daily_remaining"],
                       halts=out["risk"]["halts"]),
            executor=dict(working=len(orders), orders=n_orders[0], filled_orders=n_orders[1], cancelled_or_expired=n_orders[2], fills=n_fills, settlements=n_set,
                          last=last_of({"order", "fill", "cancel", "settle"})))
        # ---- trial progress
        tot = db.execute("SELECT COUNT(*), COALESCE(SUM(settled),0) FROM windows").fetchone()
        out["trial"] = dict(target=C.PAPER_TARGET_WINDOWS, windows_recorded=tot[0], windows_settled=tot[1],
                            coverage_rule="cov-v3-healthy-fresh-nogap (adopted 2026-11-02 21:34 Berlin)",
                            observed_v3=sum((e.get("adequately_observed_v3") or 0) for e in cnt), eligible_v3=sum((e.get("eligible_v3") or 0) for e in cnt),
                            undeterminable_v3=sum((e.get("v3_undeterminable") or 0) for e in cnt),
                            observed_v2=sum(e["adequately_observed_v2"] for e in cnt), observed_v1=sum(e["adequately_observed"] for e in cnt),
                            fingerprint=cur_ep and cur_ep["fingerprint"], params=C.PARAMS_VERSION, strategy=C.STRATEGY_VERSION)
        # ---- freshness
        bk = [x for x in (mk.get("up"), mk.get("down")) if x]
        hb_bn = (hb.get("bn_age_ms") + hb_age) if (hb and hb.get("bn_age_ms") is not None and out["engine"]["available"]) else None
        out["freshness"] = dict(binance_age_ms=hb_bn if hb_bn is not None else ((now_ms - bn[3]) if bn else None),
                                binance_age_source="engine last-trade age" if hb_bn is not None else "last stored 1 s bar",
                                binance_src_age_ms=(now_ms - bn[2]) if bn else None,
                                twap_age_ms=(now_ms - tw[2]) if tw else None,
                                book_age_ms=(now_ms - max(x["recv_ms"] for x in bk)) if bk else None,
                                limits=dict(binance_ms=C.MAX_BINANCE_AGE_MS, twap_ms=30000, book_ms=C.MAX_BOOK_AGE_MS))
        f = out["freshness"]
        out["live_market_data"] = bool(out["engine"]["available"] and f["binance_age_ms"] is not None and f["binance_age_ms"] <= LIVE_BADGE_MS["binance"]
                                       and f["twap_age_ms"] is not None and f["twap_age_ms"] <= LIVE_BADGE_MS["twap"] and f["book_age_ms"] is not None and f["book_age_ms"] <= LIVE_BADGE_MS["book"])
        f["live_badge_limits_ms"] = LIVE_BADGE_MS
    finally:
        try: db.execute("COMMIT")
        except Exception: pass
        try: dd.execute("COMMIT")
        except Exception: pass
        db.close(); dd.close()
    out["equity"] = equity_series(desk_db, pres_db)
    out["build_ms"] = round((time.time() - t0) * 1000, 1)
    return out

def _fmt_side(o): return o or ""

def events(db, dd, now_ms):
    ev = []
    since = now_ms - 36 * 3600 * 1000
    # decisions: enters / skips / cancels individually; rejects grouped by consecutive identical (play, market, reason)
    rows = db.execute("""SELECT id, ts_ms, market_start, play, action, reason FROM decisions WHERE ts_ms>=? ORDER BY id DESC LIMIT ?""", (since, DECISION_SCAN)).fetchall()
    rows.reverse(); groups = {}
    for r in rows:
        if r[4] == "reject":
            key = (r[3], r[2], "shadow" if r[3] not in C.ENABLED_PLAYS else (reason_cat(r[5]) if r[5] and r[5].startswith("edge ") else r[5]))
            grp = groups.get(key)
            if grp:
                grp["count"] += 1; grp["ts_ms"] = r[1]; grp["message"] = r[5] if r[3] in C.ENABLED_PLAYS else grp["message"]; continue
            grp = groups[key] = dict(id=f"rej-{r[0]}", _key=key, ts_ms=r[1], first_ms=r[1], kind="reject", comp="Guard" if any(x in (r[5] or "") for x in ("allowance", "risk")) else "Brain",
                       play=r[3], market_start=r[2], message=r[5], category=reason_cat(r[5]), count=1)
            if r[3] not in C.ENABLED_PLAYS:
                grp.update(kind="shadow", message="play A disabled — shadow evaluations only, no orders")
            ev.append(grp)
        else:
            ev.append(dict(id=f"dec-{r[0]}", ts_ms=r[1], kind="signal" if r[4] == "enter" else r[4], comp="Brain", play=r[3], market_start=r[2],
                           message=("signal accepted by Guard: " if r[4] == "enter" else "") + (r[5] or ""), count=1))
    for e in ev: e.pop("_key", None)
    for o in db.execute("""SELECT id, play, market_start, outcome, kind, price, shares, filled, status, created_ms, cancel_eff_ms, reason
                           FROM orders WHERE created_ms>=? ORDER BY id DESC LIMIT 60""", (since,)):
        ev.append(dict(id=f"ord-{o[0]}", ts_ms=o[9], kind="order", comp="Executor", play=o[1], market_start=o[2], side=o[3],
                       message=f"paper {o[4]} order #{o[0]} buy {o[3]} {o[6]:g} sh @ ≤{o[5]:.2f}", value=None, count=1))
        if o[8] in ("cancelled", "expired") and o[10]:
            ev.append(dict(id=f"ordx-{o[0]}", ts_ms=o[10], kind="cancel", comp="Executor", play=o[1], market_start=o[2], side=o[3],
                           message=f"order #{o[0]} {o[8]} · filled {o[7]:g}/{o[6]:g} sh" + (f" · {o[11].split('|')[-1].strip()}" if o[11] and "|" in o[11] else ""), count=1))
    for f in db.execute("""SELECT f.id, f.order_id, f.play, f.market_start, f.outcome, f.price, f.shares, f.fee, f.liquidity, f.sim_ms, o.shares, o.filled
                           FROM fills f LEFT JOIN orders o ON o.id=f.order_id WHERE f.sim_ms>=? ORDER BY f.id DESC LIMIT 60""", (since,)):
        partial = f[10] is not None and f[11] is not None and f[11] + 1e-9 < f[10]
        ev.append(dict(id=f"fill-{f[0]}", ts_ms=f[9], kind="fill", comp="Executor", play=f[2], market_start=f[3], side=f[4], partial=partial,
                       message=f"PAPER FILL {f[6]:g} sh {f[4]} @ {f[5]:.2f} (order #{f[1]}, {f[8] or ''}) fee ${f[7]:.4f}", value=-(f[5] * f[6] + f[7]), count=1))
    for p in db.execute("""SELECT market_start, outcome, play, shares, cost, fees, payout, settle_ms FROM positions WHERE settled=1 AND settle_ms>=?
                           ORDER BY settle_ms DESC LIMIT 40""", (since,)):
        pnl = p[6] - p[4] - p[5]
        ev.append(dict(id=f"set-{p[0]}-{p[2]}-{p[1]}", ts_ms=p[7], kind="settle", comp="Executor", play=p[2], market_start=p[0], side=p[1],
                       message=f"SETTLED {p[2]} {p[1]} {p[3]:g} sh · payout ${p[6]:.2f} · realized {'+' if pnl >= 0 else '-'}${abs(pnl):.2f}", value=round(pnl, 4), count=1))
    for s in db.execute("SELECT market_start, outcome, price_to_beat, final_price, settled_ms FROM settlements WHERE settled_ms>=? ORDER BY market_start DESC LIMIT 40", (since,)):
        ev.append(dict(id=f"res-{s[0]}", ts_ms=s[4], kind="resolution", comp="Watcher", market_start=s[0], side=s[1],
                       message=f"official resolution {s[1]} (price to beat {s[2]:.2f} → final {s[3]:.2f})", count=1))
    for w in db.execute("SELECT market_start, ref_status, ref_twap FROM windows WHERE market_start>=? AND ref_status IN ('ok','missing') ORDER BY market_start DESC LIMIT 40", (since // 1000,)):
        ev.append(dict(id=f"ref-{w[0]}", ts_ms=w[0] * 1000 + 1, kind="reference" if w[1] == "ok" else "fault", comp="Watcher", market_start=w[0],
                       message=(f"opening reference captured: Chainlink TWAP-60 {w[2]:.2f}" if w[1] == "ok" else "opening reference MISSING → window skipped"), count=1))
    for (st, disc) in dd.execute("SELECT start_ts, discovered_ms FROM markets WHERE discovered_ms>=? ORDER BY start_ts DESC LIMIT 40", (since,)):
        ev.append(dict(id=f"mkt-{st}", ts_ms=disc, kind="market", comp="Watcher", market_start=st,
                       message=f"new market observed {datetime.datetime.fromtimestamp(st, C.TZ):%H:%M}–{datetime.datetime.fromtimestamp(st + C.WINDOW, C.TZ):%H:%M} Berlin", count=1))
    for i in db.execute("SELECT id, cls, opened_ms, closed_ms, first_detail, last_detail FROM incidents WHERE opened_ms>=? OR closed_ms>=? ORDER BY id DESC LIMIT 30", (since, since)):
        ev.append(dict(id=f"inc-{i[0]}-open", ts_ms=i[2], kind="fault", comp="Desk", message=f"FAULT [{i[1]}] {i[4] or ''}"[:200], count=1))
        if i[3]: ev.append(dict(id=f"inc-{i[0]}-close", ts_ms=i[3], kind="recovered", comp="Desk", message=f"RECOVERED [{i[1]}] {i[5] or ''}"[:200], count=1))
    for (ts, feed, kind, detail) in dd.execute("""SELECT ts_ms, feed, kind, detail FROM feed_events WHERE ts_ms>=? AND kind IN ('disconnected','connected')
                                                 AND feed IN ('binance','rtds','clob') ORDER BY ts_ms DESC LIMIT 60""", (since,)):
        ev.append(dict(id=f"feed-{feed}-{ts}-{kind}", ts_ms=ts, kind="feed_down" if kind == "disconnected" else "feed_up", comp="Watcher",
                       message=f"{feed} feed {kind}" + (f": {detail[:80]}" if kind == "disconnected" and detail else ""), count=1))
    ev = [e for e in ev if e.get("ts_ms")]
    ev.sort(key=lambda e: (e["ts_ms"], e["id"]), reverse=True)
    # group repeated feed reconnect flaps into one row with a count
    out = []
    for e in ev:
        if out and e["kind"] in ("feed_down", "feed_up") and out[-1]["kind"] in ("feed_down", "feed_up", "feed_flap") and out[-1]["message"].split(" feed ")[0] == e["message"].split(" feed ")[0] \
                and out[-1].get("first_ms", out[-1]["ts_ms"]) - e["ts_ms"] < 120000:
            o = out[-1]; o["count"] += 1; o["first_ms"] = e["ts_ms"]
            if o["kind"] != "feed_flap": o["kind"] = "feed_flap"; o["message"] = o["message"].split(" feed ")[0] + " feed reconnecting"
            continue
        out.append(e)
    return out[:EVENT_LIMIT]

def equity_series(desk_db, pres_db):
    """(1) presentation snapshots recorded by this dashboard (marked-at-bid equity), (2) ledger book equity after each journal entry
    (cash + reserved + open cost basis; recorded ledger history, not marked to market)."""
    out = dict(snapshots=[], ledger=[])
    if pres_db and os.path.exists(pres_db):
        p = ro(pres_db)
        try:
            rows = p.execute("SELECT ts_ms, equity_bid, book_equity, epoch FROM equity_snapshots ORDER BY ts_ms DESC LIMIT 4000").fetchall()
            out["snapshots"] = [[r[0], r[1], r[2], r[3]] for r in reversed(rows)]
            out["snapshot_interval_s"] = 15
        finally: p.close()
    db = ro(desk_db)
    try:
        start = db.execute("SELECT v FROM account WHERE k='start_balance'").fetchone()[0]
        real = 0.0; pts = []
        init = db.execute("SELECT ts_ms FROM journal WHERE kind='init' ORDER BY id LIMIT 1").fetchone()
        if init: pts.append([init[0], start])
        for ts, pnl in db.execute("SELECT settle_ms, payout-cost-fees FROM positions WHERE settled=1 ORDER BY settle_ms"):
            real += pnl; pts.append([ts, round(start + real, 6)])
        out["ledger"] = pts[-2000:]
    finally: db.close()
    return out
