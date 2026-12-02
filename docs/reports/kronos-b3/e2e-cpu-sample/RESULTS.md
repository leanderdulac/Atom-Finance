# Kronos K1 results (3 origins, 2021-05-31 to 2024-06-28)

Paper only. `eligible_for_live_trading` is false.

## all, h5

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | -0.067 | -0.14 | 0.400 | 0.0278 | -0.071 | 0.267 | 0.467 | n/a | n/a | n/a |
| small | 0.200 | 0.46 | 0.467 | 0.0370 | -0.425 | 0.333 | 0.667 | n/a | n/a | n/a |
| base | 0.333 | 0.71 | 0.600 | 0.2626 | -9.110 | 0.067 | 0.200 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0260 | 0.000 | 0.533 | 0.867 | n/a | n/a | n/a |
| mom | -0.200 | -0.42 | 0.467 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | -0.233 | -0.53 | 0.467 | 0.0265 | -0.019 | 0.400 | 0.800 | n/a | n/a | n/a |

## all, h20

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | -0.100 | -0.43 | 0.400 | 0.0705 | -1.226 | 0.333 | 0.467 | n/a | n/a | n/a |
| small | 0.333 | 0.78 | 0.667 | 0.1558 | -3.921 | 0.533 | 0.600 | n/a | n/a | n/a |
| base | 0.100 | 0.38 | 0.400 | 0.3256 | -9.283 | 0.000 | 0.000 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0317 | 0.000 | 0.867 | 1.000 | n/a | n/a | n/a |
| mom | 0.033 | 0.10 | 0.600 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | 0.000 | 0.00 | 0.600 | 0.0355 | -0.121 | 0.667 | 1.000 | n/a | n/a | n/a |

## post_cutoff, h5

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | n/a | n/a | 0.500 | 0.0211 | -0.132 | 0.400 | 0.500 | n/a | n/a | n/a |
| small | n/a | n/a | 0.500 | 0.0250 | -0.343 | 0.400 | 0.800 | n/a | n/a | n/a |
| base | n/a | n/a | 0.700 | 0.2088 | -10.203 | 0.100 | 0.300 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0186 | 0.000 | 0.700 | 0.900 | n/a | n/a | n/a |
| mom | n/a | n/a | 0.400 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | n/a | n/a | 0.400 | 0.0182 | 0.024 | 0.600 | 0.900 | n/a | n/a | n/a |

## post_cutoff, h20

| forecaster | IC | t | hit | CRPS | skill vs rw | cov50 | cov80 | SR gross | DSR | SR net |
|---|---|---|---|---|---|---|---|---|---|---|
| mini | n/a | n/a | 0.300 | 0.0734 | -1.331 | 0.300 | 0.400 | n/a | n/a | n/a |
| small | n/a | n/a | 0.600 | 0.1140 | -2.620 | 0.600 | 0.700 | n/a | n/a | n/a |
| base | n/a | n/a | 0.300 | 0.2642 | -7.391 | 0.000 | 0.000 | n/a | n/a | n/a |
| rw | n/a | n/a | n/a | 0.0315 | 0.000 | 0.800 | 1.000 | n/a | n/a | n/a |
| mom | n/a | n/a | 0.700 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| hist_mean | n/a | n/a | 0.700 | 0.0304 | 0.034 | 0.700 | 1.000 | n/a | n/a | n/a |

Caveats:
- Kronos pretraining data may include B3 history; pre-cutoff origins are not clean out-of-sample.
- Sharpe uses one observation per monthly origin (12 per year); horizon-5 windows cover about a quarter of each month.
- Portfolio returns winsorised 1/99 per origin; no dividend adjustment; gross unless stated.
- paper only; eligible_for_live_trading stays false
