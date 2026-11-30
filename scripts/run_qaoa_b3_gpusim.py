"""Run the diagonal-cost QAOA simulation pilot from a prepared bundle.

Research only. Paper only. Needs numpy + scipy (+ cupy for the GPU). Reads the
bundle written by ``prepare_qaoa_b3_gpusim.py`` and writes one results JSON,
rewritten after every stage so a stopped run keeps what it finished.

Per date: p = 1..p_max with INTERP warm start; after each stage the final
state is measured exactly (<C>, feasible mass, P(MILP optimum)) and sampled
(4096 shots, fixed seed) for a best-of-N comparison with MILP and SA.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
for cand in (HERE, HERE.parent / "backend" / "app" / "models"):
    if (cand / "qaoa_b3_gpusim.py").exists():
        sys.path.insert(0, str(cand))
        break
import qaoa_b3_gpusim as gs  # noqa: E402

HOLD = 63


def score(chosen, mu, sigma, cost, lam):
    k = len(chosen)
    x = np.zeros(len(mu))
    x[list(chosen)] = 1.0
    return (HOLD / k) * float(x @ mu) - lam * (HOLD / (k * k)) * float(x @ sigma @ x) - (1.0 / k) * float(x @ cost)


def bits(x: int, n: int) -> list[int]:
    return [i for i in range(n) if (x >> i) & 1]


def measure(sim, inst, betas, gammas, shots, seed):
    n, k = inst["n"], inst["k"]
    mu, sig, cost, lam = (np.array(inst["mu"]), np.array(inst["sigma"]), np.array(inst["cost"]), inst["lam"])
    sim.evolve(betas, gammas)
    mom = sim.moments()
    scale = inst["scale"]
    H = mom.energy * scale
    e_plus, e_opt = inst["energy_plus_state"], inst["energy_optimum"]
    rnd, milp = inst["random_k_mean_instance"], inst["milp_objective_instance"]
    p_opt = sim.probability(inst["milp_bitindex"])
    sa_idx = inst.get("sa_indices")
    p_sa = sim.probability(sum(1 << i for i in sa_idx)) if sa_idx is not None else None
    feas_score = (-mom.feasible_energy * scale / mom.feasible_mass) if mom.feasible_mass > 0 else None
    draws = sim.sample(shots, seed)
    uniq, counts = np.unique(draws, return_counts=True)
    feas = [(int(u), int(c)) for u, c in zip(uniq, counts) if bin(int(u)).count("1") == k]
    nfeas = sum(c for _, c in feas)
    best_s, best_x = None, None
    for u, _c in feas:
        sc = score(bits(u, n), mu, sig, cost, lam)
        if best_s is None or sc > best_s:
            best_s, best_x = sc, u
    hits_opt = int(counts[uniq == inst["milp_bitindex"]].sum())
    ar = lambda v: None if v is None else (v - rnd) / (milp - rnd)  # noqa: E731
    best_idx = bits(best_x, n) if best_x is not None else None
    return {
        "energy_norm": mom.energy,
        "energy": H,
        "norm": mom.norm,
        "ar_energy_plus_to_ground": (e_plus - H) / (e_plus - e_opt),
        "feasible_mass": mom.feasible_mass,
        "feasible_mass_uniform": inst["feasible_mass_uniform"],
        "expected_objective_given_feasible": feas_score,
        "ar_expected_feasible": ar(feas_score),
        "p_milp_optimum": p_opt,
        "p_milp_optimum_over_uniform_feasible": p_opt * math.comb(n, k),
        "p_sa_solution": p_sa,
        "shots": shots,
        "sample_seed": seed,
        "samples_feasible": nfeas,
        "samples_distinct_feasible": len(feas),
        "samples_hit_milp_optimum": hits_opt,
        "best_sample_objective": best_s,
        "best_sample_indices": best_idx,
        "best_sample_tickers": None if best_idx is None else [inst["tickers"][i] for i in best_idx],
        "ar_best_sample": ar(best_s),
        "best_sample_overlap_milp": None if best_idx is None else len(set(best_idx) & set(inst["milp_indices"])),
        "best_sample_minus_milp": None if best_s is None else best_s - inst["milp_objective"],
        "best_sample_minus_sa": None if best_s is None else best_s - inst["sa_objective"],
        "ar_sa": ar(inst["sa_objective"]),
    }


def gpu_info():
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dates", nargs="*", default=None)
    ap.add_argument("--p-max", type=int, default=5)
    ap.add_argument("--budget", choices=["full", "econ", "auto"], default="auto")
    ap.add_argument("--compute-hours", type=float, default=3.2, help="auto: pick full only if the projection fits")
    ap.add_argument("--deadline-hours", type=float, default=3.4, help="hard stop for all optimization")
    ap.add_argument("--shots", type=int, default=4096)
    ap.add_argument("--seed", type=int, default=20261130)
    a = ap.parse_args()
    t_start = time.time()
    deadline = t_start + a.deadline_hours * 3600
    bundle = json.loads(a.bundle.read_text())
    insts = bundle["instances"]
    if a.dates:
        order = {d: i for i, d in enumerate(a.dates)}
        insts = sorted([x for x in insts if x["date"] in order], key=lambda x: order[x["date"]])
    out = {
        "schema_version": "qaoa-b3-gpusim-pilot-1",
        "paper_only": True,
        "eligible_for_live_trading": False,
        "simulator": "diagonal-cost statevector (complex64 state, float32 cost, float64 reductions)",
        "gpu": gpu_info(),
        "cupy": gs.HAVE_CUPY,
        "python": platform.python_version(),
        "p_max": a.p_max,
        "shots": a.shots,
        "optimizer": "p=1: 8x12 grid + COBYLA; p>=2: COBYLA (rhobeg 0.1) from INTERP(p-1)",
        "timing": {},
        "dates": [],
    }

    def save():
        out["elapsed_s"] = time.time() - t_start
        tmp = a.out.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1))
        os.replace(tmp, a.out)

    # per-eval timing at each width, p = 1..p_max (one warm-up each)
    widths = sorted({x["n"] for x in insts})
    per_eval = {}
    for n in widths:
        inst = next(x for x in insts if x["n"] == n)
        sim = gs.DiagQaoa(inst["linear"], inst["quad"], inst["constant"], inst["scale"], inst["k"])
        row = {}
        for p in range(1, a.p_max + 1):
            sim.expectation([0.3] * p, [0.4] * p)
            t = time.perf_counter()
            reps = 3
            for _ in range(reps):
                sim.expectation([0.3] * p, [0.4] * p)
            row[p] = (time.perf_counter() - t) / reps
        per_eval[n] = row
        sim.free()
        del sim
        print("timing", n, {p: round(v, 4) for p, v in row.items()}, flush=True)
    out["timing"]["per_eval_s"] = {str(n): {str(p): v for p, v in r.items()} for n, r in per_eval.items()}

    def project(bname):
        b = gs.BUDGETS[bname]
        return sum(sum(b[p] * per_eval[x["n"]][p] for p in range(1, a.p_max + 1)) for x in insts) / 3600

    proj = {b: project(b) for b in ("full", "econ")}
    budget = a.budget if a.budget != "auto" else ("full" if proj["full"] <= a.compute_hours else "econ")
    out["timing"]["projected_compute_hours"] = proj
    out["budget"] = budget
    out["budget_evals"] = gs.BUDGETS[budget]
    print("projection h", proj, "-> budget", budget, flush=True)
    save()

    for inst in insts:
        rec = {k: inst[k] for k in ("date", "n_universe", "n", "k", "lam", "prefilter", "milp_optimum_kept",
                                    "milp_objective", "milp_objective_instance", "sa_objective",
                                    "random_k_mean_instance", "random_k_mean_universe", "tickers")}
        rec["milp_tickers"] = [inst["tickers"][i] for i in inst["milp_indices"]]
        rec["stages"] = []
        out["dates"].append(rec)
        sim = gs.DiagQaoa(inst["linear"], inst["quad"], inst["constant"], inst["scale"], inst["k"])
        if inst.get("ibm_hardware") and inst["ibm_hardware"].get("betas"):
            hw = inst["ibm_hardware"]
            rec["ideal_at_ibm_angles"] = measure(sim, inst, hw["betas"], hw["gammas"], a.shots, a.seed)
            rec["ideal_at_ibm_angles"].update({"betas": hw["betas"], "gammas": hw["gammas"],
                                               "hardware_objective": hw.get("objective")})
        save()

        def on_stage(stage, inst=inst, rec=rec, sim=sim):
            m = measure(sim, inst, stage["betas"], stage["gammas"], a.shots, a.seed + stage["p"])
            stage.update(m)
            rec["stages"].append(stage)
            print(inst["date"], "p", stage["p"], "evals", stage["evals"], "E", round(stage["energy_norm"], 6),
                  "AR_E", round(m["ar_energy_plus_to_ground"], 4), "feas", round(m["feasible_mass"], 4),
                  "Popt", f"{m['p_milp_optimum']:.3e}", "ARbest", m["ar_best_sample"],
                  "s", round(stage["seconds"], 1), "elapsed_h", round((time.time() - t_start) / 3600, 3), flush=True)
            save()

        gs.optimize_path(sim, a.p_max, gs.BUDGETS[budget], on_stage=on_stage, deadline=deadline)
        rec["evals_total"] = sim.evals
        rec["sim_seconds"] = sim.seconds
        sim.free()
        del sim
        save()
        if time.time() > deadline:
            out["stopped_by_deadline"] = True
            break
    out["done"] = True
    save()
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
