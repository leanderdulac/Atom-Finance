"""Round 41: rolling-window empirical bands vs full-history empirical.

Pre-registered a priori (N = 2 variants, no search): bands at t use only the
last W non-overlapping h-blocks, W in {20, 40}. Causal; fixtures only.
Ship criterion: coverage closer to 90% than full-history in >= 3/4 cells
WITHOUT widening bands by more than the full-history empirical already does.

Run from anywhere: python backend/research_rolling_empirical.py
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

WINDOWS = (20, 40)
MIN_BLOCKS = 10


def rolling_emp_bands(prices, horizon_days, max_blocks, warmup=60, level=0.90,
                      min_blocks=MIN_BLOCKS):
    px = np.asarray(prices, dtype=np.float64)
    rets = np.diff(np.log(px))
    lo_q = (1.0 - level) / 2.0
    hits, widths = 0, []
    for t in range(warmup, len(rets) - horizon_days + 1, horizon_days):
        nblocks = min(t // horizon_days, max_blocks)
        if t // horizon_days < min_blocks:
            continue
        blk = rets[t - nblocks * horizon_days:t].reshape(nblocks, horizon_days)
        lo, hi = np.quantile(blk.sum(axis=1), [lo_q, 1.0 - lo_q])
        realized = float(np.log(px[t + horizon_days]) - np.log(px[t]))
        widths.append(hi - lo)
        hits += lo <= realized <= hi
    n = len(widths)
    return {"coverage": hits / n if n else float("nan"), "n": n,
            "width": float(np.mean(widths)) if n else float("nan")}


def main():
    fx = default_fixture_dir()
    for ticker in ["PETR4", "ETHUSDT"]:
        closes, _ = load_fixture_closes(fx, ticker)
        print(f"== {ticker} ==")
        for h in [5, 21]:
            e = interval_coverage(closes, h, dist="empirical", min_blocks=MIN_BLOCKS)
            line = (f" h={h}: full {e['coverage']:.4f} (n {e['n_blocks']}, "
                    f"w {e['mean_width']:.4f})")
            for w in WINDOWS:
                r = rolling_emp_bands(closes, h, w)
                line += f" | w{w} {r['coverage']:.4f} (n {r['n']}, w {r['width']:.4f})"
            print(line)


if __name__ == "__main__":
    main()
