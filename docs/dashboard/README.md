# POLYMARKET DESK dashboard (read-only)

This is a presentation layer for the btc5m paper desk. It never writes to the desk databases: both are opened with `mode=ro`, and each snapshot is read inside one read transaction. It does not import execution code paths, and it has no trading controls.

## Commands
- `bin/dashboard-start.sh` starts the supervised loop (it has its own lock, `dashboard/run/dashboard-loop.lock`) and waits for `/healthz`.
- `bin/dashboard-stop.sh` stops only the dashboard loop and server. It checks each process's cmdline before stopping it.
- `bin/dashboard-status.sh` shows the state, pids and URL.
- URL: `http://127.0.0.1:8795/` (localhost only). Access needs `DASHBOARD_TOKEN` from `.env`. Open `/?t=<token>` once to set an HttpOnly cookie, or send `Authorization: Bearer`. `/healthz` is open.
- Log: `logs/dashboard.log`. Request logging is disabled, so tokens are never logged.

## Updates
- The browser polls `/api/snapshot` every 1 s. Snapshots are cached for 0.9 s, and building one takes about 15 ms.
- The countdown uses server time with a skew correction.
- Equity marked at the bid is recorded every 15 s to `dashboard/data/presentation.db`, only while the engine heartbeat is fresh. These records are kept for 30 days.

## Panels and their sources
- **Hero:**
  - Equity, cash, reserved, open value, realized, unrealized and fees, from the ledger via `versions.reconcile_full`.
  - Current-version net P&L against the carried-in baseline (start balance + realized P&L of earlier versions).
  - v1 (provisional) is shown separately from v2.
  - Chart: the ledger's realized-equity steps, plus the recorded marked-equity snapshots, with run, today and history views and version markers.
- **Market:**
  - Current window and its Polymarket link, open and close times, an MM:SS countdown, and Up/Down bid and ask from `book_1s`.
  - Chainlink TWAP, price to beat, and Binance.
  - Plays A, B and C with p and edge from the latest decisions, and a phase bar (A disabled, B 60–180 s, C 180–240 s, HANDS OFF from 240 s).
- **Pipeline:** Watcher → Brain → Guard → Executor. Each row shows the component's latest decision or event.
- **Decision stream:**
  - Built from the decisions, orders, fills, settlements, resolutions and incidents tables. Repeats are grouped.
  - Filters and a pause control.
  - Toasts appear for PAPER FILL, SETTLED, FAULT and RECOVERED. They are deduplicated by event ID in localStorage, and events already present on page load are never toasted.
- **Orders & positions:** cards for working orders and open positions.
- **Why entries were skipped:** rejection categories from the decision rows of plays B and C. Shadow evaluations of play A are counted separately.
- **Risk · Guard:** config limits (BASE_COMMIT, MAX_OPEN_COMMIT, DAILY_LOSS, WEEKLY_LOSS), plus remaining allowance and halts from the Guard's read-only `halts()`. This adds no risk logic.
- **Trial progress:** qualified windows toward the 500-window target, under the current coverage rule.
- **Operations:**
  - Engine heartbeat, feed ages and the trading-process count.
  - Three distinct failure states:
    - DASHBOARD DISCONNECTED: the browser cannot reach the server.
    - ENGINE UNAVAILABLE: the heartbeat is older than 5 s.
    - FEED STALE: the engine is up but a feed is past its limit.
  - In every failure state the last values stay on screen.
  - The LIVE MARKET DATA badge appears only when Binance is under 5 s old, the TWAP under 30 s and the book under 5 s, and the engine is up.

## Verification artifacts
- `mobile-390x844.png`, `mobile-390x844-full.png`, `desktop-1440x900.png`, `desktop-1440x900-full.png`: live views.
- `stale-fixture-390x844.png`: ENGINE UNAVAILABLE state, rendered from database copies and an old heartbeat in /tmp (fixture mode `DASHBOARD_FIXTURE=<dir> DASHBOARD_PORT=8796`). It was not produced from the live desk.
- `disconnected-fixture-1440x900.png`: the fixture server was stopped mid-session.

## Limitations
- Localhost only. No public tunnel is configured.
- Recovery after a host reboot is untested.
- The chart's marked-equity history starts when the dashboard was first started (2026-11-02 about 21:56 Berlin). Earlier history comes from the ledger's realized steps only.
