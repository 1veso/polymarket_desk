"use strict";
(() => {
const $ = id => document.getElementById(id);
const RM = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const TZ = "Europe/Berlin";
const fT = new Intl.DateTimeFormat("en-GB", {timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false});
const fHM = new Intl.DateTimeFormat("en-GB", {timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false});
const fD = new Intl.DateTimeFormat("en-GB", {timeZone: TZ, day: "2-digit", month: "short"});
const U = "Unavailable";
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const ok = v => v !== null && v !== undefined && !(typeof v === "number" && !isFinite(v));
const usd = (v, d = 2) => ok(v) ? (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}) : U;
const sgn = (v, d = 2) => ok(v) ? (v >= 0 ? "+" : "-") + "$" + Math.abs(v).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}) : U;
const cls = v => !ok(v) ? "" : v > 0 ? "pos" : v < 0 ? "neg" : "";
const cents = v => { if (!ok(v)) return "—"; const c = v * 100; return (Math.abs(c - Math.round(c)) < 1e-6 ? c.toFixed(0) : c.toFixed(1)) + "¢"; };
const px = v => ok(v) ? v.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}) : U;
const t = ms => ok(ms) ? fT.format(new Date(ms)) : "—";
const hm = s => fHM.format(new Date(s * 1000));
const age = ms => !ok(ms) ? U : ms < 1000 ? ms.toFixed(0) + " ms" : ms < 120000 ? (ms / 1000).toFixed(1) + " s" : ms < 7200000 ? Math.round(ms / 60000) + " min" : (ms / 3600000).toFixed(1) + " h";
const short = s => !s ? "" : String(s).length > 12 ? String(s).slice(0, 5) + "…" + String(s).slice(-3) : String(s);

let S = null, skew = 0, lastOk = 0, failing = false, period = "run", filter = "all", rejScope = "epoch", paused = false;
let firstLoad = true, pendingNew = 0, lastComp = {};
const SEEN_KEY = "pmdesk.seen.v1";
let seen = new Set(); try { seen = new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]")); } catch (e) {}
const saveSeen = () => { try { localStorage.setItem(SEEN_KEY, JSON.stringify([...seen].slice(-800))); } catch (e) {} };
const nowSrv = () => Date.now() + skew;

// ---------- data
async function poll() {
  try {
    const r = await fetch("/api/snapshot", {cache: "no-store", credentials: "same-origin"});
    if (r.status === 401) { setConn("bad", "access link required"); failing = true; return; }
    if (!r.ok) throw new Error("HTTP " + r.status);
    const j = await r.json();
    skew = j.server_ms - Date.now(); lastOk = Date.now(); failing = false;
    S = j; render(); setConn("ok", "live · 1 s");
  } catch (e) { failing = true; setConn("bad", "disconnected"); banners(); }
}
function setConn(c, txt) { const el = $("conn"); el.className = "conn " + c; $("connTxt").textContent = txt; }
setInterval(poll, 1000); poll();
setInterval(() => { if (S) { tickClock(); banners(); } }, 250);

// ---------- banners: three distinct failure states
function banners() {
  const b = [];
  const dashAge = Date.now() - lastOk;
  if (failing && lastOk) b.push(["bad", `DASHBOARD DISCONNECTED — cannot reach the dashboard server for ${age(dashAge)}. Showing last values received at ${t(lastOk + skew)}.`]);
  else if (failing && !lastOk) b.push(["bad", "DASHBOARD DISCONNECTED — no data received yet."]);
  if (S) {
    const e = S.engine || {};
    if (!e.available) b.push(["bad", `ENGINE UNAVAILABLE — trading service heartbeat ${ok(e.heartbeat_age_ms) ? age(e.heartbeat_age_ms) + " old (last " + t(e.heartbeat_ms) + ")" : "missing"}. Values below are the last recorded state.`]);
    else if (!S.live_market_data) {
      const f = S.freshness || {};
      b.push(["warn", `FEED CONNECTED BUT STALE — engine running; Binance ${age(f.binance_age_ms)}, Chainlink ref ${age(f.twap_age_ms)}, order book ${age(f.book_age_ms)} since last update.`]);
    }
    if (S.build_error) b.push(["warn", "Snapshot read error — showing previous snapshot: " + S.build_error]);
    if (S.risk && S.risk.halts && S.risk.halts.length) b.push(["bad", "GUARD HALT — " + S.risk.halts.join(" · ")]);
  }
  const html = b.map(([c, m]) => `<div class="banner ${c}">${esc(m)}</div>`).join("");
  if ($("banners").innerHTML !== html) $("banners").innerHTML = html;
  const stale = failing || (S && !(S.engine || {}).available);
  document.querySelector("main").classList.toggle("stale", !!stale);
}

// ---------- render
function render() {
  const a = S.account || {}, e = S.engine || {}, m = S.market || {};
  $("liveBadge").hidden = !S.live_market_data; $("staleBadge").hidden = !!S.live_market_data;
  // hero
  $("equity").textContent = usd(a.equity_marked_at_bid);
  const ce = a.current_epoch || {};
  $("epochNet").innerHTML = ce.label ? `<span class="muted">${esc(ce.label)} net P&amp;L</span> <span class="big num ${cls(ce.net)}">${sgn(ce.net)}</span>
     <span class="num ${cls(ce.net)}">(${ok(ce.net_pct) ? (ce.net_pct >= 0 ? "+" : "") + ce.net_pct.toFixed(2) + "%" : U})</span>
     <span class="muted small">vs ${usd(ce.baseline)} carried-in baseline</span>` : U;
  $("cash").textContent = usd(a.free_cash); $("reserved").textContent = usd(a.reserved_cash); $("openv").textContent = usd(a.open_value_at_bid);
  $("realized").textContent = sgn(a.realized); $("realized").className = "num " + cls(a.realized);
  $("unreal").textContent = sgn(a.unrealized_at_bid); $("unreal").className = "num " + cls(a.unrealized_at_bid);
  $("fees").textContent = usd(a.fees_total);
  const eps = (a.epochs || []).slice().reverse();
  $("epochs").innerHTML = eps.map(x => `<div class="ep ${x.provisional ? "prov" : "cur"}">
     <h3><span>${esc(x.label)}</span><span class="tag">${x.provisional ? "PROVISIONAL" : "CURRENT"}</span></h3>
     <div class="r">Realized <b class="num ${cls(x.realized)}">${sgn(x.realized)}</b></div>
     <div class="r">Wins / losses <b class="num">${x.wins} / ${x.losses}</b></div>
     <div class="r">Fees <b class="num">${usd(x.fees)}</b></div>
     ${(a.strategies || []).filter(q => q.epoch === x.label).map(q => `<div class="r"><span>Play ${esc(q.play)} · ${q.wins}W/${q.losses}L</span><b class="num ${cls(q.net_pnl)}">${sgn(q.net_pnl)}</b></div>`).join("")}
     <div class="note">Net includes fees · all trades, no coverage filter</div>
     <div class="r">Orders · fills <b class="num">${x.orders} · ${x.fills}</b></div></div>`).join("") +
     `<p class="note" style="grid-column:1/-1">Equity combines both versions on the real $${(a.start_balance ?? 0).toFixed(0)} start balance. exec-v1 results are provisional (pre-repair fill simulator) and are not part of the ${esc(ce.label || "current")} P&amp;L. ${a.marks_stale ? `${a.marks_stale} open position(s) have no fresh bid (market closed, awaiting settlement) — marked at last bid.` : ""} ${a.identity_ok === false ? '<b class="neg">Ledger identity check FAILED</b>' : "Ledger identity check ok."}</p>`;
  chart();
  // market
  renderMarket(m);
  ticker(m);
  comps();
  log();
  positions();
  rejections();
  risk();
  trial();
  ops();
  toasts();
  tickClock();
  banners();
}

function renderMarket(m) {
  $("mktTimes").textContent = m.start_s ? `${hm(m.start_s)}–${hm(m.end_s)} Berlin` : "—";
  const n = $("mktName");
  if (m.url) { n.href = m.url; n.textContent = `BTC Up or Down · ${hm(m.start_s)}–${hm(m.end_s)}`; n.title = m.question || ""; }
  else { n.removeAttribute("href"); n.textContent = "Market not discovered yet"; }
  const sd = (b, el, sub) => { $(el).textContent = b ? `${cents(b.bid)} / ${cents(b.ask)}` : U; $(sub).textContent = b ? `bid / ask · ${age(nowSrv() - b.recv_ms)}` : "no book"; };
  sd(m.up, "upPx", "upSub"); sd(m.down, "downPx", "downSub");
  $("ptb").textContent = ok(m.ptb) ? "$" + px(m.ptb) : (m.ptb_status === "pending" ? "Pending" : U);
  $("ptbSrc").textContent = m.ptb_status === "ok" ? "Chainlink TWAP-60 at open" : `reference ${m.ptb_status || "unavailable"}`;
  const tw = m.twap;
  $("twap").textContent = tw ? "$" + px(tw.value) : U; $("twapSrc").textContent = tw ? `TWAP-60 · RTDS · ${age(nowSrv() - tw.recv_ms)}` : "—";
  const bn = m.binance_bar;
  $("bn").textContent = bn ? "$" + px(bn.close) : U; $("bnSrc").textContent = bn ? `last trade · ${age(nowSrv() - bn.recv_ms)}` : "—";
  const pl = m.plays || {}; const lab = {disabled: "DISABLED", waiting: "WAITING", evaluating: "ELIGIBLE", entered: "ENTERED", rejected: "REJECTED", outside_window: "OUTSIDE WINDOW", hands_off: "HANDS OFF"};
  $("plays").innerHTML = ["A", "B", "C"].map(k => { const p = pl[k] || {}; let d;
    if (p.state === "disabled") d = "frozen backtest rule";
    else if (p.last_action) d = (ok(p.p) ? `p ${(p.p * 100).toFixed(1)}%` : "") + (ok(p.edge) ? ` · edge ${(p.edge >= 0 ? "+" : "") + (p.edge * 100).toFixed(1)}¢` : "") + ((!ok(p.p) && p.last_reason) ? p.last_reason : "");
    else d = p.window ? `window ${p.window[0]}–${p.window[1]} s` : "";
    return `<div class="play"><div class="h">Play ${k}<span class="st ${p.state}">${lab[p.state] || esc(p.state || U)}</span></div><div class="d" title="${esc(p.last_reason || "")}">${esc(d || "—")}${p.side ? " · " + esc(p.side) : ""}</div></div>`; }).join("");
}
function tickClock() {
  const m = S.market || {}; if (!m.end_s) return;
  const now = nowSrv() / 1000; let rem = m.end_s - now; let el = now - m.start_s;
  if (rem < 0) { rem = 0; el = 300; }
  const mm = Math.floor(rem / 60), ss = Math.floor(rem % 60);
  const cd = $("countdown"); cd.textContent = `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
  const ph = m.phases || {}; const ho = el >= (ph.HANDS_OFF ? ph.HANDS_OFF[0] : 240);
  cd.classList.toggle("final", ho); $("handsoff").hidden = !ho;
  $("cursor").style.left = `calc(${Math.min(100, el / 3)}% - 1px)`;
  const segs = [["seg-a", "A"], ["seg-b", "B"], ["seg-c", "C"], ["seg-h", "HANDS_OFF"]];
  for (const [c, k] of segs) { const r = ph[k]; const on = r && el >= r[0] && el < r[1]; document.querySelector("." + c).classList.toggle("on", !!on); }
  $("lastUpd").textContent = "updated " + t(S.server_ms);
}

// ---------- ticker
let tickerSig = "";
function ticker(m) {
  const f = S.freshness || {}, e = S.engine || {};
  const it = [
    ["Binance BTC/USDT", m.binance_bar ? "$" + px(m.binance_bar.close) : U, age(f.binance_age_ms)],
    ["Chainlink TWAP-60", m.twap ? "$" + px(m.twap.value) : U, "RTDS · " + age(f.twap_age_ms)],
    ["Price to beat", ok(m.ptb) ? "$" + px(m.ptb) : U, "TWAP-60 @ open"],
    ["UP", m.up ? `${cents(m.up.bid)} / ${cents(m.up.ask)}` : U, "bid / ask"],
    ["DOWN", m.down ? `${cents(m.down.bid)} / ${cents(m.down.ask)}` : U, "bid / ask"],
    ["Book", age(f.book_age_ms), "CLOB"],
    ["Time left", m.end_s ? Math.max(0, Math.round(m.end_s - nowSrv() / 1000)) + " s" : U, ""],
    ["Engine", e.available ? (e.status || "").toUpperCase() : "UNAVAILABLE", "hb " + age(e.heartbeat_age_ms)],
  ];
  const html = it.map(([k, v, s]) => `<span class="ti"><span class="muted">${esc(k)}</span><b class="num">${esc(v)}</b><small>${esc(s)}</small></span>`).join("");
  if (html === tickerSig) return; tickerSig = html;
  $("track").innerHTML = RM ? html : html + html;
}

// ---------- components
const ICON = {
  watcher: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
  brain: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 18l4-6 4 3 4-7 4 4"/><circle cx="20" cy="12" r="1.5" fill="currentColor"/></svg>',
  guard: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/></svg>',
  executor: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg>'};
function comps() {
  const c = S.components || {}, e = S.engine || {}, f = S.freshness || {};
  const feeds = e.feeds || {};
  const fd = Object.entries(feeds).map(([k, v]) => `${k} ${Array.isArray(v) ? v[0] : v}`).join(" · ");
  const fresh = S.live_market_data;
  const w = c.watcher || {}, b = c.brain || {}, g = c.guard || {}, x = c.executor || {};
  const mk = ms => ms ? `<span class="mono">${t(ms)}</span> ` : "";
  const rows = [
    ["watcher", "Watcher", "discovers markets & feeds", "#00E5FF", fresh ? "" : "w",
      `${fresh ? "feeds fresh" : "feeds stale"} · ${fd || U}`, `${w.markets_discovered ?? "—"} mkts`, S.freshness && S.market && S.market.binance_bar ? S.market.binance_bar.recv_ms : null],
    ["brain", "Brain", "probability & edge", "#D500F9", "",
      b.last_ms ? `${mk(b.last_ms)}Play ${esc(b.play)} ${esc(b.action)}${ok(b.p) ? ` · p ${(b.p * 100).toFixed(1)}%` : ""}${ok(b.edge) ? ` · edge ${(b.edge * 100).toFixed(1)}¢` : ""} — ${esc(b.reason)}` : "idle — no evaluations yet",
      `${b.evaluations_today ?? 0} evals`, b.last_ms],
    ["guard", "Guard", "risk rules", "#FF5252", (g.halts || []).length ? "b" : "",
      (g.halts || []).length ? "HALTED: " + esc(g.halts.join(", ")) : g.last_ms ? `${mk(g.last_ms)}Play ${esc(g.play)} ${esc(g.verdict)}${g.verdict === "rejected" ? " — " + esc(g.reason) : ""}` : "idle — monitoring limits",
      (g.halts || []).length ? `${g.halts.length} halt` : "0 halts", g.last_ms],
    ["executor", "Executor", "paper orders", "#00E676", "",
      x.last ? `${mk(x.last.ts_ms)}${esc(x.last.message)}` : "idle — no paper orders yet", `${x.fills ?? 0} fills`, x.last && x.last.ts_ms],
  ];
  const el = $("comps");
  if (!el.children.length) el.innerHTML = rows.map(r => `<div class="comp" id="c-${r[0]}" style="--c:${r[3]}"><div class="ic">${ICON[r[0]]}</div><div style="min-width:0"><div class="t"><span class="dot"></span>${r[1]} <small>/ ${r[2]}</small></div><div class="a"></div></div><span class="cnt"></span></div>`).join("");
  for (const r of rows) {
    const row = $("c-" + r[0]); row.querySelector(".dot").className = "dot " + r[4];
    row.querySelector(".a").innerHTML = r[5]; row.querySelector(".a").title = row.querySelector(".a").textContent; row.querySelector(".cnt").textContent = r[6];
    if (lastComp[r[0]] && r[7] && r[7] !== lastComp[r[0]] && !RM) { const ic = row.querySelector(".ic"); ic.classList.remove("pulse"); void ic.offsetWidth; ic.classList.add("pulse"); }
    lastComp[r[0]] = r[7] || lastComp[r[0]];
  }
}

// ---------- decision stream
const FILT = {all: () => true, trades: e => ["signal", "order", "fill", "cancel", "settle"].includes(e.kind),
  rejections: e => e.kind === "reject" || e.kind === "shadow" || e.kind === "skip", faults: e => ["fault", "recovered", "feed_down", "feed_up", "feed_flap"].includes(e.kind)};
const VERB = {signal: "signal", order: "order", fill: "fill", cancel: "cancel", settle: "settle", reject: "rejected", shadow: "shadow", skip: "skip",
  fault: "fault", recovered: "recovered", feed_down: "feed down", feed_up: "feed up", feed_flap: "feed flap", market: "observed", reference: "reference", resolution: "resolved"};
let shownIds = new Set(), logSig = "";
function log() {
  if (paused) { const n = (S.events || []).filter(e => !shownIds.has(e.id + ":" + e.count)).length; $("newmsg").hidden = !n; $("newmsg").textContent = `${n} new event(s) — paused`; return; }
  $("newmsg").hidden = true;
  const ev = (S.events || []).filter(FILT[filter]).slice(0, 120);
  const sig = filter + ev.map(e => e.id + ":" + e.count + ":" + e.ts_ms).join("|");
  if (sig === logSig) return;
  const first = !logSig; logSig = sig;
  $("loglist").innerHTML = ev.map(e => {
    const isNew = !first && !shownIds.has(e.id + ":" + e.count) && !RM;
    const mkt = e.market_start ? hm(e.market_start) + (e.side ? "/" + e.side : "") + (e.play ? " " + e.play : "") : "";
    return `<li class="k-${e.kind}${isNew ? " new" : ""}"><span class="ts">[${t(e.ts_ms)}]</span><span class="c ${esc(e.comp)}">${esc(e.comp)}</span>
      <span class="m">${esc(VERB[e.kind] || e.kind)} ${mkt ? `<span class="mono muted">${esc(mkt)}</span> ` : ""}- ${esc(e.message)}</span>${e.count > 1 ? `<span class="x">×${e.count}</span>` : ""}</li>`; }).join("") ||
    `<li><span class="m muted">No events in this filter yet.</span></li>`;
  shownIds = new Set((S.events || []).map(e => e.id + ":" + e.count));
}
for (const b of $("filter").querySelectorAll("button")) b.onclick = () => { filter = b.dataset.f; $("filter").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); logSig = "x"; if (S) log(); };
$("pause").onclick = () => { paused = !paused; $("pause").setAttribute("aria-pressed", paused); $("pause").textContent = paused ? "Resume" : "Pause"; if (!paused && S) { logSig = "x"; log(); } };

// ---------- toasts (dedup by event id; nothing replays after a refresh)
function toasts() {
  const ev = S.events || [];
  const kinds = {fill: "PAPER FILL", settle: "SETTLED", fault: "FAULT", recovered: "RECOVERED"};
  if (firstLoad) { ev.forEach(e => seen.add(e.id)); saveSeen(); firstLoad = false; return; }
  const fresh = ev.filter(e => kinds[e.kind] && !seen.has(e.id)).reverse();
  ev.forEach(e => seen.add(e.id)); if (fresh.length) saveSeen();
  for (const e of fresh.slice(-3)) {
    const d = document.createElement("div"); const win = e.kind === "settle" ? (e.value >= 0 ? "win" : "loss") : "";
    d.className = `toast ${e.kind} ${win}`; d.textContent = `${kinds[e.kind]} · ${e.message}`;
    $("toasts").appendChild(d); setTimeout(() => d.remove(), RM ? 3000 : 3300);
    if (e.kind === "settle" && ok(e.value) && !RM) {   // profit notification only on realized settlement
      const p = document.createElement("div"); p.className = "floatpill " + win; p.textContent = sgn(e.value);
      $("floatwrap").appendChild(p); setTimeout(() => p.remove(), 1400);
    }
  }
}

// ---------- positions
function positions() {
  const ps = S.open_positions || [], os = S.open_orders || [];
  $("posCount").textContent = `${ps.length} open · ${os.length} working`;
  const now = nowSrv() / 1000;
  const remain = end => { const r = end - now; return r > 0 ? `${Math.floor(r / 60)}:${String(Math.floor(r % 60)).padStart(2, "0")} left` : "closed · awaiting settlement"; };
  let h = os.map(o => `<div class="poscard"><div class="h"><span>Play ${esc(o.play)} · ${esc(o.outcome)} · <span class="mono muted">#${o.id}</span></span><span class="pill sm warn">${esc(o.status).toUpperCase()}</span></div>
    <div class="g"><div><span>Requested</span>${o.shares} sh</div><div><span>Filled</span>${o.filled} sh</div><div><span>Limit</span>${cents(o.price)}</div>
    <div><span>Reserved</span>${usd(o.reserved)}</div><div><span>Fees</span>${usd(o.fees, 4)}</div><div><span>Market</span>${hm(o.market_start)} · ${remain(o.market_start + 300)}</div></div></div>`).join("");
  h += ps.map(p => `<div class="poscard"><div class="h"><span>Play ${esc(p.play)} · ${esc(p.outcome)} · <span class="mono muted">${hm(p.market_start)}–${hm(p.end_s)}</span></span><span class="pill sm ok">FILLED</span></div>
    <div class="g"><div><span>Shares</span>${p.shares}</div><div><span>Entry</span>${cents(p.cost / p.shares)}</div><div><span>Cost</span>${usd(p.cost)}</div>
    <div><span>Fees</span>${usd(p.entry_fees, 4)}</div><div><span>Mark (bid ${cents(p.best_bid)})</span>${usd(p.value_at_bid)}</div><div><span>Unrealized</span><b class="${cls(p.unrealized_at_bid)}">${sgn(p.unrealized_at_bid)}</b></div>
    <div style="grid-column:1/-1"><span>Remaining</span>${remain(p.end_s)}</div></div></div>`).join("");
  $("positions").innerHTML = h || `<div class="empty">No open positions — scanning for qualifying entries.</div>`;
}

// ---------- rejections
function rejections() {
  const r = S.rejections || {}; const rows = (r.scopes || {})[rejScope] || [];
  const max = Math.max(1, ...rows.map(x => x[1]));
  $("rejgrid").innerHTML = rows.map(([l, n]) => `<div class="rc"><div class="bar" style="width:${(n / max * 100).toFixed(1)}%"></div><div class="n num">${n}</div><div class="l">${esc(l)}</div></div>`).join("") ||
    `<div class="empty" style="grid-column:1/-1">No rejections recorded in this scope.</div>`;
  const sh = (r.scopes || {})[rejScope + "_shadowA"];
  $("rejDef").textContent = `Counts = ${r.definition || ""}. ${ok(sh) ? `Play A shadow evaluations in this scope: ${sh}.` : ""}`;
}
for (const b of $("rejScope").querySelectorAll("button")) b.onclick = () => { rejScope = b.dataset.s; $("rejScope").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); if (S) rejections(); };

// ---------- risk
function meter(label, val, max, txt, cl) { const pct = ok(val) && max ? Math.max(0, Math.min(100, val / max * 100)) : 0;
  return `<div class="row"><div class="top2"><span>${label}</span><b class="num">${txt}</b></div><div class="meter"><i class="${cl || ""}" style="width:${pct}%"></i></div></div>`; }
function risk() {
  const r = S.risk || {}; const halts = r.halts || [];
  const hp = $("haltPill"); hp.textContent = halts.length ? "HALTED" : "NO HALT"; hp.className = "pill sm " + (halts.length ? "bad" : "ok");
  const dr = r.daily_remaining, wr = r.weekly_remaining;
  $("risk").innerHTML =
    `<div class="kvs"><div><span>Stake per entry</span><b class="num">${usd(r.base_commit)}</b></div><div><span>Min net edge</span><b class="num">${ok(r.min_net_edge) ? (r.min_net_edge * 100).toFixed(0) + "¢" : U}</b></div></div>` +
    meter("Open + reserved commitment", r.open_commitment, r.max_open_commit, `${usd(r.open_commitment)} / ${usd(r.max_open_commit, 0)}`, (r.open_commitment / r.max_open_commit) > .8 ? "w" : "c") +
    meter("Daily loss allowance remaining", Math.min(dr, r.daily_loss_limit), r.daily_loss_limit, `${usd(dr)} <span class="muted small">(limit ${usd(r.daily_loss_limit, 0)}, realized today ${sgn(r.realized_today)})</span>`, dr < r.daily_loss_limit * .3 ? "b" : "") +
    meter("Weekly loss allowance remaining", Math.min(wr, r.weekly_loss_limit), r.weekly_loss_limit, `${usd(wr)} <span class="muted small">(limit ${usd(r.weekly_loss_limit, 0)})</span>`, wr < r.weekly_loss_limit * .3 ? "b" : "") +
    `<div class="row"><div class="top2"><span>Halt state</span><b class="${halts.length ? "neg" : "pos"}">${halts.length ? esc(halts.join(" · ")) : "none — trading allowed"}</b></div></div>` +
    `<p class="def">Remaining = ${esc(r.remaining_definition || "")}. Figures come from Guard's own ledger reads; the dashboard adds no risk logic.</p>`;
}

// ---------- trial
function trial() {
  const tr = S.trial || {}, a = S.account || {}; const cur = (a.epochs || []).slice(-1)[0] || {};
  const fp = tr.fingerprint || {};
  $("ver").textContent = `${fp.sim || "—"} · code ${fp.code || "—"}`;
  $("trial").innerHTML = meter(`Qualified windows (${esc(tr.coverage_rule || "")})`, tr.observed_v3, tr.target, `${tr.observed_v3 ?? U} / ${tr.target}`, "") +
    `<div class="kvs" style="margin-top:8px">
      <div><span>Windows recorded</span><b class="num">${tr.windows_recorded ?? U}</b><small>settled ${tr.windows_settled ?? U}</small></div>
      <div><span>v3 undeterminable</span><b class="num amb">${tr.undeterminable_v3 ?? U}</b><small>legacy windows lacking evidence</small></div>
      <div><span>Observed (v2 rule)</span><b class="num">${tr.observed_v2 ?? U}</b><small>strict v1: ${tr.observed_v1 ?? U}</small></div>
      <div><span>Strategy / params</span><b style="font-size:12px">${esc(tr.strategy)}</b><small>${esc(tr.params)}</small></div>
      <div><span>${esc(cur.label || "current")} orders · fills</span><b class="num">${cur.orders ?? U} · ${cur.fills ?? U}</b><small>since ${cur.from_market ? fD.format(new Date(cur.from_market * 1000)) + " " + hm(cur.from_market) : "—"}</small></div>
      <div><span>${esc(cur.label || "current")} settled</span><b class="num">${cur.settled ?? U}</b><small>${cur.wins ?? 0} W / ${cur.losses ?? 0} L</small></div>
    </div><p class="def">A window counts toward the 500-window target only when it settles and the current coverage rule can verify it was observed (healthy subscription, fresh data, no gap, fresh Chainlink reference). Windows recorded before the evidence existed are undeterminable, not passed.</p>`;
}

// ---------- ops
function ops() {
  const e = S.engine || {}, f = S.freshness || {}, L = f.limits || {};
  const k = (l, v, s, c) => `<div><span>${l}</span><b class="${c || ""}">${v}</b><small>${s || ""}</small></div>`;
  const fr = (v, lim) => !ok(v) ? "amb" : v <= lim ? "pos" : "amb";
  const n = e.trading_process_count;
  $("ops").innerHTML = `<div class="kvs">` +
    k("Engine heartbeat", e.available ? "OK · " + age(e.heartbeat_age_ms) : "UNAVAILABLE", `${esc(e.status || "")} · pid ${e.pid ?? "—"} · ${t(e.heartbeat_ms)}`, e.available ? "pos" : "neg") +
    k("Trading processes", ok(n) ? String(n) : U, n === 1 ? "exactly one (expected)" : "expected exactly 1", n === 1 ? "pos" : "neg") +
    k("Binance freshness", age(f.binance_age_ms), `${esc(f.binance_age_source || "")} · desk decision limit ${age(L.binance_ms)}`, fr(f.binance_age_ms, L.binance_ms || 2000)) +
    k("Chainlink reference", age(f.twap_age_ms), `TWAP-60 via RTDS · limit ${age(L.twap_ms)}`, fr(f.twap_age_ms, L.twap_ms || 30000)) +
    k("Order book", age(f.book_age_ms), `CLOB · limit ${age(L.book_ms)}`, fr(f.book_age_ms, L.book_ms || 5000)) +
    k("Dashboard link", failing ? "DISCONNECTED" : "connected", `poll 1 s · build ${S.build_ms ?? "—"} ms`, failing ? "neg" : "pos") +
    k("Service started", e.started_ms ? t(e.started_ms) : U, e.started_ms ? fD.format(new Date(e.started_ms)) : "", "") +
    k("Loop / CLOB lag", `${ok(e.loop_lag_ms) ? e.loop_lag_ms + " ms" : U}`, `clob ${ok(e.clob_lag_ms) ? e.clob_lag_ms + " ms" : U}`, "") + `</div>`;
}

// ---------- chart (hand-drawn SVG; recorded observations only)
let chartPts = [];
function chart() {
  const svg = $("svg"), box = $("chart"); const W = box.clientWidth, H = box.clientHeight; if (!W) return;
  const eq = S.equity || {}, a = S.account || {}, ce = a.current_epoch || {};
  const now = S.server_ms;
  let from;
  if (period === "run") from = (ce.from_market || 0) * 1000;
  else if (period === "today") { const d = new Date(now); const berl = new Date(d.toLocaleString("en-US", {timeZone: TZ})); from = now - ((berl.getHours() * 3600 + berl.getMinutes() * 60 + berl.getSeconds()) * 1000); }
  else from = 0;
  const snaps = (eq.snapshots || []).filter(p => p[0] >= from).map(p => [p[0], p[1]]);
  const led = (eq.ledger || []).filter(p => p[0] >= from);
  // ledger series: carry the level in force at `from`, extend to now (step line)
  const before = (eq.ledger || []).filter(p => p[0] < from).slice(-1)[0];
  const ledPts = (before ? [[from, before[1]]] : []).concat(led); if (ledPts.length) ledPts.push([now, ledPts[ledPts.length - 1][1]]);
  if (period === "hist" && ledPts.length) from = ledPts[0][0];
  const all = snaps.concat(ledPts);
  $("chartEmpty").hidden = all.length >= 2;
  if (all.length < 2) { svg.innerHTML = ""; $("chartEmpty").textContent = "Recording equity observations — the chart fills in as snapshots accumulate (every 15 s). No synthetic history is drawn."; return; }
  const x0 = Math.min(from || all[0][0], ...all.map(p => p[0])), x1 = now;
  let y0 = Math.min(...all.map(p => p[1])), y1 = Math.max(...all.map(p => p[1]));
  const padY = Math.max(0.5, (y1 - y0) * 0.15); y0 -= padY; y1 += padY;
  const L = 6, R = 48, T = 12, B = 20;
  const X = v => L + (v - x0) / Math.max(1, x1 - x0) * (W - L - R), Y = v => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
  const path = pts => pts.map((p, i) => (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join(" ");
  const step = pts => pts.map((p, i) => i ? `H${X(p[0]).toFixed(1)} V${Y(p[1]).toFixed(1)}` : `M${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join(" ");
  // marked-equity snapshots are the main line once they cover most of the period; until then the ledger's realized-equity steps are
  const span = Math.max(1, now - (period === "hist" && ledPts.length ? ledPts[0][0] : from || now));
  const snapCover = snaps.length >= 2 ? (snaps[snaps.length - 1][0] - snaps[0][0]) / span : 0;
  const main = (snapCover >= 0.5 || ledPts.length < 2) ? snaps : ledPts; const mainStep = main === ledPts;
  const d = mainStep ? step(main) : path(main);
  const last = main[main.length - 1];
  let g = `<defs><linearGradient id="fillg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#00E676" stop-opacity=".28"/><stop offset="1" stop-color="#00E676" stop-opacity="0"/></linearGradient>
    <filter id="glow" x="-20%" y="-50%" width="140%" height="200%"><feGaussianBlur stdDeviation="2.5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>`;
  // grid + y labels
  for (let i = 0; i <= 3; i++) { const v = y0 + (y1 - y0) * (i / 3); const yy = Y(v); g += `<line x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}" stroke="#ffffff" stroke-opacity=".05"/><text class="axis" x="${W - R + 4}" y="${yy + 3}">${v.toFixed(v > 9999 ? 0 : 1)}</text>`; }
  // x labels
  const n = Math.max(2, Math.floor((W - L - R) / 90));
  for (let i = 0; i <= n; i++) { const v = x0 + (x1 - x0) * i / n; const anchor = i === 0 ? "start" : i === n ? "end" : "middle"; g += `<text class="axis" x="${X(v)}" y="${H - 5}" text-anchor="${anchor}">${(x1 - x0) > 86400000 * 1.5 ? fD.format(new Date(v)) : fHM.format(new Date(v))}</text>`; }
  // version boundaries
  for (const ep of a.epochs || []) { const b = ep.from_market * 1000; if (b > x0 && b < x1) g += `<line x1="${X(b)}" x2="${X(b)}" y1="${T - 6}" y2="${H - B}" stroke="#FFB300" stroke-opacity=".55" stroke-dasharray="3 3"/><text class="axis" x="${X(b) + 3}" y="${T + 2}" fill="#FFB300">${esc(ep.label.replace(/-2026.*/, ""))}</text>`; }
  // baseline (real carried-in baseline for the run view)
  if (period === "run" && ok(ce.baseline) && ce.baseline > y0 && ce.baseline < y1) g += `<line x1="${L}" x2="${W - R}" y1="${Y(ce.baseline)}" y2="${Y(ce.baseline)}" stroke="#A1A1AA" stroke-opacity=".35" stroke-dasharray="2 4"/>`;
  if (!mainStep && ledPts.length >= 2) g += `<path d="${step(ledPts)}" fill="none" stroke="#7C7C8A" stroke-width="1.2" stroke-dasharray="4 3"/>`;
  if (mainStep && snaps.length >= 2) g += `<path d="${path(snaps)}" fill="none" stroke="#00E5FF" stroke-width="1.4" stroke-opacity=".9"/>`;
  g += `<path d="${d} L${X(last[0])} ${H - B} L${X(main[0][0])} ${H - B} Z" fill="url(#fillg)"/>`;
  g += `<path d="${d}" fill="none" stroke="#00E676" stroke-width="2" filter="url(#glow)" stroke-linejoin="round"/>`;
  g += `<line x1="${X(last[0])}" x2="${X(last[0])}" y1="${T}" y2="${H - B}" stroke="#00E676" stroke-opacity=".25"/>`;
  g += `<circle cx="${X(last[0])}" cy="${Y(last[1])}" r="7" fill="#00E676" opacity=".18"/><circle cx="${X(last[0])}" cy="${Y(last[1])}" r="3.5" fill="#00E676" filter="url(#glow)"/>`;
  g += `<g id="hov" style="display:none"><line id="hl" y1="${T}" y2="${H - B}" stroke="#fff" stroke-opacity=".3"/><circle id="hc" r="4" fill="#fff"/></g>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = g;
  $("legend").innerHTML = mainStep ? '<span class="lg mtm"></span>realized equity (ledger)' + (snaps.length >= 2 ? ' <span class="lg cy"></span>marked equity (recorded since dashboard start)' : '') : '<span class="lg mtm"></span>marked equity <span class="lg led"></span>realized (ledger)';
  chartPts = main.map(p => [X(p[0]), Y(p[1]), p[0], p[1], mainStep ? "realized (ledger)" : "marked equity"]);
}
function hover(clientX) {
  if (!chartPts.length) return; const r = $("svg").getBoundingClientRect(); const x = clientX - r.left;
  let best = chartPts[0]; for (const p of chartPts) if (Math.abs(p[0] - x) < Math.abs(best[0] - x)) best = p;
  const hov = $("hov"); if (!hov) return; hov.style.display = ""; $("hl").setAttribute("x1", best[0]); $("hl").setAttribute("x2", best[0]); $("hc").setAttribute("cx", best[0]); $("hc").setAttribute("cy", best[1]);
  const tip = $("tip"); tip.hidden = false; tip.style.left = Math.max(60, Math.min(r.width - 60, best[0])) + "px";
  tip.innerHTML = `<b class="num">${usd(best[3])}</b> <span class="muted">${best[4]}</span><br><span class="mono muted">${fD.format(new Date(best[2]))} ${t(best[2])}</span>`;
}
const hideHover = () => { $("tip").hidden = true; const h = $("hov"); if (h) h.style.display = "none"; };
$("svg").addEventListener("mousemove", e => hover(e.clientX)); $("svg").addEventListener("mouseleave", hideHover);
$("svg").addEventListener("touchstart", e => hover(e.touches[0].clientX), {passive: true}); $("svg").addEventListener("touchmove", e => hover(e.touches[0].clientX), {passive: true});
$("svg").addEventListener("touchend", () => setTimeout(hideHover, 1500));
for (const b of $("period").querySelectorAll("button")) b.onclick = () => { period = b.dataset.p; $("period").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); if (S) chart(); };
window.addEventListener("resize", () => { if (S) chart(); });
})();
