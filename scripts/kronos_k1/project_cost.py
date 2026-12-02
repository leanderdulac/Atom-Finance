"""Project K1 GPU hours and cost from measured CPU timings and a stated FLOP model.

Research and paper only. Nothing here touches Runpod.

Forecast cost model. Kronos decodes without a key-value cache: each of the 20 autoregressive steps
re-runs the whole <=512 token context for every sample. Per forecast (one name, one origin):

    flops = S * steps * (2 * P * L + 4 * L^2 * d * layers)

with S samples, P parameters, L context tokens, d model width. The second term is attention scores
and values, counted without the causal saving. CPU wall time is measured, so the CPU effective
FLOP/s is known. The GPU sustained FLOP/s are ASSUMPTIONS, not measurements: RTX 2000 Ada peaks at
12 TFLOPS fp32 and about 48 TFLOPS bf16 dense (191.9 TFLOPS is FP8 with sparsity), on a 70 W card with
224 GB/s memory. Sustained fractions below are guesses until a GPU run measures them.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

PRICE_PER_H = 0.25
CAP_H = 5.0
BUDGET_H = 4.5
SPECS = {  # exact parameter counts of the pinned weights; width and depth from their config.json
    "mini": {"P": 4_108_032, "d": 256, "layers": 4},
    "small": {"P": 24_741_376, "d": 512, "layers": 8},
    "base": {"P": 102_310_592, "d": 832, "layers": 12},
}
# sustained TFLOPS (low, mid, high). fp32 peak 12; bf16 dense peak ~48. These are assumptions.
GPU_TFLOPS = {"fp32": (3.0, 5.0, 7.5), "bf16": (8.0, 14.0, 22.0)}


def flops_per_forecast(model: str, samples: int = 20, steps: int = 20, ctx: int = 512) -> float:
    s = SPECS[model]
    return samples * steps * (2.0 * s["P"] * ctx + 4.0 * ctx * ctx * s["d"] * s["layers"])


def n_forecasts(origins: int, names: int) -> int:
    return origins * names


def gpu_hours(models: list[str], origins: int, names: int, samples: int, prec: str, which: int) -> dict[str, float]:
    tf = GPU_TFLOPS[prec][which] * 1e12
    return {m: n_forecasts(origins, names) * flops_per_forecast(m, samples) / tf / 3600.0 for m in models}


def measured_cpu(timings: Path) -> dict[str, dict]:
    rows: dict[str, list[dict]] = {}
    for line in Path(timings).read_text().splitlines():
        r = json.loads(line)
        if r.get("device") == "cpu" and r["forecasts"] > 0:
            rows.setdefault(r["model"], []).append(r)
    out = {}
    for m, rs in rows.items():
        n = sum(r["forecasts"] for r in rs)
        sec = sum(r["seconds"] for r in rs)
        samples = rs[0]["samples"]
        eff = flops_per_forecast(m, samples) * n / sec / 1e9
        out[m] = {"shards": len(rs), "forecasts": n, "seconds": round(sec, 1), "s_per_forecast": round(sec / n, 2),
                  "effective_cpu_gflops": round(eff, 1), "samples": samples}
    return out


def table(origins: int, names: int, samples: int, models: list[str]) -> list[dict]:
    rows = []
    for prec in ("fp32", "bf16"):
        per = [gpu_hours(models, origins, names, samples, prec, i) for i in range(3)]
        tot = [sum(p.values()) for p in per]
        rows.append({"precision": prec, "hours_by_model_mid": {k: round(v, 2) for k, v in per[1].items()},
                     "hours_total_low_mid_high": [round(t, 1) for t in tot],
                     "usd_low_mid_high": [round(t * PRICE_PER_H, 2) for t in tot],
                     "fits_budget_mid": tot[1] <= BUDGET_H, "fits_budget_best_case": tot[0] <= BUDGET_H})
    return rows


SCENARIOS = {
    "full: 131 origins x 100 names x 3 models, 20 samples": dict(origins=131, names=100, samples=20),
    "half names: 131 x 50, 20 samples": dict(origins=131, names=50, samples=20),
    "half names, 10 samples: 131 x 50, 10 samples": dict(origins=131, names=50, samples=10),
    "stride 2 origins: 66 x 50, 20 samples": dict(origins=66, names=50, samples=20),
    "pilot: 24 origins x 50 names, 20 samples": dict(origins=24, names=50, samples=20),
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--timings", required=True)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    models = list(SPECS)
    res = {"price_per_hour_usd": PRICE_PER_H, "hard_cap_h": CAP_H, "budget_h": BUDGET_H, "gpu_tflops_assumed": GPU_TFLOPS,
           "flops_per_forecast": {m: flops_per_forecast(m) for m in models}, "cpu_measured": measured_cpu(Path(a.timings)),
           "scenarios": {k: {"params": v, "rows": table(**v, models=models)} for k, v in SCENARIOS.items()}}
    txt = json.dumps(res, indent=1)
    if a.out:
        Path(a.out).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
