# Backtest data coverage (generated 2026-11-02T18:26:18+01:00)

Period: Berlin days 2026-10-03 .. 2026-11-01 (30 days). Dev = first 20 days, held-out = last 10 days.

Sources: Gamma /events (official priceToBeat, finalPrice, outcome, feeSchedule, tokens); data-api /trades?takerOnly=true (taker-side trade tape, 1 s timestamps); data.binance.vision BTCUSDT 1s klines.

Not available historically: order books (depth, queue), Chainlink TWAP points, sub-second timing. Execution is therefore a trade-tape proxy (see sim.py).

Expected windows: 8652; adequately observed: 8610 (dev 5759, held-out 2851).

Skip reasons:
- no Gamma event found: 25
- too few trades: 12
- trade tape truncated: 4
- missing opening reference (priceToBeat): 1

| Berlin day | expected | adequate | skipped |
|---|---|---|---|
| 2026-10-03 | 288 | 288 | 0 |
| 2026-10-04 | 288 | 288 | 0 |
| 2026-10-05 | 288 | 288 | 0 |
| 2026-10-06 | 288 | 288 | 0 |
| 2026-10-07 | 288 | 288 | 0 |
| 2026-10-08 | 288 | 288 | 0 |
| 2026-10-09 | 288 | 287 | 1 |
| 2026-10-10 | 288 | 288 | 0 |
| 2026-10-11 | 288 | 288 | 0 |
| 2026-10-12 | 288 | 288 | 0 |
| 2026-10-13 | 288 | 288 | 0 |
| 2026-10-14 | 288 | 288 | 0 |
| 2026-10-15 | 288 | 288 | 0 |
| 2026-10-16 | 288 | 288 | 0 |
| 2026-10-17 | 288 | 288 | 0 |
| 2026-10-18 | 288 | 288 | 0 |
| 2026-10-19 | 288 | 288 | 0 |
| 2026-10-20 | 288 | 288 | 0 |
| 2026-10-21 | 288 | 288 | 0 |
| 2026-10-22 | 288 | 288 | 0 |
| 2026-10-23 | 288 | 284 | 4 |
| 2026-10-24 | 288 | 288 | 0 |
| 2026-10-25 | 300 | 300 | 0 |
| 2026-10-26 | 288 | 288 | 0 |
| 2026-10-27 | 288 | 288 | 0 |
| 2026-10-28 | 288 | 288 | 0 |
| 2026-10-29 | 288 | 276 | 12 |
| 2026-10-30 | 288 | 288 | 0 |
| 2026-10-31 | 288 | 288 | 0 |
| 2026-11-01 | 288 | 263 | 25 |
