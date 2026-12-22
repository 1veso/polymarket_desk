btc5m PAPER desk — daily report 2026-11-02 (Europe/Berlin)
All figures are SIMULATED paper results (fills are model estimates). Live execution is disabled.

Realized P&L (settled in period): $-6.58
  play A: 1 settled position(s), cost $4.70, fees $0.0000, P&L $-4.70
  play B: 11 settled position(s), cost $105.49, fees $1.2477, P&L $+10.00
  play C: 8 settled position(s), cost $71.35, fees $3.4712, P&L $-11.88
  orders play A: 2 placed, 1 with fills, 0 rejected at go-live
  orders play B: 19 placed, 11 with fills, 0 rejected at go-live
  orders play C: 9 placed, 8 with fills, 0 rejected at go-live
Simulated fills: 21 (374.12 shares, fees $4.7189)

Windows settled in period: 63 | adequately observed v3 1 (coverage undeterminable 45) | v2 52 | strict v1 13 | eligible v3 1 / v2 52 / strict 13 | skipped (no opening ref) 5
Progress toward 500 adequately observed windows (current rule cov-v3-healthy-fresh-nogap, adopted 2026-11-02 21:34 Berlin): 1 observed, 1 eligible, 45 coverage undeterminable (not counted); cov-v2: 52 observed / 52 eligible; strict cov-v1: 13 / 13 (all time)
Forward counters by run epoch (never summed across simulator versions):
  exec-v1-provisional: windows 26 | observed v3 0 (undeterminable 26) / v2 21 / strict 13 | eligible v3 0 / v2 21 / strict 13 | fills 8 | settled positions 8 (5 won) | realized $+7.86
  exec-v2-2026-11-02: windows 37 | observed v3 1 (undeterminable 19) / v2 31 / strict 0 | eligible v3 1 / v2 31 / strict 0 | fills 13 | settled positions 12 (7 won) | realized $-14.44
Decisions: */skip=5, A/enter=1, B/enter=19, C/enter=9
Top reject reasons: leg fair value below bid (64); too late in play A window (58); price not within $15 of reference (48); move below $60 (47); brain unavailable (40)

Account: cash $993.42 | reserved $0.00 | open positions at cost $0.00 | book equity $993.42 (start $1000.00, realized all-time $-6.58)
Reconciliation: OK
Halts: none

Paper vs backtest (D = |paper-bt| / max(|bt|, floor); flag D>0.20; needs >=30 paper entries):
  B: entries_per_window paper 1.4615 vs bt 0.1901 D=6.69 n<30; fill_rate paper 0.5789 vs bt 0.3690 D=0.57 n<30; pnl_per_window paper 0.7695 vs bt 0.0409 D=14.57 n<30; pnl_per_entry paper 0.9094 vs bt 0.5827 D=0.56 n<30
  C: entries_per_window paper 0.6923 vs bt 0.1659 D=3.17 n<30; fill_rate paper 0.8889 vs bt 0.4715 D=0.89 n<30; pnl_per_window paper -0.9139 vs bt 0.1656 D=6.52 n<30; pnl_per_entry paper -1.4851 vs bt 2.1169 D=1.70 n<30

Feed events: binance:agg_gap=3, binance:connected=23, binance:data_flowing=5, binance:disconnected=5, clob:connected=68, clob:disconnected=49, clob:tick_size_change=144, gamma:error=2, gamma:ok=22, rtds:connected=486, rtds:disconnected=467, rtds:subscribing=10, telegram:ok=17
Feed latency (source ts -> receive; per-minute p50/p95 summarised as median of minutes, max of max):
  binance: n=195900 p50~183 ms p95~198 ms max 19404 ms over 313 min
  clob_book: n=203761 p50~69 ms p95~105 ms max 84862 ms over 315 min
  clob_pc: n=10805971 p50~68 ms p95~102 ms max 84939 ms over 315 min
  clob_proc_us: n=6309528 p50~7 ms p95~24 ms max 103613 ms over 178 min
  loop_lag_ms: n=103243 p50~0 ms p95~1 ms max 30662 ms over 179 min
  rtds_spot: n=4335 p50~1720 ms p95~2335 ms max 60083 ms over 303 min
  rtds_twap: n=4335 p50~1807 ms p95~2425 ms max 60088 ms over 303 min
