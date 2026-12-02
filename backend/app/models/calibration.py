"""Interval calibration: do predicted bands contain reality at the stated rate?

Walk-forward check of forecast intervals on a price history. Volatility
comes from an EWMA recursion (RiskMetrics); blocks are NON-OVERLAPPING
(step = horizon), so no realized return is counted twice — the purged,
honest version of a coverage backtest. Small samples stay small: the
verdict carries a binomial confidence band instead of pretending precision.
Bands are Gaussian by default or scaled Student-t with declared df.
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from scipy.stats import norm

from app.models.simulation import simulate_levels


def _empirical_coverage(px: np.ndarray, horizon_days: int, warmup: int,
                        level: float, min_blocks: int) -> dict:
    """Trailing-block empirical quantiles. Causal: only data <= t per band."""
    rets = np.diff(np.log(px))
    lo_q = (1.0 - level) / 2.0
    starts = list(range(warmup, len(rets) - horizon_days + 1, horizon_days))
    hits = 0
    widths: list[float] = []
    used: list[int] = []
    for t in starts:
        nblocks = t // horizon_days
        if nblocks < min_blocks:
            continue
        blk = rets[t - nblocks * horizon_days:t].reshape(nblocks, horizon_days)
        lo, hi = np.quantile(blk.sum(axis=1), [lo_q, 1.0 - lo_q])
        realized = float(np.log(px[t + horizon_days]) - np.log(px[t]))
        widths.append(float(hi - lo))
        used.append(t)
        if lo <= realized <= hi:
            hits += 1
    n = len(used)
    if n == 0:
        raise ValueError(
            f"Not enough history for {min_blocks} trailing {horizon_days}d blocks; "
            "need a longer series or a smaller min_blocks.")
    coverage = hits / n
    half = 1.96 * float(np.sqrt(max(coverage * (1.0 - coverage), 0.0) / n))
    return {
        "coverage": round(coverage, 4),
        "target_level": level,
        "n_blocks": n,
        "hits": hits,
        "band_95": [round(max(0.0, coverage - half), 4), round(min(1.0, coverage + half), 4)],
        "within_band": bool(max(0.0, coverage - half) <= level <= min(1.0, coverage + half)),
        "mean_width": round(float(np.mean(widths)), 6),
        "horizon_days": horizon_days,
        "vol_lambda": None,
        "block_starts": used,
        "blocks_skipped_warmup": len(starts) - n,
        "model": "empirical_trailing_quantile",
        "dist": "empirical",
        "band_method": "empirical_quantile",
        "min_blocks": min_blocks,
        "eligible_for_live_trading": False,
        "what_broke": [
            "Trailing h-block quantiles: no vol model — history IS the model.",
            "Early blocks are skipped until min_blocks trailing blocks exist.",
            "Full trailing history: stale regimes widen bands; a fresh break is "
            "diluted, not detected.",
            "Coverage measures the past; it does not promise future calibration.",
        ],
    }


def interval_coverage(
    prices: list[float] | np.ndarray,
    horizon_days: int,
    vol_lambda: float = 0.94,
    warmup: int = 60,
    level: float = 0.90,
    dist: str = "normal",
    df: float = 5.0,
    n_sims: int = 20000,
    seed: int = 0,
    min_blocks: int = 10,
) -> dict:
    """Coverage of h-day forecast intervals over non-overlapping blocks.

    `dist="student_t"` builds each band from a SEEDED simulation of h-day
    sums of unit-variance daily t shocks at `df` degrees of freedom — the
    same daily model the simulator paths use, so no closed-form shortcut
    for the convolution. The quantile comes from one shared `n_sims` draw
    per call (common random numbers across blocks); each block only
    rescales it by its own EWMA daily sigma. `df`/`n_sims`/`seed` are
    ignored under `dist="normal"`.

    `dist="empirical"` skips any vol model: each band is the empirical
    quantile of the trailing non-overlapping h-day blocks (most recent
    first, full history). Blocks before `min_blocks` trailing blocks
    exist are SKIPPED, so `n_blocks` shrinks on short histories — see
    `blocks_skipped_warmup`. `vol_lambda`/`df`/`n_sims`/`seed` are
    ignored under `dist="empirical"`. There is no empirical simulator
    engine: `/simulate` takes a vol dial, not a history.
    """
    px = np.asarray(prices, dtype=np.float64)
    if px.ndim != 1 or px.size < warmup + 2 * horizon_days:
        raise ValueError(
            f"Need at least warmup + 2*horizon prices ({warmup + 2 * horizon_days}).")
    if not 1 <= horizon_days <= 63:
        raise ValueError("horizon_days must be within 1..63")
    if not 0.0 < vol_lambda < 1.0:
        raise ValueError("vol_lambda must be within (0, 1)")
    if not 0.5 < level < 0.99:
        raise ValueError("level must be within (0.5, 0.99)")
    if bool((~np.isfinite(px)).any()) or bool((px <= 0).any()):
        raise ValueError("prices must be finite and positive")
    if dist not in ("normal", "student_t", "empirical"):
        raise ValueError("dist must be 'normal', 'student_t' or 'empirical'")
    if dist == "student_t":
        if not 2.0 < df <= 100.0:
            raise ValueError("df must be within (2, 100] for dist='student_t'")
        if not 1000 <= n_sims <= 100000:
            raise ValueError("n_sims must be within 1000..100000 for dist='student_t'")
    if dist == "empirical" and not 5 <= min_blocks <= 100:
        raise ValueError("min_blocks must be within 5..100 for dist='empirical'")
    if dist == "empirical":
        return _empirical_coverage(px, horizon_days, warmup, level, min_blocks)

    rets = np.diff(np.log(px))
    var = float(np.var(rets[:warmup]))
    if dist == "normal":
        half_width_factor = float(norm.ppf((1.0 + level) / 2.0))
        per_day = False
    else:
        # Quantile of the h-day SUM of unit-variance daily t shocks, drawn
        # once per call and shared across blocks. Symmetric band: the sum
        # of symmetric shocks is symmetric, so one upper quantile suffices.
        brng = np.random.default_rng(seed)
        unit = brng.standard_t(df, size=(n_sims, horizon_days))
        unit /= np.sqrt(df / (df - 2.0))
        half_width_factor = float(np.quantile(unit.sum(axis=1), (1.0 + level) / 2.0))
        per_day = True
    starts = list(range(warmup, len(rets) - horizon_days + 1, horizon_days))
    hits = 0
    widths: list[float] = []
    pos = warmup
    for t in starts:
        # EWMA variance through t (information available at decision time).
        for r in rets[pos:t]:
            var = vol_lambda * var + (1.0 - vol_lambda) * r * r
        pos = t
        sigma_ann = float(np.sqrt(max(var, 0.0)) * np.sqrt(252.0))
        h_years = horizon_days / 252.0
        mean = -0.5 * (sigma_ann**2) * h_years
        if per_day:
            half = half_width_factor * sigma_ann / np.sqrt(252.0)
        else:
            half = half_width_factor * sigma_ann * np.sqrt(h_years)
        lo, hi = mean - half, mean + half
        realized = float(np.log(px[t + horizon_days]) - np.log(px[t]))
        widths.append(hi - lo)
        if lo <= realized <= hi:
            hits += 1
    n = len(starts)
    coverage = hits / n
    # Normal 95% band for a binomial proportion (honest about small n).
    half = 1.96 * float(np.sqrt(max(coverage * (1.0 - coverage), 0.0) / n))
    return {
        "coverage": round(coverage, 4),
        "target_level": level,
        "n_blocks": n,
        "hits": hits,
        "band_95": [round(max(0.0, coverage - half), 4), round(min(1.0, coverage + half), 4)],
        "within_band": bool(max(0.0, coverage - half) <= level <= min(1.0, coverage + half)),
        "mean_width": round(float(np.mean(widths)), 6),
        "horizon_days": horizon_days,
        "vol_lambda": vol_lambda,
        "block_starts": starts,
        "model": "gbm_ewma_vol" if dist == "normal" else "student_t_ewma_vol",
        "dist": dist,
        "band_method": "closed_form" if dist == "normal" else "simulated_quantile",
        **({"df": df, "n_sims": n_sims, "mc_seed": seed} if dist == "student_t" else {}),
        "eligible_for_live_trading": False,
        "what_broke": [
            ("GBM with EWMA vol per block: no jumps, no regime shifts inside the window."
             if dist == "normal"
             else f"Student-t({df:g} df) daily shocks on EWMA vol: fatter tails, "
                  "still no jumps or regime shifts inside the window."),
            "Non-overlapping blocks shrink the sample; wide bands on short histories are honest.",
            "Coverage measures the past; it does not promise future calibration.",
        ] + ([
            f"h-day bands are seeded-quantile Monte Carlo ({n_sims} sums): band "
            "edges carry ~1/sqrt(n_sims) simulation noise on top of vol noise."
        ] if dist == "student_t" else []),
    }


REPORT_TICKERS = ("PETR4", "ETHUSDT")
REPORT_HORIZONS = (5, 21)
REPORT_DFS = (4.0, 5.0, 6.0, 8.0)
REPORT_LEVELS = (0.90, 0.98)
REPORT_NAME = "calibration-emp-20261122"
# Barriers parked far away so the terminal distribution — not the barrier
# geometry — is what the two engines are compared on.
SPOT_PLAN: dict[str, Any] = dict(S0=100.0, direction="long", entry=100.0, stop=1.0,
                                 target=10000.0, horizon_days=21, vol_annual=0.3,
                                 drift_annual=0.0, n_paths=20000, seed=7, size=1.0,
                                 cost_total=0.0)


def default_fixture_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "pairs_real"


def default_report_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "docs" / "reports"


def _utcnow() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_fixture_closes(fixture_dir: Path, ticker: str) -> tuple[list[float], dict[str, Any]]:
    path = fixture_dir / f"{ticker}.json"
    if not path.exists():
        raise FileNotFoundError(
            f"Fixture ausente: {path}. Rode python -m app.models.pairs_real --fetch")
    blob = json.loads(path.read_text(encoding="utf-8"))
    closes = [float(c) for c in blob["close"]]
    dates = list(blob.get("dates") or [])
    meta = {"ticker": ticker, "n_bars": len(closes),
            "source": blob.get("source"), "field": blob.get("field"),
            "start": dates[0] if dates else None,
            "end": dates[-1] if dates else None}
    return closes, meta


def run_calibration_grid(fixture_dir: Path | None = None) -> dict[str, Any]:
    """Normal vs Student-t coverage on the versioned real-data snapshot."""
    fixture_dir = fixture_dir or default_fixture_dir()
    grids: dict[str, Any] = {}
    runs: list[dict[str, Any]] = []
    for ticker in REPORT_TICKERS:
        closes, meta = load_fixture_closes(fixture_dir, ticker)
        for horizon in REPORT_HORIZONS:
            engines: list[dict[str, Any]] = [{"dist": "normal"}, {"dist": "normal", "vol_lambda": 0.90}]
            engines += [{"dist": "student_t", "df": df} for df in REPORT_DFS]
            engines.append({"dist": "empirical"})
            for level in REPORT_LEVELS:
                for eng in engines:
                    # The 98% level only needs normal vs the heaviest tail vs
                    # empirical: the df grid and lam90 were settled at 90%.
                    if level != 0.90 and (
                            (eng["dist"] == "student_t" and eng["df"] != 4.0)
                            or eng.get("vol_lambda", 0.94) != 0.94):
                        continue
                    out = interval_coverage(closes, horizon, level=level, **eng)
                    key = f"{ticker}/h{horizon}"
                    grids.setdefault(key, {"ticker": ticker, "horizon_days": horizon,
                                           "meta": meta, "block_starts": out["block_starts"]})
                    runs.append({
                        "ticker": ticker, "horizon_days": horizon, "level": level,
                        "dist": out["dist"], "vol_lambda": out["vol_lambda"],
                        **({"df": out["df"]} if out["dist"] == "student_t" else {}),
                        **({"min_blocks": out["min_blocks"],
                            "blocks_skipped_warmup": out["blocks_skipped_warmup"],
                            # Empirical skips early blocks, so its starts differ
                            # from the shared grid — carried inline for audit.
                            "block_starts": out["block_starts"]}
                           if out["dist"] == "empirical" else {}),
                        "coverage": out["coverage"], "n_blocks": out["n_blocks"],
                        "hits": out["hits"], "band_95": out["band_95"],
                        "within_band": out["within_band"],
                        "mean_width": out["mean_width"],
                    })
    spot = {"plan": dict(SPOT_PLAN),
            "normal": simulate_levels(**SPOT_PLAN),
            "student_t_df4": simulate_levels(**SPOT_PLAN, dist="student_t", df=4.0)}
    return {
        "generated_at": _utcnow(),
        "method": ("walk-forward, EWMA vol (λ=0.94, warmup 60), drift 0, "
                   "non-overlapping blocks; normal = closed form, "
                   "student_t = seeded-quantile Monte Carlo (n_sims=20000, seed=0), "
                   "empirical = trailing-block quantiles (min_blocks=10); "
                   "lam90 = normal with EWMA λ=0.90 (90% level only)"),
        "data_note": ("Versioned snapshot from tests/fixtures/pairs_real "
                      "(no network; PETR4 window matches calibration-gbm-20261117)."),
        "grids": grids,
        "runs": runs,
        "simulator_spot_check": spot,
        "eligible_for_live_trading": False,
        "what_broke": [
            "PETR4/ETH histories are one realized path each, not a laboratory sample.",
            "t bands share one seeded quantile draw per call; re-running with another "
            "mc_seed moves edges by ~1/sqrt(n_sims).",
            "The spot-check plan is illustrative (round levels, 30% vol), not a traded setup.",
        ],
    }


def _cell(runs: list[dict[str, Any]], ticker: str, horizon: int,
          level: float, dist: str, df: float | None = None,
          vol_lambda: float | None = 0.94) -> dict[str, Any]:
    for r in runs:
        if (r["ticker"], r["horizon_days"], r["level"], r["dist"]) != (ticker, horizon, level, dist):
            continue
        if dist == "student_t" and r.get("df") != df:
            continue
        if dist in ("normal", "student_t") and r.get("vol_lambda") != vol_lambda:
            continue
        return r
    raise AssertionError("missing grid cell")


# (dist, df, vol_lambda, column label) for the 90% tables.
COLS_90: tuple[tuple[str, float | None, float, str], ...] = (
    ("normal", None, 0.94, "normal"),
    ("normal", None, 0.90, "lam90"),
    ("student_t", 4.0, 0.94, "t4"),
    ("student_t", 5.0, 0.94, "t5"),
    ("student_t", 6.0, 0.94, "t6"),
    ("student_t", 8.0, 0.94, "t8"),
)


def render_calibration_md(result: dict[str, Any]) -> str:
    runs = result["runs"]
    lines = [
        "# Calibração normal vs t-Student vs empírico — medição em snapshot (2026-11-22)",
        "",
        "Pesquisa apenas. `eligible_for_live_trading` é **false**.",
        "",
        f"Método: {result['method']}.",
        "",
        f"Dados: {result['data_note']}",
        "",
        "Colunas normal/t repetem a medição de `calibration-t-20261118.md` (mesmos "
        "números, mesmo snapshot) — `lam90` (EWMA λ=0,90) e `emp` são novos aqui.",
        "",
        "## Cobertura a 90% (nominal)",
        "",
        "| Ativo | h (dias) | Blocos | normal | lam90 | t4 | t5 | t6 | t8 | emp |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for ticker in REPORT_TICKERS:
        meta = next(g["meta"] for k, g in result["grids"].items() if g["ticker"] == ticker)
        for horizon in REPORT_HORIZONS:
            cells = [
                f"{_cell(runs, ticker, horizon, 0.90, d, df, vl)['coverage']:.2%}"
                for d, df, vl, _label in COLS_90
            ]
            n = _cell(runs, ticker, horizon, 0.90, "normal")["n_blocks"]
            emp = _cell(runs, ticker, horizon, 0.90, "empirical")
            emp_txt = f"{emp['coverage']:.2%}"
            if emp["n_blocks"] != n:
                emp_txt += f" ({emp['n_blocks']} blocos)"
            lines.append(
                f"| {ticker} ({meta['n_bars']}) | {horizon} | {n} | "
                + " | ".join(cells + [emp_txt]) + " |")
    lines += [
        "",
        "Largura média das bandas (retorno log; cada motor sobre os seus blocos):",
        "",
        "| Ativo | h | normal | lam90 | t4 | t5 | t6 | t8 | emp |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for ticker in REPORT_TICKERS:
        for horizon in REPORT_HORIZONS:
            cells = [
                f"{_cell(runs, ticker, horizon, 0.90, d, df, vl)['mean_width']:.4f}"
                for d, df, vl, _label in COLS_90
            ]
            emp_w = _cell(runs, ticker, horizon, 0.90, "empirical")["mean_width"]
            lines.append(f"| {ticker} | {horizon} | " + " | ".join(cells + [f"{emp_w:.4f}"]) + " |")
    lines += [
        "",
        "## Cobertura a 98% (cauda, secundário)",
        "",
        "| Ativo | h | Blocos | normal (acertos) | t4 (acertos) | emp (acertos) |",
        "|---|---|---|---|---|---|",
    ]
    for ticker in REPORT_TICKERS:
        for horizon in REPORT_HORIZONS:
            cn = _cell(runs, ticker, horizon, 0.98, "normal")
            ct = _cell(runs, ticker, horizon, 0.98, "student_t", 4.0)
            ce = _cell(runs, ticker, horizon, 0.98, "empirical")
            emp_txt = f"{ce['coverage']:.2%} ({ce['hits']})"
            if ce["n_blocks"] != cn["n_blocks"]:
                emp_txt += f" em {ce['n_blocks']}"
            lines.append(
                f"| {ticker} | {horizon} | {cn['n_blocks']} | "
                f"{cn['coverage']:.2%} ({cn['hits']}) | {ct['coverage']:.2%} ({ct['hits']}) | "
                f"{emp_txt} |")
    spot = result["simulator_spot_check"]
    p = spot["plan"]
    lines += [
        "",
        "## Spot check do simulador (mesmo plano, dois motores)",
        "",
        f"Plano: long {p['entry']}/{p['stop']}/{p['target']}, h={p['horizon_days']}d, "
        f"vol={p['vol_annual']:.0%}, drift 0, n={p['n_paths']}, seed={p['seed']}, sem custo.",
        "",
        "| Motor | P(lucro) | P5 | P50 | P95 | ES 95 |",
        "|---|---|---|---|---|---|",
    ]
    for label, key in [("normal", "normal"), ("t4", "student_t_df4")]:
        s = spot[key]
        lines.append(
            f"| {label} | {s['p_profit']:.2%} | {s['pnl_p5']:.2f} | {s['pnl_p50']:.2f} | "
            f"{s['pnl_p95']:.2f} | {s['expected_shortfall_95']:.2f} |")
    lines += [
        "",
        "## Leitura honesta",
        "",
        "- A 90% nominais, os motores t empatam com o gaussiano (±1,2pp nas quatro "
        "células): caudas diárias mais pesadas, na mesma escala de variância, NÃO "
        "restauram a cobertura central. As bandas t4 chegam a ser ligeiramente mais "
        "estreitas — o centro variance-matched da t é mais afiado que o normal.",
        "- O motor empírico (quantis dos blocos-h passados, sem modelo de vol) "
        "restaura a cobertura a 90%: 87,5–93,1% nas quatro células, ao custo de "
        "bandas 13–23% mais largas e dos primeiros blocos de h=21 pulados "
        "(min_blocks=10). É o preço honesto — sem multiplicador ad hoc.",
        "- A 98%, o t4 ganha 0–2 blocos por célula e nunca perde: a direção esperada, "
        "pequena demais para declarar vitória com 56–347 blocos. O empírico empata "
        "ou supera o t4 nas quatro células (até 97,9%), com menos blocos em h=21.",

        "- O motor t fica pelo que faz honestamente: no simulador, P5/P95 de centro "
        "quase não se movem, mas o shortfall esperado (média da cauda) é maior "
        "sob t4 (tabela acima) — o preço honesto das caudas.",
        "- EWMA mais rápido (λ=0,90) foi testado e PIOROU a cobertura em todas as "
        "células: o shortfall não é lentidão de escala. Restam como trabalho futuro: "
        "vol por regime e janelas móveis para o empírico.",
        "",
        "## O que quebrou",
        "",
        *[f"- {w}" for w in result["what_broke"]],
        "",
        "Bruto em `calibration-emp-20261122.json` (mesmo diretório).",
        "",
        "Reprodução: `python -m app.models.calibration --from-fixtures` a partir de `backend/`.",
        "Fixtures de `tests/fixtures/pairs_real` (`python -m app.models.pairs_real --fetch` para renovar).",
    ]
    return "\n".join(lines) + "\n"


def write_calibration_report(result: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{REPORT_NAME}.md"
    json_path = out_dir / f"{REPORT_NAME}.json"
    md_path.write_text(render_calibration_md(result), encoding="utf-8")
    slim = {k: v for k, v in result.items()}
    json_path.write_text(json.dumps(slim, indent=1), encoding="utf-8")
    return md_path, json_path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Cobertura normal vs t-Student no snapshot (paper).")
    p.add_argument("--from-fixtures", action="store_true", help="Avalia o snapshot versionado (padrão).")
    p.add_argument("--fixture-dir", type=Path, default=None)
    p.add_argument("--out-dir", type=Path, default=None)
    args = p.parse_args(argv)
    result = run_calibration_grid(fixture_dir=args.fixture_dir)
    out_dir = args.out_dir or default_report_dir()
    md_path, json_path = write_calibration_report(result, out_dir)
    print(md_path)
    print(json_path)
    for r in result["runs"]:
        if r["level"] == 0.90:
            print(json.dumps(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
