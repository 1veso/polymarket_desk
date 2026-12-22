# btc5m desk repair — 2026-11-02 (FINAL, 21:30 Berlin)

## Defect (exec-v1)
- Resting (Play A) path, `executor._resting_fill`: any SELL print *below* our bid filled our ENTIRE remainder,
  ignoring the print's size and the queue ahead. Incident: order 3 (A Up 10 @ 0.47, live 1793640314920, 734 sh queued ahead)
  was filled 10/10 by a single 0.01-sh SELL @ 0.42 (tx 0x029e7f54f8…). No SELL prints at or above 0.47 hit the queue → fill UNSUPPORTED.
  Prints were also not shared across our orders, and stale prints or prints replayed after a reconnect were accepted.
- Taker (B/C) path, `_go_live`: walked the book *at processing time*, which could be up to ~250 ms after arrival (look-ahead).
  Consumed depth was held in memory only, so it reset on restart.

## Fix (exec-v2-2026-11-02, `C.SIM_VERSION`, stamped on orders.sim_version and fill evidence)
- Resting: a SELL print at or below our bid first consumes queue_ahead. Only the overflow fills us, capped by print size. Each print is consumed once across all our orders.
  Prints are rejected if recv−src > 5 s, if they predate live_ms, or if they predate the current continuous CLOB connection. A CLOB gap cancels resting orders.
- Taker: depth per level = min(last book state at/before live_ms, book now) minus our persisted consumed depth (loaded from fills at startup).
  Without a pre-arrival book state the order expires unfilled.
- `C.HARD_DISABLED_PLAYS = {"A"}` is subtracted from ENABLED_PLAYS regardless of frozen.json.

## Tests
`.venv/bin/python -m pytest -q tests` → 40 passed. Of these, 9 are new: the incident replay, capped trade-through, single print consumption, stale/replayed prints, CLOB gap cancel, taker no-look-ahead, taker min-of-states partial, consumed depth across restart, and A hard-disabled.

## Fill audit of v1 fills (table desk.db:fill_audit; ledger NOT altered)
Depth was checked against data/market_data.db book_1s (1-second resolution, top-10 asks).
| fill | play/order | classification | basis |
|---|---|---|---|
| 1 | A / 3 | UNSUPPORTED | see incident |
| 2 | B / 5 | UNSUPPORTED | book used was received 202 ms after arrival; snapshots before and after show 0 depth ≤ 0.68 |
| 3 | B / 6 | SUPPORTED (1 s res.) | 2447.74 sh ≤ 0.86 at −745 ms vs 11.39 |
| 4 | B / 7 | SUPPORTED (1 s res.) | 3973.8 ≤ 0.90 at −298 ms vs 10.89 |
| 5 | C / 10 | SUPPORTED | pre-arrival book, 109.62 vs 28.94 |
| 6 | B / 11 | SUPPORTED | pre-arrival book, 90 vs 13.74 |
| 7 | C / 12 | SUPPORTED (1 s res.) | 2333.25 at −430 ms vs 28.11 (book src ~19 s older than recv) |
| 8 | C / 14 | MARGINAL | level 27.62 = fill 27.62 at −117 ms |
All v1 results (ledger P&L, Telegram reports, forward counts) are PROVISIONAL / unvalidated. The backtest heldout (+$588.61) uses sim.Sim rather than the desk executor, and it is unvalidated.

## Operations
Repair pause was set 19:58 Berlin. Graceful restart at 20:00:08 Berlin (pid 226747, supervisor 226739). recon OK.
`desk.py resume manual` was run afterwards, and there are no halts. B and C are enabled under exec-v2-2026-11-02; A is disabled.


## RTDS connected-but-silent incident and fix (20:41–20:54 Berlin)
- Symptom: status said `waiting_for_data, chainlink TWAP (RTDS) stale/absent`. TWAP age was ~612–744 s, while RTDS showed connected or disconnected in quick succession.
- Timeline:
  - The last TWAP point was 20:41:33 Berlin (data/market_data.db:cl_twap). The server stopped sending fresh points on that connection: it was connected but silent, and the cause is server-side and unknown.
  - At 20:42:45 the 60 s silence check fired and the desk reconnected. That was correct.
- Defect:
  - Silence was measured only from the last fresh point, and the check ran before the first recv on a new connection. Every new connection was therefore dropped about 0.1 s after connecting, before the first snapshot could arrive.
  - Backoff was reset to 1 s on connect, which gave a tight loop of ~1.4 s cycles: 380 "rtds twap silent 60s" events in logs/service.log between 20:42 and 20:54.
  - A direct probe at ~20:52 showed RTDS was healthy for new connections: a 59-point snapshot arrived 0.12 s after subscribe, with fresh points on every 6 s resubscribe.
- Fix (btc5m/watcher.py only; it is not in the epoch code hash, so the epoch stays exec-v2-2026-11-02 and code d5a0f99feccf):
  - Silence is measured from max(last fresh TWAP point, connection start), with RTDS_SILENT_MS = 20 s. A silent connection is still dropped, but a new one gets its full grace period. The Guard independently blocks entries once TWAP is >30 s old.
  - Freshness advances only for a new point that is also recent (source age ≤15 s) and consistent (|twap − Chainlink spot| / spot ≤ 1% when spot is fresh). Otherwise the point is stored as data and counted (`twap_stale_snapshot`, `twap_inconsistent`), but freshness does not advance and entries stay blocked.
  - Feed state is `subscribing` until the first fresh point on a connection, then `connected`. Status no longer shows "connected" for a silent socket.
  - Backoff is 1 s doubling, capped at 30 s, and it resets only after fresh data.
  - Subscribe/resubscribe every 5 s and the PING heartbeat every 5 s are unchanged.
- Tests: 3 new tests; the suite is now 50 passed.
  - test_rtds_silence_measured_from_connection_start_not_only_last_point
  - test_rtds_freshness_requires_new_recent_and_consistent_points
  - test_rtds_silent_server_reconnects_with_bounded_backoff_then_recovers: backoff sequence 1, 2, 4, 8, 16, 30, 30, then recovery to connected.
- Deploy: graceful bin/stop.sh + bin/start.sh at 20:54:11 Berlin.
  - Supervisor 266704, service 266715; 0 working orders, halts none (nothing cleared). The pre-fix copy is at run/watcher.py.pre-rtdsfix.
  - Log line "feed rtds data flowing: fresh twap after 0.1s". Status went to TWAP age ~4 s, rtds=connected.
  - Window 20:55 captured its opening reference (ref_status ok).
- Post-fix verification at 21:02 Berlin:
  - The desk K for 20:55 is 76790.02504980122, identical to Gamma eventMetadata.priceToBeat fetched at 21:02.
  - The 21:00 window K was also captured.
  - TWAP age was 0.3–5 s and there were no further RTDS disconnects from 20:54:13 to 21:02.
- Effect on trading:
  - Windows 20:45 and 20:50 have no opening reference (ref_status missing). They were never eligible and no entries were made.
  - No orders were placed during the outage; entries were blocked by the Guard throughout.

## Item 4: supervisor-kill fault alert and duplicate-process safety (DONE)
Evidence: /workspace/btc5m-desk/docs/verification/supervisor_fault_test.txt. Every test ran in a sandbox copy at /tmp/btc5m-ctest with its own DB, a manual halt set and no Telegram credentials.
- §A: 10 concurrent bin/start.sh calls × 3 rounds. Each round ended with exactly 1 supervisor and 1 service. The guards are a flock on start.lock, then supervisor.lock, then service.lock.
- §B: direct duplicate attempts were refused (supervisor rc=1, `desk.py run` rc=3).
- §C: an orphan service with no supervisor is detected. start.sh refuses to add a second service (rc=2).
- §D: supervisor heartbeat-stale kills and crash exits raise a FAULT alert with dedupe per (kind, hour). Of 3 heartbeat_kill records, 1 alert was queued and 2 were deduplicated. A crash loop backs off for 60 s and flushes faults directly.
- §E: simulated power loss (SIGKILL of supervisor and service), then a cold start → 1 + 1. The unclean-stop alert fired and the manual halt was preserved.
- §F: 3 restarts while halted produced 1 status alert (deduplicated per status, halt set and day).
- These §D/§F dedupe rules were **superseded at 21:14–21:25** by the incident model below ("Telegram: one alert per fault, one per recovery").

## Item 5: versioned forward counters and reconciliation (DONE; refreshed 21:26 Berlin)
/workspace/btc5m-desk/docs/verification/versions_counters.json and reconcile.json. The coverage columns are explained in the next section.

| epoch | markets | windows settled | adequately observed: strict v1 / v2 | orders | orders filled | fees $ | positions (wins) | realized $ |
|---|---|---|---|---|---|---|---|---|
| exec-v1-provisional (unvalidated) | < 1793646300 (before 20:05 Berlin) | 26 (1 had no reference) | 13 / 21 | 14 | 8 | 1.850 | 8 (5) | +7.859 |
| exec-v2-2026-11-02 | ≥ 20:05 Berlin | 14 (2 had no reference, 20:45/20:50) | 0 / 11 | 5 | 3 | 1.027 | 3 (1) | +4.811 |
| total | | 40 | 13 / 32 (target 500) | 19 | 11 | 2.877 | 11 (6) | +12.670 |

- The identity holds: free cash 1012.670 + reserved 0 + open cost 0 = 1000 + realized (+12.670). problems = [], and there are no open positions.
- The epochs are never mixed. Each order is stamped with sim_version. The v1 orders (1–14) have sim_version NULL or v1.
- No trades were deleted, no losses were removed and the bankroll was not reset. No trades were forced and no thresholds were relaxed.

## Coverage rule v2 (user-adopted 2026-11-02 21:10 Berlin; reporting only)
- **cov-v1-strict** (unchanged, still stored in windows.binance_cov / observed / eligible) counts a second only if a Binance aggTrade bar exists for that exact second. Quiet seconds with no trade count as missing.
  - The exec-v2 windows have coverage of 0.65–0.92. That comes from trade-less seconds (max gap 3–6 s, latency ~180–200 ms), not from feed faults.
- **cov-v2-connected-age5s** (new columns windows.binance_cov_v2 / observed_v2 / eligible_v2 / cov_rule) counts a second when **the Binance feed is connected** (no unresolved `disconnected` feed_event) **and the last bar is ≤ 5 s old**.
  - Book coverage (≥ 0.95) and the reference requirements are unchanged. Code: /workspace/btc5m-desk/btc5m/coverage.py.
- Historical windows were backfilled at service start: 38 at 21:14, and every window since then is computed at finalize. Under both rules: **all time 13 (v1) vs 32 (v2) of 40 settled**; exec-v1 13 vs 21; exec-v2 0 vs 11.
  - Status, the daily/weekly reports and versions_counters.json show both counts. Progress toward the 500 target now uses v2, and the strict count is shown alongside.
- **No change to execution or risk checks.** Guard, executor, plays, brain and ledger are untouched, so the epoch code hash is still d5a0f99feccf and no new epoch was opened. The observed/eligible fields are not read by any trading code.
- Tests: test_coverage_v2_counts_quiet_seconds_but_not_stale_or_disconnected.

## Telegram: one alert per fault, one per recovery (DONE 21:14, final code deployed 21:24:58)
Code: /workspace/btc5m-desk/btc5m/incidents.py, wired into btc5m/notifier.py (flush_faults) and btc5m/app.py (incident_tick).
- Every fault opens an **incident** of a class:
  - `service`: supervisor heartbeat kill, unexpected exit, crash loop, unclean restart;
  - `feed`: Binance or Chainlink TWAP stale for ≥ 60 s;
  - `loop`;
  - `reference`;
  - `halt:<type>`.
- Opening an incident queues exactly one alert (outbox key `inc-<id>-open`). While it is open, more faults of that class are only counted.
- Recovery queues exactly one alert (`inc-<id>-close`):
  - `service`: the service has been heartbeating for 60 s;
  - `feed`: fresh for 60 s;
  - `loop`: 5 min with no errors;
  - `reference`: the next window matches;
  - `halt`: the operator cleared the halt, or the daily halt expired. **Recovery logic never clears a halt.**
- The supervisor's fault records (run/faults/*.json) and the service's own unclean-restart report join the same `service` incident. A kill followed by a restart therefore sends 1 fault alert and then 1 recovery alert.
  - The old per-hour and per-day dedupe keys and the separate halt and status alerts were removed.
  - A fresh install with no previous heartbeat no longer reports an "unclean stop".
- **Kept unchanged:** the 23:00 Berlin daily report and the Sunday weekly review (report_scheduler), settlement messages and fill messages.
- Evidence: /workspace/btc5m-desk/docs/verification/alert_dedupe_test.txt (sandbox /tmp/btc5m-ctest, no Telegram credentials).
  - 2 consecutive hang kills produced outbox rows `inc-1-open` (fault) and `inc-1-close` ("RECOVERED after 1.8 min, 2 fault event(s)") and nothing else.
  - Unit tests: test_one_alert_per_fault_and_one_per_recovery_across_supervisor_and_service, and test_feed_incident_debounced_and_halt_incident_survives_restart_without_clearing.

## Item 3: feeds (DONE)
- /workspace/btc5m-desk/docs/verification/feed_disconnects.txt classifies the 42 earlier disconnects:
  - 29 self-inflicted resync loop;
  - 8 server 1013 slow-consumer;
  - 4 abnormal close with no close frame;
  - 1 Binance reset.
- Each cause has a fix: per-token resubscribe before a full resync, a stale-book guard, a non-blocking consumer, and bounded backoff of 1 s doubling to a 30 s cap.
- /workspace/btc5m-desk/docs/verification/reference_feed_check.txt has the reference-source verification: RTDS twap-60 matched Gamma's official priceToBeat/finalPrice at 50/52 boundaries. The 2 misses were during the 19:21 stall.
- Plus the 20:41 RTDS connected-but-silent incident and its fix above.

## Host startup mechanism (boot recovery NOT verified)
/workspace/btc5m-desk/docs/verification/host_lifecycle.txt
- PID 1 is tini → pod-daemon. systemd is offline, and there is no cron, at or rc.local.
- **Missing requirement:** a host- or provider-level start-on-boot hook that runs bin/start.sh.
- The user has created an **hourly Grok Bot health-check routine** that runs `bin/start.sh && bin/status.sh` and writes run/healthcheck_last.json. This bounds the downtime after a box restart to at most about 1 h.
  - That file belongs to the routine and was not touched. It did not exist yet at 21:25.
  - start.sh is idempotent and never clears halts.
- Process-level recovery was tested: hangs, crashes, orphan, duplicate starts and SIGKILL of everything followed by a cold start. Boot recovery was not tested, because no reboot was performed on a shared host.

## Item 1: B+C backtest through the real desk code (DONE; /workspace/btc5m-desk/backtest/results/SUMMARY.md)
- Harness: backtest/desk_replay.py, with unmodified btc5m Desk code (exec-v2), $1,000 per split. Report: backtest/replay_report.py, giving results/replay/replay_summary.json.
- Look-ahead perturbation test PASS; 0 look-ahead violations in both splits.
- Calibration was fitted on dev only and frozen at 21:18:34 (k = 1.34, the model is overconfident). It is **not applied to trading**.
  - On held-out data it improves log loss at every horizon.
  - The market's own price has a lower Brier than the model at every horizon.
- **Dev** (5,759 windows):
  - B+C +$384.63, fees $66.23, 390 positions in 389 windows, fill rate 14.3%, max drawdown $77.00.
  - Day-clustered 95% CI [+62.54, +717.55].
- **Held-out, previously inspected** (2,851 windows):
  - B+C +$106.96, fees $28.51, 181 positions in 180 windows, fill rate 12.9%, max drawdown $76.67.
  - Day-clustered 95% CI [−69.06, +313.35]. The old proxy gave +$588.61.
- Every fill is a print proxy, because no historical order books exist. The CIs do not capture execution-model error.

## Remaining blockers
1. A host start-on-boot hook (outside the box). Boot recovery has not been verified. The hourly routine is the current mitigation.
2. Execution evidence: no historical books exist, so the forward paper run (exec-v2, coverage v2: 32/500 adequately observed windows so far) is the only route to book-backed fill evidence.
3. Live execution stays permanently disabled because of the location restriction (Germany; docs/VERIFICATION.md). Paper results or a "go live" message do not change this.

## Coverage rule v3 — cov-v3-healthy-fresh-nogap (user decision "Choose A", 2026-11-02 21:34 Berlin)

Reporting only. Entry, execution and risk code are untouched: the epoch fingerprint is still code `d5a0f99feccf`, and there are still 2 epochs. Strict (cov-v1) and cov-v2 columns are kept side by side.

**Rule.** A second s counts as observed only when all of the following hold, evaluated at the end of the second:
- **(a) Healthy subscription.** s lies inside a Binance connection session, and fresh data had already been received on that connection. An open socket alone never counts. The evidence is a `data_flowing` feed_event for the first aggTrade with receipt lag ≤ 2000 ms. For older sessions, it is the receipt time of the first fresh bar after connect.
- **(b) Freshness.** The latest bar received by then is no older than the existing `MAX_BINANCE_AGE_MS` = 2000 ms. Age is measured from its original exchange trade time (`last_src_ms`), which is never refreshed or relabelled.
- **(c) No gap evidence.** None of the following spans s:
  - a disconnect, reconnect or restart;
  - the 15 s silence timeout (logged as a disconnect);
  - an `agg_gap` event;
  - an aggTrade-id discontinuity between consecutive bars;
  - a stale bar (max receipt lag > 2000 ms).
- **(d) Chainlink reference.** A fresh TWAP-60 point (receipt lag ≤ 15 s) was received within the previous 30 s.

A window is observed (v3) when its opening reference is ok, Binance v3 coverage is ≥ 0.95, and book coverage is ≥ 0.95. If saved evidence cannot support every criterion, the window is marked `undeterminable: <reason>`, with observed_v3 = NULL, and is not counted.

**New evidence, recorded from 21:39:31 Berlin (watcher.py only):**
- per-bar `first_agg`, `last_agg` and `max_lag_ms`;
- `data_flowing` and `agg_gap` feed_events.

No bars, trades or volume are synthesised for quiet seconds; coverage is computed read-only. Code is in `btc5m/coverage.py` (`binance_cov_v3`) and `app.coverage_v3_row` / `backfill_coverage_v3`. Columns are `windows.binance_cov_v3`, `observed_v3`, `eligible_v3` and `cov_v3_status`.

**Backfill.** All 43 earlier settled windows are undeterminable:
- 42 because their bars have no saved aggTrade-id or per-message lag evidence. Ids were checked live but only counted in memory, so (c) cannot be shown.
- 1 (the first window) because there is no connection-state event before it.

As an indicative figure only, not counted: if id continuity is assumed and only last-trade lag is used, 22 windows would pass v3 (strict 13, v2 35).

**Tests.** Added:
- open socket with no data → not covered;
- old price beyond 2 s (including a late-delivered old trade) → not covered;
- reconnect gap and id gap → not covered;
- missing Chainlink TWAP / opening reference → excluded;
- original timestamps preserved and nothing fabricated (including live bar building);
- missing evidence → undeterminable.

Full suite: 59 passed.
