"""Kalman beta: causality, regime tracking, and pairs integration.

The filter must never see the future, must cross a beta regime break
faster than the 120-day rolling OLS, and must stay opt-in in
pairs_backtest (default hedge unchanged). Paper only.
"""

import numpy as np
import pytest

from app.models.capm import CAPMAnalyzer
from app.models.cointegration import pairs_backtest
from app.models.kalman_beta import kalman_beta_series, kalman_hedge_series, rolling_beta_series


def _regime_returns(n=479, seed=7):
    rng = np.random.default_rng(seed)
    beta_true = np.empty(n)
    beta_true[:160] = 0.6
    beta_true[160:340] = 1.4
    beta_true[340:] = 0.9
    x = rng.normal(0, 0.01, n)
    y = beta_true * x + rng.normal(0, 0.008, n)
    return y, x, beta_true


def _days_to_midpoint(est, break_day, old, new):
    mid = (old + new) / 2.0
    for t in range(break_day, len(est)):
        if np.isfinite(est[t]) and est[t] >= mid:
            return t - break_day
    return 10**9


def test_kalman_beta_is_causal():
    y, x, _ = _regime_returns()
    _, beta_a, _ = kalman_beta_series(y, x)
    y2, x2 = y.copy(), x.copy()
    y2[300:] += 0.05
    x2[300:] -= 0.03
    _, beta_b, _ = kalman_beta_series(y2, x2)
    np.testing.assert_allclose(beta_a[:300], beta_b[:300], atol=1e-12)


def test_rolling_beta_is_causal():
    y, x, _ = _regime_returns()
    _, beta_a, _ = rolling_beta_series(y, x, window=120)
    y2 = y.copy()
    y2[400:] += 0.05
    _, beta_b, _ = rolling_beta_series(y2, x, window=120)
    np.testing.assert_allclose(beta_a[:400], beta_b[:400], atol=1e-12)


def test_kalman_tracks_regime_break_faster_than_window():
    y, x, beta_true = _regime_returns()
    _, beta_k, _ = kalman_beta_series(y, x)
    _, beta_w, _ = rolling_beta_series(y, x, window=120)
    cross_k = _days_to_midpoint(beta_k, 160, 0.6, 1.4)
    cross_w = _days_to_midpoint(beta_w, 160, 0.6, 1.4)
    assert cross_k < cross_w
    start = 120
    rmse_k = float(np.sqrt(np.nanmean((beta_true[start:] - beta_k[start:]) ** 2)))
    rmse_w = float(np.sqrt(np.nanmean((beta_true[start:] - beta_w[start:]) ** 2)))
    assert rmse_k < rmse_w


def test_kalman_hedge_recovers_level_beta():
    rng = np.random.default_rng(5)
    x = np.cumsum(rng.normal(0, 1, 400)) + 50
    y = 2.0 * x + 3.0 + rng.normal(0, 0.2, 400)
    _, beta, resid = kalman_hedge_series(y, x)
    assert beta[-1] == pytest.approx(2.0, abs=0.35)
    assert np.isfinite(resid[60:]).all()


def test_pairs_backtest_kalman_is_opt_in_and_paper_only():
    rng = np.random.default_rng(5)
    x = np.cumsum(rng.normal(0, 1, 400)) + 50
    y = 2.0 * x + 3.0 + rng.normal(0, 0.2, 400)
    bt = pairs_backtest(y, x, hedge_method="kalman")
    assert bt["hedge"] == "kalman_frozen_at_entry"
    assert bt["hedge_method"] == "kalman"
    assert bt["eligible_for_live_trading"] is False
    assert np.isfinite(bt["final_equity"]) and bt["final_equity"] > 0
    default = pairs_backtest(y, x)
    assert default["hedge"] == "expanding_ols_frozen_at_entry"


def test_pairs_backtest_rejects_unknown_hedge_method():
    rng = np.random.default_rng(5)
    x = np.cumsum(rng.normal(0, 1, 200)) + 50
    y = 2.0 * x + rng.normal(0, 0.2, 200)
    with pytest.raises(ValueError, match="hedge_method"):
        pairs_backtest(y, x, hedge_method="magic")


def test_dynamic_beta_constant_regime():
    rng = np.random.default_rng(99)
    market = rng.normal(0.0004, 0.012, 300)
    asset = 1.2 * market + rng.normal(0, 0.008, 300)
    out = CAPMAnalyzer.dynamic_beta(asset, market)
    assert out["beta_kalman_final"] == pytest.approx(1.2, abs=0.3)
    assert out["beta_window_final"] == pytest.approx(1.2, abs=0.3)
    assert out["eligible_for_live_trading"] is False
    assert len(out["beta_kalman_sample"]) > 10
