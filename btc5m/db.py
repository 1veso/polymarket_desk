"""SQLite schemas. Two files: market_data.db (recorder, high volume) and desk.db (ledger/decisions/risk, small).
WAL mode so the status/report CLI can read while the service writes."""
import sqlite3, time

DATA_SCHEMA = """
CREATE TABLE IF NOT EXISTS binance_1s(sec INTEGER PRIMARY KEY, open REAL, high REAL, low REAL, close REAL,
  n INTEGER, last_src_ms INTEGER, last_recv_ms INTEGER);
CREATE TABLE IF NOT EXISTS cl_twap(ts_ms INTEGER PRIMARY KEY, value REAL, full TEXT, recv_ms INTEGER);
CREATE TABLE IF NOT EXISTS cl_spot(ts_ms INTEGER PRIMARY KEY, value REAL, full TEXT, recv_ms INTEGER);
CREATE TABLE IF NOT EXISTS markets(start_ts INTEGER PRIMARY KEY, slug TEXT, event_id TEXT, market_id TEXT,
  condition_id TEXT, question TEXT, up_token TEXT, down_token TEXT, end_ts INTEGER, tick REAL, min_size REAL,
  fee_rate REAL, fee_exp REAL, taker_only INTEGER, base_fee_bps INTEGER, fees_enabled INTEGER, crypto_cfg TEXT,
  twap_lookback INTEGER, resolution_source TEXT, description TEXT, discovered_ms INTEGER, fee_fetched_ms INTEGER,
  official_ptb REAL, official_final REAL, outcome TEXT, closed_ms INTEGER, settle_seen_ms INTEGER);
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT, condition_id TEXT, price REAL,
  size REAL, side TEXT, fee_rate_bps TEXT, src_ms INTEGER, recv_ms INTEGER, tx_hash TEXT,
  UNIQUE(tx_hash, token, price, size, side, src_ms));
CREATE INDEX IF NOT EXISTS trades_tok_ms ON trades(token, src_ms);
CREATE TABLE IF NOT EXISTS book_1s(token TEXT, sec INTEGER, src_ms INTEGER, recv_ms INTEGER, bids TEXT, asks TEXT,
  PRIMARY KEY(token, sec));
CREATE TABLE IF NOT EXISTS feed_events(ts_ms INTEGER, feed TEXT, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS latency(minute INTEGER, feed TEXT, n INTEGER, p50_ms REAL, p95_ms REAL, max_ms REAL,
  PRIMARY KEY(minute, feed));
"""

DESK_SCHEMA = """
CREATE TABLE IF NOT EXISTS account(k TEXT PRIMARY KEY, v REAL);
CREATE TABLE IF NOT EXISTS risk_state(k TEXT PRIMARY KEY, v TEXT, set_ms INTEGER);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, play TEXT, market_start INTEGER, token TEXT,
  outcome TEXT, kind TEXT, price REAL, shares REAL, filled REAL DEFAULT 0, status TEXT, created_ms INTEGER,
  live_ms INTEGER, cancel_req_ms INTEGER, cancel_eff_ms INTEGER, reserved REAL DEFAULT 0, queue_ahead REAL,
  pair_id TEXT, reason TEXT, fee_rate REAL, fee_exp REAL, UNIQUE(play, market_start, outcome, pair_id));
CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, play TEXT, market_start INTEGER,
  token TEXT, outcome TEXT, price REAL, shares REAL, fee REAL, liquidity TEXT, sim_ms INTEGER, evidence TEXT,
  evidence_key TEXT, UNIQUE(order_id, evidence_key));
CREATE TABLE IF NOT EXISTS positions(market_start INTEGER, outcome TEXT, play TEXT, token TEXT, shares REAL, cost REAL,
  fees REAL, settled INTEGER DEFAULT 0, payout REAL, settle_ms INTEGER, PRIMARY KEY(market_start, outcome, play));
CREATE TABLE IF NOT EXISTS settlements(market_start INTEGER PRIMARY KEY, outcome TEXT, price_to_beat REAL,
  final_price REAL, settled_ms INTEGER);
CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY AUTOINCREMENT, ts_ms INTEGER, kind TEXT, amount REAL,
  cash_after REAL, reserved_after REAL, ref TEXT);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, ts_ms INTEGER, market_start INTEGER,
  play TEXT, elapsed REAL, action TEXT, reason TEXT, inputs TEXT);
CREATE INDEX IF NOT EXISTS dec_mkt ON decisions(market_start, play);
CREATE TABLE IF NOT EXISTS windows(market_start INTEGER PRIMARY KEY, ref_twap REAL, ref_status TEXT, binance_open REAL,
  binance_cov REAL, book_cov REAL, observed INTEGER, eligible INTEGER, settled INTEGER, notes TEXT, finalized_ms INTEGER);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT, created_ms INTEGER, kind TEXT, text TEXT,
  dedupe_key TEXT UNIQUE, sent_ms INTEGER, attempts INTEGER DEFAULT 0, last_error TEXT);
"""

def connect(path):
    c = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; explicit BEGIN for transactions
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.row_factory = sqlite3.Row
    return c

def init_data(path):
    c = connect(path); c.executescript(DATA_SCHEMA)
    cols = {r[1] for r in c.execute("PRAGMA table_info(binance_1s)")}
    for col in ("first_agg", "last_agg", "max_lag_ms"):    # cov-v3 evidence (NULL for bars recorded before 2026-11-02 cov-v3)
        if col not in cols: c.execute(f"ALTER TABLE binance_1s ADD COLUMN {col} INTEGER")
    return c

def init_desk(path, start_balance):
    c = connect(path); c.executescript(DESK_SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(orders)")]
    wcols = [r[1] for r in c.execute("PRAGMA table_info(windows)")]
    for col, typ in (("binance_cov_v2", "REAL"), ("observed_v2", "INTEGER"), ("eligible_v2", "INTEGER"), ("cov_rule", "TEXT"),
                     ("binance_cov_v3", "REAL"), ("observed_v3", "INTEGER"), ("eligible_v3", "INTEGER"), ("cov_v3_status", "TEXT")):
        if col not in wcols: c.execute(f"ALTER TABLE windows ADD COLUMN {col} {typ}")   # coverage rule v2 (reporting only)
    if "sim_version" not in cols: c.execute("ALTER TABLE orders ADD COLUMN sim_version TEXT")   # NULL = exec-v1 (pre-repair)
    c.execute("""CREATE TABLE IF NOT EXISTS fill_audit(fill_id INTEGER PRIMARY KEY, sim_version TEXT, classification TEXT,
                 note TEXT, audited_ms INTEGER)""")
    if c.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 0:
        c.execute("INSERT INTO account VALUES('cash',?),('reserved',0),('start_balance',?)", (start_balance, start_balance))
        c.execute("INSERT INTO journal(ts_ms,kind,amount,cash_after,reserved_after,ref) VALUES(?,?,?,?,?,?)",
                  (int(time.time()*1000), "init", start_balance, start_balance, 0, "simulated starting balance"))
    return c
