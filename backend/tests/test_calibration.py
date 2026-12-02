"""Calibration: GBM recovers its level, purge spacing, degenerate input."""
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.desk import router as desk_router
from app.core.limiter import limiter
from app.core.security import get_current_user
from app.models.calibration import interval_coverage


def _gbm(n, sigma=0.3, seed=0):
    rng = np.random.default_rng(seed)
    rets = rng.normal(-0.5 * sigma**2 / 252, sigma / np.sqrt(252), size=n)
    return (100.0 * np.exp(np.cumsum(rets))).tolist()


def _student_t_prices(n, sigma=0.3, df=4.0, seed=11):
    rng = np.random.default_rng(seed)
    unit = rng.standard_t(df, size=n) / np.sqrt(df / (df - 2.0))
    rets = -0.5 * sigma**2 / 252 + unit * sigma / np.sqrt(252)
    return (100.0 * np.exp(np.cumsum(rets))).tolist()


def test_gbm_recovers_nominal_coverage():
    out = interval_coverage(_gbm(3000, sigma=0.3), horizon_days=5)
    assert out["n_blocks"] > 100
    assert 0.80 <= out["coverage"] <= 0.97
    assert out["within_band"] is True


def test_level_is_respected():
    out = interval_coverage(_gbm(3000, sigma=0.2, seed=4), horizon_days=10, level=0.8)
    assert 0.68 <= out["coverage"] <= 0.90
    assert out["target_level"] == 0.8


def test_blocks_do_not_overlap():
    out = interval_coverage(_gbm(500), horizon_days=7)
    starts = out["block_starts"]
    gaps = np.diff(starts)
    assert (gaps == 7).all()
    assert out["n_blocks"] == len(starts) >= 2


def test_constant_series_degenerates_without_crashing():
    out = interval_coverage([100.0] * 300, horizon_days=5)
    assert out["mean_width"] == 0.0
    assert out["coverage"] == 1.0


def test_student_t_is_deterministic_and_labelled():
    kw = dict(dist="student_t", df=4.0)
    assert interval_coverage(_gbm(500), 5, **kw) == interval_coverage(_gbm(500), 5, **kw)
    out = interval_coverage(_gbm(500), 5, **kw)
    assert out["model"] == "student_t_ewma_vol"
    assert out["dist"] == "student_t"
    assert out["band_method"] == "simulated_quantile"
    assert (out["df"], out["n_sims"], out["mc_seed"]) == (4.0, 20000, 0)
    assert len(out["what_broke"]) == 4
    plain = interval_coverage(_gbm(500), 5)
    assert plain["model"] == "gbm_ewma_vol"
    assert plain["band_method"] == "closed_form"
    assert "df" not in plain


def test_student_t_center_is_narrower_but_coverage_matches():
    px = _student_t_prices(3000)
    normal = interval_coverage(px, horizon_days=5)
    heavy = interval_coverage(px, horizon_days=5, dist="student_t", df=4.0)
    # Variance-matched t has a sharper center: bands run ~4% narrower at 90%.
    assert 0.94 < heavy["mean_width"] / normal["mean_width"] < 0.98
    # ...and coverage stays within a point of Gaussian — no restoration.
    assert abs(heavy["coverage"] - normal["coverage"]) < 0.03
    # High df converges back to Gaussian bands.
    wide = interval_coverage(px, horizon_days=5, dist="student_t", df=100.0)
    assert 0.98 < wide["mean_width"] / normal["mean_width"] < 1.03


def test_student_t_degenerate_and_rejects_bad_input():
    out = interval_coverage([100.0] * 300, horizon_days=5, dist="student_t", df=4.0)
    assert out["mean_width"] == 0.0
    assert out["coverage"] == 1.0
    with pytest.raises(ValueError, match="dist"):
        interval_coverage(_gbm(500), 5, dist="cauchy")
    with pytest.raises(ValueError, match="df"):
        interval_coverage(_gbm(500), 5, dist="student_t", df=2.0)
    with pytest.raises(ValueError, match="n_sims"):
        interval_coverage(_gbm(500), 5, dist="student_t", df=4.0, n_sims=500)
    # Ignored-but-accepted under normal (documented).
    assert interval_coverage(_gbm(500), 5, dist="normal", df=2.0)["model"] == "gbm_ewma_vol"


def test_empirical_is_deterministic_and_labelled():
    out = interval_coverage(_gbm(800, seed=9), 5, dist="empirical")
    assert out == interval_coverage(_gbm(800, seed=9), 5, dist="empirical")
    assert out["model"] == "empirical_trailing_quantile"
    assert out["dist"] == "empirical"
    assert out["band_method"] == "empirical_quantile"
    assert out["min_blocks"] == 10
    assert out["vol_lambda"] is None
    assert out["blocks_skipped_warmup"] == 0
    assert len(out["what_broke"]) == 4


def test_empirical_recovers_nominal_on_gbm():
    out = interval_coverage(_gbm(3000, sigma=0.3), horizon_days=5, dist="empirical")
    assert out["n_blocks"] > 100
    assert 0.85 <= out["coverage"] <= 0.95
    assert out["within_band"] is True


def test_empirical_skips_early_blocks_and_degenerates():
    out = interval_coverage(_gbm(500), horizon_days=21, dist="empirical")
    assert out["blocks_skipped_warmup"] == 8
    assert out["n_blocks"] == 12
    assert out["block_starts"][0] == 228
    flat = interval_coverage([100.0] * 300, horizon_days=5, dist="empirical")
    assert flat["mean_width"] == 0.0
    assert flat["coverage"] == 1.0


def test_empirical_rejects_bad_input():
    with pytest.raises(ValueError, match="min_blocks"):
        interval_coverage(_gbm(500), 5, dist="empirical", min_blocks=4)
    with pytest.raises(ValueError, match="Not enough history"):
        interval_coverage([100.0] * 102, 21, dist="empirical")
    # min_blocks is accepted-but-ignored under normal/student_t (documented).
    assert interval_coverage(_gbm(500), 5, dist="normal", min_blocks=4)["model"] == "gbm_ewma_vol"
    out = interval_coverage(_gbm(500), 5, dist="student_t", df=4.0, min_blocks=4)
    assert out["model"] == "student_t_ewma_vol"


def test_rejects_bad_input():
    with pytest.raises(ValueError, match="at least"):
        interval_coverage([100.0] * 50, horizon_days=5)
    with pytest.raises(ValueError, match="horizon_days"):
        interval_coverage(_gbm(500), horizon_days=100)
    with pytest.raises(ValueError, match="vol_lambda"):
        interval_coverage(_gbm(500), horizon_days=5, vol_lambda=1.5)
    with pytest.raises(ValueError, match="level"):
        interval_coverage(_gbm(500), horizon_days=5, level=0.4)
    bad = _gbm(500)
    bad[100] = -3.0
    with pytest.raises(ValueError, match="positive"):
        interval_coverage(bad, horizon_days=5)


def _client(monkeypatch):
    from slowapi import _rate_limit_exceeded_handler
    from slowapi.errors import RateLimitExceeded

    limiter.reset()
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(desk_router, prefix="/t")
    app.dependency_overrides[get_current_user] = lambda: "alice"
    return TestClient(app, raise_server_exceptions=False)


def test_endpoint_returns_coverage(monkeypatch):
    client = _client(monkeypatch)
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "horizon_days": 5})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["n_blocks"] > 50
    assert 0.75 <= body["coverage"] <= 0.98
    assert body["what_broke"]


def test_endpoint_validates_input(monkeypatch):
    client = _client(monkeypatch)
    assert client.post("/t/calibration/coverage",
                       json={"prices": [100.0] * 10}).status_code == 422
    res = client.post("/t/calibration/coverage",
                      json={"prices": [100.0] * 200, "horizon_days": 100})
    assert res.status_code == 422


def test_endpoint_passes_dist_through(monkeypatch):
    client = _client(monkeypatch)
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "horizon_days": 5,
                            "dist": "student_t", "df": 6.0, "n_sims": 5000, "seed": 3})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["model"] == "student_t_ewma_vol"
    assert (body["df"], body["n_sims"], body["mc_seed"]) == (6.0, 5000, 3)
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "dist": "cauchy"})
    assert res.status_code == 422
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "dist": "student_t", "df": 2.0})
    assert res.status_code == 422


def test_endpoint_passes_empirical_through(monkeypatch):
    client = _client(monkeypatch)
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "horizon_days": 5,
                            "dist": "empirical", "min_blocks": 12})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["model"] == "empirical_trailing_quantile"
    assert body["min_blocks"] == 12
    assert body["vol_lambda"] is None
    res = client.post("/t/calibration/coverage",
                      json={"prices": _gbm(800, seed=9), "dist": "empirical",
                            "min_blocks": 4})
    assert res.status_code == 422
