"""Pre-registered spectral feature block: causality is the contract.

Spec: trailing 128 log returns, demeaned, Hann, rFFT, six features.
Truncating or mutating the future must not change any feature up to t.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.models.spectral import SPECTRAL_FEATURE_NAMES, spectral_features

WINDOW = 128


def _returns(n: int = 400, seed: int = 7) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, 0.01, n)


def test_shape_names_and_warmup_nan() -> None:
    feats = spectral_features(_returns(), window=WINDOW)
    assert feats.shape == (400, 6)
    assert len(SPECTRAL_FEATURE_NAMES) == 6
    assert np.all(np.isnan(feats[: WINDOW - 1]))
    assert np.all(np.isfinite(feats[WINDOW - 1 :]))


def test_shorter_than_window_is_all_nan() -> None:
    feats = spectral_features(_returns(WINDOW - 1), window=WINDOW)
    assert feats.shape == (WINDOW - 1, 6)
    assert np.all(np.isnan(feats))


def test_causality_by_truncation() -> None:
    returns = _returns()
    full = spectral_features(returns, window=WINDOW)
    for cut in (WINDOW, 200, 399):
        truncated = spectral_features(returns[:cut], window=WINDOW)
        np.testing.assert_array_equal(full[:cut], truncated)


def test_causality_future_mutation_does_not_reach_back() -> None:
    returns = _returns()
    base = spectral_features(returns, window=WINDOW)
    mutated = returns.copy()
    mutated[250:] = np.random.default_rng(99).normal(0.05, 0.2, len(mutated) - 250)
    alt = spectral_features(mutated, window=WINDOW)
    np.testing.assert_array_equal(base[:250], alt[:250])
    assert not np.allclose(base[300], alt[300])


def test_determinism_and_scale_invariance() -> None:
    returns = _returns()
    first = spectral_features(returns, window=WINDOW)
    second = spectral_features(returns.copy(), window=WINDOW)
    np.testing.assert_array_equal(first, second)
    # Band ratios/entropy/period/centroid are scale-free: raw power (vol in
    # disguise) must not enter the block.
    scaled = spectral_features(returns * 10.0, window=WINDOW)
    np.testing.assert_allclose(first, scaled, rtol=1e-10, atol=1e-12, equal_nan=True)


def test_band_ratios_sum_to_one_and_bounds() -> None:
    feats = spectral_features(_returns(), window=WINDOW)[WINDOW - 1 :]
    np.testing.assert_allclose(feats[:, :3].sum(axis=1), 1.0, rtol=0, atol=1e-12)
    assert np.all((feats[:, :3] >= 0.0) & (feats[:, :3] <= 1.0))
    assert np.all((feats[:, 3] >= 0.0) & (feats[:, 3] <= 1.0))
    assert np.all((feats[:, 4] >= 2.0) & (feats[:, 4] <= 64.0))
    assert np.all((feats[:, 5] > 0.0) & (feats[:, 5] <= 0.5))


def test_pure_cycle_lands_in_its_band() -> None:
    t = np.arange(400, dtype=np.float64)
    sine16 = 0.01 * np.sin(2.0 * np.pi * t / 16.0)  # period 16 -> mid band
    feats = spectral_features(sine16, window=WINDOW)[-1]
    assert feats[1] > 0.99
    assert feats[4] == pytest.approx(16.0)
    assert feats[5] == pytest.approx(1.0 / 16.0, abs=1e-6)
    noise = spectral_features(_returns(), window=WINDOW)[-1]
    assert feats[3] < noise[3]  # entropy: pure cycle << white noise


def test_nonfinite_inside_window_is_nan_not_invented() -> None:
    returns = _returns()
    returns[200] = np.nan
    feats = spectral_features(returns, window=WINDOW)
    assert np.all(np.isfinite(feats[199]))
    assert np.all(np.isnan(feats[200 : 200 + WINDOW]))
    assert np.all(np.isfinite(feats[200 + WINDOW]))


def test_constant_window_is_nan() -> None:
    feats = spectral_features(np.full(300, 0.001), window=WINDOW)
    assert np.all(np.isnan(feats))


def test_panel_input_matches_per_asset() -> None:
    panel = np.column_stack([_returns(seed=1), _returns(seed=2)])
    feats = spectral_features(panel, window=WINDOW)
    assert feats.shape == (400, 2, 6)
    np.testing.assert_allclose(feats[:, 0], spectral_features(panel[:, 0], window=WINDOW), equal_nan=True)
    np.testing.assert_allclose(feats[:, 1], spectral_features(panel[:, 1], window=WINDOW), equal_nan=True)


def test_invalid_window_rejected() -> None:
    with pytest.raises(ValueError):
        spectral_features(_returns(), window=127)
    with pytest.raises(ValueError):
        spectral_features(_returns(), window=8)
