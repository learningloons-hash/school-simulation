# M5 spend guard — builder closeout

## Branch / PR

- Branch: `m5-spend-guard`
- PR: https://github.com/learningloons-hash/school-simulation/pull/_(pending)_
- Head SHA: `05dd627`

## Files

**Added:** `backend/src/senna_backend/spend/{errors,ledger,guard,meter,run_hooks,__init__}.py`, `backend/src/senna_backend/api/spend.py`, `scripts/spend_ledger.py`, `docs/research/M5_SPEND_GUARD_SPEC.md`, `docs/handoffs/HANDOFF_SENNA_M5.md`

**Changed:** `api/simulations.py`, `api/experiments.py`, `llm/router.py`, `llm/single_author_prompt.py`, `simulation/{orchestrator,single_author,importance_scoring,reflection,preflight,economics}.py`, `db/{schema,repo}.py`, `export_bundle.py`, `main.py`, `scripts/run_single_author_baseline.py`, `.gitignore`, `docs/iterations/senna-m-baseline-closeout.md`, `CLAUDE.md`

Public names match spec §4.

## Suite (Linux VM, `uv run --extra dev pytest -q`)

| | failed | passed |
|---|---:|---:|
| `main` @ `a9bb4e2` | 15 | 810 |
| `m5-spend-guard` | 25 | 800 |

**Extra failures vs main (10):** export-version pins after `EXPORT_VERSION` `"16"` — `test_iteration29::test_export_json_run_has_economics_and_export_version`, `test_iteration28::test_export_json_includes_convergence_fields`, `test_m_baseline_surface::test_F4_*`, `test_senna_iter40_likert::test_export_version_bumped_for_likert`, `test_senna_iter45_memory_context::test_export_version_bumped`, `test_senna_iter47_*`, `test_senna_iter49_*`, `test_senna_iter50_*`, `test_senna_iter51_*`.

The original **15** failing node ids are unchanged.

## N1–N4

- **N1:** `SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK` + output/system fragments in `validate_frozen_single_author_material`.
- **N2:** `preflight_cost_for_request_async` + thread-safe sync wrapper.
- **N3:** `LLMCompletion.wire_max_tokens`; single-author `max_tokens` from completion wire value.
- **N4:** M-BASELINE closeout head SHA → `a9bb4e2`; 9×15 preflight table unchanged at this commit.

## Spec interpretation

1. **Ledger absent:** No gate, meter, or `config_snapshot.spend` until `spend_ledger.sqlite` exists (initialised). Enforces full Q0–Q6 once ledger is present. Documented for dev/test; Roach must ship an initialised ledger before paid rehearsal.
2. **§7.3:** On `SpendGuardHalt`, retain current-round rows (no single-author rollback); reservation released; `hard_stopped` on snapshot.
3. **Reserve = hard stop** at `estimate × (1 + margin)` (spec interpretation, not deviation).

## Safety

No paid API calls, no secrets read/committed, no live FX, no deploy/merge by builder.