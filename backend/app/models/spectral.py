"""Causal Fourier diagnostics and pre-registered spectral features.

The periodogram is linear-detrended and Hann-tapered. Entropy is 0 for one
pure cycle and 1 for a flat spectrum. ``rolling_spectral`` evaluates the
window that ends at t, so the print at t does not use later bars.

``spectral_features`` is the pure feature block of the 2026-12-15 spectral
experiment: six trailing-window features of log returns (band-power ratios,
spectral entropy, dominant period, frequency centroid). Rows before the
window fills, windows containing a non-finite return, and degenerate
zero-power windows are NaN; no value is invented.

Market returns sit near white noise (entropy near 1). A cycle found in a
price level is usually the trend the detrend did not fully remove. This is
a diagnostic, not a signal. ``eligible_for_live_trading`` is false.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import periodogram
from scipy.signal.windows import hann

from app.models._causal import ELIGIBLE_FOR_LIVE_TRADING, as_1d, check_positive_int

__all__ = [
    "ELIGIBLE_FOR_LIVE_TRADING",
    "SPECTRAL_FEATURE_NAMES",
    "SpectralRolling",
    "periodogram_peak",
    "rolling_spectral",
    "spectral_entropy",
    "spectral_features",
]

SPECTRAL_FEATURE_NAMES = (
    "spec_low_ratio",
    "spec_mid_ratio",
    "spec_high_ratio",
    "spec_entropy",
    "spec_dominant_period",
    "spec_centroid_freq",
)


def _spectrum(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    freq, power = periodogram(x, detrend="linear", window="hann", scaling="spectrum")
    return freq[1:], power[1:]


def periodogram_peak(x: object) -> float:
    """Dominant period, in samples, of the finite points of ``x``."""
    series = as_1d(x, "x")
    series = series[np.isfinite(series)]
    if len(series) < 8:
        raise ValueError("need at least 8 finite points")
    freq, power = _spectrum(series)
    return float(1.0 / freq[int(np.argmax(power))])


def spectral_entropy(x: object) -> float:
    """Normalised Shannon entropy of the periodogram, in [0, 1]."""
    series = as_1d(x, "x")
    series = series[np.isfinite(series)]
    if len(series) < 8:
        raise ValueError("need at least 8 finite points")
    _, power = _spectrum(series)
    total = float(power.sum())
    if total <= 0:
        return float("nan")
    q = power / total
    q = q[q > 0]
    return float(-(q * np.log(q)).sum() / np.log(len(power)))


@dataclass(frozen=True)
class SpectralRolling:
    dominant_period: np.ndarray
    entropy: np.ndarray
    eligible_for_live_trading: bool = ELIGIBLE_FOR_LIVE_TRADING


def rolling_spectral(x: object, window: int = 128) -> SpectralRolling:
    """Dominant period and spectral entropy of the window ending at t."""
    series = as_1d(x, "x")
    check_positive_int(window, "window", 8)
    period = np.full(len(series), np.nan)
    entropy = np.full(len(series), np.nan)
    need = max(8, window // 2)
    for t in range(window - 1, len(series)):
        w = series[t - window + 1 : t + 1]
        if int(np.sum(np.isfinite(w))) < need:
            continue
        period[t] = periodogram_peak(w)
        entropy[t] = spectral_entropy(w)
    return SpectralRolling(period, entropy)


def spectral_features(returns: object, window: int = 128) -> np.ndarray:
    """Six causal spectral features of the trailing ``window`` log returns.

    Input is one return series ``(time,)`` or a panel ``(time, asset)``;
    output is ``(time, 6)`` or ``(time, asset, 6)`` in
    ``SPECTRAL_FEATURE_NAMES`` order. Row ``t`` uses only returns up to
    ``t``: the window is demeaned, periodic-Hann tapered, and rFFT'd.
    Power is ``|X_k|^2`` for ``k = 1..window/2`` (DC excluded).

    Bands are by period in sessions: low ``> 32``, mid ``8..32``,
    high ``2..<8``; the three ratios sum to 1. Entropy is the normalised
    Shannon entropy of the power distribution. The dominant period is the
    argmax-power period searched over 2..64 sessions. The centroid is the
    power-weighted mean frequency in cycles per session.

    Rows with fewer than ``window`` returns, a non-finite return inside
    the window, or zero total power (constant window) are NaN.
    """
    check_positive_int(window, "window", 16)
    if window % 2:
        raise ValueError("window must be even so the band edges land on FFT bins")
    series = np.asarray(returns, dtype=np.float64)
    squeeze = series.ndim == 1
    if squeeze:
        series = series[:, None]
    if series.ndim != 2:
        raise ValueError(f"returns must be 1-D or 2-D, got shape {series.shape}")
    n_time, n_asset = series.shape
    out = np.full((n_time, n_asset, len(SPECTRAL_FEATURE_NAMES)), np.nan, dtype=np.float64)
    if n_time < window:
        return out[:, 0, :] if squeeze else out

    windows = np.lib.stride_tricks.sliding_window_view(series, window, axis=0)
    # windows: (n_time - window + 1, asset, window), row i ends at t = i + window - 1.
    finite = np.all(np.isfinite(windows), axis=2)
    clean = np.where(np.isfinite(windows), windows, 0.0)
    demeaned = clean - clean.mean(axis=2, keepdims=True)
    taper = hann(window, sym=False)  # periodic Hann, as in periodogram
    spectrum = np.fft.rfft(demeaned * taper, axis=2)
    power = np.abs(spectrum[:, :, 1:]) ** 2  # drop DC; k = 1..window/2
    total = power.sum(axis=2)
    # A constant window demeans to float dust, not exact zeros; a return
    # std at or below 1e-12 is degenerate, not a spectrum.
    valid = finite & (clean.std(axis=2) > 1e-12) & (total > 0.0)
    if not np.any(valid):
        return out[:, 0, :] if squeeze else out

    k = np.arange(1, window // 2 + 1, dtype=np.float64)
    periods = window / k
    freqs = k / window
    safe_total = np.where(valid, total, 1.0)
    q = power / safe_total[:, :, None]

    low = periods > 32.0
    mid = (periods >= 8.0) & (periods <= 32.0)
    high = periods < 8.0
    ratios = np.stack(
        [q[:, :, low].sum(axis=2), q[:, :, mid].sum(axis=2), q[:, :, high].sum(axis=2)],
        axis=2,
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        log_q = np.where(q > 0.0, np.log(np.where(q > 0.0, q, 1.0)), 0.0)
    entropy = -(q * log_q).sum(axis=2) / np.log(len(k))

    dominant_mask = (periods >= 2.0) & (periods <= 64.0)
    masked_power = np.where(dominant_mask[None, None, :], power, -np.inf)
    dominant_period = periods[np.argmax(masked_power, axis=2)]
    centroid = (q * freqs[None, None, :]).sum(axis=2)

    block = np.concatenate(
        [ratios, entropy[:, :, None], dominant_period[:, :, None], centroid[:, :, None]],
        axis=2,
    )
    block[~valid] = np.nan
    out[window - 1 :] = block
    return out[:, 0, :] if squeeze else out
