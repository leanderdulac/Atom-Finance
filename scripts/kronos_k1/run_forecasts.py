"""Forecast stage of the Kronos K1 evaluation. Resumable and checkpointed.

Research and paper only. ``eligible_for_live_trading`` is false. No order is sent.

One shard per (model, origin): ``<out>/forecasts/<model>/<YYYY-MM-DD>.npz`` holding the
tickers and, for every name, ``n_samples`` sampled log-price paths ``log(close_k / close_0)``
for k = 1..20. Shards are written atomically; a rerun skips finished shards, so a pod that
restarts, or a run stopped by the watchdog, keeps all completed work. Origins are visited
in a seeded shuffled order, so a run cut short covers a random slice of time, not only
the early years. Batches group names that share one context length and are sized by the
model's ``max_seqs`` (names x samples); a CUDA out-of-memory error halves the batch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import data as D
from . import models as M

PRED_LEN = max(D.HORIZONS)


def stable_seed(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) % (2**31 - 1)


def atomic_savez(path: Path, **arrays) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp.npz")
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)


def atomic_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def shard_path(out: Path, model: str, origin: pd.Timestamp) -> Path:
    return Path(out) / "forecasts" / model / f"{origin.date().isoformat()}.npz"


def plan_origins(market: D.Market, order: str, seed: int, limit: int | None) -> list[pd.Timestamp]:
    origins = D.month_end_origins(market)
    if order == "shuffled":
        rng = np.random.default_rng(seed)
        origins = [origins[i] for i in rng.permutation(len(origins))]
    return origins[:limit] if limit else origins  # 0 or None means all


def forecast_shard(predictor, spec: M.ModelSpec, contexts: list[D.Context], origin: pd.Timestamp, n_samples: int,
                   max_seqs: int, device: str, amp: str | None = None) -> tuple[list[str], np.ndarray, dict]:
    """Return tickers, log-price paths (N, S, 20) and batch stats for one (model, origin)."""
    groups: dict[int, list[D.Context]] = {}
    for c in contexts:
        groups.setdefault(len(c.frame), []).append(c)
    tickers: list[str] = []
    chunks: list[np.ndarray] = []
    batches = 0
    for length in sorted(groups, reverse=True):
        members = groups[length]
        bs = max(1, max_seqs // n_samples)
        i = 0
        while i < len(members):
            part = members[i:i + bs]
            seed = stable_seed(spec.name, origin.date(), length, i)
            try:
                paths = M.sample_paths(predictor, [c.frame for c in part], [c.frame["date"] for c in part],
                                       PRED_LEN, n_samples, seed=seed, amp=amp, **M.SAMPLING)
            except RuntimeError as exc:  # CUDA OOM: halve and retry the same slice
                if "out of memory" in str(exc).lower() and bs > 1:
                    import torch
                    torch.cuda.empty_cache()
                    bs = max(1, bs // 2)
                    continue
                raise
            close0 = np.array([c.frame["close"].iloc[-1] for c in part], dtype=np.float64)
            with np.errstate(divide="ignore", invalid="ignore"):
                lr = np.log(np.maximum(paths[..., 3], 1e-9) / close0[:, None, None])
            chunks.append(lr.astype(np.float32))
            tickers.extend(c.ticker for c in part)
            batches += 1
            i += len(part)
    arr = np.concatenate(chunks, axis=0) if chunks else np.zeros((0, n_samples, PRED_LEN), np.float32)
    return tickers, arr, {"batches": batches}


def run(args: argparse.Namespace) -> dict:
    import torch

    out = Path(args.out)
    market = D.load_market(Path(args.snapshot), verify=not args.skip_verify)
    origins = plan_origins(market, args.order, args.seed, args.max_origins)
    names = [m for m in args.models.split(",") if m]
    only = set(args.tickers.split(",")) if args.tickers else None
    if only:
        market.frames = {k: v for k, v in market.frames.items() if k in only}
    if args.threads:
        torch.set_num_threads(args.threads)
    device = args.device if args.device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
    predictors = {n: M.load_predictor(n, device) for n in names}
    status = {"state": "running", "device": device, "models": names, "n_origins": len(origins),
              "samples": args.samples, "top_n": args.top_n, "started": time.time(), "done_shards": 0,
              "total_shards": len(origins) * len(names), "forecasts": 0, "seconds_by_model": {n: 0.0 for n in names},
              "forecasts_by_model": {n: 0 for n in names}}
    timing_log = out / "timings.jsonl"
    deadline = time.time() + args.max_seconds if args.max_seconds else None
    for k, origin in enumerate(origins):
        ctxs = None
        for n in names:
            p = shard_path(out, n, origin)
            if p.exists():
                status["done_shards"] += 1
                continue
            if deadline and time.time() > deadline:
                status["state"] = "stopped_deadline"
                break
            if ctxs is None:
                ctxs = D.eligible_contexts(market, origin, top_n=args.top_n)
            spec = M.MODEL_SPECS[n]
            t0 = time.time()
            tickers, arr, info = forecast_shard(predictors[n], spec, ctxs, origin, args.samples,
                                                args.max_seqs or spec.max_seqs, device, args.amp or None)
            dt = time.time() - t0
            atomic_savez(p, tickers=np.array(tickers), log_paths=arr, origin=np.array(origin.date().isoformat()),
                         model=np.array(n), revision=np.array(spec.revision), n_samples=np.array(args.samples))
            nf = len(tickers)
            status["done_shards"] += 1
            status["forecasts"] += nf
            status["seconds_by_model"][n] += dt
            status["forecasts_by_model"][n] += nf
            with timing_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"model": n, "origin": origin.date().isoformat(), "forecasts": nf, "seconds": round(dt, 3),
                                     "per_forecast_s": round(dt / max(nf, 1), 4), "device": device,
                                     "samples": args.samples, "context_median": int(np.median([len(c.frame) for c in ctxs]))
                                     if ctxs else 0, **info}) + "\n")
            atomic_json(out / "status.json", {**status, "updated": time.time()})
        if status["state"] == "stopped_deadline":
            break
    if status["state"] == "running":
        status["state"] = "forecasts_complete"
    atomic_json(out / "status.json", {**status, "updated": time.time()})
    return status


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", required=True, help="b3_daily_ohlcv.parquet (manifest.json beside it)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--models", default="mini,small,base")
    ap.add_argument("--samples", type=int, default=20)
    ap.add_argument("--top-n", type=int, default=100)
    ap.add_argument("--order", choices=["shuffled", "chronological"], default="shuffled")
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--max-origins", type=int, default=None)
    ap.add_argument("--tickers", default="", help="comma list; smoke tests only")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--max-seqs", type=int, default=0, help="override names x samples per forward")
    ap.add_argument("--max-seconds", type=float, default=0.0, help="soft deadline for this stage")
    ap.add_argument("--amp", choices=["", "bf16"], default="", help="bf16 autocast for the transformer; off by default")
    ap.add_argument("--skip-verify", action="store_true")
    return ap


def main() -> None:
    print(json.dumps(run(build_parser().parse_args()), indent=1))


if __name__ == "__main__":
    main()
