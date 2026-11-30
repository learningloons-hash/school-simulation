# M-BASELINE: single-author baseline runner + simulation peer-window order fix (DRAFT v2)

**Status:** DRAFT v2, decisions locked (Mark, 30 Nov 2026).  
**Branch:** `m-baseline-single-author` (builder PR).  
**Handoff:** [`docs/handoffs/HANDOFF_SENNA_M_BASELINE.md`](../handoffs/HANDOFF_SENNA_M_BASELINE.md).

This repository copy is the study-facing spec anchor for M-BASELINE. Section-level requirements, acceptance criteria (§11), and locked decisions (§13) match the builder brief (`M_BASELINE_BUILDER_BRIEF.md` + pasted spec, 2026-11-30 coordinator).

## Summary

1. **Part A (D1, Option B):** Peer window SQL cuts exclude same-round and own turns *before* `LIMIT`; orchestrator unions inclusion-log candidates.
2. **Part B:** `run_arm=single_author_baseline` — one `single_author_round` LLM call per round, collective context union, delimiter parse, arm-neutral rater transcript, export v15.

## Locked decisions (§13)

- D1 peer cut before window; D2 scope tags; D4 same-round instruction; D5 `single_author_max_tokens` default 16384, no split; D7 rater forbidden list + dialogue allowlist hook.

See handoff for implementation map and closeout checklist.