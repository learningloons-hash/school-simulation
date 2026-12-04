# HANDOFF: M-SAMPLING (M2 inclusion + study matrix)

**Branch:** `m-sampling` → PR against `main`  
**Spec:** `docs/research/M_SAMPLING_SPEC.md` (DRAFT v1, S1–S10 decided)  
**Tests:** independent `m-sampling-tests` branch (not in this PR)

## Builder deliverables

- True inclusion strategies: `role_stratified_inclusion`, `network_priority`, `random_inclusion`
- Shared roster prep: `simulation/run_roster.py` + `inclusion_sampling.py`
- Prompt variants (`prompt_variant_id`, synthetic `p1` on demo scenario)
- Experiments: `model_profile_id`, per-step overrides, child timeout setting
- `study_matrix.py` + `scripts/run_study_matrix.py` (`--dry-run`, `--draws`)
- `EXPORT_VERSION` 17

## Review focus

- Preflight vs queue parity for inclusion draws
- Full-roster agent ids preserved (`roster_slot_indices`)
- No `skip_spend_gate` without prior batch gate
- Matrix dry-run: zero ledger events, pinned FX