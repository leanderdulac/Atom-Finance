<!-- report-guard: sources=evidence.jsonl -->

# Kronos K1 results (7 origins, 2015-08-31 to 2024-06-28)

Paper only. `eligible_for_live_trading` is false.

## all, h5

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | 0.082 | 0.97 | 0.474 | 0.0356 | -0.179 | 0.254 | 0.534 | n/a | n/a | n/a |
| small | 0.136 | 3.50 | 0.506 | 0.0525 | -0.737 | 0.326 | 0.546 | n/a | n/a | n/a |
| base | 0.160 | 1.51 | 0.445 | 0.1359 | -3.496 | 0.154 | 0.254 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0302 | 0.000 | 0.514 | 0.811 | n/a | n/a | n/a |
| mom | -0.086 | -0.77 | 0.563 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | -0.096 | -0.89 | 0.572 | 0.0303 | -0.001 | 0.537 | 0.817 | n/a | n/a | n/a |

## all, h20

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | -0.066 | -0.75 | 0.460 | 0.1187 | -1.138 | 0.154 | 0.300 | n/a | n/a | n/a |
| small | 0.072 | 0.90 | 0.514 | 0.1346 | -1.425 | 0.246 | 0.434 | n/a | n/a | n/a |
| base | -0.033 | -0.45 | 0.463 | 0.2261 | -3.074 | 0.100 | 0.171 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0555 | 0.000 | 0.606 | 0.871 | n/a | n/a | n/a |
| mom | 0.067 | 1.45 | 0.549 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | 0.042 | 0.92 | 0.546 | 0.0571 | -0.029 | 0.583 | 0.863 | n/a | n/a | n/a |

## post_cutoff, h5

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| small | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| base | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| mom | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |

## post_cutoff, h20

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| small | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| base | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| mom | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |

Caveats:
- Kronos pretraining data may include B3 history; pre-cutoff origins are not clean out-of-sample.
- Sharpe uses one observation per monthly origin (12 per year); horizon-5 windows cover about a quarter of each month.
- Portfolio returns winsorised 1/99 per origin; no dividend adjustment; gross unless stated.
- paper only; eligible_for_live_trading stays false
