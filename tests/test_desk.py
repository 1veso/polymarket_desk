import json, math, datetime, pytest
from btc5m import config as C
from btc5m.brain import fee_total, p_up
from btc5m.ledger import AccountingError
from fixtures import market, feed_state, START

T0 = START * 1000

def trade(tok, price, size, side, ts, h="0xh"):
    return dict(token=tok, condition_id="0xSYNTH", price=price, size=size, side=side, fee_rate_bps="1000", src_ms=ts, recv_ms=ts, tx_hash=h)

# ---------------- fees
def test_fee_formula_matches_docs_table():
    assert fee_total(100, 0.50, 0.07) == 1.75
    assert abs(fee_total(100, 0.25, 0.07) - 1.3125) < 1e-9     # docs table shows 1.31 (display rounding)
    assert fee_total(100, 0.01, 0.07) == 0.0693

@pytest.mark.parametrize("over,needle", [
    (dict(fee_exp=2), "exponent"), (dict(fee_rate=None), "fee rate invalid"), (dict(fee_rate="0.07"), "fee rate invalid"),
    (dict(gamma_fee_rate=0.05), "disagreement"), (dict(crypto_cfg="btc-5m-spot"), "resolution config"), (dict(twap_lookback=30), "lookback"),
    (dict(tick=None), "tick")])
def test_wrong_fee_or_market_params_rejected(desk, over, needle):
    m = market(**over); feed_state(desk, m, T0 + 5000)
    for k, v in over.items(): m[k] = v
    assert needle in desk.guard.market_ok(m, T0 + 5000)
    desk.plays.step(m, 100000.0, T0 + 5000)
    assert desk.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0

def test_stale_fee_params_rejected(desk):
    m = market(); feed_state(desk, m, T0 + 5000); m["fee_fetched_ms"] = T0 - 10 * 60_000
    assert "stale" in desk.guard.market_ok(m, T0 + 5000)

# ---------------- taker partial fill
def test_taker_partial_fill_and_release(desk):
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 3), (0.60, 100)]))
    oid = desk.ex.submit("B", m, "Up", "taker", 0.50, 15, ts, "B", "test")
    desk.ex.process(ts + C.ORDER_LATENCY_MS)
    o = desk.db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert o["filled"] == 3 and o["status"] == "expired" and o["reserved"] == 0
    f = desk.db.execute("SELECT * FROM fills").fetchall(); assert len(f) == 1 and f[0]["liquidity"] == "taker"
    assert abs(f[0]["fee"] - fee_total(3, 0.50, 0.07)) < 1e-12
    r = desk.L.reconcile(); assert not r["problems"]
    assert abs(r["cash"] - (1000 - 1.5 - f[0]["fee"])) < 1e-9

def test_taker_respects_own_consumed_depth(desk):
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 10)]))
    a = desk.ex.submit("B", m, "Up", "taker", 0.50, 8, ts, "B", "t"); desk.ex.process(ts + 300)
    b = desk.ex.submit("C", m, "Up", "taker", 0.50, 8, ts + 400, "C", "t"); desk.ex.process(ts + 800)
    fb = desk.db.execute("SELECT filled FROM orders WHERE id=?", (b,)).fetchone()[0]
    assert fb == 2  # only 10 displayed, 8 already consumed by us

# ---------------- play A single-leg fill + cancel latency
def test_play_a_single_leg_then_cancel_with_latency(desk):
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts)
    desk.plays.step(m, 100000.0, ts)
    os_ = desk.db.execute("SELECT * FROM orders WHERE play='A' ORDER BY outcome").fetchall()
    assert [o["outcome"] for o in os_] == ["Down", "Up"] and all(o["shares"] == 10 for o in os_)
    assert abs(sum(o["price"] * o["shares"] for o in os_) - 9.5) < 1e-9 and sum(o["reserved"] for o in os_) <= 10
    desk.ex.process(ts + 300)            # live; queue ahead = displayed bid at our price (0 here)
    up = next(o for o in os_ if o["outcome"] == "Up"); dn = next(o for o in os_ if o["outcome"] == "Down")
    desk.ex.on_trade(trade(m["up_token"], 0.47, 4, "SELL", ts + 1000, "0x1")); desk.ex.process(ts + 1000)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (up["id"],)).fetchone()[0] == 4
    desk.plays.step(m, 100000.0, ts + 1100)  # cancels the Down leg (request)
    assert desk.db.execute("SELECT status FROM orders WHERE id=?", (dn["id"],)).fetchone()[0] == "cancel_pending"
    # trade during cancel latency still fills the Down leg
    desk.ex.on_trade(trade(m["down_token"], 0.47, 50, "SELL", ts + 1200, "0x2")); desk.ex.process(ts + 1250)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (dn["id"],)).fetchone()[0] == 10
    # after cancel effective no more fills
    desk.ex.process(ts + 1100 + C.CANCEL_LATENCY_MS + 10)
    assert not desk.L.reconcile()["problems"]

def test_play_a_post_only_queue_and_buy_side_ignored(desk):
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts, up_book=([(0.47, 30)], [(0.52, 100)]))
    desk.plays.step(m, 100000.0, ts); desk.ex.process(ts + 300)
    up = desk.db.execute("SELECT * FROM orders WHERE outcome='Up'").fetchone()
    assert up["queue_ahead"] == 30
    desk.ex.on_trade(trade(m["up_token"], 0.47, 25, "BUY", ts + 900, "0xb")); desk.ex.process(ts + 900)   # BUY: ignored
    desk.ex.on_trade(trade(m["up_token"], 0.47, 25, "SELL", ts + 1000, "0xc")); desk.ex.process(ts + 1000)  # queue 30->5
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (up["id"],)).fetchone()[0] == 0
    desk.ex.on_trade(trade(m["up_token"], 0.47, 8, "SELL", ts + 1100, "0xd")); desk.ex.process(ts + 1100)   # 5 ahead, 3 to us
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (up["id"],)).fetchone()[0] == 3

def test_play_a_reprice_on_20_dollar_move(desk):
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts); desk.plays.step(m, 100000.0, ts); desk.ex.process(ts + 300)
    desk.s.bn_price = 100025.0; desk.s.bn_recv_ms = desk.s.bn_src_ms = ts + 1000
    desk.plays.step(m, 100000.0, ts + 1000)
    assert desk.db.execute("SELECT COUNT(*) FROM orders WHERE status='cancel_pending'").fetchone()[0] == 2
    desk.ex.process(ts + 1400)
    feed_state(desk, m, ts + 1500, bn=100002.0)   # price back near reference, fair values ok again
    desk.plays.step(m, 100000.0, ts + 1500)
    assert {r[0] for r in desk.db.execute("SELECT pair_id FROM orders")} == {"A0", "A1"}

# ---------------- duplicates
def test_duplicate_trade_event_fills_once(desk):
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts); desk.plays.step(m, 100000.0, ts); desk.ex.process(ts + 300)
    t = trade(m["up_token"], 0.46, 100, "SELL", ts + 1000, "0xdup")
    desk.ex.on_trade(t); desk.ex.on_trade(dict(t)); desk.ex.process(ts + 1000)
    assert desk.db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 1
    assert not desk.L.reconcile()["problems"]

def test_watcher_dedupes_ws_trades(desk):
    ev = {"event_type": "last_trade_price", "asset_id": "X", "market": "0x", "price": "0.5", "size": "3", "side": "SELL",
          "timestamp": "123", "transaction_hash": "0xabc"}
    desk.w._clob_event(dict(ev), 1); desk.w._clob_event(dict(ev), 2)
    assert len(desk.w.q_trades) == 1 and desk.s.counters["trade_dups"] == 1

def test_no_duplicate_entry_per_play(desk):
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, bn=100000.0, up_book=([(0.6, 50)], [(0.62, 100)]))
    for t in range(ts // 1000 - 20, ts // 1000 + 1): desk.s.bn_closes[t] = 100100.0   # synthetic +$100 move
    desk.s.bn_price = 100100.0
    desk.windows[m["start_ts"]] = dict(binance_open=100000.0, ref_status="ok", ref_twap=100000.0)
    desk.plays.play_b(m, 100000.0, desk.brain.evaluate(m["start_ts"], 100000.0, ts / 1000), 70, ts)
    desk.plays.play_b(m, 100000.0, desk.brain.evaluate(m["start_ts"], 100000.0, ts / 1000), 71, ts + 1000)
    assert desk.db.execute("SELECT COUNT(*) FROM orders WHERE play='B'").fetchone()[0] == 1

# ---------------- missing reference
def test_missing_reference_skips_window(desk):
    m = market(); ts = T0 + 31_000
    feed_state(desk, m, ts); desk.s.twap.pop(m["start_ts"] * 1000)
    assert desk.window(m, ts) is None
    desk.plays.step(m, None, ts)
    assert desk.windows[m["start_ts"]]["ref_status"] == "missing"
    assert desk.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert "reference" in desk.guard.check_new("B", m, [], ts, None)

# ---------------- risk
def legs(m, cost):
    return [dict(outcome="Up", token=m["up_token"], price=0.5, shares=10, reserve=cost, worst_loss=cost)]

def test_per_opportunity_and_open_commitment_caps(desk, monkeypatch):
    m = market(); ts = T0 + 70_000; feed_state(desk, m, ts)
    assert "per-opportunity" in desk.guard.check_new("B", m, legs(m, 10.5), ts, 1.0)
    monkeypatch.setattr(C, "DAILY_LOSS", 1000); monkeypatch.setattr(C, "WEEKLY_LOSS", 1000)
    for i in range(10):
        mm = market(START + 300 * (i + 1)); feed_state(desk, mm, ts)
        assert desk.ex.submit("B", mm, "Up", "taker", 0.5, 18, ts, "B", "x")
    assert "open commitment" in desk.guard.check_new("B", m, legs(m, 8), ts, 1.0)

def test_daily_worst_case_and_halts_persist(desk, make_desk):
    m = market(); ts = T0 + 70_000; feed_state(desk, m, ts)
    for i in range(3):   # 3 x $10 open -> worst case $30 -> a 4th entry would breach the -$30 daily allowance
        mm = market(START + 300 * (i + 1)); feed_state(desk, mm, ts)
        desk.ex.submit("B", mm, "Up", "taker", 0.5, 18, ts, "B", "x")
    assert "daily loss" in desk.guard.check_new("B", m, legs(m, 5), ts, 1.0)

def test_loss_halts_daily_reset_weekly_manual(desk, make_desk):
    m = market(); ts = T0 + 70_000; feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 1000)]))
    import time as _t
    now = int(_t.time() * 1000)
    for i in range(4):
        mm = market(START + 300 * (i + 1)); feed_state(desk, mm, ts, up_book=([(0.48, 50)], [(0.50, 1000)]))
        oid = desk.ex.submit("B", mm, "Up", "taker", 0.5, 19, ts, "B", "x"); desk.ex.process(ts + 300)
        desk.L.settle_market(mm["start_ts"], "Down", 1, 0, now)
    assert desk.guard.check_loss_limits()
    h = desk.guard.halts(); assert any("daily" in x for x in h)
    d2 = make_desk()
    assert any("daily" in x for x in d2.guard.halts())                     # persists across restart
    tomorrow = _t.time() + 86400 * 1.0
    assert not any("daily" in x for x in d2.guard.halts(tomorrow))         # resets next Berlin day
    d2.guard.set("weekly_halt", "test")
    assert any("weekly" in x for x in make_desk().guard.halts(tomorrow + 86400 * 10))  # weekly needs manual resume

def test_averaging_down_forbidden(desk):
    m = market(); ts = T0 + 70_000; feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 1000)]))
    desk.ex.submit("B", m, "Up", "taker", 0.5, 10, ts, "B", "x"); desk.ex.process(ts + 300)
    l = [dict(outcome="Up", token=m["up_token"], price=0.40, shares=10, reserve=4.5, worst_loss=4.5)]
    assert "averaging down" in desk.guard.check_new("C", m, l, ts + 400, 1.0)

def test_reservation_cannot_exceed_cash(desk):
    with pytest.raises(AccountingError):
        desk.L.create_order(dict(play="B", market_start=1, token="t", outcome="Up", kind="taker", price=0.5, shares=1,
                                 pair_id="B", fee_rate=0.07, fee_exp=1, reserve=5000, live_ms=0), 0)

# ---------------- settlement
def test_double_settlement_is_noop(desk):
    m = market(); ts = T0 + 70_000; feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 1000)]))
    desk.ex.submit("B", m, "Up", "taker", 0.5, 10, ts, "B", "x"); desk.ex.process(ts + 300)
    res = dict(outcome="Up", ptb=1.0, final=2.0)
    desk.on_resolution(m["start_ts"], res, ts + 400_000)
    cash = desk.L.cash()
    desk.on_resolution(m["start_ts"], res, ts + 500_000)
    assert desk.L.settle_market(m["start_ts"], "Down", 1, 0, ts) is None
    assert desk.L.cash() == cash and desk.db.execute("SELECT COUNT(*) FROM settlements").fetchone()[0] == 1
    r = desk.L.reconcile(); assert not r["problems"] and r["open_cost"] == 0
    assert abs(r["realized"] - (10 - 5 - fee_total(10, 0.5, 0.07))) < 1e-9

def test_settlement_refuses_with_working_orders(desk):
    m = market(); ts = T0 + 5_000; feed_state(desk, m, ts); desk.plays.step(m, 100000.0, ts)
    with pytest.raises(AccountingError): desk.L.settle_market(m["start_ts"], "Up", 1, 2, ts)

# ---------------- restart recovery
def test_restart_recovery_cancels_stale_orders_and_keeps_ledger(desk, make_desk):
    m = market(); ts = T0 + 5_000; feed_state(desk, m, ts); desk.plays.step(m, 100000.0, ts); desk.ex.process(ts + 300)
    assert desk.L.reserved() > 0
    d2 = make_desk()            # simulated crash + restart (wall clock is far past the synthetic window)
    n = d2.recover()
    assert n == 2 and d2.L.reserved() == 0 and d2.L.cash() == 1000 and not d2.L.reconcile()["problems"]

def test_accounting_fault_halts(desk):
    desk.db.execute("UPDATE account SET v=v-1 WHERE k='cash'")
    assert desk.L.reconcile()["problems"]
    desk.recover()
    assert any("ACCOUNTING" in h for h in desk.guard.halts())

# ---------------- brain
def test_brain_symmetry_and_monotonic():
    assert abs(p_up(100, 100, 2, 0, 300) - 0.5) < 1e-12
    assert p_up(110, 100, 2, 100, 300) > p_up(105, 100, 2, 100, 300) > 0.5
    assert p_up(110, 100, 2, 290, 300, known_sum=110 * 50, known_n=50) > p_up(110, 100, 2, 100, 300)

def test_live_stub_refuses():
    from btc5m.executor import LiveExecutorStub
    with pytest.raises(PermissionError): LiveExecutorStub().place()


def test_dropped_play_is_shadow_only(desk, monkeypatch):
    """A play dropped by the frozen backtest rule must never create an order."""
    from btc5m import config as C
    monkeypatch.setattr(C, "ENABLED_PLAYS", {"B", "C"})
    m = market()
    why = desk.guard.check_new("A", m, [dict(outcome="Up", token=m["up_token"], price=0.47, shares=10, reserve=4.7, worst_loss=4.7)], (START + 10) * 1000, 100000.0)
    assert why and "dropped by frozen backtest" in why


def test_telegram_chat_discovery_only_accepts_a_chat_that_messaged_the_bot(tmp_path, monkeypatch):
    """Notifier must never invent a recipient: only a single private chat whose user messaged the bot is accepted."""
    from btc5m import notifier
    def fake(updates):
        class R:
            def json(self): return {"ok": True, "result": updates}
        return lambda *a, **k: R()
    envp = tmp_path / ".env"; envp.write_text("TELEGRAM_BOT_TOKEN=x\n")
    monkeypatch.setattr(notifier.requests, "get", fake([]))
    assert notifier.discover_chat("x", str(envp))[0] is None
    grp = {"message": {"chat": {"id": -5, "type": "group"}, "from": {"id": 7, "is_bot": False}}}
    monkeypatch.setattr(notifier.requests, "get", fake([grp]))
    assert notifier.discover_chat("x", str(envp))[0] is None
    two = [{"message": {"chat": {"id": i, "type": "private"}, "from": {"id": i, "is_bot": False}}} for i in (1, 2)]
    monkeypatch.setattr(notifier.requests, "get", fake(two))
    assert notifier.discover_chat("x", str(envp))[0] is None
    monkeypatch.setattr(notifier.requests, "get", fake(two[:1] + [grp]))
    assert notifier.discover_chat("x", str(envp))[0] == "1"
    import stat, os
    assert "TELEGRAM_CHAT_ID=1" in envp.read_text() and stat.S_IMODE(os.stat(envp).st_mode) == 0o600


# ---------------- exec-v2 regression tests (fill-simulator repair 2026-11-02, docs/REPAIR_REPORT.md)
INC_LIVE = 1793640314920      # recorded live time of order 3 (A Up 10 @ 0.47)

def _incident_order(desk, queue=734.0):
    """Reproduce order 3 of the live ledger: resting A Up 10 @ 0.47, live, 734 shares displayed ahead at 0.47."""
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts, up_book=([(0.47, queue)], [(0.52, 3503.06)]))
    oid = desk.ex.submit("A", m, "Up", "resting", 0.47, 10, ts, "A0", "pair bid"); desk.ex.process(ts + 300)
    o = desk.db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert o["status"] == "live" and o["queue_ahead"] == queue
    return m, ts, oid

def test_regression_incident_0p01_print_cannot_fill_10_behind_734(desk):
    m, ts, oid = _incident_order(desk)
    # the only SELL print on the token after we were live: 0.01 sh @ 0.42 (tx 0x029e7f54f8...)
    desk.ex.on_trade(trade(m["up_token"], 0.42, 0.01, "SELL", ts + 4567, "0x029e7f54f8")); desk.ex.process(ts + 4600)
    o = desk.db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert o["filled"] == 0, "v1 filled all 10 shares here; exec-v2 must not"
    assert abs(o["queue_ahead"] - 733.99) < 1e-9
    assert desk.db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0

def test_trade_through_fills_at_most_the_print_size_after_queue(desk):
    m, ts, oid = _incident_order(desk, queue=5.0)
    desk.ex.on_trade(trade(m["up_token"], 0.42, 7.0, "SELL", ts + 1000, "0xa")); desk.ex.process(ts + 1000)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (oid,)).fetchone()[0] == 2   # 5 queue, 2 to us (partial)
    desk.ex.on_trade(trade(m["up_token"], 0.40, 100.0, "SELL", ts + 1100, "0xb")); desk.ex.process(ts + 1100)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (oid,)).fetchone()[0] == 10
    assert not desk.L.reconcile()["problems"]

def test_one_print_is_not_consumed_twice_across_our_orders(desk):
    m = market(); ts = T0 + 5_000
    feed_state(desk, m, ts, up_book=([(0.46, 0)], [(0.52, 100)]))
    a = desk.ex.submit("A", m, "Up", "resting", 0.47, 10, ts, "A0", "t")
    b = desk.ex.submit("A", m, "Up", "resting", 0.47, 10, ts, "A1", "t"); desk.ex.process(ts + 300)
    desk.ex.on_trade(trade(m["up_token"], 0.45, 12.0, "SELL", ts + 1000, "0xs")); desk.ex.process(ts + 1000)
    tot = desk.db.execute("SELECT SUM(filled) FROM orders WHERE id IN (?,?)", (a, b)).fetchone()[0]
    assert tot == 12

def test_stale_or_pre_gap_prints_are_not_fill_evidence(desk):
    m, ts, oid = _incident_order(desk, queue=0.0)
    t = trade(m["up_token"], 0.47, 50, "SELL", ts + 1000, "0xold"); t["recv_ms"] = t["src_ms"] + C.MAX_PRINT_AGE_MS + 1
    desk.ex.on_trade(t); desk.ex.process(ts + 1000)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (oid,)).fetchone()[0] == 0
    desk.s.clob_continuous_since = ts + 2000          # reconnect: prints from before the reconnect are replays
    desk.ex.on_trade(trade(m["up_token"], 0.47, 50, "SELL", ts + 1500, "0xreplay")); desk.ex.process(ts + 2100)
    assert desk.db.execute("SELECT filled FROM orders WHERE id=?", (oid,)).fetchone()[0] == 0

def test_clob_gap_cancels_resting_orders(desk):
    m, ts, oid = _incident_order(desk, queue=0.0)
    desk.ex.on_clob_gap(ts + 1000)
    assert desk.db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "cancel_pending"

def test_taker_no_lookahead_liquidity_must_exist_at_arrival(desk):
    """B/C path: an ask level that appears only AFTER the arrival time (v1 incident: order 5) must not be filled."""
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.70, 100)]))
    oid = desk.ex.submit("B", m, "Up", "taker", 0.68, 14.33, ts, "B", "t")
    b = desk.s.books[m["up_token"]]
    b.apply("SELL", 0.68, 535.62, ts + 500, ts + 502)          # level arrives 202 ms after live_ms (ts+300)
    desk.ex.process(ts + 502)
    o = desk.db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert o["filled"] == 0 and o["status"] == "expired" and o["reserved"] == 0

def test_taker_liquidity_present_at_arrival_and_after_fills(desk):
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.68, 100)]))
    oid = desk.ex.submit("B", m, "Up", "taker", 0.68, 14.33, ts, "B", "t")
    b = desk.s.books[m["up_token"]]; b.apply("SELL", 0.68, 6.0, ts + 400, ts + 402)   # some of it taken after arrival
    desk.ex.process(ts + 402)
    o = desk.db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert o["filled"] == 6.0 and o["status"] == "expired"       # min(pre 100, now 6) -> partial
    ev = json.loads(desk.db.execute("SELECT evidence FROM fills").fetchone()[0])
    assert ev["model"] == "taker_walk_v2" and ev["sim_version"] == C.SIM_VERSION

def test_taker_consumed_depth_survives_restart(desk, make_desk):
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 10)]))
    desk.ex.submit("B", m, "Up", "taker", 0.50, 8, ts, "B", "t"); desk.ex.process(ts + 300)
    d2 = make_desk(); feed_state(d2, m, ts + 400, up_book=([(0.48, 50)], [(0.50, 10)]))
    b = d2.ex.submit("C", m, "Up", "taker", 0.50, 8, ts + 400, "C", "t"); d2.ex.process(ts + 800)
    assert d2.db.execute("SELECT filled FROM orders WHERE id=?", (b,)).fetchone()[0] == 2

def test_play_a_hard_disabled_even_if_frozen_rule_enables_it():
    import importlib, btc5m.config as CC
    assert "A" in CC.HARD_DISABLED_PLAYS and "A" not in (CC._enabled_plays() - CC.HARD_DISABLED_PLAYS)

# ---------------- versioned forward evaluation
def test_epochs_registered_and_counters_kept_separate(desk, make_desk, monkeypatch):
    from btc5m import versions
    eps = versions.epochs(desk.db)
    assert eps[0]["label"] == "exec-v1-provisional" and eps[0]["to_market"] == versions.V1_END
    assert eps[-1]["label"] == C.SIM_VERSION and eps[-1]["to_market"] is None
    n = len(eps); make_desk(); assert len(versions.epochs(desk.db)) == n          # same fingerprint -> no new epoch
    monkeypatch.setattr(C, "SIM_VERSION", "exec-v3-test"); make_desk()
    eps2 = versions.epochs(desk.db); assert eps2[-1]["label"] == "exec-v3-test" and eps2[-2]["to_market"] == eps2[-1]["from_market"]
    for st in (versions.V1_END - 300, eps2[1]["from_market"]):
        desk.db.execute("INSERT INTO windows(market_start,settled,observed,eligible,ref_status) VALUES(?,1,1,1,'ok')", (st,))
    c = versions.counters(desk.db)
    assert c[0]["windows_settled"] == 1 and c[1]["windows_settled"] == 1 and sum(x["windows_settled"] for x in c) == 2
    assert eps2[1]["from_market"] == versions.V1_END    # no unattributed gap after v1

def test_full_reconciliation_identity(desk):
    from btc5m import versions
    m = market(); ts = T0 + 70_000
    feed_state(desk, m, ts, up_book=([(0.48, 50)], [(0.50, 3), (0.60, 100)]))
    desk.ex.submit("B", m, "Up", "taker", 0.50, 3, ts, "B", "t"); desk.ex.process(ts + 300)
    r = versions.reconcile_full(desk.db, desk.ddb_path if hasattr(desk, "ddb_path") else C.DATA_DB)
    assert r["identity_ok"] and abs(r["free_cash"] + r["reserved_cash"] + r["open_position_cost_incl_fees"] - r["start_balance"] - r["realized_pnl"]) < 1e-6
    p = r["open_positions"][0]; assert abs(p["cost_basis_incl_fees"] - (1.5 + fee_total(3, 0.50, 0.07))) < 1e-9


# ---------------- feed robustness (2026-11-02 disconnect diagnosis) ----------------
class _FakeWS:
    def __init__(self): self.sent = []
    async def send(self, m): self.sent.append(json.loads(m))

def _drift(desk, tok, since_ms):
    b = desk.s.books[tok]; b.mismatch = 5; b.mismatch_since = since_ms

def test_bbo_drift_resubscribes_one_token_then_full_resync(desk):
    import asyncio
    from btc5m.watcher import Watcher
    m = market(); ts = START * 1000 + 30_000; feed_state(desk, m, ts)
    w = Watcher(desk.s, desk.ddb); w.subscribed = {m["up_token"], m["down_token"]}; w.resub = {}
    ws = _FakeWS(); _drift(desk, m["up_token"], ts)
    asyncio.run(w._check_drift(ws, ts + 2000)); assert ws.sent == []          # <=3s: tolerated
    asyncio.run(w._check_drift(ws, ts + 3500))
    assert [x["operation"] for x in ws.sent] == ["unsubscribe", "subscribe"] and ws.sent[1]["assets_ids"] == [m["up_token"]]
    assert not desk.s.books[m["up_token"]].synced and desk.s.counters["clob_resub"] == 1
    assert desk.guard.data_ok([m["up_token"]], ts) == "book not synced"   # no entries until fresh snapshot
    with pytest.raises(RuntimeError, match="no snapshot 10s"):
        asyncio.run(w._check_drift(ws, ts + 14000))

def test_drift_again_after_resubscribe_forces_reconnect(desk):
    import asyncio
    from btc5m.watcher import Watcher
    m = market(); ts = START * 1000 + 30_000; feed_state(desk, m, ts)
    w = Watcher(desk.s, desk.ddb); w.subscribed = {m["up_token"]}; w.resub = {m["up_token"]: ts - 20_000}
    _drift(desk, m["up_token"], ts)
    with pytest.raises(RuntimeError, match="persisted after resubscribe"):
        asyncio.run(w._check_drift(_FakeWS(), ts + 3500))

def test_unsubscribed_stale_book_cannot_trigger_resync_loop(desk):
    """Regression for the 18:00-18:01 Berlin loop: a book for a token no longer subscribed kept its mismatch flag."""
    import asyncio
    from btc5m.watcher import Watcher
    m = market(); ts = START * 1000 + 30_000; feed_state(desk, m, ts)
    w = Watcher(desk.s, desk.ddb); w.subscribed = {m["down_token"]}; w.resub = {}
    _drift(desk, m["up_token"], ts - 600_000)
    ws = _FakeWS(); asyncio.run(w._check_drift(ws, ts)); assert ws.sent == []

def test_clob_backlog_and_loop_lag_block_new_entries(desk):
    m = market(); ts = START * 1000 + 30_000; feed_state(desk, m, ts)
    toks = [m["up_token"], m["down_token"]]
    assert desk.guard.data_ok(toks, ts) is None
    desk.s.clob_lag_ms, desk.s.clob_lag_at = 34_000, ts - 100           # the 19:33 Berlin backlog
    assert "clob feed lagging" in desk.guard.data_ok(toks, ts)
    desk.s.clob_lag_ms = 80; desk.s.loop_lag_ms = 2500
    assert "event loop lagging" in desk.guard.data_ok(toks, ts)
    desk.s.loop_lag_ms = 0; desk.s.clob_continuous_since = 0
    assert desk.guard.data_ok(toks, ts) == "clob feed disconnected"

def test_disconnect_flags_window_quality_and_writer_persists(desk, tmp_path, monkeypatch):
    import asyncio, sqlite3
    from btc5m.watcher import Watcher
    from btc5m import db as D
    p = str(tmp_path / "md.db"); D.init_data(p).close(); monkeypatch.setattr(C, "DATA_DB", p)
    ts = START * 1000 + 42_000
    desk.s.set_feed("clob", "connected"); desk.s.feed_status["clob"] = ("connected", ts - 1000, "")
    desk.s.set_feed("clob", "disconnected", "ConnectionClosedError(1013 slow consumer)")
    st = (desk.s.feed_status["clob"][1] // 1000) // 300 * 300
    assert desk.s.wq[st]["clob_disconnect"] == 1
    w = Watcher(desk.s, desk.ddb)
    async def one():
        t = asyncio.create_task(w.writer()); await asyncio.sleep(1.3); t.cancel()
    asyncio.run(one())
    row = sqlite3.connect(p).execute("SELECT flags FROM window_quality WHERE start_ts=?", (st,)).fetchone()
    assert row and json.loads(row[0])["clob_disconnect"] == 1
    ev = sqlite3.connect(p).execute("SELECT kind FROM feed_events WHERE feed='clob'").fetchall()
    assert ("disconnected",) in ev


# ---------------- RTDS connected-but-silent repair (2026-11-02 20:41 incident)
def _rtds_frame(topic, pts):
    return json.dumps({"topic": topic, "type": "subscribe", "payload": {"data": [{"timestamp": t, "value": v} for t, v in pts]}})

def test_rtds_silence_measured_from_connection_start_not_only_last_point(desk):
    """20:42 fault: after a silent period every reconnect was dropped 0.1 s later because silence used only the last point."""
    from btc5m.watcher import Watcher
    w = Watcher(desk.s, desk.ddb); desk.s.twap_recv_ms = 1_000_000
    conn = 1_000_000 + 600_000                                    # reconnect 10 min after the last fresh point
    assert not w.rtds_silent(conn + 1_000, conn)                  # new connection gets its grace period
    assert w.rtds_silent(conn + w.RTDS_SILENT_MS + 1, conn)       # but a silent new connection is still dropped

def test_rtds_freshness_requires_new_recent_and_consistent_points(desk):
    from btc5m.watcher import Watcher
    w = Watcher(desk.s, desk.ddb); s = desk.s; s.twap.clear(); s.spot.clear(); s.twap_recv_ms = 0; s.spot_recv_ms = 0
    now = 2_000_000_000
    assert w.rtds_message(_rtds_frame("crypto_prices", [(now - 1000, 70000.0)]), now) == "spot"
    assert w.rtds_message(_rtds_frame("crypto_prices_twap_sixty", [(now - 2000, 70010.0), (now - 1000, 70012.0)]), now) == "twap"
    assert s.twap_recv_ms == now
    assert w.rtds_message(_rtds_frame("crypto_prices_twap_sixty", [(now - 1000, 70012.0)]), now + 5000) is None   # repeat
    assert s.twap_recv_ms == now
    assert w.rtds_message(_rtds_frame("crypto_prices_twap_sixty", [(now + 1000, 70013.0)]), now + 21000) is None  # 20 s old
    assert s.counters["twap_stale_snapshot"] == 1 and s.twap_recv_ms == now
    assert w.rtds_message(_rtds_frame("crypto_prices_twap_sixty", [(now + 6000, 75000.0)]), now + 7000) is None   # 7% off spot
    assert s.counters["twap_inconsistent"] == 1 and s.twap_recv_ms == now
    assert now + 6000 in s.twap                                   # point is kept as data, it just does not count as fresh

def test_rtds_silent_server_reconnects_with_bounded_backoff_then_recovers(desk, monkeypatch):
    import asyncio
    from btc5m import watcher as W
    w = W.Watcher(desk.s, desk.ddb); s = desk.s; s.twap.clear(); s.spot.clear(); s.twap_recv_ms = W.now_ms() - 600_000
    monkeypatch.setattr(W.Watcher, "RTDS_SILENT_MS", 300)
    stale = [(W.now_ms() - 600_000, 70000.0)]; state = {"conns": 0, "fresh": False}; sleeps = []
    class WS:
        async def __aenter__(self): state["conns"] += 1; return self
        async def __aexit__(self, *a): return False
        async def send(self, m): pass
        async def recv(self):
            await asyncio.sleep(0.02)
            if state["fresh"]:
                t = W.now_ms(); return _rtds_frame("crypto_prices_twap_sixty", [(t - 500, 70001.0 + t % 7)])
            return _rtds_frame("crypto_prices_twap_sixty", stale)          # connected but only the old snapshot
    monkeypatch.setattr(W.websockets, "connect", lambda *a, **k: WS())
    real_sleep = asyncio.sleep
    async def fake_sleep(d):
        if d >= 1: sleeps.append(d); d = 0
        await real_sleep(d)
    monkeypatch.setattr(W.asyncio, "sleep", fake_sleep)
    async def run():
        t = asyncio.ensure_future(w.rtds())
        while len(sleeps) < 7: await real_sleep(0.01)
        assert s.feed_status["rtds"][0] in ("disconnected", "subscribing")
        state["fresh"] = True
        for _ in range(300):
            await real_sleep(0.01)
            if s.feed_status["rtds"][0] == "connected": break
        t.cancel()
    asyncio.run(run())
    assert sleeps[:7] == [1, 2, 4, 8, 16, 30, 30]                 # bounded, no tight loop
    assert s.feed_status["rtds"][0] == "connected" and W.now_ms() - s.twap_recv_ms < 2000
    assert s.counters["rtds_silent_reconnects"] >= 7


# ---------- coverage rule v2 (user-adopted 2026-11-02) and incident alert dedupe
def test_coverage_v2_counts_quiet_seconds_but_not_stale_or_disconnected(desk):
    from btc5m import coverage
    a = START; b = a + 240
    for s in range(a, b, 4):   # a trade every 4 s: strict v1 = 25%, v2 (last bar <= 5 s old) = 100%
        desk.ddb.execute("INSERT INTO binance_1s(sec,open,high,low,close,n,last_src_ms,last_recv_ms) VALUES(?,1,1,1,1,1,?,?)", (s, s*1000, s*1000))
    assert abs(coverage.binance_cov_v2(desk.ddb, a, b) - 1.0) < 1e-9
    strict = desk.ddb.execute("SELECT COUNT(*) FROM binance_1s WHERE sec>=? AND sec<?", (a, b)).fetchone()[0] / 240
    assert abs(strict - 0.25) < 1e-9
    desk.ddb.execute("DELETE FROM binance_1s WHERE sec>=? AND sec<?", (a + 100, a + 140))   # 40 s with no bars
    v = coverage.binance_cov_v2(desk.ddb, a, b)
    assert abs(v - (240 - 38) / 240) < 1e-9   # last bar a+96 covers to a+101; a+102..a+139 uncovered
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", ((a + 200) * 1000, "binance", "disconnected", "x"))
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", ((a + 210) * 1000, "binance", "connected", "x"))
    assert coverage.binance_cov_v2(desk.ddb, a, b) < v - 9 / 240   # disconnected seconds never count

def test_one_alert_per_fault_and_one_per_recovery_across_supervisor_and_service(desk, tmp_path):
    import json, os
    from btc5m import incidents, notifier
    fd = os.path.join(str(tmp_path / "run"), "faults"); os.makedirs(fd, exist_ok=True)
    for i, k in enumerate(("heartbeat_kill", "service_exit", "service_exit")):   # supervisor: kill + crash loop records
        json.dump({"kind": k, "ts": 1800000000 + i, "detail": "synthetic"}, open(os.path.join(fd, f"{i}.json"), "w"))
    notifier.flush_faults(desk.db, str(tmp_path / "run"))
    incidents.open_incident(desk.db, "service", "service restarted after an UNCLEAN stop", "synthetic")   # service-side report
    faults = desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='fault'").fetchone()[0]
    assert faults == 1
    t = 1800000100.0; tr = incidents.Tracker(desk.db)
    tr.observe("service", False, "", "ok", t); tr.observe("service", False, "", "ok", t + 30)
    assert desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='recovery'").fetchone()[0] == 0   # not yet healthy 60 s
    tr.observe("service", False, "", "ok", t + 61); tr.observe("service", False, "", "ok", t + 120)
    incidents.close_incidents(desk.db, "service")                  # repeated closes are no-ops
    assert desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='recovery'").fetchone()[0] == 1
    assert desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='fault'").fetchone()[0] == 1

def test_feed_incident_debounced_and_halt_incident_survives_restart_without_clearing(desk, make_desk):
    from btc5m import incidents
    tr = incidents.Tracker(desk.db); t = 1800000000.0
    for dt in range(0, 50, 5): tr.observe("feed", True, "feed stale", "x", t + dt)        # < 60 s: brief blip, no alert
    tr.observe("feed", False, "", "fresh", t + 51)
    assert desk.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0
    for dt in range(100, 300, 5): tr.observe("feed", True, "feed stale", "x", t + dt)     # sustained: exactly one alert
    for dt in range(300, 500, 5): tr.observe("feed", False, "", "fresh", t + dt)
    assert [r[0] for r in desk.db.execute("SELECT kind FROM outbox ORDER BY id")] == ["fault", "recovery"]
    desk.guard.set("manual_halt", "synthetic"); desk.incident_tick(1800000600000)
    d2 = make_desk(); d2.incident_tick(1800000601000); d2.incident_tick(1800000602000)   # restart while halted: no re-alert
    assert desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='fault'").fetchone()[0] == 2
    assert d2.guard.get("manual_halt") == "synthetic"                                  # recovery logic never clears a halt
    d2.guard.clear("manual_halt"); d2.incident_tick(1800000603000); d2.incident_tick(1800000604000)
    assert desk.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='recovery'").fetchone()[0] == 2


# ---------------- cov-v3-healthy-fresh-nogap (user decision 2026-11-02 21:34 Berlin) ----------------
def _v3_env(desk, a, b, conn_at=None, flowing_at=None, twap=True):
    conn_at = (a - 60) * 1000 if conn_at is None else conn_at
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", (conn_at, "binance", "connected", "x"))
    if flowing_at is not False:
        desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", (flowing_at or conn_at + 300, "binance", "data_flowing", "x"))
    if twap:
        for t in range(a - 60, b + 5, 5):    # fresh Chainlink TWAP point every 5 s (receipt lag 1 s)
            desk.ddb.execute("INSERT INTO cl_twap VALUES(?,?,?,?)", ((t - 1) * 1000, 1.0, "{}", t * 1000))

def _v3_bars(desk, secs, agg0=1000, lag=200, src_off=500):
    agg = agg0
    for s in secs:
        desk.ddb.execute("""INSERT INTO binance_1s(sec,open,high,low,close,n,last_src_ms,last_recv_ms,first_agg,last_agg,max_lag_ms)
                            VALUES(?,1,1,1,1,1,?,?,?,?,?)""", (s, s * 1000 + src_off, s * 1000 + src_off + lag, agg, agg, lag)); agg += 1

def test_v3_open_socket_without_data_is_not_covered(desk):
    from btc5m import coverage
    a = START; b = a + 240
    _v3_env(desk, a, b, flowing_at=False)                 # socket opened, nothing ever received
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    assert r["status"] == "ok" and r["covered"] == 0
    _v3_bars(desk, range(a + 100, b))                       # data starts at a+100: healthy only from then on
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    assert r["covered"] <= 140 and r["covered"] >= 135

def test_v3_old_price_beyond_freshness_limit_is_not_covered(desk):
    from btc5m import coverage, config as C
    a = START; b = a + 240
    assert C.MAX_BINANCE_AGE_MS == 2000
    _v3_env(desk, a, b)
    _v3_bars(desk, [a - 1] + list(range(a, a + 10)))      # trades until a+9 (src a+9.5 s), then a quiet but connected socket
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    # second s counts while (s+1)*1000 - (a+9)*1000-500 <= 2000 -> s <= a+10
    assert r["covered"] == 11
    # a late-delivered old price (receipt now, source ts old) never counts: freshness is measured on the ORIGINAL timestamp
    desk.ddb.execute("""INSERT INTO binance_1s(sec,open,high,low,close,n,last_src_ms,last_recv_ms,first_agg,last_agg,max_lag_ms)
                        VALUES(?,1,1,1,1,1,?,?,1011,1011,?)""", (a + 50, (a + 50) * 1000, (a + 58) * 1000, 8000))
    assert coverage.binance_cov_v3(desk.ddb, a, b)["covered"] == 11

def test_v3_reconnect_gap_is_not_covered(desk):
    from btc5m import coverage
    a = START; b = a + 240
    _v3_env(desk, a, b)
    _v3_bars(desk, range(a - 2, b))                         # a trade every second ...
    assert coverage.binance_cov_v3(desk.ddb, a, b)["covered"] == 240
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", ((a + 100) * 1000 + 100, "binance", "disconnected", "TimeoutError()"))
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", ((a + 110) * 1000, "binance", "connected", "x"))
    desk.ddb.execute("INSERT INTO feed_events VALUES(?,?,?,?)", ((a + 112) * 1000 + 700, "binance", "data_flowing", "x"))
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    assert r["covered"] <= 240 - 13                         # a+100..a+112 never count (down, then socket open without data)
    # an aggTrade-id discontinuity (missed trades) is gap evidence too
    desk.ddb.execute("UPDATE binance_1s SET first_agg=first_agg+5, last_agg=last_agg+5 WHERE sec>=?", (a + 200,))
    assert coverage.binance_cov_v3(desk.ddb, a, b)["covered"] < r["covered"]

def test_v3_missing_chainlink_reference_is_excluded(desk):
    from btc5m import coverage
    a = START; b = a + 240
    _v3_env(desk, a, b, twap=False)
    _v3_bars(desk, range(a - 2, b))
    assert coverage.binance_cov_v3(desk.ddb, a, b)["covered"] == 0           # no fresh TWAP-60 -> no second counts
    for t in range(a - 60, b + 5, 5): desk.ddb.execute("INSERT INTO cl_twap VALUES(?,?,?,?)", ((t - 1) * 1000, 1.0, "{}", t * 1000))
    assert coverage.binance_cov_v3(desk.ddb, a, b)["cov"] == 1.0
    cov, obs, el, why = desk.coverage_v3_row(a, None, "missing", 1.0, "")   # window without the opening reference
    assert cov == 1.0 and obs == 0 and el == 0 and "reference missing" in why

def test_v3_preserves_original_timestamps_and_fabricates_nothing(desk):
    from btc5m import coverage
    from btc5m.watcher import Watcher
    a = START; b = a + 240
    _v3_env(desk, a, b); _v3_bars(desk, range(a, b, 7))
    before = [tuple(r) for r in desk.ddb.execute("SELECT * FROM binance_1s ORDER BY sec")]
    coverage.binance_cov_v3(desk.ddb, a, b); desk.coverage_v3_row(a, 1.0, "ok", 1.0, "")
    assert [tuple(r) for r in desk.ddb.execute("SELECT * FROM binance_1s ORDER BY sec")] == before    # read-only: no bars added/relabelled
    # live bar building: quiet seconds produce no bars and the last price keeps its exchange timestamp
    w = desk.w; s = desk.s; s.bn_flowing = False
    w.on_agg_trade({"e": "aggTrade", "a": 5, "T": 1_800_000_000_100, "p": "100", "q": "1"}, 1_800_000_000_300, "h")
    w.on_agg_trade({"e": "aggTrade", "a": 6, "T": 1_800_000_000_900, "p": "101", "q": "1"}, 1_800_000_001_050, "h")
    w.on_agg_trade({"e": "aggTrade", "a": 7, "T": 1_800_000_009_000, "p": "102", "q": "1"}, 1_800_000_009_200, "h")  # 8 quiet seconds
    assert [b[0] for b in w.q_bars] == [1_800_000_000]                      # one closed bar; nothing for the quiet seconds
    assert w.q_bars[0][6] == 1_800_000_000_900 and w.q_bars[0][8:] == (5, 6, 200) or list(w.q_bars[0][8:]) == [5, 6, 200]
    assert s.bn_src_ms == 1_800_000_009_000                                  # original trade time, not receipt time
    assert [e[2] for e in s.events if e[1] == "binance"].count("data_flowing") == 1
    w.on_agg_trade({"e": "aggTrade", "a": 9, "T": 1_800_000_009_500, "p": "103", "q": "1"}, 1_800_000_009_600, "h")
    assert any(e[2] == "agg_gap" and e[3] == "7->9" for e in s.events)

def test_v3_without_saved_evidence_is_undeterminable_not_counted(desk):
    from btc5m import coverage
    a = START; b = a + 240
    for s in range(a - 2, b):   # legacy bars: no aggTrade ids / lag recorded
        desk.ddb.execute("INSERT INTO binance_1s(sec,open,high,low,close,n,last_src_ms,last_recv_ms) VALUES(?,1,1,1,1,1,?,?)", (s, s*1000, s*1000+100))
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    assert r["status"] == "undeterminable" and "connection-state" in r["reason"]    # no connect event saved before window
    _v3_env(desk, a, b)
    r = coverage.binance_cov_v3(desk.ddb, a, b)
    assert r["status"] == "undeterminable" and "aggTrade-id" in r["reason"]
    cov, obs, el, why = desk.coverage_v3_row(a, 1.0, "ok", 1.0, "")
    assert cov is None and obs is None and why.startswith("undeterminable")
