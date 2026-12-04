# M-SAMPLING correction closeout (brief 1)

- **Branch:** `cursor/m-sampling-2f83`
- **PR:** https://github.com/learningloons-hash/school-simulation/pull/26
- **Base:** `main` @ `afb91d7`
- **Head SHA:** _(set at push — see git log)_

## Blocker fixes

| ID | Fix |
|---|---|
| B1 | `docs/research/M_SAMPLING_SPEC.md` replaced with authoritative copy from `m-sampling-spec` (`4a445f3`). |
| B2 | `scripts/run_study_matrix.py`: whole-matrix dry-run gate before `--execute`; batches ≤16 by case via `create_experiment_endpoint` / `gate_batch_or_refuse`; `--study-label` + `--confirm-matrix-sha256`; `--skip-completed`; hybrid refused at execute; `lmstudio` execute path. |
| B3 | `study_matrix.py`: horizon/invariant/replicate validation; horizons {15,20} when study-labelled; profiles via `SELECTABLE_PROFILE_IDS` + pricing; hybrid marked `hybrid_execute_refused`. |
| B4 | `activity_windows_table_sha256` per expanded run, stored on `config_snapshot.matrix.activity_windows_sha256`. |
| B5 | `inclusion_draws_for_matrix` uses `draw_inclusion_for_core_pool`; scenarios from case `scenario_yaml_path` or registry. |
| B6 | Dry-run: per-run `collect_pricing_keys_for_run`, D3a reserve/hard_stop, ledger `remaining_usd` before/after, exit 2 on refused (incl. `--study-label`). |
| B7/B8 | Removed builtin `scenarios/data/m_sampling_demo.yaml`; canonical `docs/examples/m_sampling_demo_scenario.yaml` (+ `roster_windows`, `scenario_yaml_path` on matrix case). |
| B9 | `config_snapshot`: `inclusion_*` / `prompt_variant_*` / `matrix` only when applicable (no stray keys on legacy free runs). |
| B10 | Legacy/census queue path restored (no `personas_for_run` on orchestrator for non-inclusion); `degree_centrality` on `sampling_audit` when network CSV present. |
| B11 | `roster_windows.resolve_activity_windows(..., allow_empty_active_rounds=True)` for inclusion runs. |
| B12 | `--ledger` sets `SENNA_SPEND_LEDGER_PATH` only; dry-run skips `init_db` and does not write ledger events. |

## Nits

- N1: inclusion logic isolated in `inclusion_sampling.py` / `run_roster.py`.
- N5: `serialize.py` / `validate.py` accept `formal_role_holder` and `prompt_variants`.

## EXPORT_VERSION

17 (accepted); legacy pin updates remain on the independent tester.

## Dry-run demo (`--provider lmstudio`, FX 1.28)

```
matrix_id=demo-matrix-v1 sha256=9eca1fa0426b8e26ce117b9a22f4afe616614ba8ae07f73280b7bfe537271ed3
ledger remaining_usd_before=0.0 remaining_usd_after=0.0
runs=8 total_usd=0.0000 total_sgd=0.0000
matrix_reserve_usd=0.0000 matrix_reserve_sgd=0.0000 (margin 1.00 gate)
  rq2_random_inclusion	9101	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_random_inclusion	9102	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_random_inclusion	9103	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_random_inclusion	9104	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_random_inclusion	9105	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_random_inclusion	9106	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_network_priority	9101	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
  rq2_network_priority	9102	est=$0.0000	reserve=$0.0000	hard_stop=$0.0000	priced
spend_guard_dry_run_verdict=allowed
```

## Tests

Not re-run for sign-off; independent verifier runs the suite on Roach.