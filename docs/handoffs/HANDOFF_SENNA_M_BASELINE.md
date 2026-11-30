# HANDOFF: M-BASELINE — peer-window fix + single-author baseline

**Status:** Builder PR open on `m-baseline-single-author` (awaiting Architect review + `m-baseline-tests`).

**Scope (one PR):**
- **Part A:** `get_recent_interactions(before_round, exclude_agent_id)` + orchestrator peer-window fetch union for inclusion logging.
- **Part B:** `run_single_author_task`, collective context union, prompts/parser, rater transcript, API/CLI/export v15.

**Spec:** [`docs/research/M_BASELINE_SPEC.md`](../research/M_BASELINE_SPEC.md) (DRAFT v2, decisions locked 2026-11-30).

**Tests:** Independent branch `m-baseline-tests` (not in this PR).

**Suite parity target:** Same 15 pre-existing failures as `main` @ `161bc53`; `EXPORT_VERSION` 15 will fail version-pin tests until the tester branch updates them (spec F4).