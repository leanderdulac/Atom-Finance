# QAOA B3 em hardware IBM — primeira rodada (ibm_fez)

Pesquisa. Papel apenas. `eligible_for_live_trading` permanece `false`. Nenhuma ordem.

## O que rodou

| item | valor |
|---|---|
| backend | `ibm_fez` (Heron, 156 qubits), canal `ibm_quantum_platform` |
| job | `dc6fhkdhdvas73bscjhg` (Batch, um circuito por data) |
| especificação | K = 15, λ = 1, p = 1, 4096 shots, ângulos `aer_transfer` (proxy de 12 qubits), twirling + XY4 |
| datas | 2012-06-29, 2012-09-28, 2012-12-28 (as três primeiras do painel) |
| painéis | amostra real v2 (`qaoa-b3-snapshot-1`, regra de eventos `b3-corporate-actions-v2` do PR #70, commit `122a463`); não são as fixtures |
| circuitos transpilados | 28 / 27 / 28 qubits; profundidade 1075 / 773 / 1073; portas de 2 qubits 1380 / 1224 / 1380; profundidade 2q 365 / 252 / 365 |
| QPU estimada antes do envio | 3,48 s (orçamento 120 s) |
| QPU cobrada pela IBM | **6 s** (0,093 RU); execução de circuitos 3,69 s; `usage_estimation` do servidor 9,2 s |
| fila / execução | criado 01:17, começou 01:22, terminou 01:30 (BRT) |
| cota da instância depois | 263 s consumidos, 21.337 s restantes de 21.600 (período anual até 19/02/2027) |

A estimativa local ficou abaixo do cobrado (3,48 s contra 6 s). Para orçar as próximas rodadas, use um fator de segurança de pelo menos 3× sobre a estimativa.

## Resultado por data

Objetivo = o mesmo de `milp_exact` e `sa` (maior é melhor). Razão de aproximação (AR) = (obj − média de K-subconjuntos uniformes) / (MILP − média); 1 = ótimo, 0 = sorteio.

| data | N | QAOA obj | MILP obj | SA obj | AR melhor amostra | AR média das amostras viáveis | AR SA | sobreposição c/ MILP | c/ SA | K viável | frac. viável hw | frac. viável uniforme |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| 2012-06-29 | 28 | −0,0099 | 0,0030 | −0,0006 | 0,871 | 0,002 | 0,964 | 13/15 | 12/15 | sim, sem reparo | 13,8% | 13,9% |
| 2012-09-28 | 27 | 0,0247 | 0,0350 | 0,0299 | 0,850 | 0,017 | 0,926 | 12/15 | 12/15 | sim, sem reparo | 12,7% | 13,0% |
| 2012-12-28 | 28 | 0,0509 | 0,0807 | 0,0764 | 0,706 | 0,006 | 0,957 | 10/15 | 11/15 | sim, sem reparo | 13,5% | 13,9% |

Controle de ruído (`ibm-run-analysis.json`): para cada data, 2000 sorteios do melhor entre o mesmo número de K-subconjuntos uniformes que o hardware entregou (≈520–570). A melhor amostra do hardware fica no percentil 99 / 95 / 30 desse controle (Fisher combinado p ≈ 0,015, três datas, sem correção).

## Leitura

- **A distribuição medida é praticamente uniforme.** A fração de shots com peso K bate com C(N,K)/2^N; o peso de Hamming médio é ≈ N/2; a probabilidade marginal de cada nome fica entre 0,47 e 0,55 e não separa os nomes do MILP dos demais (Mann-Whitney p = 0,77 / 0,39 / 0,68). A AR média das amostras viáveis é 0,002–0,017, nível de sorteio.
- Com profundidade 2q de 250–365 em 27–28 qubits, o circuito passa muito do tempo de coerência. O sinal do QAOA p=1 não sobrevive.
- A seleção publicada é a melhor de ≈550 strings viáveis quase aleatórias. Ela fica um pouco acima do controle em duas datas (evidência fraca), mas abaixo do SA e do MILP nas três.
- **Gate:** `inconclusivo`. DSR diagnóstico 0,017 com N = 88 trials, PSR 0,646, SR* 4,31, 3 observações trimestrais, MinTRL infinito. Não aprova, e o piloto não é a regra travada da fase 1.

**Veredito:** o hardware não acrescenta nada aos solvers clássicos nesta configuração. O MILP exato continua sendo a referência. Antes de gastar mais cota, a pergunta útil é se um circuito raso (menos qubits por instância, por exemplo os 12–16 nomes fixados por pré-filtro, ou p=1 com roteamento nativo ao heavy-hex) sai do nível de ruído. Uma grade de datas com este circuito só repetiria o ruído.

## Reproduzir

```text
export IBM_QUANTUM_TOKEN_FILE=<arquivo com o token>
export IBM_QUANTUM_INSTANCE='<crn>'
python scripts/run_qaoa_b3_quantum.py --snapshots docs/reports/qaoa-b3/snapshots \
  --solver qaoa_ibm --backend ibm_fez --k 15 --lambda 1 --p 1 --n-dates 3 --shots 4096 \
  --budget-seconds 120 --json docs/reports/qaoa-b3/ibm-run.json \
  --selections docs/reports/qaoa-b3/ibm-selections.parquet
python scripts/analyze_qaoa_b3_ibm_job.py --run-json docs/reports/qaoa-b3/ibm-run.json \
  --snapshots docs/reports/qaoa-b3/snapshots --out docs/reports/qaoa-b3/ibm-run-analysis.json
```

A análise só lê o resultado de um job já terminado e não consome QPU.

## Correção incluída

`qiskit-ibm-runtime` 0.52 aponta o `SamplerV2` de nível superior para o sampler do lado do cliente (executor), que recusa o `options.SamplerOptions` montado pelo runner (`TypeError` antes de qualquer envio). O caminho de hardware agora usa `qiskit_ibm_runtime.server_side.SamplerV2`, que mantém twirling e XY4 no servidor. O runner também grava os ids de job em `ibm_job_ids`.

Arquivos: `ibm-dry-run.json`, `ibm-run.json`, `ibm-selections.parquet`, `ibm-run-analysis.json`.
