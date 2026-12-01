"""Negative result, round 40: regime-conditional empirical bands fail.

Question: do trailing-block empirical bands improve if each band uses only
trailing blocks from the SAME volatility state?

State(t) = trailing-60d realized vol vs its expanding history, median split
(fixed a priori): 'calm' / 'stressed'. Bands at t use only trailing h-blocks
whose own start-state matches (min 10 per state). Fully causal; fixtures only.

Result: worse than full-history empirical in 3/4 cells, collapse on ETH h21
(0.7759 vs 0.9189). N = 1 variant tried; no search, no rescue attempts.
Full-history empirical stands. See docs/reports/regime-conditional-empirical-20261122.md.

Run from anywhere: python backend/research_regime_empirical.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

from app.models.calibration import (  # noqa: E402
    default_fixture_dir,
    interval_coverage,
    load_fixture_closes,
)

RV_WINDOW = 60
RV_MIN_HIST = 126


def state_at(rets, t):
    """Vol state at index t from data[:t] only. None if not enough history."""
    if t < RV_MIN_HIST:
        return None
    cur = float(np.std(rets[t - RV_WINDOW:t]))
    trail = np.array([np.std(rets[i - RV_WINDOW:i]) for i in range(RV_WINDOW, t)])
    return "stressed" if cur > float(np.median(trail)) else "calm"


def regime_emp_bands(prices, horizon_days, warmup=60, level=0.90, min_blocks=10):
    px = np.asarray(prices, dtype=np.float64)
    rets = np.diff(np.log(px))
    lo_q = (1.0 - level) / 2.0
    starts = list(range(warmup, len(rets) - horizon_days + 1, horizon_days))
    sums = []
    for t in starts:
        nblocks = t // horizon_days
        if nblocks < 1:
            continue
        blk = rets[t - nblocks * horizon_days:t].reshape(nblocks, horizon_days)
        base = t - nblocks * horizon_days
        for j in range(nblocks):
            sums.append((base + j * horizon_days, float(blk[j].sum())))
    keyed = {}
    for s, v in sums:
        st = state_at(rets, s)
        if st is not None:
            keyed.setdefault(s, (v, st))
    hits, widths, used = 0, [], []
    for t in starts:
        st = state_at(rets, t)
        if st is None:
            continue
        pool = [v for s, (v, b) in keyed.items() if s < t and b == st]
        if len(pool) < min_blocks:
            continue
        lo, hi = np.quantile(pool, [lo_q, 1.0 - lo_q])
        realized = float(np.log(px[t + horizon_days]) - np.log(px[t]))
        widths.append(hi - lo)
        used.append(t)
        if lo <= realized <= hi:
            hits += 1
    n = len(used)
    return {"coverage": hits / n if n else float("nan"), "n": n,
            "width": float(np.mean(widths)) if n else float("nan")}


def main():
    fx = default_fixture_dir()
    for ticker in ["PETR4", "ETHUSDT"]:
        closes, _ = load_fixture_closes(fx, ticker)
        print(f"== {ticker} ==")
        for h in [5, 21]:
            g = interval_coverage(closes, h)
            e = interval_coverage(closes, h, dist="empirical")
            r = regime_emp_bands(closes, h)
            print(f" h={h}: gauss {g['coverage']:.4f} (w {g['mean_width']:.4f}) | "
                  f"emp {e['coverage']:.4f} (n {e['n_blocks']}, w {e['mean_width']:.4f}) | "
                  f"reg-emp {r['coverage']:.4f} (n {r['n']}, w {r['width']:.4f})")


if __name__ == "__main__":
    main()
