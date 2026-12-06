# Report guard and spend gate

Research and paper only. `eligible_for_live_trading` stays `false`.

## Report number checker

1. A producer script writes a ledger (`evidence.jsonl`): one line per printed number, with `key`, full-precision
   `value`, `kind` (ic, t, hit, crps, coverage, sharpe, dsr, var, cvar, usd), `source` and, for Markdown tables, the
   `line`. `scripts/kronos_k1/analyze.py` does this for `RESULTS.md`; NaN and infinities are never written.
2. A report names its evidence in a header: `<!-- report-guard: sources=pilot/evidence.jsonl,pilot/billing.json -->`
   (`.json` sources are flattened; every finite number in them counts).
3. `python -m scripts.report_guard.check_report [docs/reports]` finds every IC, t-stat, hit rate, CRPS, coverage,
   Sharpe, DSR, VaR, CVaR and US$ amount in tables and prose, and fails unless a ledger entry of the same kind lies
   within half a unit of the last printed digit. Write a gap as `não encontrado`; never estimate it.
4. Reports from before the guard are listed in `legacy_unguarded.txt` and shown as UNCHECKED. A new report with metrics
   and no header fails.

Limits: matching is by kind and value, not by table cell, so a number can pass by matching a different cell of the same
kind. Integers outside US$ amounts are not checked (thresholds such as `|t| >= 2` are common).

## Budget and permission gate (`scripts/guard/budget.py`)

`StepBudget`, `TokenBudget` (counted from API usage fields) and `LoopBudget` bound an agent loop. `ApprovalRecord` and
`PermissionGate` gate a spend. `Runpod.create_pod` needs an approval JSON (`approver`, `approved_on`, `approved_cap_usd`,
`approved_hours`, `estimate_usd`, `estimate_hours`, optional `price_per_hour_usd`, `pod_name`, `max_pods`), refuses an
estimate above the cap, an approval older than 7 days, names outside `atom-kronos-k1-`, and a second pod under one
approval. `terminate`/`stop` only act on pods in the registry that `create_pod` wrote. `watchdog.py --approval` takes its
cap from the same record.
