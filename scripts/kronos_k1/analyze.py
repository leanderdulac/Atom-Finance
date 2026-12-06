"""Analysis stage of the Kronos K1 evaluation. Reads shards, writes results.json and RESULTS.md.

Research and paper only. ``eligible_for_live_trading`` is false.

Per model x horizon (and for three baselines): cross-sectional Spearman IC with a
t-statistic over origins, directional hit rate, CRPS, 50% and 80% interval coverage, and a
top-minus-bottom decile portfolio with Sharpe and Deflated Sharpe from ATOM's
``winners_curse``. Every Kronos model x horizon variant counts as a trial.

Baselines use only rows <= origin:
- ``rw``: random walk, zero drift, Gaussian with the trailing 252-day volatility.
- ``mom``: 12-1 momentum score (log return from t-252 to t-21 sessions). Score only.
- ``hist_mean``: trailing 252-day mean drift, same volatility.

Because the Kronos weights were pretrained on a corpus that may include B3 history, no
origin before the pretraining cutoff is clean out-of-sample. Results are also reported
for origins after ``--cutoff`` (default 2025-06-30), which is a small sample.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import data as D
from . import metrics as X
from . import models as M
from scripts.report_guard.ledger import Ledger

from .run_forecasts import atomic_json

LEVELS = (0.5, 0.8)
SCORE_KINDS = ("rw", "mom", "hist_mean")


def load_shards(out: Path, model: str) -> dict[pd.Timestamp, dict]:
    res = {}
    for p in sorted((Path(out) / "forecasts" / model).glob("*.npz")):
        if p.name.endswith(".tmp.npz"):
            continue
        z = np.load(p, allow_pickle=False)
        res[pd.Timestamp(str(z["origin"]))] = {"tickers": [str(t) for t in z["tickers"]], "log_paths": z["log_paths"]}
    return res


def collect(market: D.Market, out: Path, models: list[str]) -> tuple[dict, list[pd.Timestamp]]:
    """Per origin: tickers, realised, baseline inputs, and each model's samples. Origins present for every model."""
    shards = {m: load_shards(out, m) for m in models}
    common = sorted(set.intersection(*[set(s) for s in shards.values()])) if shards else []
    rows = {}
    for o in common:
        tickers = shards[models[0]][o]["tickers"]
        if any(shards[m][o]["tickers"] != tickers for m in models):
            raise ValueError(f"ticker order differs across models at {o}")
        ctx = {c.ticker: c for c in D.eligible_contexts(market, o, top_n=len(tickers) + 500) if c.ticker in set(tickers)}
        rec = {"tickers": tickers, "real": {h: [] for h in D.HORIZONS}, "sig": [], "mu": [], "mom": [], "samples": {}}
        for t in tickers:
            r = D.realized_log_returns(market, t, o)
            for h in D.HORIZONS:
                rec["real"][h].append(r[h])
            st = D.past_stats(ctx[t].frame, market, o)
            rec["sig"].append(st["sigma_d"])
            rec["mu"].append(st["mu_d"])
            rec["mom"].append(st["mom_12_1"])
        for k in ("sig", "mu", "mom"):
            rec[k] = np.array(rec[k], dtype=float)
        for h in D.HORIZONS:
            rec["real"][h] = np.array(rec["real"][h], dtype=float)
        for m in models:
            rec["samples"][m] = shards[m][o]["log_paths"]
        rows[o] = rec
    return rows, common


def forecast_arrays(kind: str, rec: dict, h: int) -> dict:
    """score, optional samples, optional Gaussian (mu, sigma) for one origin and one forecaster."""
    sig_h = rec["sig"] * math.sqrt(h)
    if kind == "rw":
        return {"score": np.zeros_like(rec["sig"]), "mu": np.zeros_like(sig_h), "sigma": sig_h}
    if kind == "hist_mean":
        mu = rec["mu"] * h
        return {"score": mu, "mu": mu, "sigma": sig_h}
    if kind == "mom":
        return {"score": rec["mom"]}
    s = rec["samples"][kind][:, :, h - 1]
    return {"score": s.mean(axis=1), "samples": s}


def run_kind(rows, origins, kind, h, keep, cost_bps) -> dict:
    ics, ls_g, crps_l, hits = [], [], [], ([], [])
    cover = {lv: [] for lv in LEVELS}
    ls_dates = []
    for o in origins:
        if o not in keep:
            continue
        rec = rows[o]
        y = rec["real"][h]
        fa = forecast_arrays(kind, rec, h)
        ics.append(X.spearman_ic(fa["score"], y))
        d = X.decile_long_short(fa["score"], y)
        ls_g.append(d["ls"])
        ls_dates.append(o)
        hits[0].append(fa["score"])
        hits[1].append(y)
        ok = np.isfinite(y)
        if "samples" in fa:
            c = X.crps_ensemble(fa["samples"][ok], y[ok])
            crps_l.append(c)
            for lv in LEVELS:
                lo, hi = X.sample_interval(fa["samples"], lv)
                cover[lv].append(np.stack([(y >= lo) & (y <= hi), ok]).astype(float))
        elif "sigma" in fa:
            c = X.crps_gaussian(fa["mu"][ok], fa["sigma"][ok], y[ok])
            crps_l.append(c)
            for lv in LEVELS:
                lo, hi = X.gaussian_interval(fa["mu"], fa["sigma"], lv)
                cover[lv].append(np.stack([(y >= lo) & (y <= hi), ok]).astype(float))
    ls_g = np.array(ls_g, dtype=float)
    res = {"ic": X.ic_summary(ics), "ics": [None if not np.isfinite(v) else float(v) for v in ics],
           "hit": X.hit_rate(np.concatenate(hits[0]), np.concatenate(hits[1])) if hits[0] else {},
           "ls_gross_monthly": [None if not np.isfinite(v) else float(v) for v in ls_g],
           "ls_dates": [d.date().isoformat() for d in ls_dates]}
    if crps_l:
        allc = np.concatenate(crps_l)
        res["crps"] = {"mean": float(allc.mean()), "n": int(len(allc))}
        res["coverage"] = {}
        for lv in LEVELS:
            arr = np.concatenate(cover[lv], axis=1)
            res["coverage"][str(lv)] = float(arr[0][arr[1] > 0].mean()) if (arr[1] > 0).any() else float("nan")
    res["_ls_net"] = X.net_of_cost(ls_g, cost_bps)
    res["_ls_gross"] = ls_g
    return res


def analyze(args: argparse.Namespace) -> dict:
    out = Path(args.out)
    market = D.load_market(Path(args.snapshot), verify=not args.skip_verify)
    models = [m for m in args.models.split(",") if m]
    rows, origins = collect(market, out, models)
    kinds = models + list(SCORE_KINDS)
    n_trials = len(models) * len(D.HORIZONS)
    n_trials_all = n_trials + 2 * len(D.HORIZONS)  # + mom and hist_mean variants
    cutoff = pd.Timestamp(args.cutoff)
    table: dict = {}
    for h in D.HORIZONS:
        keep = set(D.purged_origins(market, origins, h, args.embargo))
        for sub, sub_keep in (("all", keep), ("post_cutoff", {o for o in keep if o > cutoff})):
            for kind in kinds:
                r = run_kind(rows, origins, kind, h, sub_keep, args.cost_bps)
                r["n_origins_used"] = len(sub_keep)
                table.setdefault(sub, {}).setdefault(f"h{h}", {})[kind] = r
    # Sharpe and DSR. Trial Sharpes come from the Kronos variants on the full purged sample.
    trial_sr = []
    for h in D.HORIZONS:
        for m in models:
            b = X.sharpe_block(table["all"][f"h{h}"][m]["_ls_gross"], n_trials)
            trial_sr.append(b["sharpe_ann"])
    trial_sr = [s for s in trial_sr if np.isfinite(s)]
    for sub in table:
        for hk, per in table[sub].items():
            for kind, r in per.items():
                r["portfolio_gross"] = X.sharpe_block(r["_ls_gross"], n_trials, trial_sr if len(trial_sr) >= 2 else None)
                r["portfolio_net"] = X.sharpe_block(r["_ls_net"], n_trials, trial_sr if len(trial_sr) >= 2 else None)
                r["portfolio_gross_trials_incl_baselines"] = X.sharpe_block(r["_ls_gross"], n_trials_all)
                del r["_ls_net"], r["_ls_gross"]
    # Skill vs random walk and paired IC difference vs momentum
    for sub in table:
        for hk, per in table[sub].items():
            rw = per["rw"].get("crps", {}).get("mean")
            for kind in kinds:
                c = per[kind].get("crps", {}).get("mean")
                per[kind]["crps_skill_vs_rw"] = None if (rw is None or c is None) else float(1.0 - c / rw)
            for m in models:
                a = np.array([np.nan if v is None else v for v in per[m]["ics"]])
                b = np.array([np.nan if v is None else v for v in per["mom"]["ics"]])
                d = (a - b)[np.isfinite(a - b)]
                per[m]["ic_minus_mom"] = X.ic_summary(list(d)) if len(d) >= 3 else {}
    result = {
        "schema": "kronos-k1-results/1.0", "eligible_for_live_trading": False, "paper_only": True,
        "models": models, "revisions": M.revisions_table(), "origins_completed": len(origins),
        "first_origin": origins[0].date().isoformat() if origins else None,
        "last_origin": origins[-1].date().isoformat() if origins else None,
        "n_trials_dsr": n_trials, "n_trials_dsr_incl_baselines": n_trials_all, "cost_bps_one_way": args.cost_bps,
        "periods_per_year": X.PERIODS_PER_YEAR, "cutoff": args.cutoff, "embargo_sessions": args.embargo,
        "caveats": [
            "Kronos pretraining data may include B3 history; pre-cutoff origins are not clean out-of-sample.",
            "Sharpe uses one observation per monthly origin (12 per year); horizon-5 windows cover about a quarter of each month.",
            "Portfolio returns winsorised 1/99 per origin; no dividend adjustment; gross unless stated.",
            "paper only; eligible_for_live_trading stays false",
        ],
        "table": table,
    }
    atomic_json(out / "results.json", result)
    ledger = Ledger()
    ledger.flatten(result, "results.json")
    (out / "RESULTS.md").write_text(render_md(result, ledger), encoding="utf-8")
    ledger.write(out / "evidence.jsonl")  # every number RESULTS.md printed, with its line; see scripts/report_guard
    return result


def _f(v, nd=3):
    return "n/a" if v is None or (isinstance(v, float) and not np.isfinite(v)) else f"{v:.{nd}f}"


GUARD_HEADER = "<!-- report-guard: sources=evidence.jsonl -->"


def render_md(res: dict, ledger: Ledger | None = None) -> str:
    """Markdown report. With ``ledger``, each printed number is recorded with its key and line in the file."""
    lines = [GUARD_HEADER, "",
             f"# Kronos K1 results ({res['origins_completed']} origins, {res['first_origin']} to {res['last_origin']})", "",
             "Paper only. `eligible_for_live_trading` is false.", ""]
    for sub in ("all", "post_cutoff"):
        for hk, per in res["table"].get(sub, {}).items():
            lines += [f"## {sub}, {hk}", "",
                      "| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |",
                      "|---|---|---|---|---|---|---|---|---|---|---|"]
            for kind, r in per.items():
                pg, pn = r["portfolio_gross"], r["portfolio_net"]
                cov = r.get("coverage", {})
                cells = [("ic.mean_ic", "ic", r["ic"].get("mean_ic"), 3), ("ic.t_stat", "t", r["ic"].get("t_stat"), 2),
                         ("hit.hit", "hit", r["hit"].get("hit"), 3), ("crps.mean", "crps", r.get("crps", {}).get("mean"), 4),
                         ("crps_skill_vs_rw", "crps", r.get("crps_skill_vs_rw"), 3),
                         ("coverage.0.5", "coverage", cov.get("0.5"), 3), ("coverage.0.8", "coverage", cov.get("0.8"), 3),
                         ("portfolio_gross.sharpe_ann", "sharpe", pg.get("sharpe_ann"), 2),
                         ("portfolio_gross.dsr", "dsr", pg.get("dsr"), 3),
                         ("portfolio_net.sharpe_ann", "sharpe", pn.get("sharpe_ann"), 2)]
                lines.append("| {} | {} |".format(kind, " | ".join(_f(v, nd) for _, _, v, nd in cells)))
                if ledger is not None:
                    for key, k, v, nd in cells:
                        if v is not None and not (isinstance(v, float) and not np.isfinite(v)):
                            ledger.add(f"table.{sub}.{hk}.{kind}.{key}", v, k, "RESULTS.md", len(lines), _f(v, nd))
            lines.append("")
    lines += ["Caveats:", *[f"- {c}" for c in res["caveats"]], ""]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--models", default="mini,small,base")
    ap.add_argument("--cutoff", default="2025-06-30")
    ap.add_argument("--cost-bps", type=float, default=25.0)
    ap.add_argument("--embargo", type=int, default=D.EMBARGO_SESSIONS)
    ap.add_argument("--skip-verify", action="store_true")
    return ap


def main() -> None:
    r = analyze(build_parser().parse_args())
    print(f"wrote results for {r['origins_completed']} origins")


if __name__ == "__main__":
    main()
