"""SYNTHETIC test fixtures. Not market data. Never used by the service, backtest, or reports."""
import time
from btc5m import config as C

START = 1_800_000_000 // 300 * 300   # synthetic window start (future timestamp, never a real recorded window)
UP, DOWN = "SYNTH_UP_TOKEN", "SYNTH_DOWN_TOKEN"

def market(start=START, **over):
    m = dict(start_ts=start, slug=f"synthetic-{start}", event_id="E", market_id="M", condition_id="0xSYNTH", question="synthetic",
             up_token=UP + str(start), down_token=DOWN + str(start), end_ts=start + 300, tick=0.01, min_size=5.0,
             fee_rate=0.07, fee_exp=1, taker_only=1, gamma_fee_rate=0.07, gamma_fee_exp=1, base_fee_bps=1000, fees_enabled=1,
             crypto_cfg="btc-5m-twap-60", twap_lookback=60, resolution_source="synthetic", description="", fee_fetched_ms=None)
    m.update(over); return m

def feed_state(desk, m, ts_ms, bn=100000.0, K=100000.0, up_book=None, down_book=None, history_s=900, flat=True):
    """Fill the in-memory state with fresh synthetic data."""
    from btc5m.watcher import Book
    s = desk.s; sec = ts_ms // 1000
    for i, t in enumerate(range(sec - history_s, sec + 1)):
        s.bn_closes[t] = bn + (0 if flat else ((-1) ** i) * 2.0)
    s.bn_price, s.bn_src_ms, s.bn_recv_ms = bn, ts_ms, ts_ms
    s.twap[m["start_ts"] * 1000] = K; s.twap_recv_ms = ts_ms
    m["fee_fetched_ms"] = ts_ms
    if not s.clob_continuous_since: s.clob_continuous_since = 1   # CLOB feed connected without gap since long before
    s.markets[m["start_ts"]] = m
    for tok, bk in ((m["up_token"], up_book), (m["down_token"], down_book)):
        b = Book(tok)
        bids, asks = bk or ([(0.46, 100)], [(0.52, 100)])
        b.snapshot([{"price": p, "size": q} for p, q in bids], [{"price": p, "size": q} for p, q in asks], ts_ms, ts_ms)
        s.books[tok] = b
    desk.ex.process(ts_ms)
