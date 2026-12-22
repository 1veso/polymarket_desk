"""Analyse backtest/results/replay/{dev,heldout}.json (produced by desk_replay.py).
Stage 1 (dev only): fit + FREEZE a one-parameter calibration (sigma multiplier k: p' = Phi(Phi^-1(p)/k)) -> calibration_frozen.json.
   Refuses to refit if a frozen file exists for a different dev result unless --refit.
Stage 2: evaluate on the held-out split (ALREADY INSPECTED in the 18:26 run -> 'previously inspected test period', not unseen).
Writes results/replay/replay_summary.json; SUMMARY.md is written by hand from it."""
import json, os, sys, hashlib, math, random, datetime, collections
import numpy as np
from statistics import NormalDist
HERE = os.path.dirname(os.path.abspath(__file__)); RD = os.environ.get("REPLAY_DIR") or os.path.join(HERE, "results", "replay")
TZ = __import__("zoneinfo").ZoneInfo("Europe/Berlin"); N = NormalDist()
day = lambda ts: datetime.datetime.fromtimestamp(ts, TZ).date().isoformat()

def ll(p, y): p = np.clip(p, 1e-6, 1 - 1e-6); return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
def recal(p, k):
    z = np.array([N.inv_cdf(min(max(x, 1e-9), 1 - 1e-9)) for x in p]); return np.array([N.cdf(v / k) for v in z])

def calib_rows(r, els=(60, 120, 180, 240)):
    rows = [c for c in r["calib"] if c["el"] in els]
    return np.array([c["p"] for c in rows]), np.array([c["y"] for c in rows]), rows

def boot(clusters, stat, n=10000, seed=11):
    rng = random.Random(seed); keys = list(clusters); out = []
    for _ in range(n):
        smp = [clusters[rng.choice(keys)] for _ in keys]; out.append(stat(smp))
    out.sort(); return [round(out[int(0.025 * n)], 2), round(out[int(0.975 * n) - 1], 2)]

def trade_stats(r, play=None):
    pos = [p for p in r["positions"] if (play is None or p["play"] == play) and p["settled"]]
    ords = [o for o in r["orders"] if play is None or o["play"] == play]
    pnl = [p["payout"] - p["cost"] - p["fees"] for p in pos]
    by_day = collections.defaultdict(float); by_win = collections.defaultdict(float)
    for p, v in zip(pos, pnl): by_day[day(p["market_start"])] += v; by_win[p["market_start"]] += v
    days = sorted({day(w) for w in range(r["first_start"], r["last_start"] + 1, 300)})
    dser = {d: by_day.get(d, 0.0) for d in days}         # zero-P&L days are clusters too
    eq = [1000.0] + [e[1] for e in r["equity"]]; peak = np.maximum.accumulate(eq); dd = float(np.max(peak - np.array(eq)))
    win_cl = {k: [v] for k, v in by_win.items()}
    st = dict(orders=len(ords), filled_orders=sum(1 for o in ords if o["filled"] > 0),
              zero_fill_orders=sum(1 for o in ords if o["filled"] <= 0), partial=sum(1 for o in ords if 0 < o["filled"] < o["shares"] - 1e-9),
              fill_rate=round(sum(1 for o in ords if o["filled"] > 0) / len(ords), 4) if ords else None,
              positions=len(pos), independent_windows=len(by_win), days_with_positions=len(by_day), unsettled_positions=sum(1 for p in r["positions"] if not p["settled"]),
              shares=round(sum(p["shares"] for p in pos), 2), cost=round(sum(p["cost"] for p in pos), 2), fees=round(sum(p["fees"] for p in pos), 2),
              pnl=round(sum(pnl), 2), wins=sum(1 for p in pos if p["payout"] > 0),
              win_rate=round(sum(1 for p in pos if p["payout"] > 0) / len(pos), 4) if pos else None,
              avg_price=round(sum(p["cost"] for p in pos) / sum(p["shares"] for p in pos), 4) if pos else None,
              pnl_per_position=round(sum(pnl) / len(pos), 4) if pos else None,
              ci95_total_pnl_day_clustered=boot({d: [v] for d, v in dser.items()}, lambda s: sum(x[0] for x in s)) if pos else None,
              ci95_pnl_per_position_window_clustered=boot(win_cl, lambda s: sum(x[0] for x in s) / len(s)) if pos else None,
              worst_day=round(min(dser.values()), 2) if dser else None, best_day=round(max(dser.values()), 2) if dser else None,
              losing_days=sum(1 for v in dser.values() if v < 0), days=len(days))
    if play is None: st["max_drawdown_book_equity"] = round(dd, 2)
    return st

def main():
    dev = json.load(open(os.path.join(RD, "dev.json"))); ho = json.load(open(os.path.join(RD, "heldout.json")))
    fz_path = os.path.join(RD, "calibration_frozen.json")
    dev_hash = hashlib.sha256(open(os.path.join(RD, "dev.json"), "rb").read()).hexdigest()[:16]
    # ---------- stage 1: dev-only fit, frozen
    if os.path.exists(fz_path) and "--refit" not in sys.argv:
        fz = json.load(open(fz_path))
        if fz["dev_result_sha"] != dev_hash: raise SystemExit("REFUSING: frozen calibration was fit on a different dev result (use --refit knowingly)")
    else:
        p, y, _ = calib_rows(dev); grid = [round(0.6 + 0.02 * i, 2) for i in range(91)]
        losses = {k: ll(recal(p, k), y) for k in grid}; kbest = min(losses, key=losses.get)
        fz = dict(frozen_at=datetime.datetime.now(TZ).isoformat(timespec="seconds"), fit_on="dev split only (Berlin 2026-10-03..10-22)",
                  dev_result_sha=dev_hash, method="p' = Phi(Phi^-1(p_model)/k), k by min log-loss on dev samples at 60/120/180/240 s",
                  n=int(len(y)), k_dev=kbest, logloss_dev_raw=round(losses[1.0], 5), logloss_dev_fit=round(losses[kbest], 5),
                  live_config_VOL_MULT=1.0, applied_to_trading=False,
                  note="Diagnostic only. The forward desk keeps VOL_MULT=1.0; adopting k would change the model version and open a new epoch.")
        json.dump(fz, open(fz_path, "w"), indent=1)
    k = fz["k_dev"]
    # ---------- stage 2: evaluate frozen calibration on held-out (previously inspected period)
    cal = {}
    for name, r in (("dev", dev), ("heldout_previously_inspected", ho)):
        per = {}
        for el in (60, 120, 180, 240, 270):
            p, y, rows = calib_rows(r, (el,))
            mk = [(c["mkt"], c["y"], c["p"]) for c in rows if c["mkt"] is not None]
            m_, ym, pm = (np.array([a[i] for a in mk]) for i in range(3))
            per[el] = dict(n=len(y), brier_raw=round(float(np.mean((p - y) ** 2)), 5), brier_frozen_recal=round(float(np.mean((recal(p, k) - y) ** 2)), 5),
                           logloss_raw=round(ll(p, y), 5), logloss_frozen_recal=round(ll(recal(p, k), y), 5),
                           n_mkt=len(mk), brier_model_same_sample=round(float(np.mean((pm - ym) ** 2)), 5), brier_market=round(float(np.mean((m_ - ym) ** 2)), 5))
        cal[name] = per
    # ---------- trading
    out = dict(calibration_frozen=fz, calibration=cal)
    for name, r in (("dev", dev), ("heldout_previously_inspected", ho)):
        ords = r["orders"]
        halts = [e for i, e in enumerate(r["equity"]) if e[5] and (i == 0 or r["equity"][i - 1][5] != e[5])]   # transitions only
        out[name] = dict(windows=r["windows"], first_start_utc=datetime.datetime.fromtimestamp(r["first_start"], datetime.timezone.utc).isoformat(),
                         last_start_utc=datetime.datetime.fromtimestamp(r["last_start"], datetime.timezone.utc).isoformat(),
                         ALL=trade_stats(r), B=trade_stats(r, "B"), C=trade_stats(r, "C"),
                         final=r["reconcile"], halts_set=[(datetime.datetime.fromtimestamp(e[0] / 1000, TZ).isoformat(timespec="minutes"), e[5]) for e in halts],
                         weekly_resumes_assumed=r["weekly_resumes"], order_status=dict(collections.Counter(o["status"] for o in ords)),
                         risk_rejects={d["reason"]: d["n"] for d in r["decisions_by_reason"] if any(w in d["reason"] for w in ("worst case", "halted", "open", "cash", "duplicate", "averaging"))},
                         lookahead_violations=r["lookahead_violations"], sim_versions=sorted({o["sim_version"] for o in ords}),
                         epoch_fingerprint=r["epoch"])
    json.dump(out, open(os.path.join(RD, "replay_summary.json"), "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str)[:12000])

if __name__ == "__main__": main()
