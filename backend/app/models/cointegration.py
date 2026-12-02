"""
Engle & Granger (1987) residual-based cointegration and a lagged pairs backtest.

Hedge ratio is OLS of y on x. Stationarity of the residual is tested with ADF(1)
against MacKinnon (2010) residual-based critical values for the bivariate case.
The trading loop uses an expanding z-score after a warm-up so the entry threshold
does not see the future. The hedge that defines the spread is expanding OLS by
default, or a causal Kalman filter (kalman_beta.py) when hedge_method="kalman".
This is still a toy: it is not Johansen and not a production execution model.
"""

from __future__ import annotations

import numpy as np

from app.models.kalman_beta import kalman_hedge_series

# MacKinnon (2010) residual-based cointegration tau critical values,
# constant, no trend, N=1 extra regressor (bivariate), T=∞.
_MACKINNON = {0.01: -3.90, 0.05: -3.34, 0.10: -3.04}


def _ols(y: np.ndarray, x: np.ndarray) -> tuple[float, float, np.ndarray]:
    n = len(y)
    a = np.column_stack([np.ones(n), x])
    coef, _, _, _ = np.linalg.lstsq(a, y, rcond=None)
    alpha, beta = float(coef[0]), float(coef[1])
    residual = y - (alpha + beta * x)
    return alpha, beta, residual


def _adf_tstat(residual: np.ndarray, lags: int = 1) -> float:
    """ADF(1) t-statistic, constant, no trend.

    The intercept column is load-bearing: callers compare this statistic
    against constant-included critical values (MacKinnon residual tables in
    engle_granger, Dickey-Fuller -2.86 in mean_reversion/target_choice).
    """
    e = np.asarray(residual, dtype=np.float64)
    de = np.diff(e)
    y = de[lags:]
    lagged = e[lags:-1]
    cols = [np.ones_like(y), lagged]
    for lag in range(1, lags + 1):
        cols.append(de[lags - lag : len(de) - lag])
    x = np.column_stack(cols)
    coef, residuals, _, _ = np.linalg.lstsq(x, y, rcond=None)
    if residuals.size:
        sse = float(residuals[0])
    else:
        sse = float(np.sum((y - x @ coef) ** 2))
    df = max(len(y) - x.shape[1], 1)
    sigma2 = sse / df
    xtx_inv = np.linalg.pinv(x.T @ x)
    se_gamma = float(np.sqrt(max(sigma2 * xtx_inv[1, 1], 1e-18)))
    return float(coef[1] / se_gamma)


def _half_life(residual: np.ndarray) -> float:
    e = residual[:-1]
    de = np.diff(residual)
    if np.std(e) < 1e-18:
        return float("inf")
    theta = float(np.dot(e, de) / np.dot(e, e))
    phi = 1.0 + theta
    if phi <= 0 or phi >= 1:
        return float("inf")
    return float(-np.log(2.0) / np.log(phi))


def engle_granger(y: np.ndarray, x: np.ndarray, significance: float = 0.05) -> dict:
    y = np.asarray(y, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    if y.shape != x.shape or len(y) < 60:
        raise ValueError("Need two aligned series with at least 60 observations")
    if not np.all(np.isfinite(y)) or not np.all(np.isfinite(x)):
        raise ValueError("Series must be finite")

    alpha, beta, residual = _ols(y, x)
    tstat = _adf_tstat(residual, lags=1)
    crit = _MACKINNON.get(significance, _MACKINNON[0.05])
    cointegrated = bool(tstat < crit)
    rho = float(np.corrcoef(y, x)[0, 1])
    return {
        "alpha": round(alpha, 8),
        "beta": round(beta, 8),
        "adf_tstat": round(tstat, 4),
        "critical_value": crit,
        "significance": significance,
        "cointegrated": cointegrated,
        "half_life_days": None if not np.isfinite(_half_life(residual)) else round(_half_life(residual), 2),
        "residual_std": round(float(np.std(residual, ddof=1)), 6),
        "correlation": round(rho, 4),
        "n": int(len(y)),
        "math": (
            "y_t = α + β x_t + e_t. Reject a unit root in e_t (Engle–Granger) "
            "if the ADF t-stat is below the MacKinnon critical value."
        ),
        "what_broke": [
            "OLS hedge ratio here is a full-sample diagnostic; pairs_backtest defines the traded spread with a causal expanding OLS or Kalman beta.",
            "ADF has low power in short samples and is sensitive to lag choice.",
            "Bivariate EG ignores a possible third common factor — run johansen() on the panel.",
            "Cointegration can vanish after a corporate action the price series did not adjust.",
        ],
    }


def _expanding_hedge(
    y: np.ndarray, x: np.ndarray, min_est: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Causal (expanding) OLS hedge ratio: at bar t, (α_t, β_t) use only data[:t+1].

    Returns (alpha, beta, residual) arrays over y, x. The residual at t is
    y_t − (α_t + β_t x_t) with coefficients that never consume the t+1…T
    observations, so a signal built on it does not look through the future.
    """
    n = len(y)
    res = np.full(n, np.nan)
    beta = np.zeros(n)
    alpha = np.zeros(n)
    sx = sxx = sxy = sy = 0.0
    for t in range(n):
        xt, yt = float(x[t]), float(y[t])
        sx += xt
        sxx += xt * xt
        sxy += xt * yt
        sy += yt
        k = t + 1
        if k < min_est:
            continue
        m = np.array([[k, sx], [sx, sxx]])
        c = np.array([sy, sxy])
        ab = np.linalg.pinv(m) @ c  # [α_t, β_t] — causal, normal-equations OLS
        alpha[t], beta[t] = ab
        res[t] = yt - (ab[0] + ab[1] * xt)
    return alpha, beta, res


def frozen_spread_return(y0: float, x0: float, y1: float, x1: float, beta0: float) -> float:
    """One-bar return of +1 y vs β0 x on the entry gross notional.

    (Δy − β0 Δx) / (|y0| + |β0||x0|). This is the book, not r_y − β r_x.
    """
    g0 = abs(float(y0)) + abs(float(beta0)) * abs(float(x0))
    if g0 < 1e-12 or not np.isfinite(beta0):
        return 0.0
    return (float(y1) - float(y0) - float(beta0) * (float(x1) - float(x0))) / g0


def pairs_backtest(
    y: np.ndarray,
    x: np.ndarray,
    entry_z: float = 2.0,
    exit_z: float = 0.5,
    warmup: int = 60,
    commission: float = 0.0005,
    slippage: float = 0.0002,
    initial_capital: float = 100_000.0,
    hedge_method: str = "expanding_ols",
    kalman_q_beta: float = 1e-4,
) -> dict:
    """
    Dollar-neutral pairs: long the cheap leg / short the rich leg when |z| > entry,
    flatten when |z| < exit. Signal at t, fill at t+1. Costs on both legs.

    PnL is the frozen book on gross two-leg notional:
    r = (Δy − β0 Δx) / (|y| + |β0||x|), with β frozen at entry. Applying a
    share-count OLS β to percent returns (r_y − β r_x) inflates ETH/SOL-like books.

    The hedge ratio that *defines the z-score* is causal: expanding OLS
    (α_t, β_t) on data[:t+1] by default, or a Kalman filter
    (hedge_method="kalman", kalman_q_beta = beta state-noise variance)
    whose spread is the one-step prediction residual. Either way β is
    frozen at entry for the open book. `engle_granger` is still run on
    the full sample as the (legitimate) cointegration hypothesis test
    and reported as diagnostics.
    """
    if hedge_method not in ("expanding_ols", "kalman"):
        raise ValueError("hedge_method must be 'expanding_ols' or 'kalman'")
    y = np.asarray(y, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    stats = engle_granger(y, x)
    try:
        joh = johansen(np.column_stack([y, x]), k_ar=2)
        stats["johansen_rank"] = joh["rank"]
        stats["johansen_trace"] = joh["trace"]
    except ValueError:
        stats["johansen_rank"] = None

    n = len(y)
    min_est = 20
    warmup = max(min_est, min(warmup, n // 3))
    if hedge_method == "kalman":
        _, beta, spread = kalman_hedge_series(y, x, q_beta=kalman_q_beta, min_est=min_est)
    else:
        _, beta, spread = _expanding_hedge(y, x, min_est)
    spread_window: list[float] = []  # causal residuals accumulated for the expanding z

    position = 0  # +1 long spread (long y, short β x)
    equity = initial_capital
    curve = [equity]
    trades = 0
    costs_paid = 0.0
    wins = 0
    closed = 0
    beta0 = 0.0
    one_way = commission + slippage  # both legs, as a fraction of gross notional

    for t in range(warmup, n - 1):
        st = spread[t]
        if np.isfinite(st):
            spread_window.append(st)
        w = np.asarray(spread_window)
        if len(w) < 2:
            continue
        mu = float(np.mean(w))
        sd = float(np.std(w, ddof=1)) if len(w) > 1 else 0.0
        z = 0.0 if sd < 1e-12 else (st - mu) / sd
        target = position
        if position == 0:
            if z > entry_z:
                target = -1
            elif z < -entry_z:
                target = 1
        elif abs(z) < exit_z:
            target = 0

        fill = t + 1
        b_sig = beta[t] if np.isfinite(beta[t]) else float(stats["beta"])
        if target != position:
            turnover = abs(target - position)
            cost = turnover * one_way
            costs_paid += cost * equity
            equity *= 1.0 - cost
            if position != 0:
                closed += 1
            trades += 1
            if target != 0:
                beta0 = float(b_sig)
            position = target
        if position != 0:
            pnl = position * frozen_spread_return(
                float(y[fill - 1]), float(x[fill - 1]),
                float(y[fill]), float(x[fill]),
                beta0,
            )
            equity *= 1.0 + pnl
        curve.append(equity)

    rets = np.diff(curve) / np.array(curve[:-1])
    if closed:
        wins = int(np.sum(rets > 0))
    total = curve[-1] / initial_capital - 1
    vol = float(np.std(rets) * np.sqrt(252)) if len(rets) else 0.0
    sharpe = float(np.mean(rets) / max(np.std(rets), 1e-12) * np.sqrt(252)) if len(rets) else 0.0
    peak = np.maximum.accumulate(curve)
    mdd = float(np.min(np.array(curve) / peak - 1.0))
    return {
        **stats,
        "entry_z": entry_z,
        "exit_z": exit_z,
        "warmup": warmup,
        "trades": trades,
        "costs_paid": round(float(costs_paid), 4),
        "total_return_pct": round(total * 100, 4),
        "sharpe": round(sharpe, 4),
        "max_drawdown_pct": round(mdd * 100, 4),
        "annualized_vol_pct": round(vol * 100, 4),
        "final_equity": round(float(curve[-1]), 2),
        "win_day_pct": round(100.0 * wins / max(len(rets), 1), 2),
        "costs_drag_note": (
            "One-way cost (c+s) of gross two-leg notional at each unit of turnover; "
            "round-trip is 2×(c+s). β frozen at entry."
        ),
        "pnl_unit": "gross_two_leg_notional",
        "hedge": "kalman_frozen_at_entry" if hedge_method == "kalman" else "expanding_ols_frozen_at_entry",
        "hedge_method": hedge_method,
        "kalman_q_beta": float(kalman_q_beta) if hedge_method == "kalman" else None,
        "out_of_sample": False,
        "eligible_for_live_trading": False,
        "equity_curve_sample": [round(v, 2) for v in curve[:: max(1, len(curve) // 80)]],
        "what_broke": stats["what_broke"] + [
            (
                "Kalman beta moves daily for the signal but the open book freezes β at entry; "
                "a regime break mid-trade leaves the hedge stale until exit, and re-hedging daily would add turnover cost."
                if hedge_method == "kalman"
                else "Expanding hedge ratio is a toy OLS; the Kalman hedge (hedge_method='kalman') reacts faster to regime breaks."
            ),
            "β shares of x vs 1 share of y ignores lot size, borrow, and dividend timing.",
            "PnL is (Δy − β0 Δx)/(|y|+|β0||x|); r_y − β r_x with share-count β inflates the book.",
            "No capacity, no halt on residual-variance jumps, no corporate-action calendar.",
        ],
    }


# MacKinnon–Haug–Michelis (1999) asymptotic 5% trace critical values,
# constant in the VECM, no deterministic trend. Indexed by (n − r).
_JOHANSEN_TRACE_5 = {1: 3.8415, 2: 15.4943, 3: 29.7971, 4: 47.8545}


def johansen(levels: np.ndarray, k_ar: int = 2) -> dict:
    """
    Johansen trace test on a levels panel (T × n).

    VECM: Δy_t = Π y_{t-1} + Σ Γ_i Δy_{t-i} + μ + ε_t,  Π = αβ′.
    Rank(Π) is the number of cointegrating relations. Bivariate EG is the
    special case n=2 estimated by OLS; Johansen does not pick a dependent
    variable and will reject a third common factor that EG would miss.
    """
    Y = np.asarray(levels, dtype=np.float64)
    if Y.ndim != 2:
        raise ValueError("levels must be a 2-D array of shape (T, n)")
    T_full, n = Y.shape
    if n < 2 or n > 4:
        raise ValueError("Johansen here supports 2 to 4 series")
    if T_full < 80:
        raise ValueError("Need at least 80 observations for Johansen")
    if not np.all(np.isfinite(Y)):
        raise ValueError("levels must be finite")

    p = max(int(k_ar), 1)
    dY = np.diff(Y, axis=0)
    lags = p - 1
    start = lags
    Z0 = dY[start:]
    Z1 = Y[start:-1]
    N = Z0.shape[0]
    if lags > 0:
        parts = [np.ones((N, 1))]
        for lag in range(1, lags + 1):
            parts.append(dY[start - lag : start - lag + N])
        Z2 = np.hstack(parts)
    else:
        Z2 = np.ones((N, 1))

    def _resid(Z: np.ndarray) -> np.ndarray:
        coef, _, _, _ = np.linalg.lstsq(Z2, Z, rcond=None)
        return Z - Z2 @ coef

    R0 = _resid(Z0)
    R1 = _resid(Z1)
    S00 = (R0.T @ R0) / N
    S11 = (R1.T @ R1) / N
    S01 = (R0.T @ R1) / N
    A = np.linalg.pinv(S11) @ (S01.T @ np.linalg.pinv(S00) @ S01)
    eigvals, eigvecs = np.linalg.eig(A)
    eigvals = np.clip(np.real(eigvals), 0.0, 0.999999)
    order = np.argsort(eigvals)[::-1]
    eigvals = eigvals[order]
    eigvecs = np.real(eigvecs[:, order])

    trace = []
    crits = []
    for r in range(n):
        stat = float(-N * np.sum(np.log(1.0 - eigvals[r:])))
        crit = _JOHANSEN_TRACE_5[n - r]
        trace.append(round(stat, 4))
        crits.append(crit)

    rank = 0
    for r, (stat, crit) in enumerate(zip(trace, crits, strict=True)):
        if stat > crit:
            rank = r + 1
        else:
            break

    vec = eigvecs[:, 0]
    if abs(vec[0]) > 1e-12:
        vec = vec / vec[0]
    return {
        "n_series": n,
        "n_obs": int(N),
        "k_ar": p,
        "eigenvalues": [round(float(v), 6) for v in eigvals],
        "trace": trace,
        "trace_crit_5pct": crits,
        "rank": int(rank),
        "cointegrated": bool(rank >= 1),
        "first_coint_vector": [round(float(v), 6) for v in vec],
        "math": (
            "Trace(r) = −T Σ_{i=r+1}^n ln(1−λ_i). Reject r=0 at 5% if trace exceeds "
            "MacKinnon–Haug–Michelis (1999). The first eigenvector is β̂, normalised on series 0."
        ),
        "what_broke": [
            "Asymptotic critical values, not a small-sample Bartlett correction.",
            "Lag p is not selected by information criteria; misspecified p distorts rank.",
            "A constant in the VECM is assumed; a linear trend needs a different table.",
            "Rank 1 is not a tradable spread: you still need a hedge, costs, and a halt rule.",
        ],
    }

