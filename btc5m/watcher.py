"""Watcher: market data recorder + in-memory state.
Feeds: Binance BTCUSDT aggTrade WS, Polymarket legacy RTDS (Chainlink BTC/USD TWAP-60 + Chainlink spot snapshots),
Polymarket CLOB market WS (books, trades), Gamma/CLOB REST (market discovery, fee params, official settlement).
Every record carries the source timestamp and our receipt timestamp. Out-of-order / duplicate data is rejected and counted."""
import asyncio, json, time, logging, collections, statistics
import requests, websockets
from . import config as C

log = logging.getLogger("watcher")
now_ms = lambda: int(time.time() * 1000)


class Book:
    def __init__(self, token):
        self.token = token; self.bids = {}; self.asks = {}
        self.src_ms = 0; self.recv_ms = 0; self.synced = False; self.mismatch = 0; self.mismatch_since = 0

    def snapshot(self, bids, asks, src_ms, recv_ms):
        self.bids = {float(b["price"]): float(b["size"]) for b in bids if float(b["size"]) > 0}
        self.asks = {float(a["price"]): float(a["size"]) for a in asks if float(a["size"]) > 0}
        self.src_ms, self.recv_ms, self.synced, self.mismatch = src_ms, recv_ms, True, 0
        self.mismatch_since = 0

    def apply(self, side, price, size, src_ms, recv_ms):
        lvl = self.bids if side == "BUY" else self.asks
        if size <= 0: lvl.pop(price, None)
        else: lvl[price] = size
        self.src_ms, self.recv_ms = max(self.src_ms, src_ms), recv_ms

    def best_bid(self): return max(self.bids) if self.bids else None
    def best_ask(self): return min(self.asks) if self.asks else None

    def top(self, n=10):
        return (sorted(self.bids.items(), key=lambda x: -x[0])[:n], sorted(self.asks.items())[:n])


class State:
    """Shared in-memory view. Single asyncio thread -> no locks needed."""
    def __init__(self):
        self.bn_price = None; self.bn_src_ms = 0; self.bn_recv_ms = 0; self.bn_last_agg = -1; self.bn_flowing = False
        self.bn_closes = collections.OrderedDict()     # sec -> close (last ~2h)
        self.bn_bar = None                             # current building bar [sec, o, h, l, c, n, src, recv, first_agg, last_agg, max_lag]
        self.twap = collections.OrderedDict()          # ts_ms -> value (official resolution stream, as relayed by RTDS)
        self.spot = collections.OrderedDict()
        self.twap_recv_ms = 0; self.spot_recv_ms = 0
        self.clob_continuous_since = 0                 # ms since which the CLOB feed has been connected without a gap
        self.gap_listeners = []                        # callables(ts_ms) on CLOB disconnect
        self.markets = {}                              # start_ts -> dict
        self.books = {}                                # token -> Book
        self.token_info = {}                           # token -> (start_ts, outcome)
        self.trade_listeners = []                      # callables(trade dict)
        self.counters = collections.Counter()
        self.feed_status = {}                          # feed -> (state, since_ms, detail)
        self.lat = collections.defaultdict(list)       # feed -> recv-src ms samples (current minute)
        self.events = []                               # feed events drained by writer
        self.lat_minute = int(time.time()) // 60
        self.wq = {}; self.wq_dirty = set()            # window start -> Counter of quality flags
        self.clob_lag_ms = 0; self.clob_lag_at = 0     # recv-src lag of the newest CLOB message (feed backlog detector)
        self.loop_lag_ms = 0; self.loop_beat = time.monotonic()

    def set_feed(self, feed, st, detail=""):
        prev = self.feed_status.get(feed)
        if not prev or prev[0] != st:
            t = now_ms()
            self.feed_status[feed] = (st, t, detail)
            self.events.append((t, feed, st, detail[:300]))
            if st == "disconnected":
                log.warning("feed %s DISCONNECTED: %s", feed, detail[:300])
                self.flag_window(t, feed + "_disconnect")
            elif prev and prev[0] == "disconnected":
                log.info("feed %s reconnected after %.1fs %s", feed, (t - prev[1]) / 1000, detail[:80])
            elif prev and prev[0] == "subscribing" and st == "connected":
                log.info("feed %s data flowing: %s", feed, detail[:80])

    def flag_window(self, ts_ms, flag, value=1):
        """Data-quality flag on the 5-minute window containing ts_ms (persisted to window_quality by the writer)."""
        st = (ts_ms // 1000) // 300 * 300
        d = self.wq.setdefault(st, collections.Counter())
        if flag.startswith("max_"): d[flag] = max(d[flag], value)
        else: d[flag] += value
        self.wq_dirty.add(st)

    def binance_close_at(self, sec):
        """last 1s close at or before sec (forward-filled), None if no data within 5s"""
        for s in range(sec, sec - 6, -1):
            if s in self.bn_closes: return self.bn_closes[s]
        return None

    def binance_mean(self, a, b):
        """mean of forward-filled 1s closes for secs in (a, b]"""
        vals = [self.binance_close_at(s) for s in range(a + 1, b + 1)]
        vals = [v for v in vals if v is not None]
        return (sum(vals) / len(vals), len(vals)) if vals else (None, 0)

    def sigma(self, end_sec, lookback=None):
        lookback = lookback or C.VOL_LOOKBACK_S
        xs = [self.binance_close_at(s) for s in range(end_sec - lookback, end_sec + 1)]
        xs = [x for x in xs if x is not None]
        if len(xs) < C.MIN_VOL_SAMPLES: return None
        d = [b - a for a, b in zip(xs, xs[1:])]
        return max(C.VOL_FLOOR, (sum(x * x for x in d) / len(d)) ** 0.5 * C.VOL_MULT)

    def twap_at(self, ts_ms):
        return self.twap.get(ts_ms)


class Watcher:
    def __init__(self, state, ddb):
        self.s = state; self.ddb = ddb
        self.q_bars = []; self.q_twap = []; self.q_spot = []; self.q_trades = []; self.q_books = []
        self.clob_ws = None; self.subscribed = set()
        self.http = requests.Session(); self.http.headers["User-Agent"] = "btc5m-paper-desk/1 (research, read-only)"

    # ---------------- Binance ----------------
    async def binance(self):
        s = self.s; backoff = 1; i = 0
        while True:
            url = C.BINANCE_WS[i % len(C.BINANCE_WS)]
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_queue=4096) as ws:
                    s.set_feed("binance", "connected", url.split("/")[2]); backoff = 1
                    s.bn_flowing = False                      # cov-v3 (a): healthy only after fresh data on THIS connection
                    while True:
                        m = await asyncio.wait_for(ws.recv(), timeout=15)   # 15 s silence check -> TimeoutError -> 'disconnected'
                        recv = now_ms()
                        d = json.loads(m).get("data", {})
                        if d.get("e") != "aggTrade": continue
                        self.on_agg_trade(d, recv, url.split("/")[2])
            except Exception as e:
                s.set_feed("binance", "disconnected", repr(e)); s.counters["bn_reconnects"] += 1; i += 1
                await asyncio.sleep(backoff); backoff = min(backoff * 2, 30)

    def on_agg_trade(self, d, recv, host=""):
        """One Binance aggTrade. Bars keep the ORIGINAL exchange timestamps (T = trade time, recv = receipt time); nothing
        is ever synthesised for quiet seconds. cov-v3 evidence persisted here: per-bar first/last aggTrade id and max
        receipt lag, a 'data_flowing' feed_event on the first fresh trade of each connection, an 'agg_gap' event on any
        aggTrade-id discontinuity."""
        s = self.s
        a, T, p, q = int(d["a"]), int(d["T"]), float(d["p"]), float(d["q"])
        if a <= s.bn_last_agg: s.counters["bn_dup_or_ooo"] += 1; return
        if T < s.bn_src_ms: s.counters["bn_out_of_order"] += 1; return
        if s.bn_last_agg > 0 and a > s.bn_last_agg + 1:
            s.counters["bn_agg_gaps"] += 1
            s.events.append((recv, "binance", "agg_gap", f"{s.bn_last_agg}->{a}"))
        s.bn_last_agg = a
        lag = recv - T
        s.lat["binance"].append(lag)
        if lag > C.MAX_BINANCE_AGE_MS: s.counters["bn_stale_msgs"] += 1
        elif not getattr(s, "bn_flowing", True):
            s.bn_flowing = True
            s.events.append((recv, "binance", "data_flowing", f"{host} first fresh aggTrade a={a} lag={lag}ms"))
        s.bn_price, s.bn_src_ms, s.bn_recv_ms = p, T, recv
        sec = T // 1000; b = s.bn_bar
        if b is None or sec > b[0]:
            if b is not None: self._close_bar(b)
            s.bn_bar = [sec, p, p, p, p, 1, T, recv, a, a, lag]
        else:
            b[2] = max(b[2], p); b[3] = min(b[3], p); b[4] = p; b[5] += 1; b[6] = T; b[7] = recv; b[9] = a; b[10] = max(b[10], lag)
        s.bn_closes[sec] = p

    def _close_bar(self, b):
        self.q_bars.append(tuple(b))
        while len(self.s.bn_closes) > 7300: self.s.bn_closes.popitem(last=False)

    # ---------------- RTDS (Chainlink TWAP60 + spot) ----------------
    RTDS_SILENT_MS = 20_000        # no FRESH twap point for this long on a connection -> force reconnect (guard blocks at 30 s)
    RTDS_MAX_SRC_AGE_MS = 15_000   # newest twap point must be this recent vs receive time to count as fresh
    RTDS_MAX_TWAP_SPOT_DEV = 0.01  # |twap - chainlink spot| / spot above this -> inconsistent, not fresh
    RTDS_BACKOFF_MAX_S = 30

    def rtds_silent(self, now, conn_ms):
        """Connected-but-silent detector. Silence is measured from the later of the last FRESH twap point and the
        connection start, so a new connection gets a full RTDS_SILENT_MS to deliver (the 20:42 fault was a reconnect loop:
        the old check used only the last point and fired again 0.1 s after every reconnect)."""
        return now - max(self.s.twap_recv_ms or 0, conn_ms) > self.RTDS_SILENT_MS

    def rtds_message(self, m, recv):
        """Parse one RTDS frame; store points; advance freshness only for new, recent and consistent twap points.
        Returns 'twap' / 'spot' when that kind became fresh, else None."""
        s = self.s
        if not m or not m.strip() or m.strip() == "PONG": return None
        try: d = json.loads(m)
        except ValueError: s.counters["rtds_bad_json"] += 1; return None
        p = d.get("payload")
        if not isinstance(p, dict): s.counters["rtds_no_payload"] += 1; return None
        topic = d.get("topic", "")
        tgt, q, kind = (s.twap, self.q_twap, "twap") if "twap" in topic else (s.spot, self.q_spot, "spot")
        pts = p.get("data") or ([{"timestamp": p.get("timestamp"), "value": p.get("value"),
                                  "full_accuracy_value": p.get("full_accuracy_value")}] if "value" in p else [])
        new = 0; newest = None
        for pt in pts:
            ts = int(pt["timestamp"]); v = float(pt["value"])
            newest = ts if newest is None or ts > newest else newest
            if ts in tgt:
                if abs(tgt[ts] - v) > 1e-6: s.counters[f"{kind}_revised"] += 1
                continue
            tgt[ts] = v; new += 1
            q.append((ts, v, str(pt.get("full_accuracy_value", "")), recv))
        for od in (s.twap, s.spot):
            if len(od) > 8000:
                for k in sorted(od)[: len(od) - 7200]: od.pop(k)
        s.counters[f"{kind}_points"] += new
        if not new or newest is None: return None                 # repeated snapshot is not fresh data
        if len(tgt) > new: s.lat["rtds_" + kind].append(recv - newest)
        if recv - newest > self.RTDS_MAX_SRC_AGE_MS:
            s.counters[f"{kind}_stale_snapshot"] += 1; return None
        if kind == "spot":
            s.spot_recv_ms = recv; return "spot"
        if s.spot and s.spot_recv_ms and recv - s.spot_recv_ms < 30_000:
            sp = s.spot[max(s.spot)]
            if sp > 0 and abs(tgt[newest] - sp) / sp > self.RTDS_MAX_TWAP_SPOT_DEV:
                s.counters["twap_inconsistent"] += 1; return None
        s.twap_recv_ms = recv; return "twap"

    async def rtds(self):
        """Legacy RTDS only pushes a ~60-point snapshot per subscribe; we re-subscribe every 5s on the same
        connection (verified 2026-11-02 to return fresh snapshots) and dedupe by timestamp.
        Feed state: 'subscribing' until the first fresh twap point on a connection, then 'connected'; a connection that
        delivers no fresh twap for RTDS_SILENT_MS is dropped ('disconnected'). Backoff (1 s doubling, cap 30 s) resets
        only after fresh data, so a silent server cannot cause a tight reconnect loop."""
        s = self.s; backoff = 1
        subs = [("crypto_prices_twap_sixty", "twap"), ("crypto_prices_chainlink", "spot")]
        while True:
            try:
                async with websockets.connect(C.RTDS_WS, ping_interval=None, max_queue=256) as ws:
                    conn_ms = now_ms(); fresh_on_conn = False; last_sub = 0; last_ping = 0
                    s.set_feed("rtds", "subscribing")
                    while True:
                        t = time.time()
                        if t - last_sub >= 5:
                            for topic, _ in subs:
                                await ws.send(json.dumps({"action": "subscribe", "subscriptions": [{"topic": topic, "type": "*",
                                                         "filters": json.dumps({"symbol": "btc/usd"})}]}))
                            last_sub = t
                        if t - last_ping >= 5: await ws.send("PING"); last_ping = t
                        if self.rtds_silent(now_ms(), conn_ms):
                            s.counters["rtds_silent_reconnects"] += 1
                            raise RuntimeError(f"rtds connected but no fresh twap for {self.RTDS_SILENT_MS // 1000}s")
                        try: m = await asyncio.wait_for(ws.recv(), timeout=1)
                        except asyncio.TimeoutError: continue
                        if self.rtds_message(m, now_ms()) == "twap" and not fresh_on_conn:
                            fresh_on_conn = True; backoff = 1
                            s.set_feed("rtds", "connected", f"fresh twap after {(now_ms() - conn_ms) / 1000:.1f}s")
            except Exception as e:
                s.set_feed("rtds", "disconnected", repr(e)); s.counters["rtds_reconnects"] += 1
                await asyncio.sleep(backoff); backoff = min(backoff * 2, self.RTDS_BACKOFF_MAX_S)

    # ---------------- Gamma / CLOB REST ----------------
    def _get(self, url, **params):
        r = self.http.get(url, params=params, timeout=10); r.raise_for_status(); return r.json()

    def fetch_market(self, start_ts):
        """Discover one window's market + fee params. Returns dict or None."""
        evs = self._get(f"{C.GAMMA}/events", slug=f"{C.SERIES_SLUG_PREFIX}{start_ts}")
        if not evs: return None
        ev = evs[0]; m = ev["markets"][0]
        outcomes = json.loads(m["outcomes"]); toks = json.loads(m["clobTokenIds"])
        if outcomes != ["Up", "Down"] or len(toks) != 2:
            raise ValueError(f"unexpected outcomes {outcomes}")
        cm = self._get(f"{C.CLOB}/clob-markets/{m['conditionId']}")
        tmap = {t["o"]: t["t"] for t in cm.get("t", [])}
        if tmap.get("Up") != toks[0] or tmap.get("Down") != toks[1]:
            raise ValueError("token/outcome mapping mismatch between Gamma and CLOB")
        fs = m.get("feeSchedule") or {}; fd = cm.get("fd") or {}
        cc = m.get("cryptoMarketConfig") or ev.get("cryptoMarketConfig") or {}
        if isinstance(cc, str):
            try: cc = json.loads(cc)
            except ValueError: cc = {}
        try: base = self._get(f"{C.CLOB}/fee-rate", token_id=toks[0]).get("base_fee")
        except Exception: base = None
        es = ev.get("eventStartTime") or m.get("eventStartTime")
        md = ev.get("eventMetadata") or {}
        if isinstance(md, str):
            try: md = json.loads(md)
            except ValueError: md = {}
        return dict(start_ts=start_ts, slug=ev["slug"], event_id=str(ev["id"]), market_id=str(m["id"]),
                    condition_id=m["conditionId"], question=m.get("question"), up_token=toks[0], down_token=toks[1],
                    end_ts=start_ts + C.WINDOW, tick=float(cm.get("mts") or m.get("orderPriceMinTickSize")),
                    min_size=float(cm.get("mos") or m.get("orderMinSize")),
                    fee_rate=fd.get("r"), fee_exp=fd.get("e"), taker_only=1 if fd.get("to") else 0,
                    gamma_fee_rate=fs.get("rate"), gamma_fee_exp=fs.get("exponent"),
                    base_fee_bps=base, fees_enabled=1 if m.get("feesEnabled", True) else 0,
                    crypto_cfg=cc.get("id"), twap_lookback=cc.get("twapLookbackSeconds"),
                    resolution_source=m.get("resolutionSource") or ev.get("resolutionSource"),
                    description=(m.get("description") or "")[:2000], event_start=es,
                    closed=bool(m.get("closed")), outcome_prices=m.get("outcomePrices"), metadata=md,
                    accepting=m.get("acceptingOrders"), discovered_ms=now_ms(), fee_fetched_ms=now_ms())

    async def discovery(self):
        s = self.s
        while True:
            try:
                cur = int(time.time()) // C.WINDOW * C.WINDOW
                for st in (cur, cur + C.WINDOW, cur + 2 * C.WINDOW):
                    old = s.markets.get(st)
                    if old and now_ms() - old["fee_fetched_ms"] < 60000: continue
                    m = await asyncio.to_thread(self.fetch_market, st)
                    if m:
                        if old and (old["fee_rate"], old["fee_exp"]) != (m["fee_rate"], m["fee_exp"]):
                            s.counters["fee_param_changes"] += 1
                            s.events.append((now_ms(), "gamma", "fee_change", f"{st} {old['fee_rate']}->{m['fee_rate']}"))
                        s.markets[st] = m
                        s.token_info[m["up_token"]] = (st, "Up"); s.token_info[m["down_token"]] = (st, "Down")
                        self._save_market(m)
                s.set_feed("gamma", "ok")
                for st in [k for k in s.markets if k < cur - 3 * C.WINDOW and s.markets[k].get("settled_seen")]:
                    m = s.markets.pop(st)
                    for t in (m["up_token"], m["down_token"]): s.books.pop(t, None)
                await self._sync_subs()
            except Exception as e:
                s.set_feed("gamma", "error", repr(e)); s.counters["gamma_errors"] += 1
            await asyncio.sleep(15)

    def _save_market(self, m):
        self.ddb.execute("""INSERT INTO markets(start_ts,slug,event_id,market_id,condition_id,question,up_token,down_token,end_ts,
          tick,min_size,fee_rate,fee_exp,taker_only,base_fee_bps,fees_enabled,crypto_cfg,twap_lookback,resolution_source,description,
          discovered_ms,fee_fetched_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(start_ts) DO UPDATE SET tick=excluded.tick,min_size=excluded.min_size,fee_rate=excluded.fee_rate,
          fee_exp=excluded.fee_exp,taker_only=excluded.taker_only,base_fee_bps=excluded.base_fee_bps,fee_fetched_ms=excluded.fee_fetched_ms""",
          (m["start_ts"], m["slug"], m["event_id"], m["market_id"], m["condition_id"], m["question"], m["up_token"], m["down_token"],
           m["end_ts"], m["tick"], m["min_size"], m["fee_rate"], m["fee_exp"], m["taker_only"], m["base_fee_bps"], m["fees_enabled"],
           m["crypto_cfg"], m["twap_lookback"], m["resolution_source"], m["description"], m["discovered_ms"], m["fee_fetched_ms"]))

    def fetch_resolution(self, start_ts):
        evs = self._get(f"{C.GAMMA}/events", slug=f"{C.SERIES_SLUG_PREFIX}{start_ts}")
        if not evs: return None
        ev = evs[0]; m = ev["markets"][0]
        md = ev.get("eventMetadata") or {}
        if isinstance(md, str): md = json.loads(md)
        op = json.loads(m.get("outcomePrices") or "[]")
        if not (m.get("closed") and md.get("finalPrice") is not None and md.get("priceToBeat") is not None and op in (["1", "0"], ["0", "1"])):
            return None
        outcome = "Up" if op == ["1", "0"] else "Down"
        ptb, fin = float(md["priceToBeat"]), float(md["finalPrice"])
        if (fin >= ptb) != (outcome == "Up"):
            raise ValueError(f"resolution inconsistent: final {fin} ptb {ptb} outcome {outcome}")
        return dict(outcome=outcome, ptb=ptb, final=fin, closed_time=m.get("closedTime"))

    # ---------------- CLOB market WS ----------------
    def wanted_tokens(self):
        cur = int(time.time()) // C.WINDOW * C.WINDOW
        out = set()
        for st in (cur - C.WINDOW, cur, cur + C.WINDOW):   # previous window kept briefly for trade evidence after end
            m = self.s.markets.get(st)
            if m and (st >= cur or time.time() < st + C.WINDOW + 30): out |= {m["up_token"], m["down_token"]}
        return out

    async def _sync_subs(self):
        ws = self.clob_ws
        if ws is None: return
        want = self.wanted_tokens()
        add, rem = want - self.subscribed, self.subscribed - want
        try:
            if add:
                await ws.send(json.dumps({"operation": "subscribe", "assets_ids": sorted(add), "custom_feature_enabled": True}))
            if rem:
                await ws.send(json.dumps({"operation": "unsubscribe", "assets_ids": sorted(rem)}))
                for t in rem: self.s.books.pop(t, None)
            self.subscribed = want
        except Exception as e:
            self.s.counters["clob_sub_errors"] += 1

    async def clob(self):
        s = self.s; backoff = 1
        while True:
            try:
                while not self.wanted_tokens(): await asyncio.sleep(1)
                async with websockets.connect(C.CLOB_WS, ping_interval=None, max_queue=8192, max_size=2**23) as ws:
                    want = self.wanted_tokens()
                    await ws.send(json.dumps({"assets_ids": sorted(want), "type": "market", "custom_feature_enabled": True}))
                    self.clob_ws, self.subscribed = ws, want
                    s.books.clear()          # every book must be rebuilt from a fresh snapshot (stale unsubscribed books caused
                    self.resub = {}          # the 18:00-18:01 resync loop: their old mismatch flag re-triggered on each reconnect)
                    s.clob_continuous_since = now_ms()
                    s.set_feed("clob", "connected"); backoff = 1; last_ping = time.time(); last_msg = time.time()
                    while True:
                        if time.time() - last_ping > 8: await ws.send("PING"); last_ping = time.time()
                        if time.time() - last_msg > 30: raise RuntimeError("clob ws silent 30s")
                        try: m = await asyncio.wait_for(ws.recv(), timeout=1)
                        except asyncio.TimeoutError: continue
                        last_msg = time.time(); recv = now_ms()
                        if m == "PONG" or not m: continue
                        try: d = json.loads(m)
                        except ValueError: s.counters["clob_bad_json"] += 1; continue
                        t0 = time.perf_counter()
                        for ev in (d if isinstance(d, list) else [d]):
                            self._clob_event(ev, recv)
                        s.lat["clob_proc_us"].append(int((time.perf_counter() - t0) * 1e6))
                        await self._check_drift(ws, recv)
            except Exception as e:
                self.clob_ws = None; s.clob_continuous_since = 0
                s.set_feed("clob", "disconnected", repr(e)); s.counters["clob_reconnects"] += 1
                for f in s.gap_listeners:
                    try: f(now_ms())
                    except Exception: log.exception("gap listener")
                for b in s.books.values(): b.synced = False
                await asyncio.sleep(backoff); backoff = min(backoff * 2, 30)

    async def _check_drift(self, ws, recv):
        """Book drift handling: first re-subscribe only the drifted token (fresh snapshot, no connection drop);
        full reconnect only if the token drifts again or its snapshot does not arrive within 10s."""
        s = self.s
        for tok in list(self.subscribed):
            b = s.books.get(tok)
            r = self.resub.get(tok)
            if r and (b is None or not b.synced) and recv - r > 10000:
                s.counters["clob_resync"] += 1; raise RuntimeError(f"no snapshot 10s after resubscribe {tok[-6:]} -> resync")
            if b is None or not b.mismatch or recv - b.mismatch_since <= 3000: continue
            if r and recv - r < 60000:
                s.counters["clob_resync"] += 1; raise RuntimeError("book checksum drift persisted after resubscribe -> resync")
            s.counters["clob_resub"] += 1; self.resub[tok] = recv
            b.synced = False; b.mismatch = 0
            s.events.append((recv, "clob", "resubscribe", f"bbo drift >3s on {tok[-8:]}"))
            log.warning("clob book drift on %s -> per-token resubscribe", tok[-8:])
            s.flag_window(recv, "clob_resubscribe")
            s.clob_continuous_since = recv     # prints for this token may be missed while resubscribing
            for f in s.gap_listeners:
                try: f(recv)
                except Exception: log.exception("gap listener")
            await ws.send(json.dumps({"operation": "unsubscribe", "assets_ids": [tok]}))
            await ws.send(json.dumps({"operation": "subscribe", "assets_ids": [tok], "custom_feature_enabled": True}))

    def _clob_event(self, ev, recv):
        s = self.s; et = ev.get("event_type")
        try: ts = int(ev.get("timestamp") or 0)
        except ValueError: ts = 0
        if ts: s.clob_lag_ms = recv - ts; s.clob_lag_at = recv
        if et == "book":
            tok = ev["asset_id"]
            if tok not in self.subscribed: return
            b = s.books.get(tok) or Book(tok)
            if ts and ts < b.src_ms: s.counters["book_ooo"] += 1; return
            b.snapshot(ev.get("bids", []), ev.get("asks", []), ts, recv); s.books[tok] = b
            s.lat["clob_book"].append(recv - ts)
        elif et == "price_change":
            for pc in ev.get("price_changes", []):
                tok = pc["asset_id"]; b = s.books.get(tok)
                if not b or not b.synced: continue
                if ts and ts < b.src_ms: s.counters["pc_older_than_book"] += 1   # WS is TCP-ordered; applied anyway, BBO check below guards
                b.apply(pc["side"], float(pc["price"]), float(pc["size"]), ts, recv)
                bb, ba = pc.get("best_bid"), pc.get("best_ask")
                if bb is not None and ba is not None:
                    mb = b.best_bid(); ma = b.best_ask()   # exchange reports an empty side as bid 0 / ask 1
                    ok = abs((0.0 if mb is None else mb) - float(bb)) < 1e-9 and abs((1.0 if ma is None else ma) - float(ba)) < 1e-9
                    if ok: b.mismatch = 0
                    else:
                        if not b.mismatch: b.mismatch_since = recv
                        b.mismatch += 1; s.counters["book_bbo_mismatch"] += 1
            if ts: s.lat["clob_pc"].append(recv - ts)
        elif et == "last_trade_price":
            tok = ev["asset_id"]
            tr = dict(token=tok, condition_id=ev.get("market"), price=float(ev["price"]), size=float(ev["size"]),
                      side=ev.get("side"), fee_rate_bps=str(ev.get("fee_rate_bps")), src_ms=ts, recv_ms=recv,
                      tx_hash=ev.get("transaction_hash") or "")
            key = (tr["tx_hash"], tok, tr["price"], tr["size"], tr["side"], ts)
            if key in self._seen_trades: s.counters["trade_dups"] += 1; return
            self._seen_trades.append(key)
            self.q_trades.append(tr); s.counters["trades"] += 1
            for f in s.trade_listeners: f(tr)
        elif et == "tick_size_change":
            tok = ev.get("asset_id"); info = s.token_info.get(tok)
            if info and info[0] in s.markets:
                s.markets[info[0]]["tick"] = float(ev.get("new_tick_size")); s.counters["tick_changes"] += 1
            s.events.append((recv, "clob", "tick_size_change", json.dumps(ev)[:300]))
        elif et == "market_resolved":
            s.events.append((recv, "clob", "market_resolved", json.dumps(ev)[:300]))

    _seen_trades = collections.deque(maxlen=20000)

    # ---------------- persistence ----------------
    async def writer(self):
        """Once per second: snapshot queues on the event loop, then write them to SQLite in a worker thread on a
        dedicated connection, so WAL checkpoints / fsync / lock waits can never block the feed readers."""
        s = self.s
        import sqlite3
        self.wdb = sqlite3.connect(C.DATA_DB, timeout=30, isolation_level=None, check_same_thread=False)
        self.wdb.execute("PRAGMA journal_mode=WAL"); self.wdb.execute("PRAGMA synchronous=NORMAL")
        self.wdb.execute("""CREATE TABLE IF NOT EXISTS window_quality(start_ts INTEGER PRIMARY KEY, flags TEXT, updated_ms INTEGER)""")
        while True:
            await asyncio.sleep(1)
            sec = int(time.time())
            for tok, b in list(s.books.items()):
                if b.synced and tok in self.subscribed:
                    bids, asks = b.top(10)
                    self.q_books.append((tok, sec, b.src_ms, b.recv_ms, json.dumps(bids), json.dumps(asks)))
            nm = now_ms()
            if s.clob_lag_at and nm - s.clob_lag_at < 2000 and s.clob_lag_ms > 2000:
                s.flag_window(nm, "max_clob_lag_ms", int(s.clob_lag_ms))
            if s.loop_lag_ms > 1000: s.flag_window(nm, "max_loop_lag_ms", int(s.loop_lag_ms))
            lat_rows = []
            minute = sec // 60
            if minute != s.lat_minute:
                for feed, xs in list(s.lat.items()):
                    if xs:
                        xs = sorted(xs)
                        lat_rows.append((s.lat_minute, feed, len(xs), xs[len(xs)//2], xs[int(len(xs)*0.95)], xs[-1]))
                s.lat.clear(); s.lat_minute = minute
            wq_rows = [(st, json.dumps(dict(s.wq[st]), sort_keys=True), nm) for st in s.wq_dirty if st in s.wq]
            s.wq_dirty = set()
            for st in [k for k in s.wq if k < sec - 7200]: s.wq.pop(k)
            batch = (self.q_bars, self.q_twap, self.q_spot, self.q_trades, self.q_books, list(s.events), lat_rows, wq_rows)
            self.q_bars, self.q_twap, self.q_spot, self.q_trades, self.q_books = [], [], [], [], []
            s.events.clear()
            try:
                await asyncio.to_thread(self._flush, batch)
            except Exception:
                s.counters["writer_errors"] += 1; log.exception("writer")
                # keep the data: put it back in front of the next batch (nothing is dropped silently)
                self.q_bars[:0], self.q_twap[:0], self.q_spot[:0], self.q_trades[:0], self.q_books[:0] = batch[:5]
                s.events[:0] = batch[5]
                for st, _, _ in batch[7]: s.wq_dirty.add(st)

    def _flush(self, batch):
        bars, twap, spot, trades, books, events, lat_rows, wq_rows = batch
        db = self.wdb
        db.execute("BEGIN")
        try:
            if bars: db.executemany("INSERT OR IGNORE INTO binance_1s(sec,open,high,low,close,n,last_src_ms,last_recv_ms,first_agg,last_agg,max_lag_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)", bars)
            if twap: db.executemany("INSERT OR IGNORE INTO cl_twap VALUES(?,?,?,?)", twap)
            if spot: db.executemany("INSERT OR IGNORE INTO cl_spot VALUES(?,?,?,?)", spot)
            if trades:
                db.executemany("""INSERT OR IGNORE INTO trades(token,condition_id,price,size,side,fee_rate_bps,src_ms,recv_ms,tx_hash)
                  VALUES(:token,:condition_id,:price,:size,:side,:fee_rate_bps,:src_ms,:recv_ms,:tx_hash)""", trades)
            if books: db.executemany("INSERT OR IGNORE INTO book_1s VALUES(?,?,?,?,?,?)", books)
            if events: db.executemany("INSERT INTO feed_events VALUES(?,?,?,?)", events)
            if lat_rows: db.executemany("INSERT OR REPLACE INTO latency VALUES(?,?,?,?,?,?)", lat_rows)
            if wq_rows: db.executemany("INSERT OR REPLACE INTO window_quality VALUES(?,?,?)", wq_rows)
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK"); raise

    async def loop_monitor(self):
        """Event-loop lag probe + watchdog thread that dumps the main-thread stack if the loop stalls >10s
        (the 19:21-19:23 stall left no trace; this makes the next one diagnosable)."""
        import threading, sys, traceback
        s = self.s; main_id = threading.main_thread().ident
        def watchdog():
            dumped = False
            while True:
                time.sleep(1)
                stalled = time.monotonic() - s.loop_beat
                if stalled > 10 and not dumped:
                    fr = sys._current_frames().get(main_id)
                    log.error("EVENT LOOP STALLED %.0fs; main thread stack:\n%s", stalled,
                              "".join(traceback.format_stack(fr)) if fr else "?")
                    dumped = True
                elif stalled < 2: dumped = False
        threading.Thread(target=watchdog, name="loop-watchdog", daemon=True).start()
        win_max = 0; win_t = time.monotonic()
        while True:
            t = time.monotonic()
            await asyncio.sleep(0.1)
            lag = (time.monotonic() - t - 0.1) * 1000
            s.loop_beat = time.monotonic()
            s.lat["loop_lag_ms"].append(int(lag))
            win_max = max(win_max, lag)
            if s.loop_beat - win_t >= 5:
                s.loop_lag_ms = win_max; win_max = 0; win_t = s.loop_beat
            if lag > 1000: s.loop_lag_ms = max(s.loop_lag_ms, lag)
