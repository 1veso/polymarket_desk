# Backtest summary: plays B+C through the real desk code (exec-v2)

Generated 2026-11-02 at about 21:25 Berlin. Source files are in /workspace/btc5m-desk/backtest/results/replay/:
replay_summary.json, dev.json, heldout.json, calibration_frozen.json, and the logs. **All P&L figures are SIMULATED ESTIMATES. They are not trading results.**
This file replaces the old trade-tape proxy summary. That summary is kept for reference at /workspace/btc5m-desk/run/SUMMARY.md.old-proxy.

## What was run
- `backtest/desk_replay.py` drives the unmodified desk: `btc5m.app.Desk`, then Plays B+C, then Guard, then PaperExecutor **exec-v2-2026-11-02**, then Ledger.
  - Epoch fingerprint: code d5a0f99feccf, frozen params 5f81603afab4, strategy plays-BC-v1-2026-11-02, params v1-2026-11-02.
  - Risk settings: per-opportunity $10, open $100, daily −$30, weekly −$100, edge 0.03, slippage 0.005.
  - Latency: order and cancel 300 ms. Play A is hard-disabled.
- Each split is one chronological $1,000 account, simulated in 1 s steps (Plays.step once per second; executor every 250 ms).
- The replay ran with the app.py from before 21:14. The later app.py changes are coverage reporting and alert deduplication only. They do not touch execution, risk or strategy code, which is in the epoch hash.

## Sources and resolution
| input | source | resolution | used as |
|---|---|---|---|
| BTC price | data.binance.vision BTCUSDT 1 s klines | 1 s; only seconds ≤ sec−1 are visible | model input |
| opening reference K | Gamma eventMetadata priceToBeat (the official Chainlink TWAP-60) | per window; visible at start+5 s | strike |
| outcome / final | Gamma (official) | per window | settlement |
| executable liquidity | data-api taker-only trade tape | 1 s timestamps | **order-book proxy** (no historical books exist) |
| fees | Gamma feeSchedule per market | per market | fee model |

## Period and window counts (UTC bounds)
- Berlin 2026-10-03 00:00 to 2026-11-02 00:00 is **UTC 2026-10-02T22:00Z to 2026-11-01T23:00Z**.
  - That span is 721 hours, because 2026-10-25 has 25 Berlin hours (DST end): 721 × 12 = **8,652 expected windows**.
- **Dev** is UTC [2026-10-02T22:00Z, 2026-10-22T22:00Z): 5,760 expected and **5,759 adequate** (last window start 10-22T21:55Z).
- **Held-out** is UTC [2026-10-22T22:00Z, 2026-11-01T23:00Z): 2,892 expected and **2,851 adequate** (last window start 11-01T22:55Z).
- **42 windows were excluded**. They are listed with reasons in /workspace/btc5m-desk/backtest/results/exclusions.csv; per-day counts are in coverage.md.
  - 25 had no Gamma event: 2026-11-01 05:55–07:55 Berlin.
  - 12 had too few trades: 2026-10-29 19:00–19:55.
  - 4 had a truncated trade tape: 2026-10-23.
  - 1 was missing priceToBeat: dev, 2026-10-09 07:45.

## Look-ahead test
The test is in /workspace/btc5m-desk/docs/verification/backtest_lookahead_test.txt, and the result is **PASS**.
- Setup: 96 dev windows. After a cut point, every Binance close and every trade print was replaced with garbage.
- Before the cut, decisions (227 vs 227) and orders (5 vs 5) were identical.
- State assertion violations (a future Binance second being visible): 0. Both replays also reported 0 look-ahead violations.

## Price coverage vs execution evidence (read this before the numbers)
- **Price coverage is good.** Binance 1 s data, the official K and the official outcomes exist for every adequate window.
- **Execution evidence is weak.** No historical order books or queue positions exist, so every simulated fill is a **print proxy**:
  - The strategy sees prints in [sec−5, sec−1].
  - The executor fills only against prints strictly after the arrival second, in [a+1, a+2], and only up to min(size before arrival, size at arrival) per level, minus liquidity it already consumed.
  - This is conservative on fill rate (12.9–14.3 % of orders filled). It is **not** evidence that real resting depth existed at those prices.
- No fill in this backtest is backed by real book evidence.
- Intra-window Chainlink TWAP points are not available historically. The basis is K minus the mean Binance price over the 60 s before the start.
- CLOB, RTDS and loop health are assumed perfect. The settle delay of 120 s is an estimate.

## Calibration (dev only, frozen before held-out scoring)
The frozen fit is in /workspace/btc5m-desk/backtest/results/replay/calibration_frozen.json, frozen at 2026-11-02T21:18:34+01:00. It binds to the dev result by sha c6f419d01330358c.
- Method: p' = Φ(Φ⁻¹(p)/k), with k fit by minimum log loss on 23,036 dev samples (60/120/180/240 s).
  - Fitted **k = 1.34**: the model is overconfident. Dev log loss goes from 0.42897 raw to 0.41783 fitted.
- The fit is **not applied to trading**. VOL_MULT stays 1.0, and adopting k would open a new model version and epoch.
- Held-out results (the held-out split was previously inspected, see below), with the same k:

| s into window | n | Brier raw | Brier recal | log loss raw | log loss recal | Brier model / market, same sample (n_mkt) |
|---|---|---|---|---|---|---|
| 60 | 2851 | 0.20714 | 0.20525 | 0.61082 | 0.59766 | 0.20704 / 0.20343 (2846) |
| 120 | 2851 | 0.16631 | 0.16543 | 0.51991 | 0.50279 | 0.16666 / 0.16445 (2840) |
| 180 | 2851 | 0.11901 | 0.11855 | 0.38520 | 0.37187 | 0.12399 / 0.11893 (2725) |
| 240 | 2851 | 0.05640 | 0.05698 | 0.20024 | 0.19091 | 0.07746 / 0.07338 (2063) |
| 270 | 2851 | 0.02673 | 0.02605 | 0.09754 | 0.08623 | 0.06307 / 0.04390 (1208) |

Reading:
- The recalibration improves log loss at every horizon on held-out data.
- On the same sample, the market's last price has a **lower Brier than the model at every horizon**. The model is not a better general forecaster than the market.
- Any edge would have to come from specific price conditions, and the execution proxy above cannot confirm those conditions.

## Results: B+C in one $1,000 account per split (SIMULATED ESTIMATES)
| split | play | orders | filled (partial) | fill rate | positions / indep. windows | cost $ | fees $ | P&L $ | win rate | 95% CI total P&L, day-clustered $ | 95% CI per position, window-clustered $ | worst / best day $ | losing days |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| dev | B | 1537 | 173 (85) | 0.113 | 173 / 173 | 1289.99 | 14.16 | +143.63 | 0.913 | [65.68, 221.65] | [0.39, 1.25] | −10.96 / +20.77 | 2/20 |
| dev | C | 1191 | 217 (170) | 0.182 | 217 / 217 | 1068.07 | 52.07 | +241.00 | 0.346 | [−31.53, 524.09] | [−0.18, 2.44] | −30.85 / +70.36 | 7/20 |
| dev | **B+C** | 2728 | 390 (255) | 0.143 | 390 / 389 | 2358.06 | 66.23 | **+384.63** | 0.597 | [62.54, 717.55] | [0.26, 1.75] | −27.92 / +88.75 | 6/20 |
| held-out* | B | 779 | 84 (46) | 0.108 | 84 / 84 | 585.33 | 5.88 | +42.18 | 0.893 | [8.92, 77.24] | [−0.11, 1.05] | −4.13 / +14.44 | 3/10 |
| held-out* | C | 624 | 97 (81) | 0.155 | 97 / 97 | 464.83 | 22.62 | +64.78 | 0.351 | [−102.85, 258.32] | [−1.17, 2.62] | −27.76 / +66.41 | 4/10 |
| held-out* | **B+C** | 1403 | 181 (127) | 0.129 | 181 / 180 | 1050.16 | 28.51 | **+106.96** | 0.602 | [−69.06, 313.35] | [−0.42, 1.64] | −26.93 / +70.57 | 3/10 |

- Max drawdown of book equity: dev 77.00, held-out 76.67.
- Final cash: dev $1,384.63, held-out $1,106.96. Both reconcile with no problems, and there are 0 unsettled positions.
- No halts were set and no weekly resume was assumed in either split.
- Expired orders with zero fill: dev 2,338, held-out 1,222.
- Rejects for "worst case would breach daily loss allowance": dev 454, held-out 154.

\* **The held-out split was previously inspected.** The old proxy backtest and its parameter-freeze rule (enable a play iff dev P&L > 0 and it has ≥ 20 fills) were decided with that data visible in earlier runs. The held-out numbers are therefore not a clean out-of-sample test. This real-desk run did not tune anything on them.

## What the confidence intervals do NOT capture
- Execution-model error. The print proxy could be optimistic about price or size, or pessimistic about fill rate. No real book data is available to bound this.
- Regime and selection risk. There are only 30 days in total (10 held-out days), and the play selection used this data.
- Live latency and feed faults. Historical feed health is assumed perfect.
- Fee schedule changes, and settle-delay assumptions.
- Dependence between days beyond what day clustering removes.

The day-clustered held-out B+C interval includes a loss, and so does C alone in both splits. Only B's day-clustered interval is positive in both splits. Its window-clustered per-position interval includes 0 on held-out data.

## Comparison with the old trade-tape proxy (sim.Sim, not desk code)
| | old proxy | real desk (exec-v2) |
|---|---|---|
| held-out, B+C-only account | +588.61 (423 filled orders, fees 105.58) | **+106.96** (181 filled, fees 28.51) |
| dev, B+C attributed inside the all-plays account (A included) | B +132.23, C +660.24 | B+C-only account: +384.63 |

The old proxy's held-out P&L was about 5.5× the real-desk figure. The main difference is the fill model: exec-v2 fills only liquidity that is printed both before and strictly after order arrival, net of what it already consumed, and it routes every order through the real Guard and Ledger. The old proxy got about 2.3× as many fills, plus 3.7× the fees.

## Coverage rule change (live desk; does not affect this backtest)
Adequately-observed counting on the live desk was re-versioned on 2026-11-02 at 21:10 Berlin. The rules and both counts are in /workspace/btc5m-desk/docs/REPAIR_REPORT.md.
- Old rule: cov-v1-strict.
- New rule: cov-v2-connected-age5s, which counts a second when the Binance feed is connected and the last bar is ≤ 5 s old.

The backtest windows above use the backtest's own data-availability rule (exclusions.csv), which this change does not affect.
