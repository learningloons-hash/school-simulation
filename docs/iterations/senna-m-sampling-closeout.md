# M-SAMPLING closeout (correction brief 2)

- **Branch:** `cursor/m-sampling-2f83`
- **PR:** https://github.com/learningloons-hash/school-simulation/pull/26
- **Head SHA:** `7d3d48e`

## Correction brief 2 (C1–C8)

| ID | Fix |
|---|---|
| C1 | `ExperimentCreateRequest.model_profile_id` uses `local_lmstudio_default` (or per-step override); lazy import of experiments API on execute only. |
| C2 | Legacy queue path matches `afb91d7`: visibility before tiers; **always** stamp `degree_centrality` on every `sampling_audit.per_agent` row (0.0 when no network). |
| C3 | Dry-run: no experiments import at startup; async scenario load inside dry-run loop; verified zero `socket.connect` under blocked sockets for demo matrix. |
| C4 | `--execute`: `expand_matrix` validation (exit 1, all errors) **before** `--confirm-matrix-sha256` check. |
| C5 | `expand_matrix(..., repo_root=None)` defaults via `default_repo_root()`; `expand_matrix(load_matrix(path))` works. |
| C6 | `resolve_scenario_config` / async matrix loader: user `user_scenarios` DB (read-only existing file), then yaml, then builtin; runner passes `SQLITE_PATH` / settings path without creating DB on dry-run. |
| C7 | Added `docs/examples/m_sampling_matrix_prereg_shaped.yaml` + `m_sampling_case_horizon_15.yaml` (52 priced Anthropic + 6 unpriced OpenAI synthetic runs). |
| C8 | This table + head SHA below. |

## Prior brief 1 (B1–B12)

See git history / PR #26 description for blocker fixes B1–B12 and EXPORT_VERSION 17.

## Tests

Independent verifier runs full suite on Roach; builder does not claim pass.