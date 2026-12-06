<!-- report-guard: sources=pilot/evidence.jsonl -->

# Kronos K1: relatório do piloto (parcial)

Pesquisa e paper. `eligible_for_live_trading` continua `false`. Nenhuma ordem foi enviada. **Este piloto foi aprovado pelo Leandro em 02/12/2026 às 10:49 BRT** ("Pode dar partida no piloto"): 24 origens × 50 nomes × 3 modelos, fp32, teto de 5 h e US$ 1,25, um único pod `atom-kronos-k1-pilot`, encerramento automático. Sem merge.

O lote planejado **não terminou no conjunto de shards que conseguimos recuperar**. A análise abaixo cobre **7 das 24 origens** (todas com os três modelos). O veredito formal do critério pré-registrado (IC com |t| ≥ 2 no piloto completo) **não se aplica** a este recorte.

## 0. Resumo

| Item | Resultado |
|---|---|
| GPU | RTX 2000 Ada 16 GB, nuvem segura, **US$ 0,24/h** de GPU (o catálogo listava disponibilidade baixa; o pod subiu). |
| Pod | `atom-kronos-k1-pilot`, id `jweo5rlqun6703`, datacenter EU-RO-1. Imagem `runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04`, device `cuda`, fp32 (sem bf16). |
| Criado | 2026-12-02 10:51:49 BRT. Previsões a partir de 10:56:12 BRT. |
| Faturado | **3,961 h**, **US$ 0,978** no total (US$ 0,951 GPU + US$ 0,027 disco de 50 GB). Abaixo do teto de US$ 1,25. |
| Encerramento | O pod **não** foi derrubado pelo teto de 4,75 h (isso cairia às 15:36 BRT). A vigilância só registrou `pod gone` às **15:17:28 BRT** e saiu, sem emitir `terminate_cap`. O mais coerente é o orçamento interno de 4,25 h, a análise e 20 min de carência, e o próprio job se encerrar. Conferido depois: GET do pod devolve **404**; o pod **não está na lista**. Nenhum outro pod foi tocado. |
| Cobertura recuperada | Último checkpoint baixado às **12:23 BRT**: 23 de 72 shards, 1.150 previsões (mini 400, small 400, base 350). Origens com os três modelos: **7**. Mini e small têm também 2024-08-30 (8ª origem), sem o base. Shards gravados no pod depois das 12:23 **não foram recuperados** (disco efêmero). |
| Tempo medido na GPU | mini **0,599 s**, small **2,804 s**, base **10,219 s** por previsão (20 amostras, 20 passos, contexto 512). |
| Sinal? | **Não está estabelecido.** No recorte de 7 origens, só `small` no horizonte de 5 pregões tem IC de Spearman 0,136 e t = 3,50 (os sete ICs são positivos). Hit rate 50,6% (cara ou coroa), CRPS pior que o passeio aleatório, intervalos mal calibrados, Sharpe e DSR indisponíveis (menos de 8 observações). As outras cinco variantes Kronos não têm \|t\| ≥ 2. Sem amostra pós-corte de pré-treino. |
| Custo do desenho completo, com a velocidade medida | 131 origens × 100 nomes × 3 modelos: **49,6 h** de cálculo, **US$ 11,9** só de GPU a US$ 0,24/h, mais disco e alguma folga de parede. **Não cabe em um único teto de 5 h.** |

## 1. Máquina, preço e encerramento

O catálogo `/v2/catalog/gpus` listava a RTX 2000 Ada com disponibilidade `LOW` e preço seguro de US$ 0,24/h (o preço e a cota da faixa comunitária: não encontrado no registro arquivado). O pod foi criado na faixa segura, 1 GPU, 50 GB de disco, porta HTTP 8000, job no boot. SHA do snapshot conferido no boot: `644fd4070d90e40f88c95bb9323bc7430bb1be3d40317d2afec4682e501b0f85`. Mini usou o tokenizador `Kronos-Tokenizer-2k`.

Fatura do provedor (`/v2/billing/pods`, registro do dia 2/12, arquivo `pilot/billing-jweo5rlqun6703.json`):

| Campo | Valor |
|---|---|
| `timeBilledMs` | 14.258.207 (3,961 h) |
| GPU | US$ 0,9505 (implica US$ 0,2400/h) |
| Disco | US$ 0,0272 (50 GB) |
| CPU | US$ 0,00 |
| **Total** | **US$ 0,9777** |

O faturamento do intervalo até as 15:17 BRT (quando a vigilância viu o pod sumir) não foi relido depois do dia 2/12, então o valor final, se o provedor ainda cobrar mais horas: **não encontrado**. O valor postado é US$ 0,98, abaixo do teto de US$ 1,25 (registro do teto: `pilot/approval.json`).

A vigilância externa estava com teto de 4,75 h (15:36 BRT); o teto em US$ que ela recebeu: não encontrado no log. O log contém só `cap hours 4.750` e `pod gone`. Ela não mandou terminar por teto. Nós também não derrubamos o pod. O orçamento interno era `K1_MAX_HOURS=4,25`, com 15 min reservados para a análise e 20 min de carência de serviço; esse relógio fecha com um encerramento espontâneo por volta das 15:10–15:17 BRT.

## 2. Cobertura (parcial)

O piloto planejado: 24 origens embaralhadas (semente 20261201), 50 nomes, 3 modelos, 72 shards.

Último `status.json` baixado (atualizado às 12:18:31 BRT, arquivo às 12:23 BRT): `state=running`, 23/72 shards, ainda no ar.

| Modelo | Shards | Previsões | Origens no checkpoint | Segundos | s / previsão |
|---|---:|---:|---|---:|---:|
| mini | 8 | 400 | 2015-08-31, 2016-08-31, 2017-12-28, 2021-05-31, 2021-06-30, 2023-07-31, 2024-06-28, 2024-08-30 | 239,8 | **0,599** |
| small | 8 | 400 | as mesmas 8 | 1.121,8 | **2,804** |
| base | 7 | 350 | as 8 menos 2024-08-30 | 3.576,7 | **10,219** |

A análise usa a interseção dos três modelos: **7 origens**, 50 nomes cada, 350 previsões por modelo. As origens são um pedaço aleatório do calendário 2015–2024, não um bloco contínuo. O recorte pós-corte (`--cutoff 2025-06-30`) ficou vazio: nenhuma origem recuperada é posterior a junho de 2025.

O pod provavelmente gerou shards depois das 12:23 (a conta de tempo da GPU permitiria perto de 20 origens completas até o orçamento interno). Esses arquivos não estão no checkpoint e o disco do pod já acabou. Por isso o relatório está marcado como **parcial**.

## 3. Métricas (7 origens, horizontes 5 e 20)

Régua: IC de Spearman entre origens (t-stat com n = 7), hit rate direcional, CRPS, cobertura dos intervalos de 50% e 80%, carteira long-short de decil. DSR com N = 6 trials (3 modelos × 2 horizontes), código `winners_curse` do ATOM. Sharpe e DSR exigem pelo menos 8 retornos mensais: com 7 origens saem `n/a`. Os retornos long-short brutos mensais estão em `pilot/results.json`, só como descrição.

Paper only. `eligible_for_live_trading` é false.

### Horizonte 5 pregões

| Previsor | IC | t | hit | CRPS | skill vs rw | cov 50% | cov 80% | SR bruto | DSR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mini | 0,082 | 0,97 | 0,474 | 0,0356 | −0,18 | 0,25 | 0,53 | n/a | n/a |
| **small** | **0,136** | **3,50** | 0,506 | 0,0525 | −0,74 | 0,33 | 0,55 | n/a | n/a |
| base | 0,160 | 1,51 | 0,445 | 0,1359 | −3,50 | 0,15 | 0,25 | n/a | n/a |
| passeio aleatório | n/a | n/a | n/a | **0,0302** | 0,00 | **0,51** | **0,81** | n/a | n/a |
| momentum 12-1 | −0,086 | −0,77 | 0,563 | n/a | n/a | n/a | n/a | n/a | n/a |
| média histórica | −0,096 | −0,89 | 0,572 | 0,0303 | −0,00 | 0,54 | 0,82 | n/a | n/a |

ICs do small, h = 5, nas 7 origens (todas positivas): 0,093; 0,154; 0,063; 0,099; 0,311; 0,008; 0,219. A taxa de acerto direcional (50,6%) não bate o viés de alta da amostra (60% dos pares nome-origem subiram). O CRPS e a calibração perdem feio para o passeio aleatório: o ranqueamento até ajuda, a magnitude e a incerteza não.

### Horizonte 20 pregões

| Previsor | IC | t | hit | CRPS | skill vs rw | cov 50% | cov 80% | SR bruto | DSR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mini | −0,066 | −0,75 | 0,460 | 0,1187 | −1,14 | 0,15 | 0,30 | n/a | n/a |
| small | 0,072 | 0,90 | 0,514 | 0,1346 | −1,43 | 0,25 | 0,43 | n/a | n/a |
| base | −0,033 | −0,45 | 0,463 | 0,2261 | −3,07 | 0,10 | 0,17 | n/a | n/a |
| passeio aleatório | n/a | n/a | n/a | **0,0555** | 0,00 | **0,61** | **0,87** | n/a | n/a |
| momentum 12-1 | 0,067 | 1,45 | 0,549 | n/a | n/a | n/a | n/a | n/a | n/a |
| média histórica | 0,042 | 0,92 | 0,546 | 0,0571 | −0,03 | 0,58 | 0,86 | n/a | n/a |

Nenhuma variante Kronos tem \|t\| ≥ 2 em 20 pregões. O base continua com a pior calibração e o pior CRPS (trajetórias muito dispersas, já vistas na amostra de CPU). O momentum tem IC um pouco positivo (t = 1,45), na mesma ordem do small, sem ser decisivo.

## 4. Veredito

**Sinal negociável: não estabelecido. `eligible_for_live_trading` permanece `false`.**

Motivos, em ordem:

1. A amostra analisada é um recorte parcial e não planejado (7 de 24 origens), não o piloto pré-registrado.
2. Só uma das seis variantes (small, 5 pregões) tem \|t\| ≥ 2. Com seis testes, isso pode ser sorte de busca.
3. Mesmo nessa variante, o CRPS perde para o passeio aleatório, os intervalos não acertam 50% nem 80%, e o hit rate é de moeda. Ranquear não é o mesmo que prever o retorno ou a incerteza.
4. Sharpe e DSR não dá para calcular com 7 observações. Sem DSR não há promoção na régua do ATOM.
5. Nenhuma origem recuperada é posterior ao corte de pré-treino (2025-06-30). As sete podem ter entrado no pré-treino do Kronos.

O que **não** dá para concluir: que o small no horizonte de 5 pregões não tenha um IC de ranqueamento. Os sete ICs positivos são um indício, só isso. Para aplicar a regra do piloto (|t| ≥ 2 no conjunto de 24 origens, e depois CRPS, calibração e DSR), falta recuperar ou repetir as origens que faltam, com os shards saindo do pod antes de ele se apagar.

Não recomendo ajuste fino nem o desenho completo enquanto isso não for fechado.

## 5. Custo do lote cheio, com a velocidade medida

Os tempos da GPU são estáveis no checkpoint (mini 0,599 s, faixa curta; small 2,804 s; base 10,219 s). 20 amostras e 20 passos, contexto 512, fp32. Já não é uma hipótese de TFLOPS: é medida nesta placa.

Horas de cálculo = previsões × segundos por previsão / 3600, a US$ 0,24/h de GPU (mais disco, da ordem de alguns centavos por hora de 50 GB):

| Cenário | previsões / modelo | mini h | small h | base h | total h | US$ GPU |
|---|---:|---:|---:|---:|---:|---:|
| Piloto completo (24 × 50) | 1.200 | 0,20 | 0,93 | 3,41 | **4,54** | **1,09** |
| Completo (131 × 100) | 13.100 | 2,18 | 10,20 | 37,19 | **49,6** | **11,9** |
| 131 × 50 | 6.550 | 1,09 | 5,10 | 18,60 | 24,8 | 5,95 |
| 24 × 50 só mini+small | 1.200 | 0,20 | 0,93 | — | 1,13 | 0,27 |

O piloto completo (4,54 h de cálculo mais boot e alguma folga) é justo no teto de 5 h e custa US$ 1,09 só de GPU; disco e folga de parede: não encontrado. O desenho completo, cerca de US$ 12 só de GPU, precisa de vários pods em sequência, cada um com teto próprio, ou do decode com cache de chaves e valores (ainda não implementado; a preparação estimou uma queda perto de 15 vezes, ainda não medida nesta GPU).

## 6. Arquivos

- `docs/reports/kronos-b3/pilot/timings.jsonl`, `status.json`: último checkpoint (12:23 BRT).
- `docs/reports/kronos-b3/pilot/results.json`, `RESULTS.md`: saída de `scripts/kronos_k1/analyze.py` nas 7 origens comuns.
- `docs/reports/kronos-b3/pilot/billing-jweo5rlqun6703.json`: fatura do pod, sem os outros pods da conta.
- `docs/reports/kronos-b3/pilot/approval.json`: registro do teto aprovado (reconstruído depois da execução).
- `docs/reports/kronos-b3/pilot/evidence.jsonl`: livro-razão de todos os números impressos por `analyze.py` e das cobranças e projeções derivadas (`python -m scripts.kronos_k1.pilot_evidence`). Este relatório é conferido contra ele por `python -m scripts.report_guard.check_report` (tolerância: meia unidade do último dígito impresso); lacunas aparecem como "não encontrado", nunca estimadas.
- Os `.npz` das 23 previsões não entram no git (cerca de 76 KB cada); ficam no diretório de trabalho da execução.

Nenhuma chave, token ou segredo foi gravado. `eligible_for_live_trading` é false em todos os artefatos.
