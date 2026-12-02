"""Dynamic beta via Kalman filter, with rolling-OLS beta for comparison.

Model (Harvey 1989; standard state-space regression):
    state:       [alpha_t, beta_t] = [alpha_{t-1}, beta_{t-1}] + eta_t
    observation: y_t = alpha_t + beta_t * x_t + e_t

The beta is a latent state that moves every bar, updated with a gain
proportional to its own uncertainty — unlike a W-day rolling OLS, whose
estimate is by construction a mixture of the old and new regimes for W
days after a break (its expected midpoint crossing is W/2 days).

The react-vs-smooth trade-off is explicit, not hidden in a window
length: Q (state-noise variance, q_beta / q_alpha) against R
(observation-noise variance). Larger q_beta tracks breaks faster and
chases more noise in calm stretches; there is no free lunch, and the
sim in atom-sims (kalman_beta.py, 200 seeds) measured both sides.

Everything here is causal: the estimate at t uses only data[:t+1].
The innovation (one-step prediction residual) is returned as the
spread/residual series, so the signal at t never reuses y_t twice.
Paper/backtest only — nothing here places or sizes live orders.
"""

from __future__ import annotations

import numpy as np

DEFAULT_WINDOW = 120
DEFAULT_Q_BETA = 5e-4  # beta random-walk step: sd ~0.022/day


def _validate(y: np.ndarray, x: np.ndarray, min_est: int) -> tuple[np.ndarray, np.ndarray]:
    y = np.asarray(y, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    if y.shape != x.shape or y.ndim != 1:
        raise ValueError("y and x must be aligned 1-D series")
    if len(y) < max(min_est + 10, 30):
        raise ValueError("Need at least 30 aligned observations")
    if not np.all(np.isfinite(y)) or not np.all(np.isfinite(x)):
        raise ValueError("Series must be finite")
    return y, x


def _ols_init(y: np.ndarray, x: np.ndarray) -> tuple[float, float, float, np.ndarray]:
    """OLS on the init window -> (alpha, beta, residual variance, coef covariance)."""
    n = len(y)
    a = np.column_stack([np.ones(n), x])
    coef, _, _, _ = np.linalg.lstsq(a, y, rcond=None)
    resid = y - a @ coef
    dof = max(n - 2, 1)
    r_var = float(np.dot(resid, resid) / dof)
    cov = r_var * np.linalg.pinv(a.T @ a)
    return float(coef[0]), float(coef[1]), max(r_var, 1e-18), cov


def _kalman_regression(
    y: np.ndarray,
    x: np.ndarray,
    q_beta: float,
    q_alpha: float | None,
    r: float | None,
    min_est: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Causal Kalman regression. Returns (alpha, beta, innovation).

    alpha/beta are the filtered state at each t (data[:t+1]); the
    innovation at t is y_t minus the one-step prediction made before
    seeing y_t, so a trading signal on it is honest. Series are NaN
    before min_est: the first min_est bars only initialise the filter.
    """
    if q_beta <= 0:
        raise ValueError("q_beta must be positive")
    y, x = _validate(y, x, min_est)
    n = len(y)
    alpha = np.full(n, np.nan)
    beta = np.full(n, np.nan)
    innov = np.full(n, np.nan)
    if n <= min_est:
        return alpha, beta, innov

    a0, b0, r_var, cov = _ols_init(y[:min_est], x[:min_est])
    obs_var = float(r) if r is not None else r_var
    if obs_var <= 0:
        raise ValueError("r must be positive")
    # Alpha lives in y units: scale its drift with the observation noise
    # unless the caller pins it. Beta is unitless and gets q_beta as-is.
    alpha_var = float(q_alpha) if q_alpha is not None else 1e-4 * obs_var
    if alpha_var < 0:
        raise ValueError("q_alpha must be non-negative")
    q = np.diag([alpha_var, float(q_beta)])

    state = np.array([a0, b0])
    p = cov.copy()
    for t in range(min_est, n):
        p = p + q  # predict: uncertainty grows with state noise
        h = np.array([1.0, x[t]])
        innov[t] = y[t] - float(h @ state)  # one-step prediction residual
        s = float(h @ p @ h) + obs_var
        gain = (p @ h) / s  # gain rises with uncertainty: fast after breaks
        state = state + gain * innov[t]
        p = p - np.outer(gain, h @ p)
        p = (p + p.T) / 2.0  # keep symmetric against float drift
        alpha[t], beta[t] = float(state[0]), float(state[1])
    return alpha, beta, innov


def kalman_beta_series(
    asset_returns: np.ndarray,
    market_returns: np.ndarray,
    q_beta: float = DEFAULT_Q_BETA,
    q_alpha: float | None = None,
    r: float | None = None,
    min_est: int = 20,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Kalman beta for returns: asset_t = alpha_t + beta_t * market_t + e_t."""
    return _kalman_regression(asset_returns, market_returns, q_beta, q_alpha, r, min_est)


def kalman_hedge_series(
    y: np.ndarray,
    x: np.ndarray,
    q_beta: float = 1e-4,
    q_alpha: float | None = None,
    r: float | None = None,
    min_est: int = 20,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Kalman hedge ratio for price levels: y_t = alpha_t + beta_t * x_t + e_t.

    Slower default beta drift than the returns filter: a hedge ratio on
    levels that jumps daily would churn the book; the pairs backtest
    still freezes beta at entry for PnL (see cointegration.py).
    """
    return _kalman_regression(y, x, q_beta, q_alpha, r, min_est)


def rolling_beta_series(
    asset_returns: np.ndarray,
    market_returns: np.ndarray,
    window: int = DEFAULT_WINDOW,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rolling OLS (with intercept) over the last `window` bars. Causal.

    Returns (alpha, beta, residual); NaN before the window fills. This
    is the estimator the Kalman filter is compared against.
    """
    if window < 10:
        raise ValueError("window must be at least 10")
    y, x = _validate(asset_returns, market_returns, window)
    n = len(y)
    alpha = np.full(n, np.nan)
    beta = np.full(n, np.nan)
    resid = np.full(n, np.nan)
    # Cumulative sums give the sliding window's sufficient statistics.
    cs_x = np.concatenate([[0.0], np.cumsum(x)])
    cs_y = np.concatenate([[0.0], np.cumsum(y)])
    cs_xx = np.concatenate([[0.0], np.cumsum(x * x)])
    cs_xy = np.concatenate([[0.0], np.cumsum(x * y)])
    for t in range(window - 1, n):
        lo = t - window + 1
        sx = cs_x[t + 1] - cs_x[lo]
        sy = cs_y[t + 1] - cs_y[lo]
        sxx = cs_xx[t + 1] - cs_xx[lo]
        sxy = cs_xy[t + 1] - cs_xy[lo]
        m = np.array([[float(window), sx], [sx, sxx]])
        ab = np.linalg.pinv(m) @ np.array([sy, sxy])
        alpha[t], beta[t] = float(ab[0]), float(ab[1])
        resid[t] = y[t] - (alpha[t] + beta[t] * x[t])
    return alpha, beta, resid


def dynamic_beta(
    asset_returns: np.ndarray,
    market_returns: np.ndarray,
    window: int = DEFAULT_WINDOW,
    q_beta: float = DEFAULT_Q_BETA,
) -> dict:
    """Side-by-side dynamic beta: rolling window vs Kalman, final values.

    The true beta is latent in real data — this reports the two causal
    estimates and how far apart they are, never a "true" beta.
    """
    y, x = _validate(asset_returns, market_returns, 20)
    _, beta_k, _ = kalman_beta_series(y, x, q_beta=q_beta)
    _, beta_w, _ = rolling_beta_series(y, x, window=window)
    finite_k = beta_k[np.isfinite(beta_k)]
    finite_w = beta_w[np.isfinite(beta_w)]
    if not len(finite_k) or not len(finite_w):
        raise ValueError("Not enough observations for a dynamic beta")
    both = np.isfinite(beta_k) & np.isfinite(beta_w)
    step = max(1, int(both.sum()) // 80)
    idx = np.where(both)[0][::step]
    return {
        "beta_kalman_final": round(float(finite_k[-1]), 4),
        "beta_window_final": round(float(finite_w[-1]), 4),
        "beta_static_note": "Full-sample OLS beta stays in CAPMAnalyzer.compute_beta.",
        "mean_abs_kalman_minus_window": round(float(np.mean(np.abs(beta_k[both] - beta_w[both]))), 4),
        "window": int(window),
        "q_beta": float(q_beta),
        "beta_kalman_sample": [round(float(beta_k[t]), 4) for t in idx],
        "beta_window_sample": [round(float(beta_w[t]), 4) for t in idx],
        "eligible_for_live_trading": False,
        "math": (
            "State [alpha_t, beta_t] random walk; observation y_t = alpha_t + "
            "beta_t x_t + e_t. Gain K_t = P_t h_t / (h_t' P_t h_t + R): the "
            "estimate leans on new data exactly when its own uncertainty is high."
        ),
        "what_broke": [
            "True beta is latent in real returns; only the two estimates exist.",
            "q_beta is a judgement call: too high chases noise in calm stretches, "
            "too low re-creates the window's lag inside the filter.",
            "A daily-moving beta implies a daily-rebalanced hedge; turnover cost "
            "is not modelled here.",
        ],
    }
