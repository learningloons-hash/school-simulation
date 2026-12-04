# M5: spend guard (study_label, spend ledger, hard gates) (DRAFT v1)

**Repo:** [learningloons-hash/school-simulation](https://github.com/learningloons-hash/school-simulation)  
**Branch:** `m5-spend-guard` from `main` @ `a9bb4e2`  
**Status:** DRAFT v1; decisions **D1–D11 locked by Mark, 4 Dec 2026** (recommendations in §12 of the architect brief).  
**Tests:** branch `m5-tests` (independent tester).

> Canonical long-form spec text was authored in the M5 builder brief appendix (same as DRAFT v1). This committed file tracks the locked contract and builder implementation; expand from the brief if any section drifts.

## Goal

Study-labelled paid runs only; append-only ledger; pre-run gates; per-run meter with hard stop at `llm_complete`; export v16.

## Public contract (§4)

See implemented names in `backend/src/senna_backend/spend/` and `SimulationRunRequest` / `ExperimentCreateRequest` fields: `study_label`, `spend_cap_sgd`, `spend_override_reason`; exceptions `SpendGuardRefused`, `SpendGuardHalt`; HTTP 409 body; reason codes; env vars `SENNA_SPEND_LEDGER_PATH`, `SENNA_STUDY_LABEL`, `SENNA_SPEND_ADHOC_LABEL`, `SENNA_SPEND_OVERRIDE_ENABLED`; `EXPORT_VERSION = "16"`; `LLMCompletion.wire_max_tokens`; `preflight_cost_for_request_async`.

## Decisions (locked)

| ID | Value |
|----|--------|
| D2 | S$1,400 effective cap; S$2,100 absolute |
| D3 | `run_overrun_margin` default 1.00 |
| D3a | Per-run reserve / hard stop = **max**(estimate × (1 + margin), estimate + one worst-case call); worst-case call uses max output tokens at the costliest call site and conservative input bound (§7.2); applies to single-run and batch gating |
| D4 | Override env-gated; bypasses Q5, Q6, margin stop only |
| D6 | Ad-hoc paid without run → `SENNA_SPEND_ADHOC_LABEL` |
| D7 | Only `anthropic_sonnet_5_5` price row `verified` |
| D8 | Export version `"16"` |
| D1 | FX not built-in; NULL until `set-fx` |
| D10 | Separate SQLite ledger outside git |

## Gates (summary)

Q0 ledger + FX; Q1 label; Q2 verified prices + estimate; Q3 effective cap; Q4 absolute ceiling; Q5 per-request cap (batch sum for multi-child); Q6 label cap. Reserve per **D3a** (micro-USD, rounded up). Batch gate before experiment row. Paid runs **fail closed** when the ledger is missing or not initialised (`ledger_unavailable`).