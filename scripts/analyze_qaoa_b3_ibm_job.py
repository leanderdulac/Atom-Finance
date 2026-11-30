"""Re-read a finished IBM QAOA B3 job and compare its samples with a uniform-random control.

Paper only. ``eligible_for_live_trading`` stays false. Reading a finished job's
result does not consume QPU time. Credentials come from IBM_QUANTUM_TOKEN or
IBM_QUANTUM_TOKEN_FILE and IBM_QUANTUM_INSTANCE; nothing secret is written.

    python scripts/analyze_qaoa_b3_ibm_job.py \
        --run-json docs/reports/qaoa-b3/ibm-run.json \
        --snapshots docs/reports/qaoa-b3/snapshots \
        --out docs/reports/qaoa-b3/ibm-run-analysis.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models.qaoa_b3 import objective_score  # noqa: E402
from app.models.qaoa_b3_io import load_snapshot_dir  # noqa: E402
from app.models.qaoa_b3_quantum import (  # noqa: E402
    CHANNEL,
    counts_from_pub,
    indices_from_bitstring,
    instance_from_snapshot,
    load_instance,
    load_token,
    redact,
)

CONTROL_REPS = 2000
CONTROL_SEED = 7


def _fetch_counts(job_id: str) -> tuple[list[dict[str, int]], dict]:
    from qiskit_ibm_runtime import QiskitRuntimeService

    token = load_token()
    try:
        service = QiskitRuntimeService(channel=CHANNEL, token=token, instance=load_instance())
        job = service.job(job_id)
        result = job.result()
        metrics = job.metrics()
        usage = service.usage()
    except Exception as exc:  # never echo the token
        raise RuntimeError(redact(str(exc), token)) from None
    counts = [counts_from_pub(result[i]) for i in range(len(result))]
    info = {
        "job_id": job_id,
        "backend": job.backend().name,
        "status": str(job.status()),
        "timestamps_utc": metrics.get("timestamps"),
        "qpu_charge_time_seconds": (metrics.get("usage") or {}).get("qpu_charge_time_seconds"),
        "resource_units": (metrics.get("usage") or {}).get("value"),
        "circuits_execution_time_s": (metrics.get("circuits_execution_time_ns") or 0) / 1e9,
        "instance_usage_after": {
            key: usage.get(key)
            for key in (
                "usage_consumed_seconds",
                "usage_remaining_seconds",
                "usage_limit_seconds",
                "usage_consumed_ru",
                "usage_remaining_ru",
            )
        },
    }
    return counts, info


def _random_k_objectives(mu, sigma, cost, k, lam, n_draws, rng) -> np.ndarray:
    """Objective of ``n_draws`` fresh uniform K-subsets. Same formula as ``objective_score``."""
    from app.models.qaoa_b3 import HOLDING_SESSIONS

    n = mu.shape[0]
    keys = rng.random((n_draws, n))
    picks = np.argpartition(keys, k, axis=1)[:, :k]
    x = np.zeros((n_draws, n), dtype=np.float64)
    np.put_along_axis(x, picks, 1.0, axis=1)
    quad = np.einsum("ij,jk,ik->i", x, sigma, x)
    return (HOLDING_SESSIONS / k) * (x @ mu) - lam * (HOLDING_SESSIONS / (k * k)) * quad - (1.0 / k) * (x @ cost)


def _best_of(mu, sigma, cost, k, lam, draws, reps, rng) -> np.ndarray:
    return np.asarray([_random_k_objectives(mu, sigma, cost, k, lam, draws, rng).max() for _ in range(reps)])


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze a finished IBM QAOA B3 job. Paper only.")
    parser.add_argument("--run-json", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run = json.loads(args.run_json.read_text(encoding="utf-8"))
    job_ids = run.get("ibm_job_ids") or []
    if len(job_ids) != 1:
        raise SystemExit("expected exactly one IBM job id in the run JSON")
    k, lam = int(run["K"]), float(run["lambda"])
    days = [date.fromisoformat(d) for d in run["rebalance_dates"]]
    snaps = {s.rebalance: s for s in load_snapshot_dir(args.snapshots, days)}
    counts_list, info = _fetch_counts(job_ids[0])
    rng = np.random.Generator(np.random.PCG64(CONTROL_SEED))
    per_date = []
    for day, counts, row in zip(days, counts_list, run["rows"], strict=True):
        tickers, mu, sigma, cost = instance_from_snapshot(snaps[day], k)
        n = len(tickers)
        total = int(sum(counts.values()))
        weights = []
        feasible_scores = []
        for bits, shots in counts.items():
            chosen = indices_from_bitstring(str(bits), n)
            weights.extend([len(chosen)] * int(shots))
            if len(chosen) == k:
                feasible_scores.extend([objective_score(mu, sigma, cost, chosen, lam)] * int(shots))
        weights_a = np.asarray(weights)
        marginal = np.zeros(n)
        for bits, shots in counts.items():
            for j in indices_from_bitstring(str(bits), n):
                marginal[j] += int(shots)
        marginal /= total
        in_milp = np.zeros(n, dtype=bool)
        in_milp[list(row["milp_indices"])] = True
        from scipy.stats import mannwhitneyu

        mwu_p = float(mannwhitneyu(marginal[in_milp], marginal[~in_milp], alternative="greater").pvalue)
        feas = np.asarray(feasible_scores)
        n_feas = int(feas.size)
        p_uniform = math.comb(n, k) / 2**n
        # Control: uniform bitstrings with the same number of shots keep ~p_uniform*shots K-strings.
        n_ctrl = max(1, int(round(p_uniform * total)))
        pool = _random_k_objectives(mu, sigma, cost, k, lam, 200000, rng)
        ctrl_best_same_feasible = _best_of(mu, sigma, cost, k, lam, max(1, n_feas), CONTROL_REPS, rng)
        ctrl_best_uniform_shots = _best_of(mu, sigma, cost, k, lam, n_ctrl, CONTROL_REPS, rng)
        mean_rand = float(pool.mean())
        milp = float(row["milp_objective"])
        best = float(row["objective"])

        def ar(x: float, base: float = mean_rand, top: float = milp) -> float:
            return (x - base) / (top - base)

        per_date.append(
            {
                "rebalance_date": day.isoformat(),
                "n_qubits": n,
                "shots": total,
                "frac_feasible_hw": n_feas / total,
                "frac_feasible_uniform": p_uniform,
                "hamming_weight_mean_hw": float(weights_a.mean()),
                "hamming_weight_mean_uniform": n / 2,
                "distinct_feasible_bitstrings": int(len({b for b in counts if len(indices_from_bitstring(str(b), n)) == k})),
                "best_objective_hw": best,
                "mean_feasible_objective_hw": float(feas.mean()) if n_feas else None,
                "mean_random_k_objective": mean_rand,
                "milp_objective": milp,
                "sa_objective": float(row["sa_objective"]),
                "approx_ratio_best_hw": ar(best),
                "approx_ratio_mean_feasible_hw": ar(float(feas.mean())) if n_feas else None,
                "approx_ratio_sa": ar(float(row["sa_objective"])),
                "control_best_of_same_feasible_count_mean": float(ctrl_best_same_feasible.mean()),
                "control_best_of_same_feasible_count_p95": float(np.quantile(ctrl_best_same_feasible, 0.95)),
                "hw_best_percentile_vs_same_feasible_control": float((ctrl_best_same_feasible < best).mean()),
                "control_best_of_uniform_shots_mean": float(ctrl_best_uniform_shots.mean()),
                "hw_best_percentile_vs_uniform_shots_control": float((ctrl_best_uniform_shots < best).mean()),
                "random_k_beating_hw_mean_feasible": float((pool > feas.mean()).mean()) if n_feas else None,
                "marginal_p1_min": float(marginal.min()),
                "marginal_p1_max": float(marginal.max()),
                "marginal_p1_mean_milp_names": float(marginal[in_milp].mean()),
                "marginal_p1_mean_other_names": float(marginal[~in_milp].mean()),
                "marginal_milp_names_higher_mwu_p": mwu_p,
                "overlap_vs_milp": row["overlap_vs_milp"],
                "overlap_vs_sa": row["overlap_vs_sa"],
            }
        )
    out = {
        "schema_version": "qaoa-b3-ibm-analysis-1",
        "paper_only": True,
        "eligible_for_live_trading": False,
        "solver": run["solver"],
        "K": k,
        "lambda": lam,
        "p": run["p"],
        "job": info,
        "control": {
            "kind": "uniform random K-subsets (same objective, same K)",
            "reps": CONTROL_REPS,
            "seed": CONTROL_SEED,
            "fresh_draws_per_rep": "same count as the hardware's K-feasible shots, or round(C(N,K)/2^N * shots)",
            "mean_pool": 200000,
        },
        "per_date": per_date,
    }
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for item in per_date:
        print(json.dumps(item))
    print(json.dumps(info, default=str))


if __name__ == "__main__":
    main()
