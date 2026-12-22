"""All tunable parameters live here. Strategy params are FROZEN for the paper run (see docs/PARAMS_FROZEN.md).
Changing anything below after the held-out evaluation invalidates the comparison; bump PARAMS_VERSION if you do."""
import os
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DB = os.path.join(ROOT, "data", "market_data.db")   # high-volume recorded market data
DESK_DB = os.path.join(ROOT, "data", "desk.db")          # ledger, decisions, risk state (small, precious)
RUN_DIR = os.path.join(ROOT, "run")
LOG_DIR = os.path.join(ROOT, "logs")
HEARTBEAT = os.path.join(RUN_DIR, "heartbeat.json")
TZ = ZoneInfo("Europe/Berlin")
PARAMS_VERSION = "v1-2026-11-02"
STRATEGY_VERSION = "plays-BC-v1-2026-11-02"   # play rules in plays.py (A hard-disabled)

MODE = "paper"            # the ONLY supported mode. live adapter is a disabled stub.

# ---- endpoints (verified against docs.polymarket.com on 2026-11-02, see docs/VERIFICATION.md)
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
CLOB_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
RTDS_WS = "wss://ws-live-data.polymarket.com"      # legacy public RTDS (deprecated; PolyBolt needs CLOB creds)
BINANCE_WS = ["wss://stream.binance.com:443/stream?streams=btcusdt@aggTrade",          # :9443 is reset from this box
              "wss://data-stream.binance.vision/stream?streams=btcusdt@aggTrade"]   # market-data-only mirror (fallback)
SERIES_SLUG_PREFIX = "btc-updown-5m-"
WINDOW = 300
EXPECTED_CRYPTO_CONFIG = "btc-5m-twap-60"
TWAP_LOOKBACK = 60

# ---- data quality
MAX_BINANCE_AGE_MS = 2000      # binance last trade must be newer than this for any decision
MAX_CLOB_LAG_MS = 2000         # newest CLOB message must be <2s behind exchange time (backlog => no new entries)
MAX_LOOP_LAG_MS = 1000         # event-loop lag over the last ~5s must be below this for new entries
MAX_BOOK_AGE_MS = 5000         # book must have had an update/snapshot within this (books update many times/s)
MAX_FEE_AGE_S = 120            # fee params must have been fetched within this
MIN_VOL_SAMPLES = 300          # seconds of binance 1s closes needed for volatility

# ---- Brain
VOL_LOOKBACK_S = 900           # realized vol lookback (frozen after dev split; see backtest)
VOL_FLOOR = 1.0                # $ per sqrt(second) floor on sigma
VOL_MULT = 1.0                 # multiplier on realized sigma (calibration knob; frozen)

# ---- plays (elapsed seconds since eventStartTime)
A_END, B_START, B_END, C_START, C_END, HANDS_OFF = 60, 60, 180, 180, 240, 240
A_UP_BID, A_DOWN_BID, A_MAX_PAIR = 0.47, 0.48, 0.95
A_REPRICE_USD = 20.0           # |binance - quote_ref| > this => cancel both, re-bid (rule in plays.py)
A_MAX_REPRICES = 3
B_MOVE_USD = 60.0
C_BAND_USD = 15.0
C_PRICE_LO, C_PRICE_HI = 0.25, 0.35
MIN_NET_EDGE = 0.03            # $ per $1-payout share after fees + slippage
SLIPPAGE_PER_SHARE = 0.005     # extra execution cost assumed on taker entries, on top of walking the book

# ---- sizing & risk (ceilings, not targets)
START_BALANCE = 1000.0
BASE_COMMIT = 10.0
AGREEMENT_CEILING = 50.0
AGREEMENT_ENABLED = False      # plays occupy disjoint time windows -> no valid simultaneous agreement exists
MAX_OPEN_COMMIT = 100.0
DAILY_LOSS = 30.0
WEEKLY_LOSS = 100.0

# ---- paper execution assumptions
ORDER_LATENCY_MS = 300         # decision -> order live at exchange (measured CLOB HTTPS RTT ~160-190ms incl. handshake)
CANCEL_LATENCY_MS = 300        # cancel request -> cancel effective; fills can still happen in between
SIM_VERSION = "exec-v2-2026-11-02"   # v1 = everything before this repair (provisional, see docs/REPAIR_REPORT.md)
MAX_PRINT_AGE_MS = 5000        # trade prints older than this on receipt are not fill evidence
QUEUE_MODEL = "conservative"   # resting fills only from trades at our price after displayed queue ahead is consumed, or trades through our price

# ---- reports
DAILY_REPORT_HOUR = 23         # Europe/Berlin
WEEKLY_REPORT_WEEKDAY = 6      # Sunday
PAPER_TARGET_WINDOWS = 500

# ---- plays enabled for paper trading: decided by the frozen dev-split rule (backtest/run.py dev), never by hand.
# Dropped plays are still evaluated and logged as shadow rejects ("dropped by backtest") so they stay measurable.
def _enabled_plays():
    import json
    try:
        return set(json.load(open(os.path.join(ROOT, "backtest", "results", "frozen.json")))["enabled_plays"])
    except Exception:
        return {"A", "B", "C"}   # before any backtest exists
HARD_DISABLED_PLAYS = {"A"}   # operator decision 2026-11-02: A stays disabled for new entries/replacements regardless of any re-run
ENABLED_PLAYS = _enabled_plays() - HARD_DISABLED_PLAYS
