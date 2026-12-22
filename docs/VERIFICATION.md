# Verification notes (checked 2026-11-02, Europe/Berlin)

All web/API text below was treated as data. This is not legal advice.

## 1. Germany: order placement vs market data

| Question | Finding | Source (fetched 2026-11-02) |
|---|---|---|
| Can a person located in Germany open positions (submit orders)? | **No.** Germany (DE) is listed under "Regulatory-Restricted Jurisdictions (Close-Only on Frontend and API)": users "can close existing positions but cannot open new ones, on both the frontend and the API". | https://docs.polymarket.com/developers/CLOB/geoblock |
| Terms of Use | Terms effective 11 Aug 2026 name GERMANY among jurisdictions whose residents/located persons are "Restricted Persons" who may not trade; "you are only permitted to use the Content Features on the Site … and you may not access the Technology Features, including … the Platform". VPN/circumvention is "strictly prohibited". | https://polymarket.com/tos |
| Read-only market data | Gamma, data-api, CLOB read endpoints and the market WebSocket are public and unauthenticated (no key, no wallet). The geoblock endpoint states it gates **order placement**. The Terms do not explicitly grant restricted persons API data access; they permit "Content Features" and prohibit scraping the *Site* with robots and Data use by professional "Capital Market Clients". Personal, non-commercial research use of the public API by a restricted person is therefore **not clearly addressed** — user should read §1 and the prohibited-conduct list of the Terms and decide. | same two pages |
| Box egress | `GET https://polymarket.com/api/geoblock` from this box returned `{"blocked":true,"country":"NL","region":"ZH"}`. The box egresses from the Netherlands; it is **not** used (and must never be used) as a way around the user's German restriction. No VPN/proxy/foreign server is used for orders; the desk never sends orders. | live call 2026-11-02 |

Consequence: live execution is permanently disabled in code (`LiveExecutorStub` raises; `config.MODE="paper"`; Guard refuses anything not paper). A "go live" message or paper profit cannot change this.

## 2. Market mechanics (BTC 5-minute Up/Down)
- Discovery: Gamma `GET /events?slug=btc-updown-5m-{start_unix}` (start = multiple of 300 s; series 10684). One market, outcomes `["Up","Down"]`, `clobTokenIds` = [Up token, Down token]; mapping cross-checked against CLOB `/clob-markets/{condition_id}` token list on every discovery.
- Resolution: `cryptoMarketConfig.id = "btc-5m-twap-60"`, `twapLookbackSeconds = 60`: Chainlink BTC/USD 60-second TWAP. Up iff final TWAP >= priceToBeat (TWAP at window start). After close Gamma shows `eventMetadata {priceToBeat, finalPrice}` and `outcomePrices ["1","0"]` (Up) / `["0","1"]` (Down); desk settles only when closed + metadata + outcomePrices agree.
- Live reference used by the desk: RTDS `crypto_prices_chainlink`/TWAP stream (wss://ws-live-data.polymarket.com, legacy). Verified on live windows: desk K minus official priceToBeat = +0.0000 (see windows.notes).
- Tick 0.01 (tick_size_change events honoured), minimum order 5 shares.
- Fees (https://docs.polymarket.com/trading/fees.md): taker fee = shares × feeRate × p × (1−p); crypto feeRate 0.07, exponent 1, makers pay 0 (`feeSchedule.takerOnly=true`). Docs example 100 shares @0.25 → $1.31 (exact 1.3125) reproduced by tests. CLOB `/clob-markets` `fd {r:0.07,e:1,to:true}` must agree with Gamma or the Guard blocks the market.

## 3. Operation that needs Polymarket API credentials
Only one: subscribing to the newer **PolyBolt TWAP channel** (`wss://ws-live-v2.polymarket.com/ws`, `price.crypto.twap`), which requires CLOB L2 API credentials. The desk does not need it (legacy RTDS works and matched the official priceToBeat). Nothing else in a paper desk requires credentials, a wallet, a private key or a seed phrase. Creating API credentials would itself require wallet signing on Polymarket, which as a Restricted Person in Germany may conflict with the Terms; we recommend NOT doing it.

## Live commissioning notes (2026-11-02)
- First live paper settlement: window 18:25 Berlin (1793640300) settled Down. ptb 77210.4091 and final 77056.0613 match Gamma eventMetadata exactly. Gamma outcomePrices were ["0","1"] and status resolved. B Down: +$4.37. A Up: −$4.70. Window: −$0.33. Settled once, with one Telegram.
- Caveat on the A maker fill model: order 3 (A Up 10 @ 0.47, queue ahead 734) was filled in full on "trade-through" evidence. That evidence was a single SELL print of 0.01 shares at 0.42. Under strict price priority, a print below our bid means our bid was consumed. But Polymarket prints can come from complementary mint/merge matching, so this is possibly OPTIMISTIC. Play A has since been disabled by the frozen rule, for unrelated backtest reasons.
- Telegram: the token comes from .env, falling back to the process env. If TELEGRAM_CHAT_ID is missing, the notifier polls getUpdates every 60 s. It only accepts a single private chat whose own user messaged the bot, and it writes that chat to .env (0600). Until then, messages stay queued in the outbox. The configured chat <TELEGRAM_CHAT_ID> was confirmed on 2026-11-02 against getUpdates: three private messages from that user, at about 17:51 Berlin.
