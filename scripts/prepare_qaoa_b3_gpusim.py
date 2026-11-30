"""Build the self-contained instance bundle for the GPU QAOA simulation pilot.

Research only. Paper only. Reads snapshot JSON, writes one JSON bundle with the
cost polynomial (same ``portfolio_cost`` as the IBM path) plus the classical
references (MILP exact, SA) for every date. No network, no orders.

Names above the 32-qubit cap are pre-filtered to the top 32 by the standalone
score ``63/K*mu_i - lambda*63/K^2*Sigma_ii - c_i/K``; the bundle records whether
the full-universe MILP optimum survived the cut.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.models.qaoa_b3 import HOLDING_SESSIONS, SA_SEED, objective_score, solve_milp, solve_sa  # noqa: E402
from app.models.qaoa_b3_gpusim import energy_of, pauli_scale  # noqa: E402
from app.models.qaoa_b3_io import load_snapshot_json  # noqa: E402
from app.models.qaoa_b3_quantum import instance_from_snapshot, portfolio_cost  # noqa: E402

CAP = 32


def random_k_mean(mu: np.ndarray, sigma: np.ndarray, cost: np.ndarray, k: int, lam: float) -> float:
    """Exact mean objective of a uniform K-subset of the given names."""
    n = len(mu)
    h = HOLDING_SESSIONS
    p1 = k / n
    p2 = k * (k - 1) / (n * (n - 1))
    tr = float(np.trace(sigma))
    off = float(sigma.sum()) - tr
    quad = p1 * tr + p2 * off
    return (h / k) * p1 * float(mu.sum()) - lam * (h / (k * k)) * quad - (1.0 / k) * p1 * float(cost.sum())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshots", type=Path, required=True)
    ap.add_argument("--dates", nargs="+", required=True)
    ap.add_argument("--k", type=int, default=15)
    ap.add_argument("--lam", type=float, default=1.0)
    ap.add_argument("--ibm-run", type=Path, default=None, help="ibm-run.json, to carry the hardware angles")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    k, lam = a.k, a.lam
    hw_rows = {}
    if a.ibm_run is not None:
        for row in json.loads(a.ibm_run.read_text())["rows"]:
            hw_rows[str(row["rebalance_date"])] = row
    out = []
    for d in a.dates:
        snap = load_snapshot_json(a.snapshots / f"{d}.json")
        tickers, mu, sigma, cost = instance_from_snapshot(snap, k)
        n_univ = len(tickers)
        full_milp = solve_milp(mu, sigma, cost, k, lam)
        full_sa = solve_sa(mu, sigma, cost, k, lam, SA_SEED)
        milp_obj = objective_score(mu, sigma, cost, full_milp, lam)
        sa_obj = objective_score(mu, sigma, cost, full_sa, lam)
        if n_univ > CAP:
            h = HOLDING_SESSIONS
            st = (h / k) * mu - lam * (h / k**2) * np.diag(sigma) - cost / k
            idx = np.sort(np.argsort(-st, kind="stable")[:CAP])
            rule = "standalone_top32"
        else:
            idx = np.arange(n_univ)
            rule = "none"
        pos = {int(g): j for j, g in enumerate(idx)}
        smu, ssig, scost = mu[idx], sigma[np.ix_(idx, idx)], cost[idx]
        kept = set(full_milp) <= set(pos)
        sub_milp = solve_milp(smu, ssig, scost, k, lam)
        sub_milp_obj = objective_score(smu, ssig, scost, sub_milp, lam)
        model = portfolio_cost(smu, ssig, scost, k, lam)
        scale = pauli_scale(model.linear, model.quad)
        assert math.isclose(scale, model.scale, rel_tol=1e-9), (scale, model.scale)
        e_opt = energy_of(sub_milp, model.linear, model.quad, model.constant)
        assert math.isclose(e_opt, -sub_milp_obj, rel_tol=1e-7, abs_tol=1e-9), (e_opt, sub_milp_obj)
        q = np.triu(model.quad, 1)
        e_plus = model.constant + model.linear.sum() / 2 + q.sum() / 4
        rec = {
            "date": d,
            "n_universe": n_univ,
            "n": int(len(idx)),
            "k": k,
            "lam": lam,
            "prefilter": rule,
            "universe_indices": [int(i) for i in idx],
            "tickers": [tickers[int(i)] for i in idx],
            "milp_optimum_kept": bool(kept),
            "linear": model.linear.tolist(),
            "quad": model.quad.tolist(),
            "constant": float(model.constant),
            "scale": float(model.scale),
            "penalty": float(model.penalty),
            "mu": smu.tolist(),
            "sigma": ssig.tolist(),
            "cost": scost.tolist(),
            "milp_objective": float(milp_obj),
            "milp_indices_universe": [int(i) for i in full_milp],
            "milp_objective_instance": float(sub_milp_obj),
            "milp_indices": [int(i) for i in sub_milp],
            "milp_bitindex": int(sum(1 << int(i) for i in sub_milp)),
            "sa_objective": float(sa_obj),
            "sa_indices_universe": [int(i) for i in full_sa],
            "sa_indices": [pos[int(i)] for i in full_sa] if set(full_sa) <= set(pos) else None,
            "random_k_mean_instance": float(random_k_mean(smu, ssig, scost, k, lam)),
            "random_k_mean_universe": float(random_k_mean(mu, sigma, cost, k, lam)),
            "energy_plus_state": float(e_plus),
            "energy_optimum": float(e_opt),
            "feasible_mass_uniform": math.comb(len(idx), k) / 2 ** len(idx),
        }
        hw = hw_rows.get(d)
        if hw is not None:
            rec["ibm_hardware"] = {
                "betas": hw.get("betas"),
                "gammas": hw.get("gammas"),
                "objective": hw.get("objective"),
                "indices": hw.get("indices"),
            }
        out.append(rec)
        print(d, n_univ, "->", len(idx), "kept", kept, "milp", round(milp_obj, 5), "sa", round(sa_obj, 5), flush=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"schema_version": "qaoa-b3-gpusim-bundle-1", "paper_only": True,
                                 "eligible_for_live_trading": False, "instances": out}, indent=None))


if __name__ == "__main__":
    main()
