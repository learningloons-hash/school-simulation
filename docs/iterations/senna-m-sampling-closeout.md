# M-SAMPLING closeout (correction brief 3)

- **Branch:** `cursor/m-sampling-2f83`
- **PR:** https://github.com/learningloons-hash/school-simulation/pull/26
- **Head SHA:** see `git rev-parse HEAD` on this branch (last commit).

## Correction brief 3 (D1–D4)

| ID | Fix |
|---|---|
| D1 | Removed nested `asyncio.run` from scenario resolution; read-only `sqlite3` URI (`file:…?mode=ro`) SELECT on `user_scenarios` only. `expand_matrix` stays sync-safe under a running loop. |
| D2 | Resolution order: `scenario_yaml_path` → user DB → builtin. `config_snapshot.matrix.scenario_resolution_source` set on queued runs (`scenario_yaml` \| `user_scenarios` \| `builtin`). |
| D3 | Dry-run prints `N priced (Anthropic) + M unpriced (OpenAI) = total rows` before USD totals. |
| D4 | Default dry-run path is sync (`_dry_run`); single `asyncio.run` only for preflight gather (dry-run) or execute. Execute uses `await _dry_run_matrix_async` (no nested loops). |

## Prior briefs

Briefs 1–2: `docs/iterations` git history / PR #26 body (B1–B12, C1–C8).

## Tests

Independent verifier on Roach; builder does not claim pass.