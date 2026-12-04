# M-SAMPLING closeout

- **Branch:** `cursor/m-sampling-2f83`
- **PR:** https://github.com/learningloons-hash/school-simulation/pull/26
- **Head SHA:** see `git rev-parse HEAD` on this branch.

## Correction 5 (F1)

| ID | Fix |
|---|---|
| F1 | Dry-run totals block prints pinned FX: `fx_usd_sgd=<ledger or --fx rate>` before USD/SGD row lines (allowed and refused verdicts both call `_print_dry_run`). |

**Spec (§6.2 dry-run / §6.3 clarification 4 Dec):** per-run preflight and matrix totals are shown in USD and SGD at the **ledger’s pinned FX**, and that rate is **printed explicitly** (`fx_usd_sgd=…`) — not only implied from the SGD columns.

## Correction 4 (E1)

| ID | Fix |
|---|---|
| E1 | `expand_matrix` no longer defaults omitted `agent_limit` to 19. Uses `resolved_agent_limit_for_case` (same as `_personas_for_case` / experiment submit): explicit case value, else `len(resolved scenario personas)`. Dry-run preflight agent count matches execute. |

**Example matrices:** `docs/examples/m_sampling_matrix_prereg_shaped.yaml` and `m_sampling_matrix_demo.yaml` already set `agent_limit` explicitly (9 and 19 on their cases), so shipped dry-run totals are unchanged (prereg-shaped: 52 priced + 6 unpriced, total_usd 230.4009 at FX 1.28). Matrices that omit `agent_limit` now cost from the resolved roster size (e.g. a 4-persona user scenario → 4 agents, not 19).

**CLI:** Call `main()` synchronously (`python scripts/run_study_matrix.py …`); do not wrap `main()` in `asyncio.run()`. Internally, dry-run is sync; `--execute` uses one `asyncio.run(_execute(...))` at the bottom of `main()` only.

## Prior briefs

Briefs 1–3: git history / PR #26.

## Tests

Independent verifier on Roach; builder does not claim pass.