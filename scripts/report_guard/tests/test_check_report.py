"""Report guard: a report citing a number the producer never printed fails; one that matches passes.

Stdlib only; no network, no GPU, no paid API.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.report_guard import check_report as C
from scripts.report_guard.ledger import Ledger, infer_kind

REPO = Path(__file__).resolve().parents[3]

REPORT = """<!-- report-guard: sources=evidence.jsonl -->
# Teste

O small tem IC de Spearman 0,136 e t = 3,50. Hit rate 50,6% no h5. CRPS 0,0525.

| Previsor | IC | t | hit | CRPS | SR bruto | DSR |
|---|---:|---:|---:|---:|---:|---:|
| small | 0,136 | 3,50 | 0,506 | 0,0525 | não encontrado | n/a |

Custo: US$ 0,98 no total. Sharpe: não encontrado.
"""


def ledger() -> Ledger:
    led = Ledger()
    led.add("t.small.ic.mean_ic", 0.13553, source="RESULTS.md", line=7)
    led.add("t.small.ic.t_stat", 3.504, source="RESULTS.md", line=7)
    led.add("t.small.hit.hit", 0.50575, source="RESULTS.md", line=7)
    led.add("t.small.crps.mean", 0.052489, source="RESULTS.md", line=7)
    led.add("bill.totalAmountUsd", 0.97775, source="billing.json")
    return led


def missing(text: str, led: Ledger | None = None):
    return [f for f in C.check_text(text, led or ledger()) if f.status == "missing"]


def test_report_with_only_printed_numbers_passes():
    findings = C.check_text(REPORT, ledger())
    assert findings and all(f.status == "ok" for f in findings)
    assert {f.kind for f in findings} >= {"ic", "t", "hit", "crps", "usd"}


def test_unprinted_number_fails_in_prose_and_in_a_table():
    bad = missing(REPORT.replace("IC de Spearman 0,136", "IC de Spearman 0,250"))
    assert [(f.kind, f.printed) for f in bad] == [("ic", "0,250")]
    bad = missing(REPORT.replace("| small | 0,136 |", "| small | 0,300 |"))
    assert [(f.kind, f.printed) for f in bad] == [("ic", "0,300")]


def test_each_metric_family_is_checked():
    for text, kind in [("IC 0,5", "ic"), ("t-stat = 9,1", "t"), ("hit rate 61,0%", "hit"), ("CRPS 0,9", "crps"),
                       ("Sharpe anual 1,8", "sharpe"), ("DSR 0,97", "dsr"), ("VaR 95% de 2,31", "var"),
                       ("CVaR de 3,10", "cvar"), ("custou US$ 4,20", "usd")]:
        bad = missing(text)
        assert bad and bad[0].kind == kind, text


def test_a_number_of_the_wrong_kind_does_not_pass():
    # 0,5257 is no ledger CRPS; the t-stat 3,504 must not vouch for a Sharpe of 3,50
    assert missing("Sharpe 3,50")


def test_rounding_tolerance_is_half_a_unit_of_the_last_digit():
    assert not missing("IC 0,136")           # 0.13553 rounds to 0,136
    assert not missing("IC 0,14")            # 0.13553 within 0,005
    assert missing("IC 0,15")                # 0.0145 away from 0.13553, tolerance 0,005
    assert not missing("hit rate 50,6%")     # percent form of 0.50575
    assert missing("hit rate 52,0%")
    assert not missing("US$ 0,98") and missing("US$ 1,10")


def test_gap_text_has_no_number_and_never_excuses_one_next_to_it():
    assert not missing("Sharpe: não encontrado. DSR: não encontrado. US$ não encontrado.")
    assert missing("Sharpe estimado em 1,2 (não encontrado no registro).")   # the phrase does not excuse the number
    assert missing("Sharpe: não encontrado.\nSharpe 1,2 na prática.")
    cell = "| s | não encontrado |\n"
    assert not missing("| nome | Sharpe |\n|---|---|\n" + cell)


def test_nan_and_non_finite_values_never_enter_a_ledger(tmp_path):
    led = Ledger()
    led.flatten({"portfolio": {"sharpe_ann": float("nan"), "dsr": float("inf"), "n_obs": 7}}, "r.json")
    assert [e.key for e in led.entries] == ["portfolio.n_obs"]  # only the finite count; no Sharpe, no DSR
    assert missing("Sharpe 1,0", led) and missing("DSR 0,5", led)


def test_infer_kind():
    assert infer_kind("table.all.h5.small.ic.mean_ic") == "ic"
    assert infer_kind("table.all.h5.small.ic.t_stat") == "t"
    assert infer_kind("table.all.h5.small.crps_skill_vs_rw") == "crps"
    assert infer_kind("portfolio_gross.sharpe_ann") == "sharpe"
    assert infer_kind("totalAmountUsd") == "usd"
    assert infer_kind("risk.cvar_95") == "cvar" and infer_kind("risk.var_95") == "var"
    assert infer_kind("ic.n") is None


def test_ledger_jsonl_round_trip_and_cli(tmp_path, capsys):
    led = ledger()
    led.write(tmp_path / "evidence.jsonl")
    rep = tmp_path / "ok.md"
    rep.write_text(REPORT, encoding="utf-8")
    assert C.main([str(rep), "--root", str(tmp_path)]) == 0
    bad = tmp_path / "bad.md"
    bad.write_text(REPORT.replace("US$ 0,98", "US$ 0,75"), encoding="utf-8")
    assert C.main([str(bad), "--root", str(tmp_path)]) == 1
    assert "usd 0,75" in capsys.readouterr().out


def test_report_without_header_fails_unless_legacy_and_numberless_reports_pass(tmp_path):
    (tmp_path / "evidence.jsonl").write_text("", encoding="utf-8")
    plain = tmp_path / "plain.md"
    plain.write_text("Sem métricas aqui. Só texto e a data 2026-12-06.\n", encoding="utf-8")
    assert C.check_file(plain, tmp_path)[0] == "no-numbers"
    naked = tmp_path / "naked.md"
    naked.write_text("O IC foi 0,12.\n", encoding="utf-8")
    assert C.check_file(naked, tmp_path)[0] == "unguarded-fail"
    assert C.check_file(naked, tmp_path, strict=True)[0] == "unguarded-fail"


def test_k1_pilot_report_matches_its_ledger():
    pilot = REPO / "docs" / "reports" / "kronos-b3"
    for rel in ("K1-PILOT.md", "pilot/RESULTS.md"):
        status, findings = C.check_file(pilot / rel, REPO)
        assert status == "ok", [f for f in findings if f.status == "missing"]
        assert len(findings) > 50


def test_k1_pilot_report_fails_when_a_number_is_tampered():
    pilot = REPO / "docs" / "reports" / "kronos-b3"
    text = (pilot / "K1-PILOT.md").read_text(encoding="utf-8")
    led = C.load_ledger(pilot / "K1-PILOT.md", C.declared_sources(text))
    tampered = text.replace("US$ 0,9777", "US$ 0,7777", 1)
    assert [f.printed for f in missing(tampered, led)] == ["0,7777"]


def test_no_report_outside_the_legacy_list_is_unguarded():
    root = REPO
    legacy = C.legacy_set(root)
    for f in C.collect([root / "docs" / "reports"]):
        status, _ = C.check_file(f, root)
        assert status in ("ok", "no-numbers") or (status == "unguarded-legacy" and str(f.relative_to(root)) in legacy), f


def test_pilot_evidence_files_hold_no_secret_and_keep_paper_only():
    d = REPO / "docs" / "reports" / "kronos-b3" / "pilot"
    for p in d.glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data.get("eligible_for_live_trading", False) is False
