"""Metrics, baselines and the deflated-Sharpe step for K1.

Research and paper only. ``eligible_for_live_trading`` is false.
Reuses ATOM's own ``winners_curse.deflated_sharpe``.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
from scipy import stats

BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.winners_curse import deflated_sharpe, sharpe_moments  # noqa: E402

SQRT2PI = math.sqrt(2.0 * math.pi)
PERIODS_PER_YEAR = 12.0  # one observation per monthly origin


def spearman_ic(score: np.ndarray, realized: np.ndarray) -> float:
    m = np.isfinite(score) & np.isfinite(realized)
    if m.sum() < 5 or np.ptp(score[m]) == 0 or np.ptp(realized[m]) == 0:
        return float("nan")
    return float(stats.spearmanr(score[m], realized[m]).statistic)


def ic_summary(ics: list[float]) -> dict[str, float]:
    a = np.asarray([x for x in ics if np.isfinite(x)], dtype=float)
    if len(a) < 3:
        return {"n": int(len(a)), "mean_ic": float("nan"), "t_stat": float("nan")}
    sd = float(a.std(ddof=1))
    t = float(a.mean() / (sd / math.sqrt(len(a)))) if sd > 0 else float("nan")
    return {"n": int(len(a)), "mean_ic": float(a.mean()), "std_ic": sd, "t_stat": t,
            "hit_origins": float((a > 0).mean())}


def hit_rate(pred_sign_score: np.ndarray, realized: np.ndarray) -> dict[str, float]:
    """Share of (name, origin) pairs where the sign of the score equals the sign of the outcome."""
    m = np.isfinite(pred_sign_score) & np.isfinite(realized) & (pred_sign_score != 0) & (realized != 0)
    if m.sum() == 0:
        return {"n": 0, "hit": float("nan"), "base_rate_up": float("nan")}
    hit = float((np.sign(pred_sign_score[m]) == np.sign(realized[m])).mean())
    return {"n": int(m.sum()), "hit": hit, "base_rate_up": float((realized[m] > 0).mean())}


def crps_ensemble(samples: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Energy-form CRPS per forecast. ``samples`` is (N, S), ``y`` is (N,). Fair (S-1) estimator."""
    s = np.asarray(samples, dtype=np.float64)
    n, k = s.shape
    term1 = np.abs(s - y[:, None]).mean(axis=1)
    srt = np.sort(s, axis=1)
    w = 2.0 * np.arange(1, k + 1) - k - 1.0
    sum_pairs = (srt * w).sum(axis=1)  # sum_{i<j}|x_i-x_j| = sum_i (2i-k-1) x_(i)
    term2 = sum_pairs / (k * (k - 1))
    return term1 - term2


def crps_gaussian(mu: np.ndarray, sigma: np.ndarray, y: np.ndarray) -> np.ndarray:
    sigma = np.maximum(sigma, 1e-9)
    z = (y - mu) / sigma
    return sigma * (z * (2 * stats.norm.cdf(z) - 1) + 2 * stats.norm.pdf(z) - 1.0 / math.sqrt(math.pi))


def interval_coverage(lo: np.ndarray, hi: np.ndarray, y: np.ndarray) -> float:
    m = np.isfinite(lo) & np.isfinite(hi) & np.isfinite(y)
    return float(((y[m] >= lo[m]) & (y[m] <= hi[m])).mean()) if m.any() else float("nan")


def sample_interval(samples: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    a = (1.0 - level) / 2.0
    return np.quantile(samples, a, axis=1), np.quantile(samples, 1.0 - a, axis=1)


def gaussian_interval(mu: np.ndarray, sigma: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    z = stats.norm.ppf(0.5 + level / 2.0)
    return mu - z * sigma, mu + z * sigma


def winsorize(x: np.ndarray, lo: float = 0.01, hi: float = 0.99) -> np.ndarray:
    m = np.isfinite(x)
    if m.sum() < 10:
        return x
    a, b = np.quantile(x[m], [lo, hi])
    return np.clip(x, a, b)


def decile_long_short(score: np.ndarray, realized_log: np.ndarray, frac: float = 0.1) -> dict[str, float]:
    """Equal-weight top minus bottom decile, one rebalance. Realised simple returns, winsorised 1/99."""
    m = np.isfinite(score) & np.isfinite(realized_log)
    if m.sum() < 20:
        return {"ls": float("nan"), "long": float("nan"), "short": float("nan"), "n": int(m.sum())}
    sc, rl = score[m], winsorize(np.expm1(realized_log[m]))
    k = max(2, int(round(len(sc) * frac)))
    order = np.argsort(sc, kind="mergesort")
    lo_i, hi_i = order[:k], order[-k:]
    lg, sh = float(rl[hi_i].mean()), float(rl[lo_i].mean())
    return {"ls": lg - sh, "long": lg, "short": sh, "n": int(m.sum()), "k": k}


def net_of_cost(ls: np.ndarray, one_way_bps: float) -> np.ndarray:
    """Flat cost, full turnover each rebalance: both legs, in and out (4 one-way trades per name pair)."""
    return ls - 4.0 * one_way_bps / 1e4


def sharpe_block(returns: np.ndarray, n_trials: int, trial_sharpes: list[float] | None = None) -> dict:
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 8:
        return {"n_obs": int(len(r)), "sharpe_ann": float("nan"), "dsr": float("nan")}
    mom = sharpe_moments(r, PERIODS_PER_YEAR)
    out = {"n_obs": int(mom["n_obs"]), "sharpe_ann": float(mom["observed_sharpe"]), "skew": float(mom["skew"]),
           "excess_kurtosis": float(mom["excess_kurtosis"]), "mean_monthly": float(r.mean()),
           "std_monthly": float(r.std(ddof=1))}
    d = deflated_sharpe(mom["observed_sharpe"], n_trials, int(mom["n_obs"]), mom["skew"], mom["excess_kurtosis"],
                        PERIODS_PER_YEAR)
    out.update({"n_trials": n_trials, "sr_star": d["sr_star"], "dsr": d["deflated_sharpe_prob"],
                "significant_at_95": d["significant_at_95"]})
    if trial_sharpes is not None and len(trial_sharpes) >= 2:
        d2 = deflated_sharpe(mom["observed_sharpe"], n_trials, int(mom["n_obs"]), mom["skew"],
                             mom["excess_kurtosis"], PERIODS_PER_YEAR, trial_sharpes=trial_sharpes)
        out["dsr_empirical_trial_var"] = d2["deflated_sharpe_prob"]
    return out
