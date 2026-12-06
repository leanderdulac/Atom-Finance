"""Rebuild the evidence ledger of the K1 pilot report from the files archived next to it.

Research and paper only. Nothing here touches Runpod or any paid API.

Reads ``results.json``, the provider billing record, ``approval.json`` and the last ``status.json`` of
the pilot directory, re-renders ``RESULTS.md`` from ``results.json`` (and fails if the committed file
differs, apart from the guard header), and writes ``evidence.jsonl``. Figures that the report derives
(the GPU rate and the full-run projections) are computed here from the measured seconds in
``status.json`` and the billed rate, so the report can cite them without estimating anything.

    python -m scripts.kronos_k1.pilot_evidence docs/reports/kronos-b3/pilot
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.report_guard.ledger import Ledger

from .analyze import GUARD_HEADER, SCORE_KINDS, render_md

SCENARIOS = {
    "pilot_24x50": (24 * 50, ("mini", "small", "base")),
    "full_131x100": (131 * 100, ("mini", "small", "base")),
    "half_names_131x50": (131 * 50, ("mini", "small", "base")),
    "pilot_24x50_mini_small": (24 * 50, ("mini", "small")),
}


def build(pilot: Path) -> Ledger:
    led = Ledger()
    result = json.loads((pilot / "results.json").read_text(encoding="utf-8"))
    led.flatten(result, "results.json")
    # results.json is written with sorted keys; render in the analysis order (horizon, then models, then baselines)
    order = list(result["models"]) + list(SCORE_KINDS)
    result["table"] = {sub: {hk: {k: per[k] for k in order if k in per}
                             for hk, per in sorted(t.items(), key=lambda kv: int(kv[0][1:]))}
                       for sub, t in result["table"].items()}
    md = render_md(result, led)
    committed = (pilot / "RESULTS.md").read_text(encoding="utf-8")
    body = lambda t: sorted(ln for ln in t.replace(GUARD_HEADER, "").splitlines() if ln.strip())  # noqa: E731
    if body(committed) != body(md):
        raise SystemExit("RESULTS.md content differs from the render of results.json; refusing to write a ledger for it")
    (pilot / "RESULTS.md").write_text(md, encoding="utf-8")

    billing_files = sorted(pilot.glob("billing-*.json"))
    if len(billing_files) != 1:
        raise SystemExit("expected exactly one billing-*.json")
    bill = json.loads(billing_files[0].read_text(encoding="utf-8"))
    led.flatten(bill, billing_files[0].name)
    rate = bill["gpuAmountUsd"] / bill["hoursBilled"]
    led.add("derived.gpu_usd_per_hour", rate, "usd", f"{billing_files[0].name} (gpuAmountUsd / hoursBilled)")

    led.flatten(json.loads((pilot / "approval.json").read_text(encoding="utf-8")), "approval.json")

    status = json.loads((pilot / "status.json").read_text(encoding="utf-8"))
    spf = {m: status["seconds_by_model"][m] / status["forecasts_by_model"][m] for m in status["forecasts_by_model"]}
    for m, v in spf.items():
        led.add(f"derived.seconds_per_forecast.{m}", v, "seconds", "status.json (seconds_by_model / forecasts_by_model)")
    for name, (n, models) in SCENARIOS.items():
        hours = {m: n * spf[m] / 3600.0 for m in models}
        total = sum(hours.values())
        for m, h in hours.items():
            led.add(f"derived.projection.{name}.hours.{m}", h, "hours", "status.json (forecasts x s/forecast / 3600)")
        led.add(f"derived.projection.{name}.hours.total", total, "hours", "status.json")
        led.add(f"derived.projection.{name}.usd_gpu", total * rate, "usd", "status.json x derived.gpu_usd_per_hour")
    return led


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pilot_dir")
    a = ap.parse_args()
    pilot = Path(a.pilot_dir)
    led = build(pilot)
    led.write(pilot / "evidence.jsonl")
    print(f"wrote {len(led.entries)} entries to {pilot / 'evidence.jsonl'}")


if __name__ == "__main__":
    main()
