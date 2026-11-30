# M-BASELINE closeout (builder)

_Fill head SHA and peer-window probe after Architect review._

## Branch / PR

- Branch: `m-baseline-single-author`
- PR: _(URL after push)_
- Head SHA: _(after push)_

## Part A

- `db/repo.py`: `before_round` / `exclude_agent_id` on `get_recent_interactions`.
- `simulation/orchestrator.py`: filtered peer fetch + `_union_turn_rows_by_id`; `compute_interaction_last_k` helper.
- ADR-001 note under `interaction_last_k`.

## Part B

**Added:** `simulation/single_author.py`, `context_union.py`, `rater_transcript.py`, `llm/single_author_prompt.py`, `scripts/run_single_author_baseline.py`.

**Changed:** `api/simulations.py`, `api/experiments.py`, `preflight.py`, `anthropic_request.py`, `router.py`, `claude_client.py`, `schema.py`, `repo.py`, `export_bundle.py` (v15), `economics.py`, `transcript_writer.py` (optional `run_arm` header).

## Suite

- `main` @ `161bc53`: 673 passed, 15 failed, 2 skipped (reference list in builder brief §6).
- This branch: see PR CI; expect extra failures on `test_export_version_bumped*` until `m-baseline-tests` updates pins.

## Compliance

- No paid API calls, secrets, deploy, or merge by builder.
- No edits to existing test files or `m-baseline-tests`.