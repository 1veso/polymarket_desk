"""Historical data fetch for the 30-day backtest (public endpoints only, read-only).
- Gamma events (official priceToBeat / finalPrice / outcome / feeSchedule / tokens) for every 5-minute BTC window
- Polymarket data-api taker trades per window (side = taker side, 1-second timestamps)
- Binance BTCUSDT 1s klines (data.binance.vision daily zips)
Everything lands in backtest/data/hist.db. Re-runnable (idempotent)."""
import sqlite3, json, time, io, zipfile, csv, datetime, sys, os, concurrent.futures as cf
from zoneinfo import ZoneInfo
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "data", "hist.db")
TZ = ZoneInfo("Europe/Berlin")
FIRST_DAY, N_DAYS = datetime.date(2026, 10, 3), 30

def conn():
    c = sqlite3.connect(DB, timeout=60); c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS windows(start_ts INTEGER PRIMARY KEY, slug TEXT, condition_id TEXT, up_token TEXT, down_token TEXT,
      ptb REAL, final REAL, outcome TEXT, outcome_prices TEXT, closed INTEGER, fee_rate REAL, fee_exp REAL, taker_only INTEGER,
      tick REAL, min_size REAL, crypto_cfg TEXT, raw_fetched_ms INTEGER, trades_status TEXT, n_trades INTEGER);
    CREATE TABLE IF NOT EXISTS trades(condition_id TEXT, asset TEXT, outcome TEXT, side TEXT, price REAL, size REAL, ts INTEGER, tx TEXT,
      UNIQUE(condition_id, asset, side, price, size, ts, tx));
    CREATE INDEX IF NOT EXISTS trades_c ON trades(condition_id, ts);
    CREATE TABLE IF NOT EXISTS binance_1s(sec INTEGER PRIMARY KEY, o REAL, h REAL, l REAL, c REAL, v REAL);
    CREATE TABLE IF NOT EXISTS fetch_log(ts_ms INTEGER, what TEXT, detail TEXT);""")
    return c

def window_starts():
    a = datetime.datetime.combine(FIRST_DAY, datetime.time(), TZ); b = a + datetime.timedelta(days=N_DAYS)
    b = datetime.datetime.combine(FIRST_DAY + datetime.timedelta(days=N_DAYS), datetime.time(), TZ)
    s, e = int(a.timestamp()), int(b.timestamp())
    return list(range(s - s % 300, e, 300))

def fetch_gamma(c):
    have = {r[0] for r in c.execute("SELECT start_ts FROM windows WHERE closed=1")}
    todo = [s for s in window_starts() if s not in have]
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        for attempt in range(5):
            try:
                r = requests.get("https://gamma-api.polymarket.com/events", timeout=30,
                                 params=[("slug", f"btc-updown-5m-{s}") for s in batch] + [("limit", 100)])
                r.raise_for_status(); evs = r.json(); break
            except Exception as e:
                time.sleep(2 * (attempt + 1)); evs = None
        if evs is None: c.execute("INSERT INTO fetch_log VALUES(?,?,?)", (int(time.time()*1000), "gamma_fail", str(batch[0]))); continue
        for ev in evs:
            try:
                m = ev["markets"][0]; st = int(ev["slug"].rsplit("-", 1)[1])
                toks = json.loads(m["clobTokenIds"]); outs = json.loads(m["outcomes"])
                if outs != ["Up", "Down"]: continue
                md = ev.get("eventMetadata") or {}
                op = json.loads(m.get("outcomePrices") or "[]")
                outcome = "Up" if op == ["1", "0"] else "Down" if op == ["0", "1"] else None
                fs = m.get("feeSchedule") or {}
                cfg = m.get("cryptoMarketConfig") or {}
                c.execute("""INSERT OR REPLACE INTO windows(start_ts,slug,condition_id,up_token,down_token,ptb,final,outcome,outcome_prices,closed,
                    fee_rate,fee_exp,taker_only,tick,min_size,crypto_cfg,raw_fetched_ms,trades_status,n_trades)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,COALESCE((SELECT trades_status FROM windows WHERE start_ts=?),NULL),
                    COALESCE((SELECT n_trades FROM windows WHERE start_ts=?),NULL))""",
                    (st, ev["slug"], m["conditionId"], toks[0], toks[1], md.get("priceToBeat"), md.get("finalPrice"), outcome, m.get("outcomePrices"),
                     1 if m.get("closed") else 0, fs.get("rate"), fs.get("exponent"), 1 if fs.get("takerOnly") else 0,
                     float(m.get("orderPriceMinTickSize") or 0) or None, float(m.get("orderMinSize") or 0) or None,
                     (cfg.get("id") if isinstance(cfg, dict) else None) or m.get("cryptoMarketConfigId"), int(time.time()*1000), st, st))
            except Exception as e:
                c.execute("INSERT INTO fetch_log VALUES(?,?,?)", (int(time.time()*1000), "gamma_parse", repr(e)[:200]))
        c.commit(); print("gamma", i + len(batch), "/", len(todo), flush=True)

def _trades(cond):
    out = []; off = 0
    while True:
        for attempt in range(6):
            try:
                r = requests.get("https://data-api.polymarket.com/trades", timeout=60,
                                 params={"market": cond, "limit": 10000, "offset": off, "takerOnly": "true"})
                if r.status_code == 429: time.sleep(5 * (attempt + 1)); continue
                r.raise_for_status(); d = r.json(); break
            except Exception: time.sleep(3 * (attempt + 1)); d = None
        if d is None: return None, "fail"
        out += d
        if len(d) < 10000: return out, "ok"
        off += 10000
        if off >= 10000: return out, "truncated"   # offset cap

def fetch_trades(c, workers=6):
    todo = [r for r in c.execute("SELECT start_ts, condition_id FROM windows WHERE closed=1 AND (trades_status IS NULL OR trades_status='fail')")]
    done = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(_trades, cond): (st, cond) for st, cond in todo}
        for f in cf.as_completed(futs):
            st, cond = futs[f]; d, status = f.result()
            if d is not None:
                c.executemany("INSERT OR IGNORE INTO trades VALUES(?,?,?,?,?,?,?,?)",
                              [(cond, x["asset"], x.get("outcome"), x["side"], float(x["price"]), float(x["size"]), int(x["timestamp"]),
                                x.get("transactionHash")) for x in d])
            c.execute("UPDATE windows SET trades_status=?, n_trades=? WHERE start_ts=?", (status, len(d) if d else 0, st))
            done += 1
            if done % 50 == 0: c.commit(); print("trades", done, "/", len(todo), flush=True)
    c.commit()

def fetch_binance(c):
    days = [FIRST_DAY - datetime.timedelta(days=1) + datetime.timedelta(days=i) for i in range(N_DAYS + 1)]
    for d in days:
        a = int(datetime.datetime.combine(d, datetime.time(), datetime.timezone.utc).timestamp())
        n = c.execute("SELECT COUNT(*) FROM binance_1s WHERE sec>=? AND sec<?", (a, a + 86400)).fetchone()[0]
        if n > 86000: continue
        url = f"https://data.binance.vision/data/spot/daily/klines/BTCUSDT/1s/BTCUSDT-1s-{d.isoformat()}.zip"
        r = requests.get(url, timeout=120)
        if r.status_code != 200:
            c.execute("INSERT INTO fetch_log VALUES(?,?,?)", (int(time.time()*1000), "binance_missing", url)); c.commit()
            print("binance missing", d, r.status_code); continue
        z = zipfile.ZipFile(io.BytesIO(r.content)); rows = []
        for row in csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]))):
            t = int(row[0]); t = t // 1_000_000 if t > 10**14 else t // 1000
            rows.append((t, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])))
        c.executemany("INSERT OR REPLACE INTO binance_1s VALUES(?,?,?,?,?,?)", rows); c.commit()
        print("binance", d, len(rows), flush=True)

if __name__ == "__main__":
    c = conn()
    what = sys.argv[1:] or ["gamma", "binance", "trades"]
    if "gamma" in what: fetch_gamma(c)
    if "binance" in what: fetch_binance(c)
    if "trades" in what: fetch_trades(c)
    print("done")
