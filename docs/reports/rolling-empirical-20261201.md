# Round 41 — rolling-window empirical bands (negative, not shipped)

Pre-registered a priori: N = 2 variants (last 20 / last 40 h-blocks), no search.
Fixtures only, 90% nominal, min_blocks=10. Reproduce: `python backend/research_rolling_empirical.py`.

| cell | full-history | w20 | w40 |
|---|---|---|---|
| PETR4 h5 | 0.9114 (w 0.157) | 0.8270 (w 0.124) | 0.8439 (w 0.136) |
| PETR4 h21 | 0.8750 (w 0.339) | 0.8125 (w 0.301) | 0.8542 (w 0.337) |
| ETH h5 | 0.9308 (w 0.282) | 0.8415 (w 0.205) | 0.8559 (w 0.230) |
| ETH h21 | 0.9189 (w 0.625) | 0.7568 (w 0.485) | 0.8243 (w 0.564) |

Rolling windows are worse in 4/4 cells: shorter history narrows the bands faster
than it adapts to regime. Full-history empirical stands. Not shipped.
