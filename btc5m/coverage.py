"""Adequately-observed coverage rules (reporting only; NOT used by execution or risk checks).

cov-v1-strict (original, 2026-11-02 and earlier): a second counts for Binance coverage only if a binance_1s bar exists for that
  exact second, i.e. at least one aggTrade printed in it. Quiet seconds with no trade count as missing even when the feed is healthy.
cov-v2-connected-age5s (adopted by the user 2026-11-02 21:10 Berlin): a second s counts as covered when the Binance feed is
  connected at s (no unresolved 'disconnected' feed_event) AND the most recent bar is at most 5 s old (a bar exists in
  [s-5, s]). Book coverage (both tokens' books in book_1s for that second) and the reference requirements are unchanged.
A window is adequately observed when the opening reference is 'ok', Binance cov >= 0.95 and book cov >= 0.95."""
import bisect
RULE_V1 = "cov-v1-strict"
RULE_V2 = "cov-v2-connected-age5s"
RULE_V2_ADOPTED = "2026-11-02T21:10+01:00"
MAX_BAR_AGE_S = 5
THRESH = 0.95

def disconnected_intervals(ddb, a, b):
    """[(from_s, to_s)] when the binance feed was disconnected (from feed_events), clipped to [a, b)."""
    ev = ddb.execute("SELECT ts_ms, kind FROM feed_events WHERE feed='binance' AND kind IN ('connected','disconnected') ORDER BY ts_ms").fetchall()
    out = []; down = None
    for ts, k in ev:
        if k == "disconnected" and down is None: down = ts / 1000
        elif k == "connected" and down is not None: out.append((down, ts / 1000)); down = None
    if down is not None: out.append((down, 1e12))
    return [(max(x, a), min(y, b)) for x, y in out if y > a and x < b]

def binance_cov_v2(ddb, a, b):
    secs = [r[0] for r in ddb.execute("SELECT sec FROM binance_1s WHERE sec>=? AND sec<? ORDER BY sec", (a - MAX_BAR_AGE_S, b))]
    gaps = disconnected_intervals(ddb, a, b); n = 0
    for s in range(a, b):
        i = bisect.bisect_right(secs, s) - 1
        if i < 0 or s - secs[i] > MAX_BAR_AGE_S: continue
        if any(x <= s < y for x, y in gaps): continue
        n += 1
    return n / (b - a)

# ---------------------------------------------------------------------------------------------------------------------
# cov-v3-healthy-fresh-nogap (user decision 2026-11-02 21:34 Berlin, "Choose A"). Reporting only; execution/risk untouched.
#
# A second s (interval [s, s+1)) counts as observed only when ALL hold, evaluated at the END of the second (t = (s+1)*1000):
#  (a) healthy subscription: s lies inside a Binance connection session (opened by a 'connected' feed_event, ended by the
#      next 'disconnected' or 'connected' event or, for a session ended by a restart, by its last received bar) AND fresh
#      data had already been received on that connection by s*1000 ('data_flowing' event, or for older sessions the
#      receipt time of the first bar received after connect whose receipt lag <= the freshness limit). An open socket is
#      never enough.
#  (b) freshness from the ORIGINAL timestamp: the latest bar received by t (on this connection) has
#      t - last_src_ms <= C.MAX_BINANCE_AGE_MS (the existing 2000 ms decision limit). last_src_ms is the exchange trade
#      time; it is never refreshed, relabelled or synthesised.
#  (c) no evidence of a gap spanning s: no disconnect/reconnect (session logic), no 'agg_gap' event, no aggTrade-id
#      discontinuity between consecutive bars of the session (first_agg != previous last_agg + 1 taints [prev.sec, sec]),
#      no stale bar (max_lag_ms > limit taints the bar's second until the next good bar), no silence-check trip (the
#      15 s recv timeout produces a 'disconnected' event, handled by the session logic).
#  (d) the required Chainlink reference is present: a fresh TWAP-60 point (receipt lag <= 15 s) was received within the
#      30 s guard window before t.
# A window's v3 coverage is determinable only when the saved evidence supports every criterion: a 'connected' event
# before the window and aggTrade-id + receipt-lag evidence on every bar used. Otherwise status 'undeterminable: <reason>'
# and the window is NOT counted (observed_v3 = NULL). Window adequately observed (v3) = opening reference 'ok' AND
# binance_cov_v3 >= 0.95 AND book cov >= 0.95 (book rule unchanged).
RULE_V3 = "cov-v3-healthy-fresh-nogap"
RULE_V3_ADOPTED = "2026-11-02T21:34+01:00"
TWAP_FRESH_LAG_MS = 15_000      # = Watcher.RTDS_MAX_SRC_AGE_MS
TWAP_MAX_AGE_MS = 30_000        # = guard / compute_status TWAP staleness limit

def _sessions(ddb, upto_ms, max_age_ms):
    ev = ddb.execute("""SELECT ts_ms, kind FROM feed_events WHERE feed='binance' AND kind IN ('connected','disconnected','data_flowing')
                        AND ts_ms<=? ORDER BY ts_ms, rowid""", (upto_ms,)).fetchall()
    out = []; cur = None
    for ts, k in ev:
        if k == "connected":
            if cur is not None: cur["end"] = ts; cur["end_kind"] = "restart"; out.append(cur)
            cur = dict(start=ts, flowing=None, end=None, end_kind=None)
        elif k == "disconnected" and cur is not None:
            cur["end"] = ts; cur["end_kind"] = "disconnect"; out.append(cur); cur = None
        elif k == "data_flowing" and cur is not None and cur["flowing"] is None:
            cur["flowing"] = ts
    if cur is not None: out.append(cur)
    for x in out:
        hi = x["end"] if x["end"] is not None else 10 ** 15
        if x["flowing"] is None:     # older sessions: first bar received on this connection with a fresh receipt
            r = ddb.execute("""SELECT last_recv_ms FROM binance_1s WHERE last_recv_ms>? AND last_recv_ms<? AND last_recv_ms-last_src_ms<=?
                               ORDER BY sec LIMIT 1""", (x["start"], hi, max_age_ms)).fetchone()
            x["flowing"] = r[0] if r else None
        if x["end_kind"] == "restart":   # process ended at an unknown time: trust it only up to its last received bar
            r = ddb.execute("SELECT MAX(last_recv_ms) FROM binance_1s WHERE last_recv_ms>? AND last_recv_ms<?", (x["start"], hi)).fetchone()
            x["end"] = r[0] if r and r[0] else x["start"]
    return out

def binance_cov_v3(ddb, a, b, max_age_ms=None):
    """Returns dict(cov, covered, n, status, reason). status 'ok' or 'undeterminable'. Read-only: never writes bars."""
    from . import config as C
    max_age_ms = C.MAX_BINANCE_AGE_MS if max_age_ms is None else max_age_ms
    n = b - a
    sess = [x for x in _sessions(ddb, b * 1000, max_age_ms) if (x["end"] is None or x["end"] > a * 1000)]
    first_conn = ddb.execute("SELECT MIN(ts_ms) FROM feed_events WHERE feed='binance' AND kind='connected'").fetchone()[0]
    if first_conn is None or first_conn > a * 1000:
        return dict(cov=None, covered=None, n=n, status="undeterminable", reason="no saved Binance connection-state evidence before the window")
    look = max_age_ms // 1000 + 2
    sess = [x for x in sess if x["start"] < b * 1000]
    s0 = min((x["start"] for x in sess), default=b * 1000)   # only bars received on the sessions overlapping the window
    p = ddb.execute("SELECT MAX(sec) FROM binance_1s WHERE sec<? AND last_recv_ms>?", (a - look, s0)).fetchone()[0]
    lo = p if p is not None else a - look          # one earlier bar of the session for the id-continuity check
    bars = ddb.execute("""SELECT sec, last_src_ms, last_recv_ms, first_agg, last_agg, max_lag_ms FROM binance_1s
                          WHERE sec>=? AND sec<? AND last_recv_ms>? ORDER BY sec""", (lo, b + 1, s0)).fetchall()
    bars = [tuple(r) for r in bars]
    if any(r[3] is None or r[4] is None or r[5] is None for r in bars):
        return dict(cov=None, covered=None, n=n, status="undeterminable",
                    reason="bars lack aggTrade-id / receipt-lag evidence (recorded before cov-v3 instrumentation), so ID gaps and stale messages cannot be ruled out")
    # (c) tainted seconds
    taint = set()
    for i, r in enumerate(bars):
        if i and r[3] != bars[i - 1][4] + 1: taint.update(range(bars[i - 1][0], r[0] + 1))
        if r[5] > max_age_ms:
            nxt = bars[i + 1][0] if i + 1 < len(bars) else b
            taint.update(range(r[0], nxt))
    for (ts,) in ddb.execute("SELECT ts_ms FROM feed_events WHERE feed='binance' AND kind='agg_gap' AND ts_ms>=? AND ts_ms<?", ((a - look) * 1000, (b + look) * 1000)):
        taint.update(range(ts // 1000 - look, ts // 1000 + 1))
    # (d) Chainlink TWAP receipts
    tw = [r[0] for r in ddb.execute("""SELECT recv_ms FROM cl_twap WHERE recv_ms>=? AND recv_ms<=? AND recv_ms-ts_ms<=? ORDER BY recv_ms""",
                                    (a * 1000 - TWAP_MAX_AGE_MS, b * 1000 + 1000, TWAP_FRESH_LAG_MS))]
    covered = 0; secs = [r[0] for r in bars]
    for s in range(a, b):
        t0, t = s * 1000, (s + 1) * 1000
        if s in taint: continue
        ss = next((x for x in sess if x["start"] <= t0 and (x["end"] is None or x["end"] >= t)), None)
        if ss is None or ss["flowing"] is None or ss["flowing"] > t0: continue            # (a)
        last = None; j = bisect.bisect_right(secs, s) - 1
        while j >= 0 and secs[j] >= s - look:
            r = bars[j]
            if r[2] <= t and r[2] > ss["start"]: last = r; break
            j -= 1
        if last is None or t - last[1] > max_age_ms: continue                              # (b) original source ts
        i = bisect.bisect_right(tw, t) - 1
        if i < 0 or t - tw[i] > TWAP_MAX_AGE_MS: continue                                  # (d)
        covered += 1
    return dict(cov=covered / n, covered=covered, n=n, status="ok", reason="")
