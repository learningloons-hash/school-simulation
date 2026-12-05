# HANDOFF: M4 + hybrid visibility (bundle B)

**Branch:** `m4-hybrid-visibility` (from `main` @ `74824e2`)  
**Spec:** [`docs/research/M4_SPEC.md`](../research/M4_SPEC.md) (authoritative; S1–S8 option (a))  
**Tests:** independent branch `m4-tests` (builder did not write tests)

## Delivered

- Tier-3 / inactive Likert skip (`likert_eligible_agents`); fail-closed anchors at preflight, queue, matrix validation, runtime.
- Hybrid core actors all Tier 1; remainder only with `hybrid_core_remainder`; SQL filters hide Tier-3 rows from peer/Likert/round-summary/rater context.
- Inert remainder: interaction plan and `last_k` over LLM speakers only.
- Preflight Likert turns = active non-Tier-3 agent-rounds; matrix hybrid cell `remainder_count`; `hybrid_requires_m4` refusal removed.
- `EXPORT_VERSION` unchanged (`"17"`).

## Closeout

[`docs/iterations/senna-m4-closeout.md`](../iterations/senna-m4-closeout.md)