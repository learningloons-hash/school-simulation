# M-SAMPLING builder closeout

- **Branch:** `cursor/m-sampling-2f83` (builder brief name `m-sampling`)
- **PR:** https://github.com/learningloons-hash/school-simulation/pull/26
- **Base:** `main` @ `afb91d7` (fast-forwarded at start; no rebase)
- **Head SHA:** `ddb998382f938a6403f388b156efc76fb2f4ce84`

## Files

**Add:** `simulation/inclusion_sampling.py`, `simulation/run_roster.py`, `study_matrix.py`, `scripts/run_study_matrix.py`, `docs/research/M_SAMPLING_SPEC.md`, `docs/handoffs/HANDOFF_SENNA_M_SAMPLING.md`, `docs/examples/m_sampling_*`, `scenarios/data/m_sampling_demo.yaml`  
**Change:** `api/simulations.py`, `api/experiments.py`, `sampling_strategy.py`, `orchestrator.py`, `prompt_templates.py`, `scenarios/registry.py`, `export_bundle.py` (`EXPORT_VERSION` 17), `config.py`, `CLAUDE.md`, `.gitignore`

## Agent ids

Included agents **keep full-roster ids** (`persona_id_{original_slot:03d}`) via `roster_slot_indices`; no re-indexing.

## Dry-run demo

`docs/examples/m_sampling_matrix_demo.yaml`, FX 1.28, 8 runs (demo subset):

- total_usd≈32.3840, total_sgd≈41.4515
- matrix_reserve_usd≈64.7680, matrix_reserve_sgd≈82.9030
- `spend_guard_dry_run_verdict=refused` without `--study-label` (expected for paid pricing keys)

## Tests (builder did not edit tests)

`main` @ `afb91d7`: 938 passed, 29 failed (pre-existing incl. `test_state_engine` on main).  
Branch: same failure set + `EXPORT_VERSION` pin tests expect `"16"` (tester updates to `"17"`).

## Spec note

Committed `M_SAMPLING_SPEC.md` is a **contract summary** (like M5 stub). Full DRAFT v1 appendix text was in the builder launch brief; expand file if architect requires byte-for-byte appendix in-repo.

## Safety

No paid LLM calls, no `.env` read, no force-push, no merge/deploy, no edits under `backend/tests/`.