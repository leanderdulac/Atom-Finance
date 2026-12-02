# Bandas empíricas condicionais a regime — resultado negativo (2026-11-22)

Pesquisa apenas. `eligible_for_live_trading` é **false**. N = 1 variante testada; sem busca, sem resgate.

## Pergunta

As bandas empíricas de `calibration-emp-20261122.md` usam todo o histórico passado.
Condicionar cada banda só aos blocos passados **do mesmo estado de vol** aperta as
bandas sem perder cobertura?

## Método (tudo causal, só fixtures)

- Estado(t) = vol realizada de 60d vs sua mediana expanding (mín. 126 obs): `calm` / `stressed`. Split na mediana fixado a priori. Proxy de realized-vol — **não** é o classificador ATOM (que precisa de VIX/FRED, indisponíveis offline).
- Banda em t = quantis dos blocos-h passados não sobrepostos cujo próprio estado inicial coincide (mín. 10 por estado; senão o bloco é pulado).
- Mesmas 4 células do relatório empírico (PETR4/ETHUSDT × 5/21d, nível 90%).

## Resultado

| Ativo | h | gaussiana | empírica (n) | reg-emp (n) |
|---|---|---|---|---|
| PETR4 | 5 | 85,65% | 91,14% (237) | 87,68% (203) |
| PETR4 | 21 | 83,93% | 87,50% (48) | 87,50% (32) |
| ETHUSDT | 5 | 89,63% | 93,08% (347) | 91,69% (313) |
| ETHUSDT | 21 | 84,15% | 91,89% (74) | **77,59% (58)** |

Larguras médias (reg-emp vs empírica): 0,1413/0,1572 · 0,2532/0,3393 · 0,2651/0,2822 · 0,4804/0,6254.

## Leitura honesta

- O condicionamento PIORA ou empata em todas as células; em ETH h21 colapsa para 77,6%. As bandas mais estreitas aqui são excesso de confiança, não precisão.
- Mecanismo provável: o split parte as amostras ao meio (~30 blocos por estado em h=21) e o estado mediano é ruidoso — o ruído de estimação come mais do que a homogeneidade entrega.
- Nenhum motor de regime foi shipado. A empírica de histórico cheio continua valendo. Candidato restante: janelas móveis (a tentativa ingênua w252 já falhou em sondagem: 82–90%).

Reprodução (lento, O(n²), determinístico): `python backend/research_regime_empirical.py` — fixtures de `tests/fixtures/pairs_real`, sem rede.
