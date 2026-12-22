# Focused operational audit — 2026-11-07
All times Europe/Berlin (CET, UTC+1). PAPER only. No strategy, risk, executor, coverage or configuration changes. All trades remain in account history. No tunnel requested or created.

## 1. Which report / cutoff?
Two different artifacts exist and MUST NOT be conflated:

1. Original durable outbox daily-2026-11-02: enqueued **2026-11-02 23:00:19.354 CET**, sent **23:00:20.004 CET**. Saved here as `daily-20261102-sent.txt`. 59 settled windows, account realized +11.69, RTDS 467 disconnect transitions, CLOB 48, Binance 5.
2. `reports/daily-2026-11-02.md` was subsequently regenerated/overwritten: 63 settled windows, account realized -6.58, RTDS 467, CLOB 49, Binance 5. Preserved as `daily-20261102-later-file.md`.

**Exact historical database cutoff is undeterminable.** Old report code recorded no generation/as-of timestamp and used multiple queries without a read transaction. Enqueue time is an exact recorded timestamp and an upper bound on generation, not an invented atomic cutoff. From finalized windows #63 and #64, the later file's window query occurred in **[23:17:00.858, 23:23:01.242) CET Nov 2**. File mtimes were refreshed when this box state was restored and cannot supply historical generation time. Original sent text is stronger evidence than the overwritten file.

## 2. Reconnects: transitions, causes, attempts — not log-line incidents
Counts below are DISTINCT state transitions retained in `market_data.db:feed_events`, cross-checked against warnings. No duplicate disconnect rows. Reconnect/connected lines and RTDS resubscriptions every 5 s are NOT added to these counts. Cross-feed correlated failures are not necessarily separate underlying incidents. Retry attempts that failed while already disconnected are not exhaustively recorded (`State.set_feed` suppresses same-state repeats), so their total is undeterminable; counts below do not pretend otherwise.

Fix boundaries: CLOB/shared nonblocking writer + freshness gates deployed 20:17:39.324, final redeploy **20:22:16.151** Nov 2. No events between those two deployments change the split. RTDS silence grace/backoff fix **20:54:12.852**. Binance's **21:39:30.624** deployment added coverage instrumentation, NOT a new transport-reliability fix.

| feed | before its repair | after, ORIGINAL sent report | after, later file | latest transition in original / later file |
|---|---:|---:|---:|---|
| RTDS | 462 | 5 | 5 | 22:54:55.840 / same |
| CLOB | 39 | 9 | 10 | 22:54:56.821 / 23:07:35.791 |
| Binance | 1 | 4 | 4 | 22:54:56.313 / same |

- **RTDS 467** specifically, NOT a combined feed count: pre-fix 1 unexpected abnormal socket close + **461 deliberately raised old `rtds twap silent 60s` reconnects** (20:42:45.201–20:54:11.151). Those 461 are one initial silence recovery plus **460 subsequent faulty reconnect/retry cycles**, not 461 independent network outages. Earlier repair prose said 380; the full retained event table and log now support 461. Post-fix: 3 abnormal socket closes + 2 intentional 20 s no-fresh-TWAP watchdog reconnects (22:26:46.616, 22:54:55.840). This is 4 unexpected close transitions and 463 deliberate reconnect transitions overall; the repeated retries are a subset, not extra incidents.
- **CLOB original 48**: pre-fix 29 deliberate checksum-resync loops, 8 unexpected server 1013 slow-consumer closes, 2 abnormal closes. Post-fix 4 abnormal closes, 2 server-1013 closes, 3 deliberate 30 s silence reconnects. Thus the slow-consumer issue did recur after the fix: do NOT claim permanently cured. Later file adds one 1013 at 23:07:35.791 (post-fix count 10, total49). Root cause of every 1013 cannot be recovered from INFO-level logs.
- **Binance 5**: pre shared-infrastructure repair 1 unexpected TCP reset; afterward 1 abnormal socket close + 3 silence-timeout recoveries. For the latest 21:39 instrumentation deployment only, the split is **2 before / 3 after**; this is NOT evidence of a transport fix.
- `connected` counts additionally include initial starts/restarts. They cannot be treated as unexpected reconnects. Gamma's 2 error transitions and Telegram's OK states are not WS reconnects.

### Time without usable fresh data: evidence and limits
Socket reconnect timers are NOT fresh-data downtime. Last original-report drop to connected: RTDS **1.507 s** (connected means fresh TWAP after its repair), CLOB **1.365 s** (socket only), Binance **2.297 s** (socket only; first fresh trade at 22:54:58.655). Summed disconnect→next-connected timers before/after fixes: RTDS 644.936/7.637 s; CLOB 57.190/12.522 s; Binance 158.435/9.069 s. These sums INCLUDE repeated retry intervals and MUST NOT be presented as independent outage durations. Binance's long initial timer includes unlogged failed attempts/host rotation.

Strongest fresh-data outage: RTDS last saved new-point receipt **20:41:34.675**, first fresh receipt **20:54:13.368**: **758.693 s** without a saved new TWAP receipt; with the actual 30 s entry freshness grace, **728.693 s** beyond the limit, conditional on those being the last/first fresh in-memory points (supported by logs and repair evidence). This is one prolonged silence episode underlying the retry storm.

During the 22:56 freeze/restart, saved receipt gaps were:
- RTDS **22:54:57.346 →22:56:20.252**, **82.906 s**, implying **52.906 s** beyond the 30 s receipt-age allowance on the saved evidence.
- Binance last-bar receipts **22:54:59.015 →22:56:20.989**, **81.974 s**; roughly 80 s beyond the 2 s allowance, but NOT an exact per-message downtime: bars retain only their last receipt, and a terminal unflushed bar may be absent.
- CLOB current-window tokens last saved recv **22:54:59.467**, first after recovery **22:56:21.290**, **81.823 s**; roughly 77 s beyond the 5 s book receive-age allowance. Book snapshots are only 1 s and top10; exact tick-level usability/source-lag intervals are undeterminable.

Complete feed-wide fresh-data downtime cannot be reconstructed exactly: raw Binance messages, every in-memory freshness transition, lost shutdown batches and all books were not persisted. `evidence.json:receipt_gaps` contains the ten largest saved gaps; these are observations, not a fabricated exact uptime SLA. Most short Binance failures of v3 coverage are quiet-second/source-age failures, not socket disconnects.

## 3. Completed vs finalized/qualified windows, since Nov 2 21:40
Original sent report upper cutoff (enqueue 23:00:19.354):
- **16 clock-completed** 5-minute windows (21:40 through 22:55).
- **14 finalized / included in report** (21:40 through 22:45); **2 awaiting official settlement** at report time (22:50 finalized23:02:29.747;22:55 finalized23:08:30.266).
- Of14: **1 qualified** (21:40, 228/240=95%); **12 fail Binance v3 <95%**, of which22:25 also fails book coverage; **1 excluded for missing opening Chainlink reference** (22:45, also below Binance threshold).
- The 12 Binance-only-or-joint failures have covered seconds: 21:45=216,21:50=214,21:55=221,22:00=226,22:05=220,22:10=214,22:15=225,22:20=220,22:25=157,22:30=219,22:35=224,22:40=227. Need228/240. Book failure22:25=0.8042.
- Per-second mutually exclusive FIRST-failure breakdown across14×240=3360 seconds: **3012 covered;270 no saved bar received by second end whose original source age≤2s;78 gap/stale-message tainted seconds**. No remaining seconds first-failed healthy-session or Chainlink-receipt tests. Missing opening reference is a separate window-level requirement. Reproduction is in `capture.py`, leaving coverage.py unchanged. This explains the single qualification; it is NOT merely the instrumentation/counter restart.
- Entire original report59 finalized windows:45 older windows undeterminable,1 qualified,13 determinable but excluded. Trade P&L remains included for all of them.

Later overwritten file (63 finalized): **18 finalized since21:40 =1 qualified +15 failing Binance coverage +2 missing opening references**. Added22:50=214/240,22:55 missing reference (and book/Binance fail),23:00=219/240,23:05=220/240. At its bounded unknown cutoff there were **19 or20 clock-completed windows**, not an exact recoverable number. Both artifacts still say1 qualified; do not mix their denominators.

## 4. 22:56 freeze/recovery: runtime evidence plus code, not retrospective test claims
- Last old-session saved data around22:54:59. Supervisor reported heartbeat **66 s stale** at **22:56:04**.
- Old process resumed enough to log `waiting_for_data: binance feed stale/absent` at **22:56:04.766**, and a missing-opening-reference SKIP at **22:56:04.784**; stopped22:56:05.011.
- Restart **22:56:19.178**, working-order recovery cancelled **0**, halts unchanged, cash1002.30/open-cost9.39. This was an existing filled position, not a recovery fill.
- First fresh recovered TWAP22:56:20.252; Binance source/receipt fresh trade22:56:20.989 (151ms receive lag); current-token saved book22:56:21.290. At22:56:21.345 status correctly rejected missing opening reference for22:55. Service incident closed22:57:20.431.
- **No new order or fill from22:54 through recovery**. Previous order29 C entered22:53:21.755 and filled **22:53:22.261**. Next order30 C entered23:08:19.245, filled **23:08:19.749**; no invented catch-up fills.
- Fill20 evidence: live_ms22:53:22.055, prearrival recv22:53:22.005, current book source22:53:22.187/recv22:53:22.261. Fill21: live23:08:19.545, prearrival recv23:08:19.496, current book source23:08:19.702/recv23:08:19.743 (6ms processing age). Price/size evidence preserved in fills.evidence.

Code inspected:
- `plays.py` routes accepted B/C entries through `guard.check_new`; guard64–79 checks Binance receive age2s, source age3s, TWAP receive age30s, CLOB continuously connected, recent exchange lag≤2s, loop lag≤1s, synchronized book receive age≤5s. It does not refresh old timestamps.
- A frozen event loop cannot submit new orders while it is not executing. On resumed loop, current wall-clock ts is used by those guards. The observed missing reference also prevented entries after recovery.
- `app.py:recover`49–50 **closes all working orders** with restart-unknown-state reason, never calls apply_fill or fabricates missed trades. `State()` starts fresh, not from saved books. CLOB clears books at every connection.
- `executor.py:_go_live` rejects absent/unsynced/receive-stale books, uses min(prearrival,current) depth and persists consumed liquidity. Resting prints require timely source timestamps/continuous-session evidence; A is disabled anyway.

**Supported finding:** no stale entry or manufactured recovery fill occurred in this incident. **Not claimed:** tests prove history or that all conceivable stale-source executions are impossible. In particular taker go-live checks receive age/sync, not a second full Guard/source-age check, and prearrival evidence stores recv but not its source timestamp. No order was pending at the freeze, so that hypothetical edge was not exercised. Raw per-message evidence needed for an unconditional historical proof is absent. No trading logic was changed on speculation.

## 5. Current Nov7 operational state and narrow completion
At first check19:17 CET: **zero trading processes and dashboard stopped**. `.venv` was missing in the restored workspace; saved heartbeat was19:13:01. No claim that historical pids were still live. Restored local venv (websockets14.2 to avoid v15 automatic proxy discovery, pytest; system requests), ran original59 tests, then existing idempotent startup scripts. No tunnel or network-routing change.

One deliberate graceful restart at19:20:39 loaded the authorized REPORT/PRESENTATION corrections (no working orders, open positions or halts); no other strategy restart. All original limits and fingerprint preserved. Current verification details in `final-verification.json` (19:23:05 CET,101 settled/9 observed/8 eligible v3), `dashboard-api-verification.json` and `current-status.txt`; it is a timestamped snapshot, not the historical report.

Retained logs show12 earlier supervisor heartbeat-kill incidents through Nov7 19:08, including multi-hour/day gaps. Host suspension/migration vs CPU stalls cannot be distinguished from these logs; current code cannot guarantee an asleep/suspended host will recover within60s. Some watchdog stacks show Python thread shutdown rather than a trading-loop blocking call. Do not claim a known ongoing code defect was identified or that host-reboot recovery is proven. Existing routines/autostart were not changed or inspected outside this workspace.

All-time account (at audit): cash/equity **985.18836**, realized **-14.81164**, no reserve/open position. Identity1000+7.85881-22.67045=985.18836. Version results (already NET fees):
- **v1 PROVISIONAL:** +7.85881;5W/3L;8fills;fees1.84999. A -4.70, B +10.87878, C +1.68003.
- **v2:** -22.67045;10W/6L;17fills;fees3.42435. A0 (disabled/no orders), B +0.57362, C -23.24407.
- Current coverage snapshot9 adequately observed v3,8 eligible;45 historical undeterminable. One observed window is ineligible owing to recorded market-check notes; do not conflate observed with qualified.

Changes: `btc5m/presentation_stats.py`, `btc5m/reports.py`, `dashboard/snapshot.py`, `dashboard/static/app.js`, `dashboard/static/app.css`, `tests/test_presentation_audit.py`. Subsequent daily/weekly reports and dashboard group strategy results by epoch AND play. Net=payout-cost-fees once; fees informational only. Account reconciliation retains every trade independent of coverage. Removed pooled version/backtest performance ratios and their misleading qualified-only denominator; now all finalized epoch windows are denominator and qualified count shown separately. Added generated/query-cutoff timestamps and per-DB read transactions to future reports. Historical report and outbox untouched. No strategy/risk/coverage changes; code fingerprint **d5a0f99feccf**.

**65 tests pass**, including6 new regressions: versions/fees/unqualified retention, period cutoff/query-only, freeze Guard age, recovery cancel-without-fill, future report grouping, snapshot read-only/stale retained values. JS syntax passes. Tests are not historical evidence.

## Dashboard / access
**http://127.0.0.1:8795/** — localhost only, not a phone/public URL. Existing .env token authentication unchanged; token is NOT in this report. Unauthorized root/API/config paths401; authenticated API200; no .env secrets or chat id in payload; .env permissions0600; no-store, no-referrer, frame-deny/CSP preserved. SQLite opens mode=ro plus query_only. Dashboard writes only its own presentation.db. Poll1s/equity recording15s. Distinct disconnected/engine-unavailable/feed-stale states retain last values.

Commands: `bin/dashboard-start.sh`, `bin/dashboard-stop.sh`, `bin/dashboard-status.sh`.

GUI follow-up for parent (no browser available here): open clean localhost URL in an already-authenticated session; verify six per-version/play rows, no horizontal overflow at390×844/1440×900, pause/filter/chart hover/touch, refresh does not replay toasts. Existing screenshots in docs/dashboard are Nov2 evidence only; no new GUI verification is claimed. An unauthenticated session needs the existing local access mechanism; never paste token in chat/report.
