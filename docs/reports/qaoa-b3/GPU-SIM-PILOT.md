# QAOA B3: simulação clássica em GPU, piloto A + A′ (PARCIAL)

Pesquisa. Papel apenas. `eligible_for_live_trading` permanece `false`. Nenhuma ordem.

**Status: parcial.** Rodada interrompida por controle de custo: 5 de 6 datas; 2022-03-31 só até p=3; 2025-06-30 não rodou.

## O que rodou

| item | valor |
|---|---|
| hardware | 1× NVIDIA A100-SXM4-80GB, Runpod Secure Cloud (US$ 2,19/h) |
| simulador | `backend/app/models/qaoa_b3_gpusim.py`: custo diagonal, estado complex64, vetor de custo float32, reduções float64, mixer RX em blocos (4 passagens por camada a 32 qubits) |
| validação | GPU vs referência NumPy a 20/22/24 qubits: fidelidade 1 − O(1e−6), erro relativo de ⟨C⟩ ≤ 1,2e−8 (`gpu-sim-validate.json`); NumPy vs Qiskit Statevector a 12/16 qubits (`gpu-sim-validate-cpu.json`, testes em `backend/tests/test_qaoa_b3_gpusim.py`) |
| tempo por avaliação (n=32) | p=1 0,25 s … p=5 1,15 s |
| especificação | K = 15, λ = 1, p = 1..5, warm start INTERP, orçamento "full" (200/750/1000/1000/1000 avaliações) com COBYLA; p=1 = grade 8×12 + COBYLA |
| datas A′ | 2012-06-29, 2012-09-28, 2012-12-28 (27–28 qubits, as mesmas do ibm_fez) |
| datas A | 2018-12-28, 2022-03-31, 2025-06-30: universos de 38/57/51 nomes cortados para 32 pela nota individual; o ótimo do MILP no universo completo sobreviveu ao corte nas três; datas escolhidas entre as que o ranking guloso não resolve |
| amostragem | 4096 amostras exatas do estado final por (data, p) |
| tempo de pod | ≈ 1,5 h (criado 02:51, encerrado 04:22 BRT) |

## Resultado

AR ⟨C⟩ = (E₊ − ⟨H⟩)/(E₊ − E_ótimo), de |+⟩ (0) ao estado fundamental (1). As demais AR usam (obj − média de K-subconjuntos uniformes)/(MILP − média), a mesma definição do relatório IBM. "Controle" = média do melhor entre o mesmo número de K-subconjuntos uniformes (2000 repetições). "ideal@ibm_angles" = estado sem ruído nos ângulos que foram ao ibm_fez.

| data | n | p | AR ⟨C⟩ | AR esperado viável | massa viável (unif.) | P(ótimo)/uniforme viável | AR melhor amostra (controle) | Δ vs MILP | Δ vs SA |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 2012-06-29 | 28 | ideal@ibm_angles | -0.000 | 0.0000 | 0.137 (0.139) | 0.14 | 0.783 (0.705) | -0.0218 | -0.0181 |
| 2012-06-29 | 28 | p1 | 0.498 | -0.0002 | 0.094 (0.139) | 0.09 | 0.730 (0.676) | -0.0271 | -0.0234 |
| 2012-06-29 | 28 | p2 | 0.886 | 0.0003 | 0.468 (0.139) | 0.47 | 0.754 (0.764) | -0.0247 | -0.0210 |
| 2012-06-29 | 28 | p3 | 0.908 | 0.0003 | 0.523 (0.139) | 0.53 | 0.925 (0.768) | -0.0075 | -0.0039 |
| 2012-06-29 | 28 | p4 | 0.908 | 0.0003 | 0.523 (0.139) | 0.53 | 0.826 (0.769) | -0.0175 | -0.0138 |
| 2012-06-29 | 28 | p5 | 0.906 | 0.0002 | 0.505 (0.139) | 0.51 | 0.733 (0.766) | -0.0267 | -0.0231 |
| 2012-09-28 | 27 | ideal@ibm_angles | 0.180 | -0.0001 | 0.028 (0.130) | 0.03 | 0.589 (0.630) | -0.0283 | -0.0232 |
| 2012-09-28 | 27 | p1 | 0.215 | -0.0001 | 0.085 (0.130) | 0.08 | 0.697 (0.701) | -0.0209 | -0.0158 |
| 2012-09-28 | 27 | p2 | 0.894 | 0.0002 | 0.449 (0.130) | 0.45 | 0.765 (0.791) | -0.0162 | -0.0111 |
| 2012-09-28 | 27 | p3 | 0.929 | -0.0003 | 0.557 (0.130) | 0.55 | 0.800 (0.801) | -0.0138 | -0.0086 |
| 2012-09-28 | 27 | p4 | 0.931 | -0.0004 | 0.572 (0.130) | 0.57 | 0.832 (0.800) | -0.0116 | -0.0064 |
| 2012-09-28 | 27 | p5 | 0.934 | -0.0006 | 0.581 (0.130) | 0.58 | 0.753 (0.801) | -0.0170 | -0.0119 |
| 2012-12-28 | 28 | ideal@ibm_angles | -5.413 | -0.0002 | 0.109 (0.139) | 0.11 | 0.686 (0.729) | -0.0318 | -0.0275 |
| 2012-12-28 | 28 | p1 | 0.497 | -0.0003 | 0.092 (0.139) | 0.09 | 0.750 (0.724) | -0.0253 | -0.0210 |
| 2012-12-28 | 28 | p2 | 0.885 | 0.0004 | 0.468 (0.139) | 0.47 | 0.792 (0.795) | -0.0211 | -0.0168 |
| 2012-12-28 | 28 | p3 | 0.910 | 0.0004 | 0.531 (0.139) | 0.53 | 0.775 (0.799) | -0.0227 | -0.0184 |
| 2012-12-28 | 28 | p4 | 0.910 | 0.0004 | 0.528 (0.139) | 0.53 | 0.780 (0.800) | -0.0223 | -0.0180 |
| 2012-12-28 | 28 | p5 | 0.907 | 0.0003 | 0.506 (0.139) | 0.51 | 0.868 (0.798) | -0.0133 | -0.0090 |
| 2018-12-28 | 32 | p1 | 0.541 | -0.0001 | 0.089 (0.132) | 0.09 | 0.605 (0.620) | -0.0334 | -0.0134 |
| 2018-12-28 | 32 | p2 | 0.895 | 0.0002 | 0.459 (0.132) | 0.46 | 0.730 (0.707) | -0.0228 | -0.0028 |
| 2018-12-28 | 32 | p3 | 0.918 | 0.0002 | 0.522 (0.132) | 0.52 | 0.691 (0.712) | -0.0261 | -0.0061 |
| 2018-12-28 | 32 | p4 | 0.915 | 0.0002 | 0.509 (0.132) | 0.51 | 0.735 (0.711) | -0.0224 | -0.0024 |
| 2018-12-28 | 32 | p5 | 0.907 | 0.0002 | 0.480 (0.132) | 0.48 | 0.653 (0.709) | -0.0293 | -0.0094 |
| 2022-03-31 | 32 | p1 | 0.541 | -0.0001 | 0.088 (0.132) | 0.09 | 0.661 (0.596) | -0.0250 | -0.0093 |
| 2022-03-31 | 32 | p2 | 0.897 | 0.0001 | 0.460 (0.132) | 0.46 | 0.777 (0.679) | -0.0165 | -0.0007 |
| 2022-03-31 | 32 | p3 | 0.917 | 0.0002 | 0.514 (0.132) | 0.52 | 0.611 (0.687) | -0.0287 | -0.0129 |

Nenhuma das 4096 amostras atingiu o ótimo do MILP em nenhuma (data, p). P(ótimo) ficou entre 1e−9 e 3e−8.

Referência ibm_fez p=1 (melhor amostra, AR): 0,871 / 0,850 / 0,706. AR média das viáveis no hardware: 0,002–0,017.

## Leitura

- **Mais profundidade aprende só a restrição.** De p=1 para p=3–5, a massa em K = 15 sobe de ~0,09 para ~0,5 (uniforme: 0,13–0,14) e AR ⟨C⟩ vai a 0,91–0,93. Dentro do subespaço viável, porém, o estado continua uniforme: AR esperado viável ≈ 0 (|·| < 0,001) e P(ótimo)/uniforme viável é igual à massa viável. A diferença de objetivo entre carteiras é pequena perante a penalidade no Hamiltoniano normalizado, e ângulos que impõem K não resolvem o objetivo.
- **p=3→5 não melhora.** A energia fica estável ou piora levemente com p (o INTERP parte de um ponto pior que o ótimo anterior e o COBYLA esgota as 1000 avaliações na maioria dos estágios).
- **A "melhor amostra" é busca aleatória.** O best-of-4096 acompanha o controle uniforme com o mesmo número de viáveis (percentis de 0,06 a 0,99 sem padrão). Fica abaixo do SA e do MILP em todas as datas.
- **Sobre o ibm_fez:** nos ângulos enviados (β ≈ π/2, ou seja, um RX(π) que só troca bits), até o simulador sem ruído dá uma distribuição praticamente uniforme em 2012-06-29. O resultado "ruído" do hardware não se deve só ao ruído. A configuração p=1 já não teria sinal mesmo num dispositivo ideal.

**Veredito:** com esta formulação (penalidade quadrática + mixer X), QAOA p=3–5 sem ruído a 27–32 qubits não supera busca aleatória dentro do espaço viável, e os solvers clássicos seguem ganhando. Rodar a grade completa com este ansatz não tem valor. Se houver uma próxima etapa, ela deve trocar o ansatz: mixer XY que preserva o peso de Hamming, partindo de um estado de Dicke com K = 15, para que todo o estado fique no espaço viável e γ possa resolver o objetivo. Antes disso, convém testar barato em ≤ 20 qubits em CPU.

## Arquivos

`gpu-sim-pilot.json` (saída bruta, parcial), `gpu-sim-summary.json` (tabela + controle), `gpu-sim-bundle.json` (instâncias), `gpu-sim-validate.json`, `gpu-sim-validate-cpu.json`. Scripts: `scripts/prepare_qaoa_b3_gpusim.py`, `scripts/run_qaoa_b3_gpusim.py`, `scripts/summarize_qaoa_b3_gpusim.py`.
