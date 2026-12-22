# Frozen parameters

Frozen at 2026-11-02T18:24:41+01:00 (Europe/Berlin), after the dev run and BEFORE the held-out run.

Fingerprint: `11ff44ac8882b28d`

Rule: play enabled iff dev P&L > 0 and >= 20 filled orders (decided before any held-out run)

Enabled: ['B', 'C']; dropped: ['A']

```json
{
 "WINDOW": 300,
 "TWAP_LOOKBACK": 60,
 "MIN_VOL_SAMPLES": 300,
 "VOL_LOOKBACK_S": 900,
 "VOL_FLOOR": 1.0,
 "VOL_MULT": 1.0,
 "A_END": 60,
 "B_START": 60,
 "B_END": 180,
 "C_START": 180,
 "C_END": 240,
 "HANDS_OFF": 240,
 "A_UP_BID": 0.47,
 "A_DOWN_BID": 0.48,
 "A_MAX_PAIR": 0.95,
 "A_REPRICE_USD": 20.0,
 "A_MAX_REPRICES": 3,
 "B_MOVE_USD": 60.0,
 "C_BAND_USD": 15.0,
 "C_PRICE_LO": 0.25,
 "C_PRICE_HI": 0.35,
 "MIN_NET_EDGE": 0.03,
 "SLIPPAGE_PER_SHARE": 0.005,
 "BASE_COMMIT": 10.0,
 "MAX_OPEN_COMMIT": 100.0,
 "DAILY_LOSS": 30.0,
 "WEEKLY_LOSS": 100.0,
 "ORDER_LATENCY_MS": 300,
 "CANCEL_LATENCY_MS": 300,
 "SETTLE_DELAY_S": 120,
 "K_ARRIVAL_S": 5,
 "MIN_WINDOW_TRADES": 50,
 "MIN_BN_COVERAGE": 0.95,
 "DEV_DAYS": 20,
 "PARAMS_VERSION": "v1-2026-11-02"
}
```
