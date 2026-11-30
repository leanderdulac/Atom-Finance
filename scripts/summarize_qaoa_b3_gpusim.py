"""Summarize the GPU QAOA simulation pilot and add a uniform-random control.

Research only. Paper only. Reads the run JSON, the instance bundle and the
IBM hardware analysis; writes a compact summary JSON and prints a markdown
table. The control draws, for every (date, p), as many uniform K-subsets as
the simulated state delivered feasible samples and records the best one
(2000 repetitions), so best-of-N can be read against plain random search.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

HOLD = 63
REPS = 2000
SEED = 7


def score_many(sel: np.ndarray, mu, sigma, cost, k, lam):
    x = np.zeros((sel.shape[0], len(mu)))
    np.put_along_axis(x, sel, 1.0, axis=1)
    quad = np.einsum("ri,ij,rj->r", x, sigma, x)
    return (HOLD / k) * (x @ mu) - lam * (HOLD / (k * k)) * quad - (1.0 / k) * (x @ cost)


def best_of_uniform(inst, n_draws, rng):
    n, k = inst["n"], inst["k"]
    mu, sig, cost = np.array(inst["mu"]), np.array(inst["sigma"]), np.array(inst["cost"])
    out = np.empty(REPS)
    for r in range(REPS):
        sel = np.argsort(rng.random((max(1, n_draws), n)), axis=1)[:, :k]
        out[r] = score_many(sel, mu, sig, cost, k, inst["lam"]).max()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, required=True)
    ap.add_argument("--ibm-analysis", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    run = json.loads(a.run.read_text())
    insts = {x["date"]: x for x in json.loads(a.bundle.read_text())["instances"]}
    hw = {r["rebalance_date"]: r for r in json.loads(a.ibm_analysis.read_text())["per_date"]}
    rng = np.random.default_rng(SEED)
    rows = []
    for rec in run["dates"]:
        inst = insts[rec["date"]]
        milp, rnd = inst["milp_objective_instance"], inst["random_k_mean_instance"]
        entries = [("ideal@ibm_angles", rec["ideal_at_ibm_angles"])] if rec.get("ideal_at_ibm_angles") else []
        entries += [(f"p{st['p']}", st) for st in rec["stages"]]
        for label, st in entries:
            ctrl = best_of_uniform(inst, st["samples_feasible"], rng)
            best = st["best_sample_objective"]
            row = {
                "date": rec["date"], "n": rec["n"], "n_universe": rec["n_universe"], "label": label,
                "p": st.get("p", 1), "evals": st.get("evals"), "hit_maxiter": st.get("hit_maxiter"),
                "energy_norm": st["energy_norm"], "ar_energy": st["ar_energy_plus_to_ground"],
                "ar_expected_feasible": st["ar_expected_feasible"], "feasible_mass": st["feasible_mass"],
                "feasible_mass_uniform": st["feasible_mass_uniform"], "p_opt": st["p_milp_optimum"],
                "p_opt_over_uniform_feasible": st["p_milp_optimum_over_uniform_feasible"],
                "samples_feasible": st["samples_feasible"], "samples_hit_opt": st["samples_hit_milp_optimum"],
                "best_sample": best, "ar_best_sample": st["ar_best_sample"], "ar_sa": st["ar_sa"],
                "best_overlap_milp": st["best_sample_overlap_milp"],
                "best_minus_milp": st["best_sample_minus_milp"], "best_minus_sa": st["best_sample_minus_sa"],
                "control_best_uniform_mean": float(ctrl.mean()),
                "control_ar_best_uniform_mean": float((ctrl.mean() - rnd) / (milp - rnd)),
                "best_sample_percentile_vs_control": None if best is None else float((ctrl < best).mean()),
            }
            if rec["date"] in hw:
                h = hw[rec["date"]]
                row["ibm_fez_ar_best_sample"] = h["approx_ratio_best_hw"]
                row["ibm_fez_ar_mean_feasible"] = h["approx_ratio_mean_feasible_hw"]
                row["ibm_fez_frac_feasible"] = h["frac_feasible_hw"]
            rows.append(row)
    summary = {
        "schema_version": "qaoa-b3-gpusim-summary-1", "paper_only": True, "eligible_for_live_trading": False,
        "control": {"kind": "best of N uniform K-subsets, N = simulated feasible samples", "reps": REPS, "seed": SEED},
        "rows": rows,
    }
    a.out.write_text(json.dumps(summary, indent=1))
    print("| data | n | p | AR ⟨C⟩ | AR esperado viável | massa viável (unif.) | P(ótimo)/uniforme viável | AR melhor amostra (controle) | Δ vs MILP | Δ vs SA |")
    print("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        print(f"| {r['date']} | {r['n']} | {r['label']} | {r['ar_energy']:.3f} | {r['ar_expected_feasible']:.4f} | "
              f"{r['feasible_mass']:.3f} ({r['feasible_mass_uniform']:.3f}) | {r['p_opt_over_uniform_feasible']:.2f} | "
              f"{r['ar_best_sample']:.3f} ({r['control_ar_best_uniform_mean']:.3f}) | {r['best_minus_milp']:+.4f} | {r['best_minus_sa']:+.4f} |")


if __name__ == "__main__":
    main()
