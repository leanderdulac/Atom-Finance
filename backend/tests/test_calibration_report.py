"""Frozen t-calibration report (round 38): artifact checks. No network.

The live grid moved on (empirical + lam90 live in test_calibration_emp_report.py,
which also proves this file's cells still reproduce). These tests pin the frozen
artifact itself: snapshot continuity and the markdown it shipped with.
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
JSON_PATH = REPO / "docs/reports/calibration-t-20261118.json"
MD_PATH = REPO / "docs/reports/calibration-t-20261118.md"


def _runs_by_key(result):
    keyed = {}
    for r in result["runs"]:
        keyed[(r["ticker"], r["horizon_days"], r["level"], r["dist"], r.get("df"))] = r
    return keyed


def test_petr4_normal_reproduces_first_calibration():
    """The snapshot window matches calibration-gbm-20261117 exactly."""
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    first = json.loads((REPO / "docs/reports/calibration-gbm-20261117.json").read_text(
        encoding="utf-8"))
    first_cov = {(r["horizon_days"], r["coverage"], r["hits"], r["n_blocks"])
                 for r in first["runs"]}
    assert (5, 0.8565, 203, 237) in first_cov
    assert (21, 0.8393, 47, 56) in first_cov
    for horizon, cov, hits, n in [(5, 0.8565, 203, 237), (21, 0.8393, 47, 56)]:
        cell = _runs_by_key(committed)[("PETR4", horizon, 0.90, "normal", None)]
        assert (cell["coverage"], cell["hits"], cell["n_blocks"]) == (cov, hits, n)


def test_frozen_grid_shape():
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    keys = _runs_by_key(committed)
    assert len(keys) == len(committed["runs"]) == 28
    assert {k[3] for k in keys} == {"normal", "student_t"}


def test_markdown_matches_frozen_json():
    text = MD_PATH.read_text(encoding="utf-8")
    committed = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    assert text.splitlines()[0].startswith("# Calibração normal vs t-Student — medição")
    assert "Reprodução: `python -m app.models.calibration --from-fixtures`" in text
    assert "Bruto em `calibration-t-20261118.json`" in text
    # Every 90% cell in the JSON appears in the markdown table.
    for r in committed["runs"]:
        if r["level"] == 0.90:
            assert f"{r['coverage']:.2%}" in text, r
