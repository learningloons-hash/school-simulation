# M4 + hybrid visibility closeout (builder)

**Branch:** `m4-hybrid-visibility`  
**Base:** `main` @ `74824e2`  
**Date:** 2026-12-05 (UTC)

## Summary

Implemented bundle B per `M4_SPEC.md` v2.1 (decisions S1–S8 (a)): Likert skip for Tier 3 and inactive actors, fail-closed anchor validation, hybrid core Tier-1-only tiering, Tier-3 row exclusion from prompt-bearing SQL reads (before `LIMIT`), inert remainder for interaction planning/window size, preflight Likert eligibility counts, and matrix hybrid `remainder_count` with execute refusal lifted.

## Public API / names added

- `LikertAnchorMissingError` (`simulation/likert.py`)
- `likert_eligible_agents`, `validate_likert_anchors`, `compute_likert_eligible_per_round`
- `parse_anchor_labels_with_invalid`
- `ScenarioConfig.likert_anchor_invalid`, `PersonaTemplate.likert_anchor_invalid`
- `MatrixRunSpec.remainder_count`
- `get_recent_interactions(..., include_tier3=False)` (default excludes Tier 3)
- `get_turns_for_round(..., include_tier3=True)` (round summary passes `False`)
- `get_agent_turns_for_rater(..., include_tier3=False)` (default)

## Certification

Builder did **not** write or run independent M4 tests (M4-T1–T34). Offline runs below are informational only.

## Commands run (provider isolation)

```bash
export LLM_PROVIDER=lmstudio ANTHROPIC_API_KEY= OPENAI_API_KEY= OPENROUTER_API_KEY=
cd backend && pip install -e ".[dev]" -q && PYTHONPATH=src python3 -c "from senna_backend.study_matrix import validate_matrix_doc; print('import ok')"
cd backend && PYTHONPATH=src python3 -m pytest -q tests/test_iteration22.py tests/test_senna_iter38_preflight.py
cd .. && PYTHONPATH=backend/src python3 scripts/run_study_matrix.py docs/examples/m_sampling_matrix_prereg_shaped.yaml --dry-run --fx 1.28 --ledger /tmp/m4-ledger.sqlite
```

Dry-run of prereg-shaped matrix (after change): `total_usd=234.0441`, hybrid rows `est=$7.6912` each (58 rows).