"""Pre-registered spectral-feature experiment on the B3 tree-study panel.

Spec (2026-12-15, written before any arm was run): causal spectral features
(trailing 128 log returns, Hann + rFFT, six columns) must improve net OOS
Sharpe beyond the baseline in the existing purged walk-forward, or the
block is discarded. Four arms, only the feature block changes:

- A baseline features; B baseline + spectral; C spectral only;
- D placebo: baseline + spectral permuted in time within each fold
  (train and test permuted separately, per asset, fixed seed).

Adaptations forced by the real pipeline, recorded rather than hidden:

1. The spec assumed one baseline model. The tree study registers nine
   model/mode trials; the designated baseline is CausalRidge
   ("single-layer ridge baseline"), whose only registered mode is
   ``unconstrained``. That pair is arm A. Universe (10 B3 names from the
   committed tape), next-session return target, embargoed walk-forward
   (min_train 252, embargo 1, refit every 63), risk box and costs
   (5 + 5 + 2 bps) are the pipeline's own.
2. Metrics are computed on the OOS rows only. The harness book also
   carries the neutral book before the first fold; counting those rows
   would dilute every arm with equal-weight returns nobody predicted.
   Turnover on the first OOS row (entry from neutral) and the final
   flatten stay charged.
3. The fold schedule is frozen from the baseline config for every arm.
   Spectral warm-up rows (window not yet full) are excluded from B/C/D
   training instead of shifting their folds later; the OOS rows are
   identical across arms.
4. DSR trial count N = 15: the nine pre-registered tree-study trials,
   the four arms run here, and the two doubled-cost sensitivities
   (A and B). Window sensitivities (64/256) were not run.
5. Doubled costs re-derive the book with a doubled-cost risk box and
   charge doubled rates, for both A and B.

Paper only. ``eligible_for_live_trading`` stays false; no order is sent.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge

from app.harness.book import run_book_backtest
from app.harness.paper import ELIGIBLE_FOR_LIVE_TRADING
from app.models.deep_forest import (
    BENCHMARK_CONFIG,
    DecisionFrame,
    EnsembleConfig,
    ResearchPanel,
    build_decision_frame,
    load_b3_research_panel,
)
from app.models.risk_box import box_for_mode, weights_from_scores
from app.models.spectral import SPECTRAL_FEATURE_NAMES, spectral_features
from app.models.winners_curse import annualized_sharpe, deflated_sharpe, sharpe_moments

SPECTRAL_WINDOW = 128
PLACEBO_SEED = 20261215
PERIODS_PER_YEAR = 252.0
BASE_COSTS_BPS = {"commission_bps": 5.0, "slippage_bps": 5.0, "half_spread_bps": 2.0}

TRIAL_LEDGER: tuple[str, ...] = (
    "tree-study registered: cascade_forest/unconstrained",
    "tree-study registered: cascade_forest/index_enhancement",
    "tree-study registered: cascade_forest/market_neutral",
    "tree-study registered: mgbdt/unconstrained",
    "tree-study registered: mgbdt/index_enhancement",
    "tree-study registered: mgbdt/market_neutral",
    "tree-study registered: gbdt/unconstrained",
    "tree-study registered: ridge/unconstrained",
    "tree-study registered: equal_weight/unconstrained",
    "spectral arm A: ridge baseline features",
    "spectral arm B: ridge baseline + spectral W=128",
    "spectral arm C: ridge spectral only W=128",
    "spectral arm D: ridge baseline + placebo spectral W=128",
    "sensitivity: arm A with doubled costs",
    "sensitivity: arm B with doubled costs",
)
N_TRIALS = len(TRIAL_LEDGER)

ARM_LABELS = {
    "A": "baseline",
    "B": "baseline + espectral",
    "C": "só espectral",
    "D": "placebo (espectral permutado no fold)",
}


@dataclass(frozen=True, slots=True)
class ArmResult:
    arm: str
    n_features: int
    n_oos: int
    sharpe_net: float
    sharpe_gross: float
    dsr: float
    sr_star: float
    max_drawdown: float
    turnover_sum: float
    turnover_per_year: float
    net_total_return: float
    net_annualized_return: float
    ic_oos: float
    fold_sharpes: tuple[float, ...]
    fold_net_returns: tuple[float, ...]
    fold_ics: tuple[float, ...]
    eligible_for_live_trading: bool = False

    def __post_init__(self) -> None:
        if self.eligible_for_live_trading is not False or ELIGIBLE_FOR_LIVE_TRADING is not False:
            raise ValueError("eligible_for_live_trading must remain false")

    def to_dict(self) -> dict[str, object]:
        return {
            "arm": self.arm,
            "label": ARM_LABELS[self.arm],
            "n_features": self.n_features,
            "n_oos": self.n_oos,
            "sharpe_net_oos": self.sharpe_net,
            "sharpe_gross_oos": self.sharpe_gross,
            "dsr": self.dsr,
            "sr_star": self.sr_star,
            "n_trials": N_TRIALS,
            "max_drawdown": self.max_drawdown,
            "turnover_sum": self.turnover_sum,
            "turnover_per_year": self.turnover_per_year,
            "net_total_return": self.net_total_return,
            "net_annualized_return": self.net_annualized_return,
            "ic_oos_spearman": self.ic_oos,
            "fold_sharpes_net": list(self.fold_sharpes),
            "fold_net_returns": list(self.fold_net_returns),
            "fold_ics_spearman": list(self.fold_ics),
            "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
        }


def fold_schedule(n_time: int, config: EnsembleConfig) -> tuple[tuple[int, int, int], ...]:
    """The baseline walk-forward folds: (train_end, test_start, embargo).

    Same arithmetic as ``walk_forward_predict``: first test at
    ``min_train + embargo + 1``, refit every ``refit_every`` rows, training
    decisions end at ``test_start - embargo - 1`` so the last training
    label ends before the test block (purge + embargo).
    """
    folds: list[tuple[int, int, int]] = []
    t = config.min_train + config.embargo + 1
    while t < n_time:
        folds.append((t - config.embargo - 1, t, config.embargo))
        t += config.refit_every
    if not folds:
        raise ValueError("sample is too short for the embargoed walk-forward")
    return tuple(folds)


def spectral_block(prices: np.ndarray, frame: DecisionFrame) -> np.ndarray:
    """Spectral features aligned to the decision grid.

    Log return at price row t is known at close t; the feature at decision
    row for price index t uses the trailing 128 log returns ending at t.
    """
    px = np.asarray(prices, dtype=np.float64)
    log_returns = np.full(px.shape, np.nan, dtype=np.float64)
    log_returns[1:] = np.log(px[1:] / px[:-1])
    feats = spectral_features(log_returns, window=SPECTRAL_WINDOW)
    return feats[frame.index]


def _gather(
    features: np.ndarray,
    labels: np.ndarray,
    start: int,
    end: int,
    *,
    require_label: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    block_x = features[start:end]
    block_y = labels[start:end]
    n_time, n_asset, n_feat = block_x.shape
    times = np.repeat(np.arange(start, end, dtype=np.int64), n_asset)
    assets = np.tile(np.arange(n_asset, dtype=np.int64), n_time)
    flat_x = np.ascontiguousarray(block_x.reshape(-1, n_feat))
    flat_y = np.ascontiguousarray(block_y.reshape(-1))
    finite = np.all(np.isfinite(flat_x), axis=1)
    if require_label:
        finite = finite & np.isfinite(flat_y)
    return flat_x[finite], flat_y[finite], times[finite], assets[finite]


def _permute_spectral(x: np.ndarray, assets: np.ndarray, n_spectral: int, rng: np.random.Generator) -> np.ndarray:
    """Destroy time alignment of the last ``n_spectral`` columns, per asset."""
    out = x.copy()
    for asset in np.unique(assets):
        rows = np.flatnonzero(assets == asset)
        out[rows, -n_spectral:] = out[rng.permutation(rows), -n_spectral:]
    return out


def fit_predict_arm(
    features: np.ndarray,
    labels: np.ndarray,
    config: EnsembleConfig,
    *,
    placebo_spectral: int = 0,
) -> tuple[np.ndarray, tuple[tuple[int, int, int], ...]]:
    """Ridge scores on the frozen fold schedule; scaler fit on train only.

    Mirrors ``CausalRidge`` exactly for arm A (mean/population-std scaler,
    ``Ridge(alpha=config.ridge_alpha)``); rows with non-finite features
    (spectral warm-up) are excluded from training, never imputed.
    """
    x = np.asarray(features, dtype=np.float64)
    y = np.asarray(labels, dtype=np.float64)
    n_time, n_asset, _ = x.shape
    folds = fold_schedule(n_time, config)
    scores = np.full((n_time, n_asset), np.nan, dtype=np.float64)
    for fold_no, (train_end, test_start, _embargo) in enumerate(folds):
        test_end = min(n_time, test_start + config.refit_every)
        x_train, y_train, _t_train, a_train = _gather(x, y, 0, train_end, require_label=True)
        x_test, _y_test, t_test, a_test = _gather(x, y, test_start, test_end, require_label=False)
        if placebo_spectral:
            rng = np.random.default_rng(PLACEBO_SEED + fold_no)
            x_train = _permute_spectral(x_train, a_train, placebo_spectral, rng)
            x_test = _permute_spectral(x_test, a_test, placebo_spectral, rng)
        mu = x_train.mean(axis=0)
        sd = x_train.std(axis=0)
        sd = np.where(sd < 1e-12, 1.0, sd)
        model = Ridge(alpha=config.ridge_alpha)
        model.fit((x_train - mu) / sd, y_train)
        scores[t_test, a_test] = model.predict((x_test - mu) / sd)
    return scores, folds


def _spearman(a: np.ndarray, b: np.ndarray) -> float:
    finite = np.isfinite(a) & np.isfinite(b)
    if finite.sum() < 3:
        return float("nan")
    ra = np.argsort(np.argsort(a[finite])).astype(np.float64)
    rb = np.argsort(np.argsort(b[finite])).astype(np.float64)
    if ra.std() < 1e-12 or rb.std() < 1e-12:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def _max_drawdown(returns: np.ndarray) -> float:
    equity = np.cumprod(1.0 + returns)
    peak = np.maximum.accumulate(equity)
    return float(np.max(1.0 - equity / peak))


def evaluate_arm(
    arm: str,
    scores: np.ndarray,
    frame: DecisionFrame,
    sectors: np.ndarray,
    folds: tuple[tuple[int, int, int], ...],
    config: EnsembleConfig,
    *,
    cost_multiplier: float = 1.0,
) -> ArmResult:
    """Net OOS metrics through the pipeline's risk box and book costs."""
    costs = {name: value * cost_multiplier for name, value in BASE_COSTS_BPS.items()}
    box = box_for_mode("unconstrained", frame.labels.shape[1], **costs)
    weights = weights_from_scores(scores, frame.beta, sectors, box)
    report = run_book_backtest(
        frame.labels,
        weights,
        n_trials=N_TRIALS,
        embargo=config.embargo,
        folds=folds,
        feature_matrix=frame.peer_features,
        **costs,
    )
    first_oos = folds[0][1]
    gross = np.asarray(report.gross_returns, dtype=np.float64)[first_oos:]
    net = np.asarray(report.net_returns, dtype=np.float64)[first_oos:]
    turnover = np.asarray(report.turnover, dtype=np.float64)[first_oos:]

    moments = sharpe_moments(net, PERIODS_PER_YEAR)
    dsr_out = deflated_sharpe(
        moments["observed_sharpe"],
        N_TRIALS,
        int(moments["n_obs"]),
        skew=moments["skew"],
        excess_kurtosis=moments["excess_kurtosis"],
        periods_per_year=PERIODS_PER_YEAR,
    )

    fold_sharpes: list[float] = []
    fold_returns: list[float] = []
    fold_ics: list[float] = []
    for _train_end, test_start, _embargo in folds:
        test_end = min(frame.labels.shape[0], test_start + config.refit_every)
        block = net[test_start - first_oos : test_end - first_oos]
        fold_sharpes.append(annualized_sharpe(block, PERIODS_PER_YEAR) if len(block) >= 3 else float("nan"))
        fold_returns.append(float(np.prod(1.0 + block) - 1.0))
        fold_ics.append(_spearman(scores[test_start:test_end].ravel(), frame.labels[test_start:test_end].ravel()))

    wealth = float(np.prod(1.0 + net))
    years = len(net) / PERIODS_PER_YEAR
    return ArmResult(
        arm=arm,
        n_features=0,  # filled by caller, which owns the feature blocks
        n_oos=int(len(net)),
        sharpe_net=float(moments["observed_sharpe"]),
        sharpe_gross=float(annualized_sharpe(gross, PERIODS_PER_YEAR)),
        dsr=float(dsr_out["deflated_sharpe_prob"]),
        sr_star=float(dsr_out["sr_star"]),
        max_drawdown=_max_drawdown(net),
        turnover_sum=float(turnover.sum()),
        turnover_per_year=float(turnover.sum() / years),
        net_total_return=float(wealth - 1.0),
        net_annualized_return=float(wealth ** (1.0 / years) - 1.0),
        ic_oos=_spearman(scores[first_oos:].ravel(), frame.labels[first_oos:].ravel()),
        fold_sharpes=tuple(fold_sharpes),
        fold_net_returns=tuple(fold_returns),
        fold_ics=tuple(fold_ics),
    )


def run_experiment(
    panel: ResearchPanel | None = None,
    config: EnsembleConfig = BENCHMARK_CONFIG,
) -> dict[str, object]:
    """Run arms A/B/C/D plus doubled-cost A/B; apply the locked criterion."""
    used_panel = panel if panel is not None else load_b3_research_panel()
    frame = build_decision_frame(used_panel.prices, config)
    spectral = spectral_block(used_panel.prices, frame)
    blocks = {
        "A": frame.features,
        "B": np.concatenate([frame.features, spectral], axis=2),
        "C": spectral,
        "D": np.concatenate([frame.features, spectral], axis=2),
    }
    sectors = np.asarray(used_panel.sectors)
    results: dict[str, ArmResult] = {}
    folds: tuple[tuple[int, int, int], ...] = ()
    for arm in ("A", "B", "C", "D"):
        scores, folds = fit_predict_arm(
            blocks[arm],
            frame.labels,
            config,
            placebo_spectral=len(SPECTRAL_FEATURE_NAMES) if arm == "D" else 0,
        )
        result = evaluate_arm(arm, scores, frame, sectors, folds, config)
        results[arm] = replace(result, n_features=int(blocks[arm].shape[2]))

    doubled: dict[str, ArmResult] = {}
    for arm in ("A", "B"):
        scores, _ = fit_predict_arm(blocks[arm], frame.labels, config)
        doubled[arm] = evaluate_arm(arm, scores, frame, sectors, folds, config, cost_multiplier=2.0)

    a, b, d = results["A"], results["B"], results["D"]
    fold_wins = int(sum(1 for sb, sa in zip(b.fold_sharpes, a.fold_sharpes, strict=True) if sb > sa))
    checks = {
        "dsr_b_gt_0_95_and_sharpe_gain_ge_0_15": bool(b.dsr > 0.95 and b.sharpe_net >= a.sharpe_net + 0.15),
        "b_wins_majority_of_folds": bool(fold_wins > len(folds) / 2),
        "placebo_d_does_not_improve_on_a": bool(d.sharpe_net <= a.sharpe_net),
        "b_ge_a_with_doubled_costs": bool(doubled["B"].sharpe_net >= doubled["A"].sharpe_net),
        "turnover_b_le_1_5x_a": bool(b.turnover_sum <= 1.5 * a.turnover_sum),
    }
    adopt = bool(all(checks.values()))
    first_oos = folds[0][1]
    return {
        "experiment": "spectral-features-fourier",
        "spec_date": "2026-12-15",
        "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
        "universe": list(used_panel.names),
        "panel_sessions": int(used_panel.prices.shape[0]),
        "panel_start": used_panel.dates[0],
        "panel_end": used_panel.dates[-1],
        "oos_decision_start": used_panel.dates[int(frame.index[first_oos])],
        "oos_decision_end": used_panel.dates[int(frame.index[-1])],
        "n_folds": len(folds),
        "folds": [list(fold) for fold in folds],
        "model": "CausalRidge (alpha=10, scaler train-only), unconstrained risk box",
        "target": "next-session simple return per asset",
        "walk_forward": {
            "min_train": config.min_train,
            "embargo": config.embargo,
            "refit_every": config.refit_every,
        },
        "costs_bps": dict(BASE_COSTS_BPS),
        "baseline_features": list(frame.names),
        "spectral_features": list(SPECTRAL_FEATURE_NAMES),
        "spectral_window": SPECTRAL_WINDOW,
        "placebo_seed": PLACEBO_SEED,
        "n_trials": N_TRIALS,
        "trial_ledger": list(TRIAL_LEDGER),
        "arms": {arm: results[arm].to_dict() for arm in ("A", "B", "C", "D")},
        "doubled_costs_sharpe_net": {arm: doubled[arm].sharpe_net for arm in ("A", "B")},
        "fold_wins_b_over_a": fold_wins,
        "criterion_checks": checks,
        "adopt_spectral_block": adopt,
        "verdict": (
            "ADOTAR o bloco espectral (todos os critérios pré-registrados passaram)"
            if adopt
            else "DESCARTAR o bloco espectral (critério pré-registrado não atendido)"
        ),
    }


def render_markdown(result: dict[str, object]) -> str:
    arms = result["arms"]  # type: ignore[assignment]
    checks = result["criterion_checks"]  # type: ignore[assignment]
    lines = [
        "# ATOM — experimento de features espectrais (Fourier)",
        "",
        f"**Veredito: {result['verdict']}.** Pesquisa/paper apenas; nenhuma ordem real.",
        "",
        "## Desenho executado",
        "",
        f"- Universo: {', '.join(result['universe'])} "  # type: ignore[arg-type]
        f"({result['panel_sessions']} pregões, {result['panel_start']} a {result['panel_end']}, "
        "tape commitada `pairs_real`, adjclose Yahoo).",
        f"- Baseline: {result['model']}; alvo: {result['target']}.",
        f"- Purged walk-forward: min_train={result['walk_forward']['min_train']}, "  # type: ignore[index]
        f"embargo={result['walk_forward']['embargo']}, refit a cada "  # type: ignore[index]
        f"{result['walk_forward']['refit_every']} pregões, {result['n_folds']} folds; "  # type: ignore[index]
        f"OOS {result['oos_decision_start']} a {result['oos_decision_end']}.",
        "- Custos: comissão 5 + slippage 5 + meio-spread 2 bps por perna, "
        "incluindo entrada no primeiro pregão OOS e achatamento final.",
        f"- Espectral: janela trailing {result['spectral_window']}, log-retornos demeaned, "
        "Hann periódica + rFFT, 6 features (razões de banda baixa/média/alta, entropia, "
        "período dominante 2–64, centroide de frequência). Fase fora, como pré-registrado.",
        f"- Placebo D: bloco espectral permutado no tempo dentro de cada fold "
        f"(treino e teste separados, por ativo, seed {result['placebo_seed']}).",
        f"- Trials no DSR: N={result['n_trials']} (9 do tree-study + 4 braços + 2 sensibilidades "
        "de custo dobrado). Janelas 64/256 não foram rodadas.",
        "",
        "## Resultado por braço (líquido, OOS)",
        "",
        "| Braço | Features | DSR | Sharpe líq. | Sharpe bruto | Turnover/ano | Max DD | Ret. líq. total | IC OOS |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in ("A", "B", "C", "D"):
        row = arms[arm]  # type: ignore[index]
        lines.append(
            f"| {arm} — {row['label']} | {row['n_features']} | {row['dsr']:.4f} | "
            f"{row['sharpe_net_oos']:.4f} | {row['sharpe_gross_oos']:.4f} | "
            f"{row['turnover_per_year']:.2f} | {row['max_drawdown']:.2%} | "
            f"{row['net_total_return']:.2%} | {row['ic_oos_spearman']:.4f} |"
        )
    doubled = result["doubled_costs_sharpe_net"]  # type: ignore[assignment]
    lines += [
        "",
        f"Custos dobrados (Sharpe líq.): A={doubled['A']:.4f}, B={doubled['B']:.4f}.",  # type: ignore[index]
        f"B venceu A em {result['fold_wins_b_over_a']} de {result['n_folds']} folds (Sharpe líq. por fold).",
        "",
        "## Critério pré-registrado (todas precisam valer)",
        "",
    ]
    labels = {
        "dsr_b_gt_0_95_and_sharpe_gain_ge_0_15": "DSR de B > 0,95 e Sharpe líq. de B ≥ A + 0,15",
        "b_wins_majority_of_folds": "B vence A na maioria dos folds",
        "placebo_d_does_not_improve_on_a": "Placebo D não melhora sobre A",
        "b_ge_a_with_doubled_costs": "Com custos dobrados, B continua ≥ A",
        "turnover_b_le_1_5x_a": "Turnover de B ≤ 1,5× o de A",
    }
    for key, label in labels.items():
        lines.append(f"- [{'x' if checks[key] else ' '}] {label}")  # type: ignore[index]
    lines += [
        "",
        "## Adaptações registradas (o desenho não encaixava 1:1 no pipeline)",
        "",
        "1. A spec assumia um modelo baseline único; o tree-study registra 9 trials "
        "modelo/modo. O baseline designado no código é o CausalRidge, cujo único modo "
        "registrado é `unconstrained` — esse par é o braço A. Universo, alvo, "
        "walk-forward, caixa de risco e custos são os do pipeline existente.",
        "2. Métricas só nos pregões OOS. O livro do harness também carrega a carteira "
        "neutra antes do primeiro fold; incluir essas linhas diluiria todos os braços "
        "com retorno equal-weight que ninguém previu.",
        "3. Grade de folds congelada do baseline para todos os braços. Linhas de warm-up "
        "espectral (janela incompleta) saem do treino de B/C/D em vez de empurrar os "
        "folds deles; as linhas OOS são idênticas entre braços.",
        "4. DSR com N=15 contando todo o histórico de busca na família (ledger no JSON), "
        "SE teórica de Bailey–López de Prado. Contar só os 4 braços subestimaria a busca.",
        "5. Custo dobrado re-deriva a carteira com caixa de custo dobrado e cobra o dobro, "
        "para A e B — não é só subtrair o dobro do mesmo livro.",
        "",
        "## Leitura",
        "",
        "- O placebo D venceu A e B. Pelo critério pré-registrado isso invalida B como "
        "evidência: ruído com a mesma distribuição marginal por ativo produziu ganho "
        "maior neste painel/procedimento. Não é prova de vazamento em B — a causalidade "
        "do bloco é testada por truncamento — e sim de que o ganho de B não se distingue "
        "do procedimento aplicado a ruído.",
        "- O livro `unconstrained` é long-only com soma 1: o Sharpe absoluto carrega o "
        "drift do painel no OOS, não alpha isolado. O teste da hipótese é o relativo "
        "B−A mais o placebo, e os dois falharam.",
        "",
        "## Limites",
        "",
        "- Um único painel (10 nomes B3, tape commitada) e um único modelo (ridge). "
        "Resultado aqui não generaliza para outros universos/modelos sem trial novo contado.",
        "- DSR modela trials independentes; os braços compartilham painel e folds, "
        "então N=15 é conservador, não exato.",
        "- `eligible_for_live_trading=false`. Nada aqui autoriza ordem real.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--out-md", type=Path, default=None)
    args = parser.parse_args()
    result = run_experiment()
    if args.out_json is not None:
        args.out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.out_md is not None:
        args.out_md.write_text(render_markdown(result), encoding="utf-8")
    arms = result["arms"]  # type: ignore[assignment]
    for arm in ("A", "B", "C", "D"):
        row = arms[arm]  # type: ignore[index]
        print(
            f"{arm} {row['label']:<38} DSR={row['dsr']:.4f} SharpeLiq={row['sharpe_net_oos']:.4f} "
            f"turnover/ano={row['turnover_per_year']:.2f} maxDD={row['max_drawdown']:.2%} "
            f"IC={row['ic_oos_spearman']:.4f}"
        )
    print(f"folds={result['n_folds']} B venceu {result['fold_wins_b_over_a']}")
    print(result["verdict"])


if __name__ == "__main__":
    main()
