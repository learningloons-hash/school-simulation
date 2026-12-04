# HANDOFF: Senna M5 — spend guard

**Branch:** `m5-spend-guard` (from `main` @ `a9bb4e2`)  
**Spec:** [`docs/research/M5_SPEND_GUARD_SPEC.md`](../research/M5_SPEND_GUARD_SPEC.md) (DRAFT v1; decisions D1–D11 locked 4 Dec 2026)  
**Tests:** independent branch `m5-tests` (builder does not edit tests)

## Delivered

- `study_label` + optional `spend_cap_sgd` / `spend_override_reason` on run and experiment requests
- Append-only spend ledger (`backend/src/senna_backend/spend/`, default path sibling of simulation SQLite)
- Gates Q0–Q6 + per-run meter on `llm_complete`; `EXPORT_VERSION` `"16"`
- Read-only `GET /spend/status`, `GET /spend/ledger`; Mark-only `scripts/spend_ledger.py`
- PR #22 nits N1–N4

## Builder interpretation (see closeout)

- Guard enforcement requires an **initialised ledger file** on disk. Without it, behaviour matches pre-M5 (tests and local dev without Roach ledger). Production Roach must run `spend_ledger.py init` + `set-fx` before paid labelled runs.

## Follow-up

- Architect review; merge after `m5-tests` green
- Mark: pin FX (`set-fx`), register study labels, never commit ledger file