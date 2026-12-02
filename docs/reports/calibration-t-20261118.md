# Calibração normal vs t-Student — medição em snapshot (2026-11-18)

Pesquisa apenas. `eligible_for_live_trading` é **false**.

Método: walk-forward, EWMA vol (λ=0.94, warmup 60), drift 0, non-overlapping blocks; normal = closed form, student_t = seeded-quantile Monte Carlo (n_sims=20000, seed=0).

Dados: Versioned snapshot from tests/fixtures/pairs_real (no network; PETR4 window matches calibration-gbm-20261117).

## Cobertura a 90% (nominal)

| Ativo | h (dias) | Blocos | normal | t4 | t5 | t6 | t8 |
|---|---|---|---|---|---|---|---|
| PETR4 (1249) | 5 | 237 | 85.65% | 84.81% | 85.65% | 85.65% | 85.65% |
| PETR4 (1249) | 21 | 56 | 83.93% | 83.93% | 83.93% | 83.93% | 85.71% |
| ETHUSDT (1800) | 5 | 347 | 89.63% | 88.47% | 89.05% | 89.05% | 89.63% |
| ETHUSDT (1800) | 21 | 82 | 84.15% | 84.15% | 84.15% | 84.15% | 85.37% |

Largura média das bandas (retorno log, mesmos blocos):

| Ativo | h | normal | t4 | t5 | t6 | t8 |
|---|---|---|---|---|---|---|
| PETR4 | 5 | 0.1396 | 0.1336 | 0.1378 | 0.1383 | 0.1403 |
| PETR4 | 21 | 0.2763 | 0.2735 | 0.2756 | 0.2747 | 0.2791 |
| ETHUSDT | 5 | 0.2486 | 0.2380 | 0.2454 | 0.2463 | 0.2499 |
| ETHUSDT | 21 | 0.5076 | 0.5025 | 0.5063 | 0.5046 | 0.5128 |

## Cobertura a 98% (cauda, secundário)

| Ativo | h | Blocos | normal (acertos) | t4 (acertos) |
|---|---|---|---|---|
| PETR4 | 5 | 237 | 94.94% (225) | 95.78% (227) |
| PETR4 | 21 | 56 | 89.29% (50) | 91.07% (51) |
| ETHUSDT | 5 | 347 | 95.97% (333) | 95.97% (333) |
| ETHUSDT | 21 | 82 | 92.68% (76) | 93.90% (77) |

## Spot check do simulador (mesmo plano, dois motores)

Plano: long 100.0/1.0/10000.0, h=21d, vol=30%, drift 0, n=20000, seed=7, sem custo.

| Motor | P(lucro) | P5 | P50 | P95 | ES 95 |
|---|---|---|---|---|---|
| normal | 48.22% | -13.55 | -0.37 | 14.89 | 16.60 |
| t4 | 48.26% | -13.55 | -0.38 | 14.65 | 17.00 |

## Leitura honesta

- A 90% nominais, os motores t empatam com o gaussiano (±1,2pp nas quatro células): caudas diárias mais pesadas, na mesma escala de variância, NÃO restauram a cobertura central. As bandas t4 chegam a ser ligeiramente mais estreitas — o centro variance-matched da t é mais afiado que o normal.
- A 98%, o t4 ganha 0–2 blocos por célula e nunca perde: a direção esperada, pequena demais para declarar vitória com 56–347 blocos.
- O motor t fica pelo que faz honestamente: no simulador, P5/P95 de centro quase não se movem, mas o shortfall esperado (média da cauda) é maior sob t4 (tabela acima) — o preço honesto das caudas.
- O shortfall de cobertura segue em aberto; candidatos futuros (não medidos aqui): estimação de escala mais rápida (EWMA agressivo/GARCH), vol por regime, ou bandas por quantil empírico.

## O que quebrou

- PETR4/ETH histories are one realized path each, not a laboratory sample.
- t bands share one seeded quantile draw per call; re-running with another mc_seed moves edges by ~1/sqrt(n_sims).
- The spot-check plan is illustrative (round levels, 30% vol), not a traded setup.

Bruto em `calibration-t-20261118.json` (mesmo diretório).

Reprodução: `python -m app.models.calibration --from-fixtures` a partir de `backend/`.
Fixtures de `tests/fixtures/pairs_real` (`python -m app.models.pairs_real --fetch` para renovar).
