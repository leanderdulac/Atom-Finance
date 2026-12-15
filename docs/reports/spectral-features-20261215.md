# ATOM — experimento de features espectrais (Fourier)

**Veredito: DESCARTAR o bloco espectral (critério pré-registrado não atendido).** Pesquisa/paper apenas; nenhuma ordem real.

## Desenho executado

- Universo: PETR3, PETR4, VALE3, CSNA3, GGBR4, USIM5, ITUB4, BBDC4, CMIG3, CMIG4 (1249 pregões, 2021-11-17 a 2026-11-17, tape commitada `pairs_real`, adjclose Yahoo).
- Baseline: CausalRidge (alpha=10, scaler train-only), unconstrained risk box; alvo: next-session simple return per asset.
- Purged walk-forward: min_train=252, embargo=1, refit a cada 63 pregões, 15 folds; OOS 2023-02-23 a 2026-11-16.
- Custos: comissão 5 + slippage 5 + meio-spread 2 bps por perna, incluindo entrada no primeiro pregão OOS e achatamento final.
- Espectral: janela trailing 128, log-retornos demeaned, Hann periódica + rFFT, 6 features (razões de banda baixa/média/alta, entropia, período dominante 2–64, centroide de frequência). Fase fora, como pré-registrado.
- Placebo D: bloco espectral permutado no tempo dentro de cada fold (treino e teste separados, por ativo, seed 20261215).
- Trials no DSR: N=15 (9 do tree-study + 4 braços + 2 sensibilidades de custo dobrado). Janelas 64/256 não foram rodadas.

## Resultado por braço (líquido, OOS)

| Braço | Features | DSR | Sharpe líq. | Sharpe bruto | Turnover/ano | Max DD | Ret. líq. total | IC OOS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A — baseline | 6 | 0.4792 | 0.9031 | 1.0374 | 19.67 | 17.67% | 70.49% | 0.0361 |
| B — baseline + espectral | 12 | 0.5071 | 0.9328 | 0.9872 | 8.44 | 17.12% | 78.60% | 0.0323 |
| C — só espectral | 6 | 0.4532 | 0.8663 | 0.8978 | 5.22 | 21.12% | 75.50% | 0.0072 |
| D — placebo (espectral permutado no fold) | 12 | 0.6036 | 1.0638 | 1.2429 | 26.84 | 17.15% | 91.40% | 0.0418 |

Custos dobrados (Sharpe líq.): A=0.8395, B=0.8630.
B venceu A em 5 de 15 folds (Sharpe líq. por fold).

## Critério pré-registrado (todas precisam valer)

- [ ] DSR de B > 0,95 e Sharpe líq. de B ≥ A + 0,15
- [ ] B vence A na maioria dos folds
- [ ] Placebo D não melhora sobre A
- [x] Com custos dobrados, B continua ≥ A
- [x] Turnover de B ≤ 1,5× o de A

## Adaptações registradas (o desenho não encaixava 1:1 no pipeline)

1. A spec assumia um modelo baseline único; o tree-study registra 9 trials modelo/modo. O baseline designado no código é o CausalRidge, cujo único modo registrado é `unconstrained` — esse par é o braço A. Universo, alvo, walk-forward, caixa de risco e custos são os do pipeline existente.
2. Métricas só nos pregões OOS. O livro do harness também carrega a carteira neutra antes do primeiro fold; incluir essas linhas diluiria todos os braços com retorno equal-weight que ninguém previu.
3. Grade de folds congelada do baseline para todos os braços. Linhas de warm-up espectral (janela incompleta) saem do treino de B/C/D em vez de empurrar os folds deles; as linhas OOS são idênticas entre braços.
4. DSR com N=15 contando todo o histórico de busca na família (ledger no JSON), SE teórica de Bailey–López de Prado. Contar só os 4 braços subestimaria a busca.
5. Custo dobrado re-deriva a carteira com caixa de custo dobrado e cobra o dobro, para A e B — não é só subtrair o dobro do mesmo livro.

## Leitura

- O placebo D venceu A e B. Pelo critério pré-registrado isso invalida B como evidência: ruído com a mesma distribuição marginal por ativo produziu ganho maior neste painel/procedimento. Não é prova de vazamento em B — a causalidade do bloco é testada por truncamento — e sim de que o ganho de B não se distingue do procedimento aplicado a ruído.
- O livro `unconstrained` é long-only com soma 1: o Sharpe absoluto carrega o drift do painel no OOS, não alpha isolado. O teste da hipótese é o relativo B−A mais o placebo, e os dois falharam.

## Limites

- Um único painel (10 nomes B3, tape commitada) e um único modelo (ridge). Resultado aqui não generaliza para outros universos/modelos sem trial novo contado.
- DSR modela trials independentes; os braços compartilham painel e folds, então N=15 é conservador, não exato.
- `eligible_for_live_trading=false`. Nada aqui autoriza ordem real.
