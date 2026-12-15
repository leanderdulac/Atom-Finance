"""Spectral experiment runner: fold contract and arm-A equivalence.

Synthetic panel only — the recorded experiment runs on the committed B3
tape via ``python -m app.harness.spectral_study``.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from app.harness.spectral_study import (
    N_TRIALS,
    fit_predict_arm,
    fold_schedule,
    run_experiment,
    spectral_block,
)
from app.models.deep_forest import (
    BENCHMARK_CONFIG,
    CausalRidge,
    ResearchPanel,
    build_decision_frame,
)

CONFIG = replace(BENCHMARK_CONFIG, min_train=200, refit_every=50)


def _panel(n: int = 700, seed: int = 3) -> ResearchPanel:
    rng = np.random.default_rng(seed)
    returns = rng.normal(0.0003, 0.012, size=(n, 4))
    prices = 100.0 * np.exp(np.cumsum(returns, axis=0))
    return ResearchPanel(
        names=("AAA3", "BBB3", "CCC3", "DDD3"),
        sectors=("S1", "S1", "S2", "S2"),
        dates=tuple(f"20{20 + i // 252:02d}-01-01" for i in range(n)),
        prices=prices,
    )


def test_fold_schedule_matches_baseline_arithmetic() -> None:
    folds = fold_schedule(1185, BENCHMARK_CONFIG)
    assert folds[0] == (252, 254, 1)
    assert folds[1] == (315, 317, 1)
    assert len(folds) == 15
    for train_end, test_start, embargo in folds:
        assert train_end + embargo < test_start  # purge + embargo gap


def test_arm_a_replicates_causal_ridge_exactly() -> None:
    panel = _panel()
    frame = build_decision_frame(panel.prices, CONFIG)
    scores, folds = fit_predict_arm(frame.features, frame.labels, CONFIG)
    expected, expected_folds = CausalRidge(CONFIG).predict(frame.features, frame.labels)
    assert folds == expected_folds
    np.testing.assert_allclose(scores, expected, rtol=0, atol=1e-12, equal_nan=True)


def test_spectral_block_alignment_and_warmup() -> None:
    panel = _panel()
    frame = build_decision_frame(panel.prices, CONFIG)
    block = spectral_block(panel.prices, frame)
    assert block.shape == (frame.features.shape[0], 4, 6)
    # Decision rows are price indices 63..; spectral needs 128 log returns,
    # so rows with price index < 128 are NaN and the rest are finite.
    warmup = frame.index < 128
    assert np.all(np.isnan(block[warmup]))
    assert np.all(np.isfinite(block[~warmup]))


def test_placebo_is_deterministic_and_differs_from_b() -> None:
    panel = _panel()
    frame = build_decision_frame(panel.prices, CONFIG)
    spectral = spectral_block(panel.prices, frame)
    both = np.concatenate([frame.features, spectral], axis=2)
    b_scores, _ = fit_predict_arm(both, frame.labels, CONFIG)
    d_first, _ = fit_predict_arm(both, frame.labels, CONFIG, placebo_spectral=6)
    d_second, _ = fit_predict_arm(both, frame.labels, CONFIG, placebo_spectral=6)
    np.testing.assert_allclose(d_first, d_second, equal_nan=True)
    finite = np.isfinite(b_scores) & np.isfinite(d_first)
    assert not np.allclose(b_scores[finite], d_first[finite])


def test_run_experiment_structure_and_trial_count() -> None:
    result = run_experiment(_panel(), CONFIG)
    assert result["n_trials"] == N_TRIALS == 15
    assert result["eligible_for_live_trading"] is False
    assert set(result["arms"]) == {"A", "B", "C", "D"}  # type: ignore[arg-type]
    for row in result["arms"].values():  # type: ignore[attr-defined]
        assert row["n_oos"] > 0
        assert len(row["fold_sharpes_net"]) == result["n_folds"]
        assert 0.0 <= row["dsr"] <= 1.0
    assert isinstance(result["adopt_spectral_block"], bool)
    assert set(result["criterion_checks"]) == {  # type: ignore[arg-type]
        "dsr_b_gt_0_95_and_sharpe_gain_ge_0_15",
        "b_wins_majority_of_folds",
        "placebo_d_does_not_improve_on_a",
        "b_ge_a_with_doubled_costs",
        "turnover_b_le_1_5x_a",
    }
