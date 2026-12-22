"""Backtest driver. Usage:
  python backtest/run.py coverage        -> results/coverage.md
  python backtest/run.py dev             -> dev split results + writes results/frozen.json & docs/PARAMS_FROZEN.md
  python backtest/run.py heldout         -> refuses unless params fingerprint == frozen.json; writes held-out results,
                                            calibration and results/frozen_expectations.json
All numbers are ESTIMATES from a trade-tape execution proxy (see sim.py docstring)."""
import sys, os, json, math, datetime, collections, random
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import Data, Sim, adequacy, berlin_day, params_fingerprint, DEV_DAYS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "backtest", "results"); os.makedirs(RES, exist_ok=True)
FROZEN = os.path.join(RES, "frozen.json")
from fetch import FIRST_DAY, N_DAYS, window_starts

def split_of(st):
    d = berlin_day(st); i = (d - FIRST_DAY).days
    return None if i < 0 or i >= N_DAYS else ("dev" if i < DEV_DAYS else "heldout")

def classify(D):
    have = {w["start_ts"]: w for w in D.windows}
    out = []
    for st in window_starts():
        w = have.get(st)
        why = "no Gamma event found" if w is None else adequacy(D, w)
        out.append((st, split_of(st), w, why))
    return out

def coverage(D, cls):
    per = collections.defaultdict(lambda: collections.Counter())
    for st, sp, w, why in cls:
        per[berlin_day(st)]["expected"] += 1
        per[berlin_day(st)]["adequate" if why is None else "skip: " + why] += 1
    reasons = collections.Counter(why for _, _, _, why in cls if why)
    tot = collections.Counter(sp for _, sp, _, why in cls if why is None)
    L = ["# Backtest data coverage (generated %s)" % datetime.datetime.now(sim.TZ).isoformat(timespec="seconds"), "",
         f"Period: Berlin days {FIRST_DAY} .. {FIRST_DAY + datetime.timedelta(days=N_DAYS - 1)} ({N_DAYS} days). "
         f"Dev = first {DEV_DAYS} days, held-out = last {N_DAYS - DEV_DAYS} days.", "",
         "Sources: Gamma /events (official priceToBeat, finalPrice, outcome, feeSchedule, tokens); data-api /trades?takerOnly=true "
         "(taker-side trade tape, 1 s timestamps); data.binance.vision BTCUSDT 1s klines.", "",
         "Not available historically: order books (depth, queue), Chainlink TWAP points, sub-second timing. Execution is therefore a "
         "trade-tape proxy (see sim.py).", "",
         f"Expected windows: {len(cls)}; adequately observed: {sum(tot.values())} (dev {tot['dev']}, held-out {tot['heldout']}).",
         "", "Skip reasons:"] + [f"- {k}: {v}" for k, v in reasons.most_common()] + ["", "| Berlin day | expected | adequate | skipped |", "|---|---|---|---|"]
    for d in sorted(per):
        c = per[d]; L.append(f"| {d} | {c['expected']} | {c['adequate']} | {c['expected'] - c['adequate']} |")
    bn_missing = [r[2] for r in D.c.execute("SELECT * FROM fetch_log WHERE what='binance_missing'")]
    if bn_missing: L += ["", "Binance files missing: " + ", ".join(bn_missing)]
    txt = "\n".join(L) + "\n"; open(os.path.join(RES, "coverage.md"), "w").write(txt); return txt

def run_split(D, cls, split, plays=("A", "B", "C")):
    S = Sim(D); S.plays = set(plays)
    wins = [w for st, sp, w, why in cls if sp == split and why is None]
    for w in wins:
        S.run_window(w)
    orders = [o for o in S.orders if o["play"] in plays]
    return S, wins, orders

def stats(orders, nwin, days):
    out = {}
    for play in ("A", "B", "C", "ALL"):
        os_ = [o for o in orders if play == "ALL" or o["play"] == play]
        fo = [o for o in os_ if o["filled"] > 0]
        pnl = sum(o["pnl"] for o in os_)
        daily = collections.defaultdict(float)
        for o in os_: daily[berlin_day(o["start"])] += o["pnl"]
        series = [daily.get(d, 0.0) for d in days]
        rng = random.Random(7); boots = []
        for _ in range(2000):
            boots.append(sum(rng.choice(series) for _ in series))
        boots.sort()
        eq = np.cumsum([0.0] + series); dd = float(np.max(np.maximum.accumulate(eq) - eq)) if len(eq) else 0.0
        out[play] = dict(windows=nwin, orders=len(os_), orders_filled=len(fo), shares=round(sum(o["filled"] for o in fo), 2),
                         cost=round(sum(o["filled"] * o["price"] for o in fo), 4), fees=round(sum(o["fee"] for o in fo), 4),
                         pnl=round(pnl, 4), wins=sum(1 for o in fo if o["win"]),
                         win_rate=round(sum(1 for o in fo if o["win"]) / len(fo), 4) if fo else None,
                         mean_model_p_filled=round(float(np.mean([o["p"] for o in fo if o["p"] is not None])), 4) if fo else None,
                         entries_per_window=round(len(os_) / max(1, nwin), 5),
                         fill_rate=round(len(fo) / len(os_), 4) if os_ else None,
                         pnl_per_window=round(pnl / max(1, nwin), 5),
                         pnl_per_entry=round(pnl / len(fo), 5) if fo else None,
                         pnl_daily_bootstrap_95ci=[round(boots[50], 2), round(boots[1949], 2)],
                         max_drawdown_daily=round(dd, 2), days_traded=len(days))
    return out

def calibration(S, wins_set):
    rows = [r for r in S.calib if r["start"] in wins_set]
    out = {}
    for el in sorted({r["el"] for r in rows}):
        rr = [r for r in rows if r["el"] == el]
        y = np.array([r["y"] for r in rr]); p = np.clip(np.array([r["p"] for r in rr]), 1e-6, 1 - 1e-6)
        mm = [r for r in rr if r["mkt"] is not None]
        ym = np.array([r["y"] for r in mm]); pm = np.clip(np.array([r["mkt"] for r in mm]), 1e-6, 1 - 1e-6)
        pmod_m = np.clip(np.array([r["p"] for r in mm]), 1e-6, 1 - 1e-6)
        bins = []
        for a in np.arange(0, 1, 0.1):
            sel = (p >= a) & (p < a + 0.1 + (1e-9 if a >= 0.9 else 0))
            if sel.sum(): bins.append(dict(bin=f"{a:.1f}-{a + 0.1:.1f}", n=int(sel.sum()), mean_p=round(float(p[sel].mean()), 3), freq_up=round(float(y[sel].mean()), 3)))
        out[str(el)] = dict(n=len(rr), brier_model=round(float(np.mean((p - y) ** 2)), 5),
                            logloss_model=round(float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))), 5),
                            n_with_market=len(mm),
                            brier_model_same_sample=round(float(np.mean((pmod_m - ym) ** 2)), 5) if mm else None,
                            brier_market_last_trade=round(float(np.mean((pm - ym) ** 2)), 5) if mm else None,
                            base_rate_up=round(float(y.mean()), 4), reliability=bins)
    return out

def fmt(st):
    L = ["| play | windows | orders | filled orders | shares | cost $ | fees $ | P&L $ (est.) | win rate | mean model p (filled) | P&L/window | daily-bootstrap 95% CI $ | max DD $ |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in st.items():
        L.append(f"| {k} | {v['windows']} | {v['orders']} | {v['orders_filled']} | {v['shares']} | {v['cost']} | {v['fees']} | {v['pnl']:+.2f} | "
                 f"{v['win_rate']} | {v['mean_model_p_filled']} | {v['pnl_per_window']:+.4f} | {v['pnl_daily_bootstrap_95ci']} | {v['max_drawdown_daily']} |")
    return "\n".join(L)

def main(cmd):
    D = Data(); cls = classify(D)
    print(coverage(D, cls).split("Skip reasons")[0][-300:])
    if cmd == "coverage": return
    fp, h = params_fingerprint()
    if cmd == "dev":
        S, wins, orders = run_split(D, cls, "dev")
        days = sorted({berlin_day(w["start_ts"]) for w in wins})
        st = stats(orders, len(wins), days)
        enabled = [p for p in ("A", "B", "C") if st[p]["pnl"] > 0 and st[p]["orders_filled"] >= 20]
        res = dict(split="dev", params=fp, fingerprint=h, stats=st, rejects=dict(S.rejects.most_common(30)),
                   calibration=calibration(S, {w["start_ts"] for w in wins}), final_cash=S.cash)
        json.dump(res, open(os.path.join(RES, "dev.json"), "w"), indent=1, default=str)
        frozen = dict(frozen_at=datetime.datetime.now(sim.TZ).isoformat(timespec="seconds"), fingerprint=h, params=fp,
                      rule="play enabled iff dev P&L > 0 and >= 20 filled orders (decided before any held-out run)",
                      enabled_plays=enabled, dropped_plays=[p for p in "ABC" if p not in enabled])
        if os.path.exists(FROZEN) and json.load(open(FROZEN))["fingerprint"] != h:
            print("WARNING: params changed after an earlier freeze; previous freeze kept in frozen.prev.json")
            os.replace(FROZEN, FROZEN.replace(".json", ".prev.json"))
        json.dump(frozen, open(FROZEN, "w"), indent=1)
        open(os.path.join(ROOT, "docs", "PARAMS_FROZEN.md"), "w").write(
            f"# Frozen parameters\n\nFrozen at {frozen['frozen_at']} (Europe/Berlin), after the dev run and BEFORE the held-out run.\n\n"
            f"Fingerprint: `{h}`\n\nRule: {frozen['rule']}\n\nEnabled: {enabled or 'none'}; dropped: {frozen['dropped_plays'] or 'none'}\n\n"
            "```json\n" + json.dumps(fp, indent=1) + "\n```\n")
        print(fmt(st)); print("enabled:", enabled)
    if cmd == "heldout":
        fz = json.load(open(FROZEN))
        if fz["fingerprint"] != h: raise SystemExit("REFUSING: parameters differ from the frozen set")
        S, wins, orders = run_split(D, cls, "heldout")
        days = sorted({berlin_day(w["start_ts"]) for w in wins})
        st = stats(orders, len(wins), days)
        comb = None; comb_per_play = {}
        if fz["enabled_plays"]:
            S2, w2, o2 = run_split(D, cls, "heldout", tuple(fz["enabled_plays"]))
            comb_full = stats(o2, len(w2), days); comb = comb_full["ALL"]
            comb_per_play = {p: comb_full[p] for p in fz["enabled_plays"]}
        cal = calibration(S, {w["start_ts"] for w in wins})
        res = dict(split="heldout", fingerprint=h, stats_note="'stats' = one run with ALL plays sharing one $1,000 account and risk limits, P&L attributed per play; "
                   "'combined_enabled_only' = separate run with only the enabled plays (the configuration paper-trades)",
                   stats=st, combined_enabled_only=comb, enabled_only_per_play=comb_per_play, enabled_plays=fz["enabled_plays"],
                   rejects=dict(S.rejects.most_common(30)), calibration=cal, final_cash=S.cash)
        json.dump(res, open(os.path.join(RES, "heldout.json"), "w"), indent=1, default=str)
        keys = ("entries_per_window", "fill_rate", "pnl_per_window", "pnl_per_entry")
        exp = dict(source="held-out backtest, enabled-plays-only run (ESTIMATE, trade-tape proxy)", fingerprint=h,
                   enabled_plays=fz["enabled_plays"],
                   plays={p: {k: v[k] for k in keys if v.get(k) is not None} for p, v in comb_per_play.items()})
        json.dump(exp, open(os.path.join(RES, "frozen_expectations.json"), "w"), indent=1)
        print(fmt(st)); print("combined enabled:", comb)
        if comb_per_play: print("enabled-only run, per play:"); print(fmt(comb_full))

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "coverage")
