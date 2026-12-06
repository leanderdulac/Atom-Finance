# Kronos K1: preparation report (zero-shot out-of-sample on B3 daily OHLCV)

Pesquisa e paper. `eligible_for_live_trading` continua `false`. Nenhuma ordem é enviada. **Nenhum pod foi criado, nada foi gasto, o token da IBM não foi usado.** Este PR só prepara o lote; ligar o pod depende de aprovação do Leandro.

Pergunta do K1: os Kronos mini, small e base, sem ajuste fino, têm sinal fora da amostra em ações da B3, com a mesma régua do resto do ATOM (origens mensais, purge, Deflated Sharpe)? Hoje `backend/app/models/kronos_agent.py` usa Kronos sem nenhuma validação.

## 0. Resumo

| Item | Resultado |
|---|---|
| torch | **2.8 funciona.** mini, small e base carregam e prevêem em `torch==2.8.0` (CPU, Python 3.11). Plano: imagem padrão `runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04` (a tag existe no Docker Hub); sem trocar de imagem. O requisito `torch>=2.13` do `backend/requirements.txt` não vale para o job, que usa `scripts/kronos_k1/requirements-pod.txt`. |
| Revisões fixadas | cinco SHAs completos, seção 1. |
| Achado importante | O ATOM carrega o **mini com o tokenizador `Kronos-Tokenizer-base`**. O cartão do modelo manda usar o `Kronos-Tokenizer-2k`. Medi: os ids de token dos dois tokenizadores concordam em **0%** das posições. Ou seja, o mini em produção recebe tokens de outro vocabulário. Não corrigi em `kronos_agent.py` (fora do escopo); o K1 usa o pareamento do cartão. |
| Dados | 453 tickers, 870.212 linhas, 2013-01-02 a 2025-12-30, sha256 `644fd407…0f85` (seção 2). |
| Testes | 38 passam (seção 3). |
| Tempo em CPU (5 ações x 3 origens x 3 modelos) | mini 13,4 s, small 53,2 s, base 131 s por previsão (seção 4). |
| **Projeção de GPU** | **O desenho completo não cabe no teto de 5 h.** Completo (131 origens x 100 nomes x 3 modelos x 20 amostras): bf16 15,6 h (9,9 a 27,3 h), US$ 3,9 (2,5 a 6,8); fp32 43,7 h, US$ 10,9. O piloto (24 origens x 50 nomes) leva 1,4 h em bf16 (0,9 a 2,5 h), US$ 0,36 (0,23 a 0,63), e 4,0 h em fp32 (2,7 a 6,7 h), US$ 1,00 (0,67 a 1,67). **A estimativa anterior de 2 a 4 h e US$ 0,50 a 1,00 estava baixa** para o desenho completo. |
| Acesso | Job no boot, com resultados por HTTP somente leitura protegido por token. Sem SSH. |
| Bloqueio | Falta decidir onde hospedar o snapshot de 17,7 MB para o pod baixar (seção 6). |

## 1. torch e versões

Ambiente testado: Python 3.11, `torch==2.8.0+cpu`, numpy 2.2.6, pandas 2.3.3, scipy 1.16.3, pyarrow 26.0.1, einops 0.8.2, huggingface-hub 0.36.2, safetensors 0.8.0 (`scripts/kronos_k1/requirements-pod.lock.txt`). O código Kronos vendido em `backend/app/models/kronos/` roda sem alteração.

Pesos (licença MIT), revisões conferidas no Hub em 2026-12-01 e usadas em `from_pretrained(..., revision=...)`:

| Repositório | Revisão | Parâmetros | Tokenizador do cartão | Contexto nativo |
|---|---|---|---|---|
| `NeoQuasar/Kronos-Tokenizer-base` | `0e0117387f39004a9016484a186a908917e22426` | (group_size 4) | | |
| `NeoQuasar/Kronos-Tokenizer-2k` | `26966d0035065a0cae0ebad7af8ece35bc1fb51c` | (group_size 5) | | |
| `NeoQuasar/Kronos-mini` | `f4e68697d9d5aed55cef5c96aabc3376bcad9f81` | 4,108 M | **2k** | 2048 |
| `NeoQuasar/Kronos-small` | `901c26c1332695a2a8f243eb2f37243a37bea320` | 24,741 M | base | 512 |
| `NeoQuasar/Kronos-base` | `2b554741eca47781b64468546e77fef3e85130e6` | 102,311 M | base | 512 |

Os três modelos usam contexto de até 512 barras no K1, para comparar na mesma janela. Amostragem como no ATOM: T = 1,0, top_p = 0,9, top_k = 0.

Caveat de pré-treino: os pesos podem ter visto histórico da B3. Nenhuma origem antes do corte do pré-treino é fora da amostra limpa. A análise reporta tudo e também o subconjunto após `--cutoff` (padrão 2025-06-30, poucas origens), e isso aparece nos resultados.

## 2. Dados

Script: `scripts/kronos_k1/build_b3_snapshot.py`. Fonte: COTAHIST anual da B3 (lote padrão BDI 02, mercado à vista 010, tickers ON, PN e UNT), 2013 a 2025. Entra um ano a mais que o pedido (2013) para que as origens de 2015 já tenham perto de 512 pregões de contexto.

Ajuste: regra `b3-corporate-actions-v2` do PR #70 (`corporate_actions.adjust_prints`, sha256 `98ed156c…1d7a`, commit `b365ffc`), com o calendário de datas-ex de grupamentos e desdobramentos (928 eventos, 544 tickers) commitado em `scripts/kronos_k1/data/chart_splits.json`. Preço e volume em ações são retroajustados pelo fator de ações; não há ajuste de dividendos; prints ruins (pares que se revertem) saem. O módulo do PR #70 ainda não está no `main`: o script o recebe por `--corporate-actions` e confere o sha256. Origem das linhas por fonte de ajuste: b3 299, heurística 34, sem ajuste 869.879.

Universo do snapshot: tickers com pelo menos 300 pregões e mediana de valor negociado em 60 pregões de R$ 200 mil ou mais em algum momento (o mesmo piso de ADV do universo do PR #67). O universo avaliado em cada origem é ponto no tempo, ver seção 3.

| Campo | Valor |
|---|---|
| Arquivo | `b3_daily_ohlcv.parquet` (fora do git, em `/workspace/kronos-k1-data/`) |
| Tickers | 453 |
| Linhas | 870.212 |
| Datas | 2013-01-02 a 2025-12-30 |
| sha256 do arquivo | `644fd4070d90e40f88c95bb9323bc7430bb1be3d40317d2afec4682e501b0f85` (17.737.325 bytes) |
| sha256 do conteúdo | `71f1c7b9c3c031f16e7d0d6ed62a2fc320cf8d5fbcc4345e61ad4140507a0204` (independe da versão do pyarrow) |
| Manifesto | `docs/reports/kronos-b3/snapshot-manifest.json` (inclui a lista de tickers e o sha256 de cada COTAHIST de entrada) |

A reconstrução foi repetida e deu os mesmos bytes. Limite conhecido: saltos de preço sem evento oficial e sem confirmação de volume ficam no retorno (`unadjusted`); por isso o contexto de um nome com salto de 45% ou mais é descartado (guarda no universo), mas o retorno realizado de um nome com salto no futuro não é filtrado (filtrar pelo desfecho seria olhar o futuro). Os retornos do portfólio são winsorizados 1/99 por origem.

## 3. Avaliador e testes

Código em `scripts/kronos_k1/`:

| Arquivo | Papel |
|---|---|
| `models.py` | revisões fixadas e `sample_paths`, que guarda **cada amostra** (o `KronosPredictor` vendido devolve só a média). Um teste confere que, com 1 amostra e a mesma semente, ele reproduz `predict_batch` do código vendido. |
| `data.py` | origens mensais, universo ponto no tempo, purge, retorno realizado |
| `run_forecasts.py` | previsões em lotes, um shard por (modelo, origem), escrita atômica, retomável |
| `analyze.py`, `metrics.py` | IC de Spearman, hit rate, CRPS, calibração, decil long-short, Sharpe e DSR |
| `pod_entrypoint.py`, `server.py` | job no boot e HTTP somente leitura com token |
| `runpod_client.py`, `watchdog.py` | cliente que recusa `ql-b1`, `ql-b2`, `ql-b3`; guarda de 5 h |
| `project_cost.py` | projeção de horas e dólares |

**Origens e universo.** 131 origens mensais, último pregão de cada mês, de 2015-01-30 a 2025-11-28 (dezembro de 2025 não tem 20 pregões à frente). Em cada origem, só linhas até a origem: print na origem, pelo menos 256 linhas, 95% dos últimos 252 pregões, ADV de 60 pregões de R$ 200 mil ou mais, sem salto de 45% no contexto. Elegíveis por origem: 144 a 252 (mediana 195). Fica o top 100 por ADV: 13.100 previsões por modelo, 39.300 no total, 221 nomes distintos ao longo do tempo. O contexto é de até 512 barras.

**Horizontes e amostras.** 5 e 20 pregões, 20 amostras por previsão. Uma única geração de 20 passos serve aos dois horizontes (o passo 5 e o passo 20 da mesma amostra).

**Purge e embargo.** Os modelos são zero-shot e não ajustam nada, então não há vazamento de rótulo entre dobras. O purge existe para os retornos realizados que se sobrepõem: para as estatísticas agregadas (IC, hit rate, CRPS, Sharpe) só entram origens cuja janela (t0, t0+h] não se sobrepõe à da origem anterior mantida. Com h = 20 sobram 108 das 131 origens, com h = 5 as 131. `--embargo` acrescenta pregões ociosos (padrão 0). O contexto termina na origem e o calendário futuro entregue ao modelo é só de dias úteis, sem preço nem feriado do futuro.

**Linhas de base** (só dados até a origem): passeio aleatório (deriva zero, gaussiana com a volatilidade de 252 dias), momentum 12-1 (só escore, sem CRPS) e média histórica (deriva de 252 dias).

**Métricas.** IC de Spearman por origem e t-stat entre origens; hit rate direcional; CRPS (estimador justo para as amostras, fórmula fechada para as gaussianas); cobertura dos intervalos de 50% e 80%; carteira long-short de decil (peso igual, retorno simples, winsorizado) com Sharpe bruto e líquido de custo plano de 25 bps por perna e giro total; DSR pelo `winners_curse.deflated_sharpe` do ATOM. **Trials do DSR: 6** (3 modelos x 2 horizontes), e uma sensibilidade com 10 (as linhas de base entram como variantes). Sharpe com uma observação por origem mensal (12 por ano), explicado nos caveats do relatório. Os resultados também saem separados antes e depois do corte do pré-treino.

**Retomada e lotes.** Cada shard é gravado de forma atômica; uma nova execução pula os prontos e, apagando um shard, só ele é refeito, com os mesmos bits (semente estável). As origens são visitadas em ordem embaralhada com semente, então uma execução interrompida cobre uma amostra aleatória do tempo, não só os primeiros anos. O lote é de nomes x amostras por forward (mini 1280, small 640, base 320 sequências), agrupado por tamanho de contexto; um erro de falta de memória da GPU divide o lote ao meio e repete.

**Testes.** `python -m pytest scripts/kronos_k1/tests -q` (os testes não usam rede, GPU nem download de pesos; usam um Kronos minúsculo com pesos aleatórios):

| Resultado | Detalhe |
|---|---|
| 38 passam | CRPS contra força bruta e contra o limite gaussiano; cobertura; IC, decil e t-stat; DSR cai com mais trials; custo; origens de fim de mês; **contexto e linhas de base idênticos mesmo corrompendo todas as linhas futuras** (sem olhar o futuro); retorno realizado usa pregões após a origem; purge sem sobreposição; guardas de salto e liquidez; hash do snapshot recusa arquivo adulterado; `sample_paths` igual ao `predict_batch` vendido; execução retomável e bit a bit reprodutível; prazo interrompe sem perder shards; OOM divide o lote; pipeline de análise premia um sinal real e não premia ruído; servidor exige token, só aceita GET/HEAD, não aceita token na URL, bloqueia travessia de caminho e link simbólico; cliente recusa pods protegidos e exige aprovação do dono para criar; decisões do watchdog; grupamento 1 para 10 retroajustado sem salto; parser de linha COTAHIST; revisões são SHAs completos. |

Um teste de grupamento e o do manifesto precisam do módulo do PR #70 (variável `K1_CORPORATE_ACTIONS` ou o arquivo no repositório); sem ele, o primeiro é ignorado.

## 4. Rodada completa em CPU, amostra pequena

5 ações (as 5 mais líquidas de cada origem) x 3 origens (2021-05-31, 2021-06-30, 2024-06-28; a ordem embaralhada com semente sorteou essas) x 3 modelos, 20 amostras, 20 passos, contexto 512, semente fixa. Arquivos: `e2e-cpu-sample/timings.jsonl` e `RESULTS.md`. A análise inteira rodou (IC, CRPS, calibração, DSR saem `n/a` onde não há ações suficientes para decis: com 5 nomes é só prova de que o pipeline fecha, **sem valor estatístico**).

CPU: 8 vCPU compartilhadas com outros trabalhos (carga média de 12 a 19), então os tempos são pessimistas e ruidosos.

| Modelo | Parâmetros | Previsões | Segundos por previsão (min a max) | GFLOP/s efetivos da CPU |
|---|---|---|---|---|
| mini | 4,1 M | 15 | **13,4** (8,3 a 16,3) | 158 |
| small | 24,7 M | 15 | **53,2** (52,4 a 54,5) | 223 |
| base | 102,3 M | 15 | **131** (113 a 147) | 351 |

Uma previsão = um nome, uma origem, 20 amostras x 20 passos sem cache de chaves e valores.

Observação (n = 15, anedótica): o base produziu trajetórias muito dispersas em alguns nomes (VALE3 em 2021-06-30: desvio de 0,38 no log do primeiro passo, média de −0,70 em 20 pregões), com CRPS 10 vezes pior que o passeio aleatório e cobertura quase nula. O preditor vendido normaliza o contexto por média e desvio globais do nível de preço; com contexto em tendência, um erro de 1 desvio normalizado vale uma fração grande do preço. Isso é o comportamento do código de produção (o teste de equivalência o reproduz), não um bug do avaliador, e é uma hipótese para o K1 testar: se for o caso, o K1 mostrará CRPS e calibração ruins mesmo que o IC exista.

## 5. Projeção de GPU e custo (RTX 2000 Ada, 16 GB, US$ 0,25/h)

**Modelo de custo.** Kronos gera sem cache de chaves e valores: em cada um dos 20 passos reprocessa as 512 barras de cada amostra. FLOPs por previsão = S x passos x (2·P·L + 4·L²·d·camadas), com S = 20, L = 512: mini 2,1e12, small 1,2e13, base 4,6e13. O modelo de FLOPs acerta a CPU: mini e small deram 158 e 223 GFLOP/s efetivos, base 351 (a mesma ordem de grandeza nos três, com ruído de carga).

**O que é medido e o que é suposição.** Medidos: tempos de CPU e parâmetros. **Suposição, não medida:** o throughput sustentado da GPU. O cartão tem 12 TFLOPS em fp32 e cerca de 48 TFLOPS em bf16 denso (os 191,9 TFLOPS do datasheet são FP8 com esparsidade), potência de 70 W e banda de 224 GB/s. Assumi sustentado, em baixo, médio e alto: **fp32 3,0 / 5,0 / 7,5 TFLOPS; bf16 8 / 14 / 22 TFLOPS.** Isso equivale a 14 a 23 vezes a CPU medida em fp32 (no caso médio) e 40 a 60 vezes em bf16. A incerteza é de pelo menos um fator 2 em cada direção até medir numa GPU. O bf16 muda a numérica e vem desligado (`--amp bf16`); só deve ligar depois de uma checagem de calibração no começo da primeira execução (comparar IC e CRPS fp32 contra bf16 em um lote pequeno).

Horas de GPU e custo, soma dos três modelos, em baixo / médio / alto (a 20 amostras salvo indicação):

| Cenário | previsões por modelo | fp32 horas | fp32 US$ | bf16 horas | bf16 US$ |
|---|---|---|---|---|---|
| **Completo:** 131 origens x 100 nomes | 13.100 | 72,8 / 43,7 / 29,1 | 18,2 / 10,9 / 7,3 | 27,3 / 15,6 / 9,9 | 6,8 / 3,9 / 2,5 |
| 131 origens x 50 nomes | 6.550 | 36,4 / 21,9 / 14,6 | 9,1 / 5,5 / 3,6 | 13,7 / 7,8 / 5,0 | 3,4 / 1,9 / 1,2 |
| 131 x 50, 10 amostras | 6.550 | 18,2 / 10,9 / 7,3 | 4,6 / 2,7 / 1,8 | 6,8 / 3,9 / 2,5 | 1,7 / 1,0 / 0,6 |
| 66 origens x 50 nomes | 3.300 | 18,4 / 11,0 / 7,3 | 4,6 / 2,8 / 1,8 | 6,9 / 3,9 / 2,5 | 1,7 / 1,0 / 0,6 |
| **Piloto:** 24 origens x 50 nomes | 1.200 | 6,7 / 4,0 / 2,7 | 1,7 / 1,0 / 0,7 | 2,5 / 1,4 / 0,9 | 0,6 / 0,4 / 0,2 |

No caso médio do desenho completo em bf16, o base sozinho gasta 12,0 h, o small 3,1 h e o mini 0,6 h. O teto duro é de 5 h, ou US$ 1,25. **Só o piloto cabe no teto** (em bf16 em todos os casos; em fp32 apenas no caso médio e no alto). O desenho completo exigiria vários pods em sequência, cada um com o teto, ou um corte de escopo.

**Alavanca ainda não implementada.** Com cache de chaves e valores e contexto de 492 barras (de modo que a janela de 512 nunca role durante os 20 passos), o custo cairia perto de 15 vezes e o desenho completo passaria a caber em poucas horas. Exigiria reescrever o decode incremental (fora do código vendido) e provar equivalência de logits em CPU, sem custo. É o próximo passo gratuito que recomendo, se o piloto mostrar sinal.

**Recomendação de execução.** (1) Piloto: 24 origens x 50 nomes x 3 modelos, bf16 só se a checagem de calibração passar, senão fp32; teto de 5 h. Parar e declarar "sem sinal" se nenhuma variante tiver IC com |t| ≥ 2 no piloto. (2) Só então decidir entre o desenho completo em vários pods ou a versão com cache.

## 6. Acesso, entrega do snapshot e vigilância

**Método recomendado: job no boot + HTTP com token.** O pod clona o branch (repositório público), instala `requirements-pod.txt`, baixa o snapshot, confere o sha256 contra o manifesto commitado, roda as previsões e a análise, e serve os resultados em `8000/http` pelo proxy do Runpod. O estado vai em `/status` (`booting`, `downloading`, `running`, `analyzing`, `results_ready`, `failed`). O servidor só aceita GET e HEAD, só lê o token do cabeçalho `Authorization: Bearer` (nunca da URL), exige token de pelo menos 24 caracteres e serve apenas nomes autorizados dentro do diretório da execução. A chave do Runpod disponível aqui não executa comandos em pods (403), por isso o SSH não é necessário e exigiria cadastrar uma chave pública na conta, o que é uma mudança de conta que não fiz.

**Bloqueio: onde hospedar o snapshot.** O corpo do pedido de criação do pod aceita até 100 KB, e o snapshot tem 17,7 MB. O pod precisa baixar de uma URL. Opções que dependem de uma decisão do Leandro: (a) anexo de um release no GitHub, (b) arquivo no Drive com link, (c) dataset privado no Hugging Face. Não publiquei nada. O manifesto commitado fixa o sha256: um arquivo diferente é recusado.

**Vigilância de 5 h (`watchdog.py`).** A parada autoritativa roda fora do pod, num processo separado do job: a cada 30 s lista os pods; sai se o pod sumiu; ao chegar a 5 h desde a criação, termina o pod (até 10 tentativas); depois de `results_ready` ou `failed` aguarda 15 min para o download e termina. O cliente (`runpod_client.py`) levanta erro ao tentar parar, apagar ou criar pod chamado `ql-b1`, `ql-b2` ou `ql-b3`, só cria pods com prefixo `atom-kronos-k1-`, e `create_pod` exige um registro de aprovação (teto em US$ e em horas, aprovador, data e estimativa; recusa se a estimativa passa do teto) e só encerra pods que ele mesmo criou (`scripts/guard/budget.py`). Dentro do pod o job também para sozinho em `K1_MAX_HOURS` (padrão 4,5, no máximo 4,75), grava o que tem, e depois de 30 min de carência tenta encerrar o próprio pod (melhor esforço; o sinal de que o ambiente do Runpod injeta o id e uma chave de pod é uma suposição não verificada, por isso a vigilância externa é a que conta).

## 7. O que falta antes de ligar o pod

1. Aprovação do Leandro para ligar, com teto de gasto, e a escolha do cenário (piloto recomendado: `K1_MAX_ORIGINS=24`, `K1_TOP_N=50`).
2. Onde hospedar o snapshot (seção 6) e um token de serviço novo.
3. Confirmar no boot que a imagem entrega `torch 2.8` com CUDA (o job registra `torch`, `cuda` e a GPU em `/status`).
4. Escolher a GPU pelo catálogo (RTX 2000 Ada 16 GB, US$ 0,25/h) no momento da criação.
5. Opcional e gratuito: o decode com cache (seção 5).

O registro formal dos trials do K1 no `TrialRegistry` não foi feito (escreve em banco); a análise já conta 6 trials no DSR.
