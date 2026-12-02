"""Empirical-calibration report: committed JSON matches a fresh fixture run."""
import json
from pathlib import Path

from app.models.calibration import (
    REPORT_DFS,
    REPORT_HORIZONS,
    REPORT_LEVELS,
    REPORT_TICKERS,
    render_calibration_md,
    run_calibration_grid,
)

REPO = Path(__file__).resolve().parents[2]
JSON_PATH = REPO / "docs/reports/calibration-emp-20261122.json"
MD_PATH = REPO / "docs/reports/calibration-emp-20261122.md"


def _runs_by_key(result):
    keyed = {}
    for r in result["runs"]:
        keyed[(r["ticker"], r["horizon_days"], r["level"], r["dist"],
               r.get("df"), r.get("vol_lambda"))] = r
    return keyed


def test_committed_report_matches_fresh_run():
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    fresh = run_calibration_grid()
    assert committed["method"] == fresh["method"]
    assert committed["grids"] == fresh["grids"]
    old, new = _runs_by_key(committed), _runs_by_key(fresh)
    assert set(old) == set(new)
    # Floats compare with tolerance: last-digit rounding can differ across
    # platforms. A moved block would shift coverage by >= 1/347 — far above.
    for key, o in old.items():
        n = new[key]
        assert o["n_blocks"] == n["n_blocks"]
        assert o["hits"] == n["hits"]
        assert o["within_band"] == n["within_band"]
        assert abs(o["coverage"] - n["coverage"]) < 5e-4
        assert abs(o["mean_width"] - n["mean_width"]) < 5e-6
        for a, b in zip(o["band_95"], n["band_95"], strict=True):
            assert abs(a - b) < 5e-4
        if o["dist"] == "empirical":
            assert o["min_blocks"] == n["min_blocks"] == 10
            assert o["blocks_skipped_warmup"] == n["blocks_skipped_warmup"]
            assert o["block_starts"] == n["block_starts"]
    for key in ("normal", "student_t_df4"):
        for field in ("pnl_p5", "pnl_p50", "pnl_p95", "p_profit", "expected_shortfall_95"):
            a = committed["simulator_spot_check"][key][field]
            b = fresh["simulator_spot_check"][key][field]
            assert abs(a - b) < 5e-4, (key, field)


def test_grid_shape_is_fixed():
    assert REPORT_TICKERS == ("PETR4", "ETHUSDT")
    assert REPORT_HORIZONS == (5, 21)
    assert REPORT_DFS == (4.0, 5.0, 6.0, 8.0)
    assert REPORT_LEVELS == (0.90, 0.98)


def test_normal_and_t_cells_repeat_frozen_t_report():
    """The round-38 report is immutable; this grid recomputes it exactly."""
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    frozen = json.loads((REPO / "docs/reports/calibration-t-20261118.json").read_text(
        encoding="utf-8"))
    new = _runs_by_key(committed)
    n_checked = 0
    for r in frozen["runs"]:
        key = (r["ticker"], r["horizon_days"], r["level"], r["dist"],
               r.get("df"), 0.94)
        assert key in new, key
        m = new[key]
        assert (m["coverage"], m["hits"], m["n_blocks"]) == (
            r["coverage"], r["hits"], r["n_blocks"])
        assert abs(m["mean_width"] - r["mean_width"]) < 5e-6
        n_checked += 1
    assert n_checked == len(frozen["runs"]) > 0


def test_empirical_cells_cover_near_nominal():
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    for r in committed["runs"]:
        if r["dist"] == "empirical" and r["level"] == 0.90:
            assert 0.87 <= r["coverage"] <= 0.94, r


def test_lam90_killed_everywhere_at_90():
    """Faster EWMA covers strictly less than λ=0.94 in all four cells."""
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    new = _runs_by_key(committed)
    for ticker in ("PETR4", "ETHUSDT"):
        for horizon in (5, 21):
            base = new[(ticker, horizon, 0.90, "normal", None, 0.94)]
            fast = new[(ticker, horizon, 0.90, "normal", None, 0.90)]
            assert fast["coverage"] < base["coverage"], (ticker, horizon)


def test_markdown_renders_from_same_result():
    fresh = run_calibration_grid()
    text = MD_PATH.read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("# Calibração normal vs t-Student vs empírico")
    assert "Reprodução: `python -m app.models.calibration --from-fixtures`" in text
    assert render_calibration_md(fresh).splitlines()[0] == text.splitlines()[0]
