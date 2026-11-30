"""Run one QAOA B3 subset on Aer or on IBM Quantum hardware.

Paper only. ``eligible_for_live_trading`` stays false. No broker order.

Local Aer, no credentials, on the versioned schema fixtures (not a market result):

    python scripts/run_qaoa_b3_quantum.py \
        --snapshots docs/reports/qaoa-b3/fixtures \
        --solver qaoa_aer \
        --k 15 \
        --lambda 1 \
        --p 1 \
        --n-dates 2 \
        --json docs/reports/qaoa-b3/quantum-pilot.json \
        --selections docs/reports/qaoa-b3/quantum-selections.parquet

IBM dry-run. Fetches the backend and transpiles. Does not call SamplerV2.run:

    export IBM_QUANTUM_TOKEN=...            # or IBM_QUANTUM_TOKEN_FILE=/path/to/token
    export IBM_QUANTUM_INSTANCE='<crn or hub/group/project>'

    python scripts/run_qaoa_b3_quantum.py \
        --snapshots docs/reports/qaoa-b3/snapshots \
        --solver qaoa_ibm \
        --backend ibm_fez \
        --k 15 \
        --lambda 1 \
        --p 1 \
        --n-dates 3 \
        --shots 4096 \
        --budget-seconds 300 \
        --dry-run \
        --json docs/reports/qaoa-b3/ibm-dry-run.json

IBM sample, same command without ``--dry-run``. Add ``--p 2`` as well to include
the optional second layer in the same budget. The process exits 2 when the
pre-submit QPU-second estimate is above the budget, and submits nothing.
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

from app.models.qaoa_b3 import (  # noqa: E402
    ELIGIBLE_FOR_LIVE_TRADING,
    SA_SEED,
    Selection,
)
from app.models.qaoa_b3_io import load_snapshot_dir, write_selections  # noqa: E402
from app.models.qaoa_b3_quantum import (  # noqa: E402
    DEFAULT_BACKEND_NAME,
    DEFAULT_BUDGET_SECONDS,
    DEFAULT_SHOTS,
    SUBMITTED_JOB_IDS,
    QpuBudgetExceeded,
    load_holdout_rows,
    run_pilot,
    select_dates,
)


def _jsonable(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(item) for item in value.tolist()]
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, float | np.floating):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str | int | bool) or value is None:
        return value
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _selection_rows(report: dict) -> list[Selection]:
    if report["solver"] == "qaoa_ibm" and not report["submitted"]:
        return []
    rows: list[Selection] = []
    gate = report.get("gate") or {}
    n_trials = None if gate.get("n_trials_decision") is None else int(gate["n_trials_decision"])
    for row in report["rows"]:
        rows.append(
            Selection(
                rebalance=date.fromisoformat(str(row["rebalance_date"])),
                solver=str(row["solver"]),
                k=int(row["K"]),
                lam=float(row["lambda"]),
                p=int(row["p"]),
                tickers=tuple(row.get("tickers") or []),
                seed=int(row["seed"]) if row.get("seed") is not None else None,
                n_trials_total=n_trials,
            )
        )
        _append_classical(rows, row, n_trials, milp_names=row.get("milp_tickers"), sa_names=row.get("sa_tickers"))
    return rows


def _append_classical(
    rows: list[Selection],
    row: dict,
    n_trials: int | None,
    *,
    milp_names: list[str] | None,
    sa_names: list[str] | None,
) -> None:
    day = date.fromisoformat(str(row["rebalance_date"]))
    if milp_names:
        rows.append(
            Selection(day, "milp_exact", int(row["K"]), float(row["lambda"]), None, tuple(milp_names), n_trials_total=n_trials)
        )
    if sa_names:
        rows.append(
            Selection(
                day,
                "sa",
                int(row["K"]),
                float(row["lambda"]),
                None,
                tuple(sa_names),
                seed=SA_SEED,
                n_trials_total=n_trials,
            )
        )


def _parse_layers(values: list[str]) -> list[int]:
    layers: list[int] = []
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            layers.append(int(part))
    if not layers:
        return [1]
    return list(dict.fromkeys(layers))


def main() -> None:
    parser = argparse.ArgumentParser(description="QAOA B3 subset on Aer or IBM Quantum. Paper only.")
    parser.add_argument("--snapshots", type=Path, default=Path("docs/reports/qaoa-b3/snapshots"))
    parser.add_argument("--holdout", type=Path, default=None)
    parser.add_argument("--solver", choices=("qaoa_aer", "qaoa_ibm"), default="qaoa_ibm")
    parser.add_argument("--backend", default=DEFAULT_BACKEND_NAME)
    parser.add_argument("--k", type=int, required=True)
    parser.add_argument("--lambda", dest="lam", type=float, required=True)
    parser.add_argument("--p", action="append", default=[])
    parser.add_argument("--n-dates", type=int, default=3)
    parser.add_argument("--dates", default=None, help="Comma-separated rebalance dates. Overrides --n-dates.")
    parser.add_argument("--shots", type=int, default=DEFAULT_SHOTS)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--budget-seconds", type=float, default=DEFAULT_BUDGET_SECONDS)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--angle-strategy", choices=("aer_transfer", "fixed"), default="aer_transfer")
    parser.add_argument("--maxiter", type=int, default=25)
    parser.add_argument("--full-optimize-qubits", type=int, default=12)
    parser.add_argument("--proxy-qubits", type=int, default=12)
    parser.add_argument("--max-hardware-evals", type=int, default=1)
    parser.add_argument("--optimization-level", type=int, default=3)
    parser.add_argument("--no-dd", action="store_true")
    parser.add_argument("--no-twirling", action="store_true")
    parser.add_argument("--json", type=Path, default=Path("docs/reports/qaoa-b3/quantum-pilot.json"))
    parser.add_argument("--selections", type=Path, default=Path("docs/reports/qaoa-b3/quantum-selections.parquet"))
    parser.add_argument("--registry", type=Path, default=Path("data/qaoa-b3/quantum-trials.sqlite"))
    args = parser.parse_args()
    explicit = None
    if args.dates:
        explicit = [date.fromisoformat(part.strip()) for part in args.dates.split(",") if part.strip()]
    snapshots = load_snapshot_dir(args.snapshots, explicit)
    snapshots = select_dates(snapshots, args.n_dates, explicit)
    holdout_dir = args.holdout
    if holdout_dir is None:
        sibling = args.snapshots / "holdout"
        holdout_dir = sibling if sibling.is_dir() else None
    market_sample = "fixtures" not in args.snapshots.parts
    try:
        report = run_pilot(
            snapshots,
            solver=args.solver,
            k=args.k,
            lam=args.lam,
            layers=_parse_layers(args.p),
            shots=args.shots,
            seed=args.seed,
            strategy=args.angle_strategy,
            full_optimize_qubits=args.full_optimize_qubits,
            proxy_qubits=args.proxy_qubits,
            maxiter=args.maxiter,
            budget_seconds=args.budget_seconds,
            submit=args.solver == "qaoa_ibm" and not args.dry_run,
            backend_name=args.backend,
            optimization_level=args.optimization_level,
            max_hardware_evals=args.max_hardware_evals,
            dynamical_decoupling=not args.no_dd,
            twirling=not args.no_twirling,
            holdout_rows=load_holdout_rows(holdout_dir),
            registry_path=args.registry,
            market_sample=market_sample,
        )
    except QpuBudgetExceeded as exc:
        payload = {
            "eligible_for_live_trading": False,
            "paper_only": True,
            "submitted": False,
            "verdict": "inconclusivo",
            "reason": str(exc),
            "qpu_estimate": exc.estimate.to_dict(),
        }
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8")
        print(payload["reason"], args.json, flush=True)
        sys.exit(2)
    report["eligible_for_live_trading"] = ELIGIBLE_FOR_LIVE_TRADING
    report["ibm_job_ids"] = list(SUBMITTED_JOB_IDS)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(_jsonable(report), ensure_ascii=False, indent=2), encoding="utf-8")
    selections = _selection_rows(report)
    if selections:
        write_selections(args.selections, selections)
    estimate = report.get("qpu_estimate")
    if estimate:
        print(
            f"qpu_seconds_per_job={estimate['qpu_seconds_per_job']:.6f} "
            f"qpu_seconds_total={estimate['qpu_seconds_total']:.6f} "
            f"within_budget={estimate['within_budget']} submitted={report['submitted']}",
            flush=True,
        )
    print(report["verdict"], args.json, flush=True)


if __name__ == "__main__":
    main()
