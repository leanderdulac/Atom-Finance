# QAOA na IBM Quantum e no Aer

Pesquisa. Papel apenas. `eligible_for_live_trading` permanece `false`. Nenhum caminho envia ordem.

O problema é o da fase 1: um qubit por nome estimável, K em {15…20}, λ em {0,5, 1, 2, 5}, p em {1, 2}. O objetivo é o mesmo de `milp_exact` e `sa`. O Ansatz é QAOA com misturador X. A restrição de cardinalidade entra como penalidade maior que a variação do polinômio, e o decodificador fica só com amostras de peso K; se não houver, repara com trocas gulosas e marca `repaired`.

Os ângulos não são otimizados na QPU. Com `aer_transfer` (padrão), COBYLA minimiza a expectativa exata num statevector: a instância inteira quando ela tem no máximo `--full-optimize-qubits` (padrão 12), senão um proxy dos nomes de maior |μ|, com K' na mesma densidade, e os ângulos são transferidos. `fixed` usa um cronograma fixo e não chama o statevector. O hardware recebe um Batch com um circuito por data e por p. `--max-hardware-evals` acima de 1 troca o Batch por uma Session e faz no máximo esse número de avaliações, todas dentro do mesmo orçamento.

`qaoa_aer` publica a amostra do Qiskit Aer. Acima de 28 qubits ele recusa. Os testes usam esse caminho e um backend genérico no lugar da IBM.

## Estimativa de segundos de QPU

Antes de qualquer `SamplerV2.run`:

```text
t_shot = t_circuit + t_rep
t_circuit = QuantumCircuit.estimate_duration(backend.target)
t_rep = default_rep_delay do backend, em segundos
        (se o backend não publicar, 250 µs, o padrão documentado dos Heron)
qpu_seconds_por_circuito = shots * t_shot
qpu_seconds_por_job = soma dos circuitos do job
qpu_seconds_total = qpu_seconds_por_job * max_hardware_evals
```

`shots` é o argumento de `SamplerV2.run`. O twirling reparte esses shots (`num_randomizations=auto`); não os multiplica. O desacoplamento dinâmico XY4 ocupa tempo ocioso que já está em `t_circuit` e não é somado de novo. O orçamento padrão é 300 s. A corrida real recusa o envio quando o total passa do orçamento. `--dry-run` transpila, imprime a estimativa e não chama `SamplerV2.run`.

`SamplerV2.run(dry_run=True)` da Runtime cria um job no servidor para preencher `usage_estimation["quantum_seconds"]`. Este runner não usa isso.

O canal é `ibm_quantum_platform`. O token vem de `IBM_QUANTUM_TOKEN` ou de um arquivo em `IBM_QUANTUM_TOKEN_FILE`. A instância vem de `IBM_QUANTUM_INSTANCE`. O token não entra no relatório nem no log.

## Aer, sem credencial

O exemplo versionado tem 24 nomes. Não é resultado de mercado. `docs/reports/qaoa-b3/quantum-pilot.json` e `quantum-selections.parquet` são a saída do comando abaixo nesse exemplo: veredito inconclusivo, `market_sample` falso, `eligible_for_live_trading` falso. Com duas datas o portão não registra a especificação, porque a série líquida tem menos de três retornos.

```bash
python scripts/run_qaoa_b3_quantum.py \
  --snapshots docs/reports/qaoa-b3/fixtures \
  --solver qaoa_aer \
  --k 15 \
  --lambda 1 \
  --p 1 \
  --n-dates 2 \
  --shots 1024 \
  --json docs/reports/qaoa-b3/quantum-pilot.json \
  --selections docs/reports/qaoa-b3/quantum-selections.parquet
```

## Dry-run na IBM

```bash
export IBM_QUANTUM_TOKEN=...
# ou: export IBM_QUANTUM_TOKEN_FILE=/caminho/do/token
export IBM_QUANTUM_INSTANCE='<crn ou hub/group/project>'

python scripts/run_qaoa_b3_quantum.py \
  --snapshots docs/reports/qaoa-b3/snapshots \
  --solver qaoa_ibm \
  --backend ibm_fez \
  --k 15 \
  --lambda 1 \
  --p 1 \
  --n-dates 3 \
  --shots 4096 \
  --budget-seconds 300 \
  --dry-run \
  --json docs/reports/qaoa-b3/ibm-dry-run.json
```

`ibm_kingston` é o outro Heron de 156 qubits aceito no mesmo comando (`--backend ibm_kingston`). Para incluir p=2 no mesmo orçamento, repita `--p 2` ou use `--p 1,2`.

## Corrida real

O mesmo comando, sem `--dry-run`. Se a estimativa passar de `--budget-seconds`, o processo sai com código 2, grava o JSON da estimativa e não envia o job. O relatório compara objetivo, sobreposição de nomes e factibilidade de K com `milp_exact` e `sa` nas mesmas instâncias. Quando o holdout tem pelo menos três retornos líquidos, o portão de DSR usa o N da fase 1 (esta família, os 32 net-nets rejeitados, os 55 de peso igual, e fatores só se um registry os tiver). O veredito do piloto permanece inconclusivo: a regra travada continua a do walk-forward de 36 meses. `eligible_for_live_trading` continua `false`.
