btc5m PAPER desk — daily report 2026-11-07 (Europe/Berlin)
All figures are SIMULATED paper results (fills are model estimates). Live execution is disabled.
Generated / query cutoff: 2026-11-07T19:20:19.296+01:00 (Europe/Berlin). Desk and feed reads each use a read transaction; not a cross-database atomic snapshot.
Account reconciliation includes ALL trades, regardless of coverage. Net P&L = payout - cost - fees; fees below are informational (already included).

Account realized net P&L (settled in period, reconciliation only): $+0.00
Executor exec-v1-provisional [PROVISIONAL / unvalidated]: net $+0.00
  A: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000
  B: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000
  C: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000
Executor exec-v2-2026-11-02: net $+0.00
  A: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000
  B: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000
  C: 0 settled (0W/0L), net $+0.00, settled fees $0.0000; orders 0, filled orders 0, go-live rejected 0; fills 0, fees paid $0.0000

Windows settled in period: 6 | adequately observed v3 1 (coverage undeterminable 0) | v2 1 | strict v1 1 | eligible v3 1 / v2 1 / strict 1 | skipped (no opening ref) 3
Progress toward 500 adequately observed windows (current rule cov-v3-healthy-fresh-nogap, adopted 2026-11-02 21:34 Berlin): 9 observed, 8 eligible, 45 coverage undeterminable (not counted); cov-v2: 68 observed / 67 eligible; strict cov-v1: 15 / 15 (all time)
Forward counters by run epoch (never summed across simulator versions):
  exec-v1-provisional: windows 26 | observed v3 0 (undeterminable 26) / v2 21 / strict 13 | eligible v3 0 / v2 21 / strict 13 | fills 8 | settled positions 8 (5 won) | realized $+7.86
  exec-v2-2026-11-02: windows 74 | observed v3 9 (undeterminable 19) / v2 47 / strict 2 | eligible v3 8 / v2 46 / strict 2 | fills 17 | settled positions 16 (10 won) | realized $-22.67
Decisions: */skip=4
Top reject reasons: brain unavailable (6); too late in play A window (4); brain unavailable (insufficient data) (4); post-only bid would cross the ask (1); play A dropped by frozen backtest rule (shadow decision, no order) (1)

Account: cash $985.19 | reserved $0.00 | open positions at cost $0.00 | book equity $985.19 (start $1000.00, realized all-time $-14.81)
Reconciliation: OK
Halts: none

Paper vs backtest (D = |paper-bt| / max(|bt|, floor); flag D>0.20; needs >=30 paper entries):
All-time strategy metrics grouped by executor. Denominator: ALL finalized windows in that epoch (not only coverage-qualified windows); every trade remains included. Qualified windows reported separately. Backtest is an unvalidated print proxy.
  exec-v1-provisional / B: entries_per_window paper 0.3077 vs bt 0.1901 D=0.62 n<30; fill_rate paper 0.5000 vs bt 0.3690 D=0.36 n<30; pnl_per_window paper 0.4184 vs bt 0.0409 D=7.55 n<30; pnl_per_entry paper 2.7197 vs bt 0.5827 D=3.67 n<30 | windows 26, qualified 0
  exec-v1-provisional / C: entries_per_window paper 0.1538 vs bt 0.1659 D=0.07 n<30; fill_rate paper 0.7500 vs bt 0.4715 D=0.59 n<30; pnl_per_window paper 0.0646 vs bt 0.1656 D=0.61 n<30; pnl_per_entry paper 0.5600 vs bt 2.1169 D=0.74 n<30 | windows 26, qualified 0
  exec-v2-2026-11-02 / B: entries_per_window paper 0.1892 vs bt 0.1901 D=0.00 n<30; fill_rate paper 0.7143 vs bt 0.3690 D=0.94 n<30; pnl_per_window paper 0.0078 vs bt 0.0409 D=0.66 n<30; pnl_per_entry paper 0.0574 vs bt 0.5827 D=0.90 n<30 | windows 74, qualified 8
  exec-v2-2026-11-02 / C: entries_per_window paper 0.0811 vs bt 0.1659 D=0.51 n<30; fill_rate paper 1.0000 vs bt 0.4715 D=1.12 n<30; pnl_per_window paper -0.3141 vs bt 0.1656 D=2.90 n<30; pnl_per_entry paper -3.8740 vs bt 2.1169 D=2.83 n<30 | windows 74, qualified 8

Feed events: binance:agg_gap=1, binance:connected=5, binance:data_flowing=5, binance:disconnected=1, clob:connected=5, clob:disconnected=1, clob:tick_size_change=12, gamma:error=1, gamma:ok=5, rtds:connected=5, rtds:disconnected=1, rtds:subscribing=5, telegram:error=1, telegram:ok=4
Feed latency (source ts -> receive; per-minute p50/p95 summarised as median of minutes, max of max):
  binance: n=3415 p50~166 ms p95~176 ms max 12851 ms over 21 min
  clob_book: n=7184 p50~54 ms p95~145 ms max 12876 ms over 21 min
  clob_pc: n=327941 p50~53 ms p95~106 ms max 13049 ms over 21 min
  clob_proc_us: n=350288 p50~10 ms p95~28 ms max 52419 ms over 21 min
  loop_lag_ms: n=11153 p50~0 ms p95~1 ms max 12966 ms over 22 min
  rtds_spot: n=215 p50~1670 ms p95~2137 ms max 2701 ms over 21 min
  rtds_twap: n=215 p50~1744 ms p95~2232 ms max 2703 ms over 21 min