# M4 + M-HYBRID-VISIBILITY ("bundle B"): Likert skip and fail-closed anchors, plus inert hybrid remainder

**Repo:** `learningloons-hash/school-simulation` · **Base:** `main` @ `74824e2` (M-SAMPLING #26). Spec branch `m4-spec` (= `main` + this file at `docs/research/M4_SPEC.md`) · **Builder branch:** `m4-hybrid-visibility` (PR against `main`) · **Tests branch:** `m4-tests` (independent tester, cut from `main`; worktree `C:\Users\thirt\Work\m4-tests`)
**Status:** FINAL (v2.1), 5 Dec 2026 (Asia/Singapore, UTC+8). **Decisions S1–S8 (§12) were all DECIDED by Mark on 5 Dec 2026 (12:13 SGT): option (a) on every one.** This spec is written to those picks. The (b)/(c)/(d) alternatives are kept in §12 only as the record of what was not chosen; the builder builds the (a) design and nothing else. Nothing built. No paid calls, no pushes, no cloud agents. v2.1 adds two tester findings (§4 upload-path check, §5.2 `failure_reason` format). v2 changes from the v1 draft: decisions marked; §10 cost reconciled and corrected (the hybrid cell is priced US$5.8696 today, not US$7.6912); acceptance M4-T33, T34 added; `docs/examples/m_sampling_matrix_prereg_shaped.yaml` added to files in scope.
**Pre-reg status:** v3.2 is **DRAFT — UNSIGNED** (l. 3–5, §19 l. 823–830; DEV-1). Line numbers below are from the frozen candidate `PREREG_SENNA_SSTRF_V3_2_FROZEN_CANDIDATE_2026-11-13.md` (study repo branch `prereg-v3-2-drafts`, blob `0d7559d`, 165,721 bytes). The box copy has the same blob hash, so line numbers match.
**Code evidence base:** `main` @ `74824e2` on Roach (`C:\Users\thirt\Work\school-simulation`, tracked tree clean; untracked `.m5scratch/`, `m5_before_tests.txt`, `m5_with_tests.txt` only). Line numbers below were read from a read-only box clone at the same commit. The git blob hashes of the seven files cited most (`orchestrator.py`, `sampling_strategy.py`, `study_matrix.py`, `preflight.py`, `db/repo.py`, `api/simulations.py`, `scripts/run_study_matrix.py`) are identical on Roach and on the box. Nothing on Roach was changed or run except `git log`, `git status`, `git hash-object`.

**Naming warning.** "M4" is overloaded. In `docs/reviews/review-iteration-{27,28,29}.md` it is an unrelated review item. In `M_SAMPLING_SPEC.md` §7 it is an acceptance test (dry-run makes zero network calls). In the pre-reg it is the Likert milestone. This spec uses the prefix **M4-T** for tests and calls the PR **"M4+HV"**.

---

## 1. Goal

One branch, one PR (bundle B, `M5_EFFORT_AND_SCHEDULE.md` §3 row 2–3 and bundles table). Make the **hybrid core-remainder check run** valid, so the two pre-registered check runs can verify "zero remainder API cost and no marker leakage" (pre-reg l. 53, 184, 276):

1. **M4.** Round-end Likert makes **no LLM call** for Tier 3 / synthetic remainder agents or inactive actors, and **fails closed** if Likert is on and anchors are missing for active LLM agents (pre-reg l. 704).
2. **M-hybrid-visibility.** Remainder marker lines never reach core agents' peer context or Likert history, and documented core actors are never auto-assigned Tier 3 by `role_level` banding (pre-reg l. 276, 711).
3. **Inertness proof.** The pre-reg's claim that a remainder count "cannot change any scored output" (l. 270) must be *true in code*. Today it is not (§4, §11 C2). This spec adds the missing channels so the claim can be tested (M4-T19).
4. **Unblock the matrix.** Lift the `hybrid_requires_m4` refusal (M-SAMPLING S10) by giving the matrix's hybrid cell a real `remainder_count`, so the dry-run prices the cell the way it would run.

## 2. Sources (where this milestone is defined)

| Source | What it says | Used in |
|---|---|---|
| Pre-reg §14.2 M4 row (l. 704) | "M4 (amended) \| Likert anchors; **skip Likert LLM calls for fidelity Tier 3 / synthetic remainder** and for inactive actors \| Required \| Fail closed if Likert is on and anchors are missing for active LLM agents in simulation trials." | §5.1, §5.2 |
| Pre-reg §14.2 M-hybrid-visibility row (l. 711) | "Do not include `[Tier 3 — heuristic state update]` marker lines in core agents' peer-context or Likert history; prevent documented core agents being auto-assigned Tier 3 solely by `role_level` banding \| Required before the two hybrid check runs" | §5.3, §5.4 |
| Pre-reg §5 table, hybrid row (l. 184) and l. 186 | "19 documented actors as the LLM core, plus a **notional, inert** remainder (D37). **Two** runs only, to verify zero remainder API cost and no marker leakage. Not a correspondence cell." Platform: "**Exists, with two required fixes (M4, M-hybrid-visibility).** After those fixes the remainder cannot change scored output." l. 186: "the Likert Tier-3 skip, and hiding of remainder marker lines must be built and tested before the relevant confirmatory cells". | §1, §11 |
| Pre-reg §5 role-stratified row (l. 181) | "Unselected documented actors are omitted, not sent to remainder, except in the hybrid cell." | §5.3 |
| Pre-reg §7.2 (l. 268–276) | l. 270: "After the Likert skip and remainder-marker fixes, a remainder count **cannot change any scored output**… A small notional `remainder_count` will be written into the freeze only so that the two hybrid check runs can exercise the remainder path (zero API cost, no marker leakage)." l. 276 "Hybrid visibility (required platform fixes)": remainder turns "can insert a non-semantic marker line into peer context, and Likert collection has no Tier-3 skip, so remainder agents might receive billed Likert calls. Before the two hybrid check runs: skip Likert LLM calls for Tier 3 / synthetic remainder (M4); do not include `[Tier 3 — heuristic state update]` marker lines in core agents' peer-context or Likert history (M-hybrid-visibility); do not auto-assign documented core agents to Tier 3 solely by `role_level` banding." | §5, §11 |
| Pre-reg §10 Likert paragraph (l. 403), Appendix A D8 (l. 956) | "Likert is **on**: 6-point scale, every completed round, for every **active LLM** agent in a *simulation* trial. Anchors are frozen in each case fixture (default constructs: support, resistance, workload stress; additional constructs only when the published case names them and six-point anchors are written into the fixture)… Inactive actors and Tier-3 remainder agents do not receive Likert LLM calls (M4)." D8: "skip Tier-3 remainder and inactive actors." | §5.1, §5.2 |
| Pre-reg §13.2 (l. 585, l. 619–638) | "Hybrid remainder cost \| Equals census **only if** remainder Likert and remainder speaking stay at zero (M4 required)." Illustration: 2 × US$9.50 = US$19.00 (S$24.32). | §10 |
| Pre-reg §11/§12 (l. 471–475, 520–537) | Hybrid is 2 runs at fixed 20, same model, Ahn only. | §6, §10 |
| Pre-reg §14.2 critical path (l. 717), §19 blocker 7 (l. 848) | "merge M3; then M-joinleave, M4, M-hybrid-visibility, M2, and M-baseline"; M4 Likert skip and M-hybrid-visibility are signing blockers. | §1 |
| `M5_EFFORT_AND_SCHEDULE.md` §3 rows 2–3, bundle B (l. 37–38, 53) | Row 2: "M4 Likert skip (Tier 3, remainder, inactive actors; fail closed if Likert is on and anchors are missing) … orchestrator Likert block (l. ~440–575), `likert.py`". Row 3: "M-hybrid-visibility … orchestrator (l. ~1118 marker), context/memory code, `sampling_strategy.py` banding … Same Tier-3 code as M4." Bundle B = both, one PR. Size M each. Planned merge Thu 10 – Fri 11 Dec. | §1, §8 |
| `v3_platform_gap.md` M4 section (box; l. 179–190) | An **earlier, different** definition: "M4 — Likert fixture anchors and role-group Likert export … Fail closed if Likert is enabled and anchors are missing. Add role-group Likert summaries if `cohort_summary` still averages only float state." No Tier-3 skip. Superseded by the v3.2 row (l. 704) but never reconciled. | §3, S1 |
| `M_SAMPLING_SPEC.md` §8, §11, S10 | M4 and M-hybrid-visibility out of scope; "Hybrid cells refused at execute until M4 + M-hybrid-visibility merge"; "Hybrid preflight double-counts remainder Likert until M4 (preflight l. ~133…). Cost note only." | §5.5, §5.6 |
| Repo docs | No repo doc defines the pre-reg M4 (`rg` over `docs/` and `CLAUDE.md`). Tier-3 design: `docs/iterations/senna-iter-23-closeout.md`, `senna-iter-24-closeout.md`, `docs/handoffs/HANDOFF_TO_BUILDER.md` l. 1624 ("They participate in state aggregation but produce no transcript text (Tier-3 marker only)"). | §4 |

Past chat context: transcript search found nothing on M4 or hybrid visibility in this run's record. The only M4 scope statements are the files above.

## 3. What "M4" is, and where the sources disagree

**Working definition (decided, S1 a):** the pre-reg v3.2 reading. M4 = (a) no Likert call for Tier 3 / synthetic remainder or inactive actors; (b) fail closed on missing Likert anchors; M-hybrid-visibility = (c) no marker lines in core context; (d) no role-level auto Tier 3 for documented core actors. Delivered together (bundle B).

**Disagreements (all become decision S1 or a flagged conflict in §11):**
- `v3_platform_gap.md` defines M4 as anchors + fail-closed + **role-group Likert summaries**. The pre-reg l. 704 drops the role-group part and adds the skip. Pre-reg l. 401 ("role-group summaries (RQ2)") says platform support for role-group summaries "exist[s]" as cohort summaries of float state. So the role-group *Likert* summary is neither required by the v3.2 row nor built. Decision S1.
- The schedule splits M4 (skip) from M-hybrid-visibility (markers, banding) but bundles them. The pre-reg l. 184 calls these "two required fixes", yet l. 276 lists **three** actions (Likert skip, marker lines, no auto Tier 3).
- Pre-reg l. 276 names two places the marker can leak (peer context, Likert history). The code has more (§4).

## 4. Code today (`main` @ `74824e2`)

**Likert (round end)**
- `simulation/orchestrator.py` l. 432 onward `_collect_round_end_likert`: one LLM call per agent in the list it is given. The caller, l. 1830–1868, passes `agents` (everyone) and, **only when windows are active**, filters to agents active that round (l. 1833–1837). **No tier filter.** So Tier-3 / remainder agents get a billed Likert call each round. Inactive actors are already skipped (M-ROSTER).
- l. 466–480: if an agent's anchors are missing or not six labels for any indicator, the code logs `likert_skip … missing anchors` and `continue`s. The run still completes, with that agent's Likert row silently absent. This is the opposite of fail-closed.
- `api/simulations.py` l. 1497–1506 (queue path): 422 only when `likert_effective` and the scenario's `likert_anchor_labels` dict is **empty**. A scenario with one valid construct and one malformed one passes. Preflight path (l. 1068, 1099) has **no** anchor check, so a preflight prices a run the queue would refuse. Persona-level anchors (`likert.py::resolve_likert_anchor_labels` l. 35–41) are never validated at queue time.
- `scenarios/registry.py` l. 203–211 `_parse_likert_anchor_labels` and `simulation/likert.py` l. 24–32 `parse_anchor_labels` **silently drop** any construct whose list is not exactly 6 labels, so a 5-label construct vanishes from `resolve_likert_indicators` (l. 44–49), which then falls back to the three defaults if nothing valid remains.
- **Upload path already checks (tester finding, 5 Dec 2026):** `scenarios/validate.py` l. 166 rejects a construct without exactly 6 anchor strings, and the scenario upload endpoint (`POST /scenarios`) returns 422 for Likert on without anchors or a 5-label construct. So the silent drop above applies only to scenarios that **bypass upload validation**: built-in and file-loaded YAML, scenarios stored directly in the app DB, matrix case resolution (`scenario_config_for_run`) and the preflight/queue paths that read them. M4 closes those paths; `scenarios/validate.py` itself is not changed.
- `study_matrix.py` has no anchor check (`rg anchor` finds none). The prereg-shaped matrix sets `likert_self_report_enabled: true` as an invariant.

**Tier 3 / remainder**
- `simulation/remainder.py` l. 20–59: synthetic personas `synthetic_remainder_NNNN`, `role="remainder"`, `role_level = max core level + 1` (l. 34–35).
- `sampling_strategy.py` l. 90–132 `_hybrid_core_remainder_for_indices`: synthetic → Tier 3. **Documented core agents are banded by `role_level`**: lowest level Tier 1, second Tier 2, **every other level Tier 3** (l. 116–127). On the repo's own synthetic 19-actor demo (`docs/examples/m_sampling_demo_scenario.yaml`: 4 role levels with 5, 5, 5 and 4 actors) this gives **5 Tier 1, 5 Tier 2, 9 Tier 3** among the 19 *documented* actors (run on the box: `m4_hybrid_banding_demo.py`). So today a "19 LLM core" hybrid run has 9 core agents with no LLM and 5 with halved peer context. That is the pre-reg's "auto-assigned Tier 3 solely by `role_level` banding".
- `compute_fidelity_tiers` l. 252–256: `full_census` gives **every** agent in the list Tier 1, including synthetic remainder. Remainder is not tied to the hybrid strategy anywhere: `SimulationRunRequest` l. 608–625 and `PlanSimulationParams` (`agent/orchestrator.py` l. 90–96) check only `remainder_count < agent_limit`. So `full_census` + `remainder_count>0` today yields **Tier-1 (LLM, paid) remainder agents**; `role_stratified` gives them Tier 2/3 (box demo: `m4_remainder_tier_demo.py` → `[1,1,1,1]`, `[1,1,3,2]`, `[1,2,3,3]`). `run_roster.py::prepare_run_roster` l. 124–137 appends remainder as Tier 3 to **inclusion** runs too, contradicting pre-reg l. 181.
- l. 1141–1187 (orchestrator): Tier-3 turn writes a row with `raw_response = "[Tier 3 — heuristic state update]"`, `effective_provider="heuristic"`, 0 tokens, `fidelity_tier=3`. It is a real `agent_turns` row.

**Where that marker row reaches core agents (all through unfiltered reads)**
- `db/repo.py` l. 1107–1163 `get_recent_interactions`: selects every `agent_turns` row, `ORDER BY … DESC LIMIT ?`, **no tier filter and the tier column is not even selected**. Callers: peer context, weighted-retrieval path (orchestrator l. 1258, 1263, 1270), default path (l. 1358, 1363, 1366); Likert history (l. 482); baseline context union (`context_union.py` l. 58).
- Because the `LIMIT` applies before the visibility filter, remainder marker rows **displace real core turns** from the last-k window (k is `working_memory_last_k*2` = 4 for most speakers, `orchestrator.py` l. 144–164). This is a leak even when the marker text is filtered afterwards.
- Round summary: l. 1953–1962 `get_turns_for_round` (`repo.py` l. 2237) → `llm/round_summary.py::build_round_summary` writes one line per row, including `Remainder N: support=?, resistance=?, posture=? — "[Tier 3 — heuristic …"`. Summaries are injected into later prompts (l. 1423–1437) and are not visibility-filtered.
- `get_turns_for_round` is **also** used by the window audit (l. 2085, `spoke_by_round`, `turns_outside_window`) and the single-author runner, so it cannot be filtered blindly.
- Rater transcripts: `repo.py` l. 2270 `get_agent_turns_for_rater` has no tier filter (M6 territory, but cheap to fix here).
- `visibility_policy=network_bounded` (the study invariant) does not rescue this: it hides non-neighbour rows only after the `LIMIT`, and summaries bypass it.

**Remainder is not inert even without the marker (demonstrated, `m4_plan_leak_demo.py`)**
- `orchestrator.py` l. 645–709 `_build_interaction_plan(round_agents, …)`, called at l. 1129 with the whole round list (remainder included, sorted last because their `role_level` is highest, l. 960–961 and `interaction_policy.py` l. 223–239). The last turn of a round is the `meeting_note`; replies target the previous speaker. With 3 core + 1 remainder the last **core** agent's plan changes from `meeting_note` to `reply`, and the remainder takes the meeting-note slot. Census: `[C1 broadcast, C2 reply, C3 meeting_note]`; with one remainder: `[C1 broadcast, C2 reply, C3 reply, Remainder meeting_note]`. So adding a remainder changes a core agent's prompt, which is exactly what pre-reg l. 270 says cannot happen.
- `compute_interaction_last_k(…, full_roster_len=len(agents))` (l. 1189–1196) counts remainder in the first-speaker window size: `min(12, max(2k, roster*(round-1)))`. No effect at 19 core (already capped at 12 from round 2) but it can differ for smaller cores (School S has 9).
- `_activity_counts_for_personas(personas_final, …)` (`simulations.py` l. 1423, 1059) counts remainder as active agents. I did not trace the export path for `active_agents_per_round`, so M4-T27 tests it.

**Preflight / matrix**
- `simulation/preflight.py` l. 133: `likert_llm_turns = rounds * agents` for the whole roster (remainder and inactive included). The existing `active_window_adjusted` block (l. 283–349) already counts Likert as `sum(active counts)` but is not the headline figure, and also ignores Tier 3.
- `study_matrix.py` l. 323–324 and l. 30, 250–251: matrix runs pass `remainder_personas=[]`. A hybrid cell has **no** remainder field. The matrix dry-run prices it through `build_preflight_response`, which applies `hybrid_core_remainder` role-level banding to the 19 documented actors, so today it is priced **US$5.8696 per run** (580 LLM turns, 180 heuristic turns; 9 of 19 core actors are Tier 3 and get no speaking cost), not the US$7.6912 of a 19-actor census (reconciled in §10). If it executed, it would run that banded roster. The refusal is only in the CLI: `scripts/run_study_matrix.py` l. 507–510 prints `hybrid_requires_m4`. `pricing_status = hybrid_execute_refused` (l. 65) is declared and never set. The API path (`POST /simulations`, experiments) does not refuse hybrid.
- `ExperimentRunStep` already carries `remainder_config` (`api/experiments.py` l. 75), so no experiment-API change is needed.

**Tests that pin today's behaviour (the tester updates only these):** `tests/test_iteration24.py` l. 32 (`tiers == [1, 2, 3, 3]` for hybrid banding); `tests/test_m_sampling_matrix.py` l. 571–583 (M10, asserts `hybrid_requires_m4`); any golden that includes hybrid banding (`rg` found none in `tests/fixtures/m_sampling/golden_s1.json`). `tests/test_iteration23.py` l. 147 asserts the marker row is *written* — it must keep passing (rows stay in `agent_turns`).

## 5. Scope (design, to the recommended picks)

### 5.1 Likert skip (M4 part 1) [S2]

- New pure helper in `simulation/likert.py`: `likert_eligible_agents(agents, round_number, activity_windows, roster_windowing) -> list[AgentInstance]` = agents with `fidelity_tier != 3` **and** active that round (windows as today).
- Replace the inline filter at `orchestrator.py` l. 1830–1837 with it. `_collect_round_end_likert` receives only eligible agents.
- No call, no row, no tokens for a skipped agent. No new snapshot key and no `EXPORT_VERSION` change (stays "17"): the audit trail is `agent_turns` (Tier 3 rows, provider `heuristic`) plus the absence of `agent_round_likert` rows for those agents.
- S2 (b) alternative: skip only `is_synthetic_remainder_persona` agents.

### 5.2 Fail-closed anchors (M4 part 2) [S3]

- New validator `validate_likert_anchors(scenario, personas, tiers, windows, total_rounds)` in `simulation/likert.py`. For every agent that **will get Likert** (non-Tier-3 and active in ≥1 round), the merged anchors (`resolve_likert_anchor_labels`) must (i) be non-empty, (ii) contain **no malformed construct** (a declared construct whose list is not exactly 6 non-empty labels), and (iii) cover the indicators the run will use. Raises `ValueError` listing agent ids, constructs and reason.
- Record malformed constructs instead of dropping them silently: add `ScenarioConfig.likert_anchor_invalid: tuple[str, ...] = ()` (and the persona equivalent), filled by `_parse_likert_anchor_labels` and `parse_anchor_labels`. **Loading a legacy fixture must not fail**; only a Likert-on run does. Likert-off behaviour is unchanged.
- Call sites: (1) preflight path (`simulations.py` before l. 1068, so a preflight cannot price what the queue refuses); (2) queue path, replacing l. 1502–1506 (422 `likert_anchor_missing: …`); (3) `study_matrix.validate_matrix_doc` for every cell where the Likert invariant is true and `run_arm=simulation` (matrix validation error, exit 1); (4) **runtime defence in depth**: replace the `continue` at `orchestrator.py` l. 471–480 with a raise so the run ends `failed` with `failure_reason` starting `likert_anchor_missing`. Check (2) must make (4) unreachable for any fixture. On `74824e2` a failed run's `failure_reason` is `"{ExceptionType}: {message}"`; the builder must make the `likert_anchor_missing` prefix explicit (raise a dedicated exception type whose handling writes `failure_reason` starting with `likert_anchor_missing`, or set it directly), because M4-T7 asserts the prefix.
- Required constructs are **whatever the fixture declares** (pre-reg l. 403: "default constructs … additional only when the published case names them"). The check that the three default constructs are present is the M-anchors freeze gate, not this runtime check. The synthetic demo fixtures declare `alignment` / `readiness` and must keep working.

### 5.3 Hybrid core tiering and remainder guards (M-hybrid-visibility part 1) [S4, S8]

- `_hybrid_core_remainder_for_indices` (`sampling_strategy.py` l. 90–132): every non-synthetic agent is **Tier 1**, rationale `"hybrid_core_remainder: documented core actor (Tier 1; role_level banding removed)"`. Synthetic stays Tier 3. Delete the banding branch; keep the function name and strategy value (S4 a).
- A roster CSV `fidelity_tier` of 2 or 3 on a documented core agent under `hybrid_core_remainder` → 422 (an explicit override would defeat the Likert and cost assumptions). Overrides under other strategies unchanged.
- `remainder_config.remainder_count > 0` is allowed **only** with `sampling_strategy == hybrid_core_remainder`; every other strategy, including the three inclusion strategies, → 422 before any LLM call. Applies to `SimulationRunRequest` (l. 608–625) and `PlanSimulationParams` (`agent/orchestrator.py` l. 90–96). `hybrid_core_remainder` with `remainder_count == 0` stays legal for dev (it is then just Tier-1 census).
- Fix the stale validation message `agent/orchestrator.py` l. 118 (lists 5 strategy values, omits the 3 inclusion values) while editing that validator.

### 5.4 Hide Tier-3 rows from every context surface (M-hybrid-visibility part 2) [S5]

Filter **in SQL, before `LIMIT`**, so remainder rows cannot displace core turns:
- `get_recent_interactions` (`repo.py` l. 1107): add `include_tier3: bool = False`; default adds `AND fidelity_tier != 3`. This covers peer context (both paths), Likert history and the context union with no per-caller change. No current caller needs Tier-3 rows here.
- `get_turns_for_round` (l. 2237): add `include_tier3: bool = True` (the window audit at orchestrator l. 2085 and the single-author runner keep their current behaviour). Pass `include_tier3=False` at the round-summary site (l. 1953). Result: no remainder line in `round_summaries`.
- `get_agent_turns_for_rater` (l. 2270): default excludes Tier 3 (rater packets must not show remainder rows).
- Tier-3 rows **stay written** to `agent_turns` and in the transcript/export bundle (`fidelity_tier=3`, provider `heuristic`, 0 tokens) as the audit trail. `tests/test_iteration23.py` l. 147 keeps passing.
- Behaviour change to flag: any run with Tier-3 agents under a legacy strategy (`role_stratified`, `posture_maxvar`, `network_centrality`, `hybrid_core_remainder`) now has marker lines and Tier-3 rows out of its prompts. Census and the three inclusion strategies have no Tier-3 agents, so their wire payloads must be **byte-identical** to `74824e2` (M4-T30).

### 5.5 Inert remainder: interaction plan and window size [S6]

- At `orchestrator.py` l. 1129 compute the plan for LLM speakers over the **non-Tier-3 subset of `round_agents`** (index within that subset). Tier-3 rows keep a plan computed on the full list (they are marker rows only). Remainder agents sort after core (their `role_level` is max+1), so LLM-subset index equals global index for core agents.
- At l. 1189–1196 pass `round_agents_len` and `full_roster_len` as the **non-Tier-3 counts**.
- Result: for the same seed and fixture, every core agent's interaction type, target and window size is identical for any `remainder_count` (M4-T19–T21).
- If S6 (b) is picked, this section is dropped, M4-T19–T21 become "documented difference" tests, and DEV-11 (§11) must change the pre-reg sentence at l. 270.

### 5.6 Preflight [S7]

- `estimate_run_preflight` (`preflight.py` l. 65–134): new optional `likert_eligible_per_round: list[int] | None`. Likert turns = `sum(likert_eligible_per_round)`; if `None`, = `rounds × (number of non-Tier-3 agents)` (so remainder is never priced for Likert). `_compute_preflight_estimate` (`simulations.py` l. 895–934) supplies per-round counts from personas, tiers and windows (one helper shared by preflight and queue, like M-SAMPLING's selection helper). Speaking-turn counting is **not** changed (`total_speaking = rounds × per_round` still ignores windows; that overstatement is pre-existing and outside M4, see S7 c). The `active_window_adjusted` block uses the same Likert counts.
- Single-author arm unchanged (no Likert). Spend guard, ledger, FX, price rows: **untouched** (`spend/` has no diff).

### 5.7 Matrix: give the hybrid cell a remainder, lift the refusal [S8]

- Matrix cell key `remainder_count: int`, valid **only** for `sampling_strategy: hybrid_core_remainder`; any other strategy → validation error. For a hybrid cell in a study-labelled matrix `remainder_count >= 1` is required (a hybrid check with no remainder checks nothing).
- `expand_matrix`: hybrid runs get `agent_limit = case agent_limit + remainder_count` (the API splits `core_limit = agent_limit − remainder_count`, `simulations.py` l. 979, 1255) and `remainder_config={"remainder_count": R}` in the `ExperimentRunStep`. `MatrixRunSpec` gains `remainder_count`; `config_snapshot.matrix` gains `remainder_count`. `activity_windows_sha256` stays a hash over the **documented core** windows only; remainder count is recorded beside it.
- Remove the `hybrid_requires_m4` refusal (`run_study_matrix.py` l. 507–510); remove the dead `hybrid_execute_refused` status. Hybrid cells still execute only through `gate_batch_or_refuse`, with a study label and the matrix sha confirmation. Demo matrix uses `remainder_count: 5` (synthetic, **not** a school-size estimate). The real notional count is a **freeze object** chosen later (pre-reg l. 270, M8).
- If S8 (b): keep the refusal, but still ship §5.3–§5.6 and the dry-run `remainder_count` field so the cell is priced correctly.

### 5.8 Out of scope

M2/M5 matrix code beyond §5.7, M6 scoring harness and packet format, M7 OpenAI pin, M8 manifest, M-anchors script, M-state-audit, M-clean, frontend, prices, spend guard, ledger, FX, Likert prompt wording, memory, real fixtures, `llm_provider=hybrid` (LM Studio + Claude routing, `routing_policies.py`; a different thing with the same word, see §11 C8), role-group Likert summaries (unless S1 b).

## 6. Data, model and run-matrix implications

- **No new data.** Synthetic fixtures only. Real Ahn / School S fixtures, the 7/5/4 draw, the 6 replicate IDs and the notional `remainder_count` are not available and are not built here.
- **Model:** no change to `claude-sonnet-5-5` pinning, thinking/effort, prices, or the wire payload for census and inclusion runs (M4-T30).
- **Run matrix:** still 52 priced Anthropic runs + 6 unpriced OpenAI rows (58 rows). The 2 hybrid runs stay in the 52 (`rq2_hybrid_check`, replicates `[0, 1]`). Their priced cost **rises** from US$5.8696 to US$7.6912 per run (all 19 core actors become Tier 1, §10), and they become executable.
- **Behaviour changes on existing runs:** (1) any run with Tier-3 agents (legacy strategies) loses marker lines from context and gets no Likert calls for Tier-3 agents; (2) `hybrid_core_remainder` no longer bands core agents; (3) `remainder_count > 0` with a non-hybrid strategy is now a 422; (4) a Likert-on run with a partial or malformed anchor set is now a 422 instead of silently running with missing rows. Census and inclusion runs: bit-identical.
- **Export:** no schema change, `EXPORT_VERSION` stays "17".

## 7. Acceptance criteria (testable behaviours)

All tests use synthetic fixtures, `LLM_PROVIDER=lmstudio` with blank `*_API_KEY`, and the faked HTTP layer (`tests/sonnet55_test_support.py::FakeAnthropicTransport`, which records every wire payload). Hybrid-run tests use a small fixture (e.g. 6 core + 3 remainder, 3 rounds) plus one 19 + 5, 20-round run. Concurrency cap 1, and comparisons keyed by `(round, agent_id, call_site)`.

**L — Likert skip**
- M4-T1 Tier-3 agents (hybrid remainder **and** a legacy-strategy Tier 3) get zero `likert_round_end` calls and zero `agent_round_likert` rows; each eligible agent gets exactly one call per round.
- M4-T2 Inactive actors get zero Likert calls and rows (pins existing M-ROSTER behaviour); an agent inactive in round 3 and active in round 4 has a row in 4 only.
- M4-T3 Skipping Tier 3 does not change eligible agents' Likert prompts: the captured Likert payload for each core agent is byte-identical between `remainder_count=0` and `remainder_count=5`.

**A — fail-closed anchors**
- M4-T4 Likert on and scenario has no anchors → 422 on **both** preflight and queue; zero experiment / run rows; zero LLM calls.
- M4-T5 Likert on, scenario declares `support` (6 labels) and `resistance` (5 labels) → 422 naming `resistance` on preflight and queue (not silently dropped). Likert off with the same scenario loads and runs exactly as before.
- M4-T6 Persona-level anchors malformed for an eligible agent → 422 naming the agent; the same malformed anchors on a Tier-3 agent → allowed (that agent never gets Likert).
- M4-T7 Runtime defence: anchors made invalid mid-run (monkeypatch) → run ends `failed`, `failure_reason` starts `likert_anchor_missing`; no warning-and-continue.
- M4-T8 `study_matrix` validation: a case whose scenario lacks valid anchors with the Likert invariant true → validation error naming the case, exit 1, nothing priced.

**H — hybrid tiering and remainder guards**
- M4-T9 `hybrid_core_remainder`, 19 synthetic core actors across ≥ 3 role levels (the demo fixture: 4 role levels with 5/5/5/4 actors) + `remainder_count=5`: `tier_list == [1]*19 + [3]*5`; no core Tier 2/3; `sampling_audit` rationale for core agents states Tier 1. (Before the change: 5/5/9 among core.)
- M4-T10 Roster CSV `fidelity_tier` 2 or 3 on a core agent under hybrid → 422 before any LLM call; same CSV under `role_stratified` unchanged.
- M4-T11 `remainder_count > 0` with each of `full_census`, `role_stratified`, `posture_maxvar`, `network_centrality`, `role_stratified_inclusion`, `network_priority`, `random_inclusion` → 422, zero LLM calls, no rows; with `hybrid_core_remainder` → accepted. `remainder_count=0` with hybrid → accepted.
- M4-T12 Legacy strategy tiering is unchanged for `full_census`, `role_stratified`, `posture_maxvar`, `network_centrality` (`sampling_audit` golden vs `74824e2`).

**V — visibility**
- M4-T13 In a hybrid run (both `visibility_policy=broadcast` and `network_bounded`), scan **every** captured wire payload (all call sites: speaking, Likert, round-summary-bearing prompts, system and user text) for `Tier 3`, `TIER 3`, `heuristic state update`, and each remainder agent's name: zero hits.
- M4-T14 `round_summaries.summary_text` for every round has no remainder line; the window-audit `spoke_by_round` still lists remainder agents (they did take heuristic turns).
- M4-T15 Audit trail intact: `agent_turns` still has one Tier-3 row per remainder agent per active round (`fidelity_tier=3`, `effective_provider='heuristic'`, 0 tokens), and the export transcript includes them (`tests/test_iteration23.py` l. 147 unchanged).
- M4-T16 Window displacement: with remainder rows interleaved in the last-k window, a core agent's peer-context turn set equals that of the `remainder_count=0` run (same prior core turns, same count).
- M4-T17 `render_rater_transcript` for a hybrid run has no remainder rows; census output unchanged.
- M4-T18 Baseline context union (`context_union._peer_rows_for_agent`) excludes Tier-3 rows.

**I — inertness canary (the pre-reg l. 270 claim)**
- M4-T19 Same fixture, seed and replicate: hybrid `remainder_count=0` vs `remainder_count=5` (and 1, 10): for every core agent and round the full set of captured wire payloads is byte-identical, and the core agents' `agent_turns` rows (interaction type, target, response) are identical.
- M4-T20 In every round the last LLM speaker has `meeting_note` for any `remainder_count`; remainder rows come after all LLM rows.
- M4-T21 `compute_interaction_last_k` inputs are the LLM-roster counts: for a 6-core fixture, rounds 2–3, the first-speaker window is identical for `remainder_count` 0 and 5.
- M4-T22 `active_agents_per_round` export for a hybrid run reports the documented-core count, not core + remainder; remainder count appears separately (if the existing export mixes them, the builder fixes it and the closeout says where).

**C — preflight and cost (offline)**
- M4-T23 Hybrid preflight (19 core + `remainder_count` R, Likert on) equals the census 19 × 20 preflight for R in {1, 5, 10, 20} (relative check, any Settings), and at the default settings equals US$7.6912 per run (`llm_max_tokens` 1024; computed with the repo's estimator, §10). On `74824e2` the same hybrid roster prices below census (banded, US$5.8696), so this test fails on main.
- M4-T24 Windowed census (9 agents, 15 rounds, windows 7/8/7): headline preflight Likert turns = sum of eligible agent-rounds (110, not 135); speaking turns unchanged (135); per-run headline US$2.4794 at default settings (US$2.7324 before). [S7 a]
- M4-T25 Single-author preflight unchanged (golden). `git diff` shows no change under `backend/src/senna_backend/spend/`.

**M — matrix**
- M4-T26 Hybrid cell without `remainder_count` or with 0 in a study-labelled matrix (an unlabelled matrix keeps `remainder_count` optional, default 0, so the M-SAMPLING M2 expansion test is unaffected) → validation error; `remainder_count` on a non-hybrid cell → validation error; with R ≥ 1, expansion count stays 52 + 6 unpriced and the hybrid runs' `agent_limit = 19 + R`.
- M4-T27 Dry-run prices a hybrid cell at the census price for every R, writes nothing to the ledger, makes zero network calls. Each hybrid run's `config_snapshot.matrix` has `remainder_count`.
- M4-T33 Dry-run of a temp copy of `docs/examples/m_sampling_matrix_prereg_shaped.yaml` whose hybrid cell has `remainder_count: 5`, `--fx 1.28`: prints `total_usd=234.0441` for the 58 rows (52 priced rows sum US$217.7934; hybrid rows `est=$7.6912`; every other row identical to the `74824e2` dry-run: US$214.1502 − 11.7392 for the other 50 rows), `matrix_reserve_usd=468.0882`. Pins §10.1 item 5.
- M4-T34 The repo's own example `docs/examples/m_sampling_matrix_prereg_shaped.yaml`, as edited by the builder, expands with zero validation errors for a study-labelled matrix (it carries `remainder_count: 5` on `rq2_hybrid_check`).
- M4-T28 `--provider lmstudio` end-to-end on a synthetic matrix with a hybrid cell completes with zero paid calls and only the guard's existing `exempt_free` ledger events at `usd_micro=0`.
- M4-T29 A paid hybrid batch still reaches `gate_batch_or_refuse` before any `experiments` / `simulation_runs` row is written (refused batch → zero rows); no new `queue_simulation_run(skip_spend_gate=True)` path (route/CLI audit, same as M-SAMPLING X1). The string `hybrid_requires_m4` is no longer emitted. [S8 a]

**R — regression and safety**
- M4-T30 Census and `random_inclusion` runs: captured wire payloads byte-identical to `74824e2` (golden); no change to census `sampling_audit`, speaking order or `inclusion_draw`.
- M4-T31 Full suite: no new failure beyond Roach's 17 baseline. The only existing tests that legitimately change: `tests/test_iteration24.py` l. 32 (`[1, 2, 3, 3]` → `[1, 1, 3, 3]`) and `tests/test_m_sampling_matrix.py` l. 571–583 (M10). The tester lists every other literal it touches.
- M4-T32 Sentinel key never appears in outputs, snapshots or logs.

## 8. Files in scope

Add: `docs/handoffs/HANDOFF_SENNA_M4.md`, `docs/iterations/senna-m4-closeout.md`, `docs/examples/m4_hybrid_demo_matrix.yaml` (synthetic; `remainder_count: 5`), `docs/research/M4_SPEC.md` (this file, committed with `m4-spec`; do not re-add).

Change: `simulation/likert.py` (eligibility helper, anchor validator), `simulation/orchestrator.py` (Likert caller l. 1830–1868; runtime raise l. 471–480; plan roster l. 1129; `last_k` args l. 1189–1196; summary site l. 1953), `simulation/sampling_strategy.py` (hybrid banding l. 90–132), `simulation/run_roster.py` (no remainder with inclusion), `simulation/preflight.py` (Likert count l. 133 and adjusted block), `simulation/rater_transcript.py` / `db/repo.py` (`get_recent_interactions`, `get_turns_for_round`, `get_agent_turns_for_rater`), `scenarios/registry.py` (+ persona parsing; `likert_anchor_invalid`), `api/simulations.py` (validator l. 608–625; anchor checks in preflight and queue; shared Likert-count helper), `agent/orchestrator.py` (validator + message l. 90–121), `study_matrix.py` (`remainder_count`, anchor validation, agent_limit), `scripts/run_study_matrix.py` (drop refusal l. 507–510), `docs/examples/m_sampling_matrix_prereg_shaped.yaml` (add `remainder_count: 5` to the `rq2_hybrid_check` cell so a study-labelled dry-run of the example still validates), `CLAUDE.md` / `docs/SESSION_STATE.md` (one line each).

**Not touched:** `scenarios/validate.py` (upload-time check already exists), `spend/`, `economics.py` price rows, `api/experiments.py` (already carries `remainder_config`), `export_bundle.py` (`EXPORT_VERSION` stays "17"), frontend, `backend/tests/` (the tester owns tests).

## 9. Don'ts

- No paid calls, no network in tests, no secrets, never open `backend/.env`.
- Synthetic data only. No MOE, School S, Ahn or CIEPSS names, text, roles or network.
- Do not change census or inclusion-strategy behaviour or wire payloads, the spend guard, ledger, FX, or any price row.
- Do not change the Likert prompt text, the anchor wording, or the six-point mapping.
- Do not delete Tier-3 `agent_turns` rows or stop writing them; hide them from context only.
- Do not edit the pre-registration or anything in `senna-sstrf-study`.
- Do not fix this by filtering text after the fact (regex on `Tier 3`): filter at the query, before `LIMIT`.
- Do not touch `llm_provider=hybrid` routing.
- No merge, no deploy, no force-push, no rebase of pushed commits, no `git reset --hard`, no `git clean`. Do not write or edit tests.

## 10. Cost (free preflight; no calls)

Computed on 5 Dec 2026 (tables) with the repo's own estimator at `74824e2` (`simulation/preflight.py::estimate_run_preflight`, `spend/reserve.py::gate_reserve_usd_micro`), defaults (`llm_max_tokens` 1024, `peer_context_max_chars` 1200, `working_memory_last_k` 2), Likert on, `claude-sonnet-5-5` profile, FX 1.28 (ledger, per `M_SAMPLING_SPEC.md` §10). Script `/workspace/senna/m4/m4_cost_check.py`; output `m4_cost_check_output.json`. I did not read Roach's `backend/.env`; if it sets `LLM_MAX_TOKENS` the Roach figures differ. The estimator is a heuristic (2,500 input tokens per turn; output = `llm_max_tokens` ÷ 2), not a measurement.

| Hybrid check run, 19 core × 20 rounds | LLM turns | US$ per run (current estimator) | 2 runs US$ | 2 runs S$ | Overstated vs census per run |
|---|---:|---:|---:|---:|---:|
| Census (reference) | 760 | 7.6912 | 15.38 | 19.69 | n/a |
| + 1 remainder | 780 | 7.8936 | 15.79 | 20.21 | +0.2024 |
| + 5 remainders | 860 | 8.7032 | 17.41 | 22.28 | +1.0120 |
| + 10 remainders | 960 | 9.7152 | 19.43 | 24.87 | +2.0240 |
| + 20 remainders | 1,160 | 11.7392 | 23.48 | 30.05 | +4.0480 |

- **What M4 changes in money (corrected in v2):** the v1 draft said "nothing". That was wrong. Today's merged matrix prices the hybrid cell **below** a census (US$5.8696 per run, banded; §10.1). After M4 every core actor is Tier 1 and the remainder costs nothing, so the cell is priced at the census price, **US$7.6912 per run**, whatever the remainder count. Net effect on the study-shaped matrix: +US$1.8216 per hybrid run, **+US$3.6432 for the 2 runs** (≈ +S$4.66); reserve +US$7.2864 (2× at margin 1.00). Totals before and after are in §10.1. The table above shows what the *current* estimator would charge once a remainder is added to an un-banded 19-actor run (+US$0.2024 per remainder per run, all of it phantom Likert), which M4 removes.
- **Isolating Likert:** at 5 remainders the Likert component is US$4.8576 per run; the remainder's share of it is the whole overstatement (US$1.012).
- **Real spend with no skip:** each remainder would cost one billed Likert call per round (20 per run). The estimator prices that at US$0.2024 per remainder per run. With the skip: zero. The two hybrid runs are inside the matrix reserve either way.
- **Windowed School S (S7 a, Likert only):** headline per run falls from US$2.7324 to US$2.4794 (−US$0.253; 25 fewer Likert turns at US$0.01012 each). Over the 10 School S simulation runs (6 census + 4 paraphrase) that is −US$2.53 (≈ −S$3.24) of *estimate* and about −US$5.06 of reserve (2× at margin 1.00). Estimate only; the code already skips inactive actors. If S7 (c) were also chosen (speaking turns window-adjusted too, the repo's existing `active_window_adjusted` figure) the per-run headline would be US$2.2264 (−US$0.506; −US$5.06 over 10 runs).
- **Pre-reg §13.2 basis:** 2 × US$9.50 = US$19.00 (S$24.32), measured Arc 12 tokens × 1.3. Estimator: US$15.38. Both unmeasured for Sonnet 5.5 hybrid.
- **Unknown:** the real Ahn windows (priced unwindowed), the real notional `remainder_count`, measured tokens for any hybrid run (rehearsal gives the real number).
- **Budget:** no change to the S$2,100 cap or the S$1,400 envelope. No paid run is needed to build or test M4; paid hybrid checks need Mark's explicit yes after 1 Jan.

### 10.1 Reconciliation: US$216.77 (M-SAMPLING estimator script) vs US$230.4009 (merged matrix dry-run)

Both were re-run offline on 5 Dec 2026 on a read-only box clone at `74824e2` (`LLM_PROVIDER=lmstudio`, blank API keys, temp ledger, FX 1.28, no network, no LLM call). Scripts and output: `/workspace/senna/m4/m4_cost_reconcile.py`, `m4_cost_reconcile_check.py`, `m4_cost_reconcile_output.json`. Command for the runner side: `uv run python ../scripts/run_study_matrix.py ../docs/examples/m_sampling_matrix_prereg_shaped.yaml --dry-run --fx 1.28 --ledger <temp>`; it prints `runs=52 priced (Anthropic) + 6 unpriced (OpenAI) = 58 rows | total_usd=230.4009 total_sgd=294.9132`, reserve US$460.8018.

**1. The two totals count different things.** US$230.4009 is **all 58 rows**: 52 priced Anthropic runs (US$214.1502) **plus the 6 unpriced OpenAI rows (US$16.2507)**. The older US$216.77 counted the 52 priced runs only. Compare like with like: 52 priced vs 52 priced is US$216.7692 vs US$214.1502 (the matrix is US$2.6190 *lower*); 58 rows vs 58 rows is not available from the old script (it did not price OpenAI).

**2. Per-cell basis, same Settings (`llm_max_tokens` 1024, defaults), same profile `anthropic_sonnet_5_5`, same Likert-on invariant, same horizons (15 / 20) and agent limits (9 for RQ1, 19 for RQ2):**

| Cell | Runs | Old script US$/run | Matrix dry-run US$/run | Difference US$ (all runs) | Cause |
|---|---:|---:|---:|---:|---|
| rq1_census, rq1 paraphrase p1/p2 (9 × 15) | 6 + 4 | 2.7324 | 2.7324 | 0 | same |
| rq1_single_author (9 × 15) | 6 | 0.9052 | 1.0759 | **+1.0242** | Old script fed School S roster windows (7/8/7 active of 9) to the single-author estimate. The matrix's synthetic case has all 9 actors active in all 15 rounds (`active_from_round: 1`, `active_until_round: 15`), so no windows are applied. Re-derived: `counts=[7]*5+[8]*5+[7]*5` gives 0.9052; `counts=None` gives 1.0759. |
| rq2_census, rq2 paraphrase, rq2_single_author (19 × 20) | 6 + 4 + 6 | 7.6912 / 3.1426 | 7.6912 / 3.1426 | 0 | same |
| rq2 role_stratified / network_priority / random_inclusion (10 of 19) | 18 | 4.0480 | 4.0480 | 0 | same |
| rq2_hybrid_check (19 core × 20) | 2 | 7.6912 | 5.8696 | **−3.6432** | Old script assumed 19 Tier-1 actors. The matrix path calls `build_preflight_response`, which applies the `hybrid_core_remainder` role-level banding (5 Tier 1, 5 Tier 2, 9 Tier 3 among the 19 documented actors of the synthetic fixture): 580 LLM turns (200 speaking + 380 Likert), 180 heuristic turns. Re-derived: `tiers=[1]*5+[2]*5+[3]*9` gives 5.8696; `[1]*19` gives 7.6912. |
| 6 OpenAI rows (`rq2_openai_*`, unpriced) | 6 | not priced | 3.8456 (census) / 1.5713 (single-author) | +16.2507 (in the 58-row total only) | `openai_default` with `llm_provider=anthropic` resolves its frontier profile to the default Anthropic id (`claude-haiku-5-5`, pricing key `anthropic_haiku_4_5`, US$1 / US$5 per MTok), exactly half the Sonnet 5.5 rate (US$2 / US$10), so 7.6912 / 2 = 3.8456 and 3.1426 / 2 = 1.5713. The spend guard separately flags the real billing key `openai` (gpt-4o-mini, US$0.15 / US$0.60) as `price_unverified`, so the rows are `unpriced` and cannot execute until that price is verified. Treat the US$16.2507 as an estimator artefact, not a quote. |

**3. Arithmetic.** 216.7692 + 1.0242 − 3.6432 = **214.1502** (52 priced, matrix). 214.1502 + 16.2507 = **230.4009** (58 rows). 230.4009 − 216.7692 = 13.6317 = 16.2507 − 2.6190. (The brief's 13.6309 used the rounded 216.77.) At FX 1.28: 214.1502 → S$274.11; 230.4009 → S$294.9132; reserve 2× = US$460.8018 (S$589.8263).

**4. Not causes (checked, equal on both sides):** settings and token caps, agent limits, Likert, horizons, replicate counts, inclusion cells, paraphrase cells, FX.

**5. After M4 (predicted from the same estimator; M4-T33 pins it):** with `remainder_count: 5` on the hybrid cell, each hybrid run prices at 7.6912 (all 19 core Tier 1, remainder free, no remainder Likert): 52 priced = 214.1502 − 11.7392 + 15.3824 = **US$217.7934** (S$278.78); 58 rows = **US$234.0441** (S$299.58); reserve 2× = US$468.0882 (S$599.15). The example case has no activity-window variation, so S7 (a) does not move any matrix-example figure; it moves only real windowed fixtures (School S: −US$0.253 per census run, above).

**6. For Mark's budget view:** the hybrid cell is the only matrix row whose price goes **up** with M4 (+US$3.6432 over 2 runs). The pre-reg §13.2 illustration (2 × US$9.50 = US$19.00) is unmeasured for Sonnet 5.5 and is not changed.

## 11. Conflicts and pre-reg deviations to flag

**Conflicts (plan vs pre-reg vs code)**
- **C1. M4 is defined three ways** (v3 platform gap, pre-reg l. 704, schedule), and "M4" is reused in repo docs and in M-SAMPLING's own test IDs. Role-group Likert summaries exist in the first only. Decision S1.
- **C2. The pre-reg inertness claim (l. 270) is false in current code** and l. 276 names only two of at least five leak channels: (i) marker rows in peer context and Likert history; (ii) the same rows in round summaries (not named); (iii) `LIMIT`-window displacement of real turns (not named); (iv) remainder takes the `meeting_note` slot and turns the last core agent's turn into a `reply` (demonstrated; not named); (v) rater packets (not named). Decisions S5, S6.
- **C3. "Two required fixes" (l. 184) vs three actions (l. 276/711).** The banding action is the one that changes the generative process most (9 of 19 demo actors would be Tier 3 today).
- **C4. "Fail closed" (l. 704) vs code:** runtime warn-and-continue (`orchestrator.py` l. 471–480); queue check only for empty anchors (`simulations.py` l. 1502–1506); malformed constructs silently dropped (`registry.py` l. 203–211); no preflight or matrix check. Decision S3.
- **C5. "Every active LLM agent gets Likert" (l. 403, D8 l. 956) vs code that includes Tier 3, and vs banding that makes core agents Tier 3** (so a naive Tier-3 skip would remove Likert from documented core actors). The banding fix must land with the skip. Decisions S2, S4.
- **C6. M-SAMPLING S10 refusal is CLI-only**, the API path does not refuse hybrid, `hybrid_execute_refused` is never set, and the matrix hybrid cell has no remainder (its dry-run price is the banded US$5.8696, §10). Decision S8.
- **C7. Remainder is not tied to the hybrid strategy:** `full_census` + `remainder_count>0` gives **Tier-1 (paid LLM) remainder agents** and inclusion runs get Tier-3 remainder, contradicting pre-reg l. 181. A latent cost and validity hazard independent of M4. Decision S4.
- **C8. Word collision:** `llm_provider="hybrid"` (LM Studio + Claude routing, `routing_policies.py`, `v3_platform_gap.md` l. 83) is unrelated to hybrid core-remainder sampling. `single_author_baseline` refuses `llm_provider=hybrid` (`simulations.py` l. 729–730). Not changed here.
- **C9. Doc hygiene:** repo `CLAUDE.md` Arc 12 row says "pre-reg signed 2026-08-25". That is the v2 pre-reg (pre-reg §0.2). v3.2 is unsigned (DEV-1). Not edited here (the builder only adds one line).
- **C10. Stale text (ride-along):** `agent/orchestrator.py` l. 118 error text omits the 3 inclusion values. Fixed in §5.3 because that validator is edited anyway.

**DEV-style entries for the unsigned v3.2 changelog** (FINAL with the (a) picks; added to `PREREG_V3_2_CHANGELOG_DRAFT.md` on 5 Dec 2026 as DEV-10 to DEV-12; all are pre-signature wording or implementation clarifications, none changes a cell, N, horizon or inclusion size):

- **DEV-10: Hybrid visibility surfaces (S5 a, decided).**
  - Pre-reg section affected: §7.2 l. 276, §14.2 l. 711.
  - What changed: the pre-reg names two surfaces (peer context, Likert history). The build hides Tier-3 rows from all prompt-bearing surfaces (peer context, Likert history, round summaries, baseline context union) and from rater packets, at the query level (before the `LIMIT`).
  - Why: with only the two named surfaces, remainder rows still reach core agents through round summaries and displace real turns.
  - Impact on validity or blinding: none negative; implements the stated intent. Classification: wording addition to §7.2 / freeze-object note.
- **DEV-11: Interaction planning excludes remainder (S6 a, decided).**
  - Pre-reg section affected: §7.2 l. 270 ("cannot change any scored output").
  - What changed: interaction types, reply targets and first-speaker window size are computed over LLM speakers only, so a remainder cannot take the `meeting_note` slot from the last core agent.
  - Why: demonstrated leak (§4). Without it the l. 270 sentence is false.
  - Classification: implementation of an existing claim. (S6 (b) was not chosen, so no pre-reg rewording is needed.)
- **DEV-12: Likert skip and anchor checks are broader than the pre-reg row (S2 a, S3 a, S4 a, decided).**
  - Pre-reg section affected: §14.2 l. 704, §10 l. 403.
  - What changed: the skip applies to **every** Tier-3 agent under every strategy (not only synthetic remainder); anchor validation runs at preflight, queue, matrix validation and runtime, and a malformed construct is an error instead of being dropped. `hybrid_core_remainder` no longer bands core actors and refuses `remainder_count > 0` for any other strategy.
  - Impact: none on confirmatory census / inclusion cells (they have no Tier 3 and valid anchors). Changes only exploratory legacy runs. Classification: freeze-object note; record the strategy semantics in the manifest.
- **Freeze-object note:** the real notional `remainder_count` (pre-reg l. 270, M8) is chosen at freeze; this PR ships only a synthetic demo value (5). It is never attributed to Ahn.

## 12. Decisions (all eight DECIDED by Mark, 5 Dec 2026, 12:13 SGT: option (a) on S1–S8; ★ marks the chosen option)

| ID | Choice | Options | Recommendation |
|---|---|---|---|
| S1 ✔ (a) | Scope and definition of "M4 + hybrid visibility" | (a) ★ the pre-reg v3.2 reading: Likert skip + fail-closed anchors + M-hybrid-visibility, one PR (bundle B); role-group Likert summaries dropped (v3.2 row does not list them; float cohort summaries already exist, pre-reg l. 401); (b) (a) plus role-group **Likert** summaries from `v3_platform_gap.md` (adds export fields and a version bump, size up); (c) two PRs (M4 first, hybrid-visibility second) | (a): matches the unsigned pre-reg, saves a test cycle, and role-group Likert is analysis, not a precondition for the hybrid check. If you want (b) it should be its own later milestone. |
| S2 ✔ (a) | Likert skip rule | (a) ★ skip every Tier-3 agent (any strategy) and inactive actors; (b) skip only synthetic remainder and inactive actors | (a): matches "fidelity Tier 3 / synthetic remainder" (l. 704) and D8, and removes the case where a Tier-3 core agent bills Likert. No confirmatory cell has Tier 3 besides the hybrid remainder. |
| S3 ✔ (a) | Fail-closed anchors | (a) ★ validate at preflight, queue, matrix and runtime; a declared construct with ≠ 6 labels is an error; required constructs = what the fixture declares; (b) queue and runtime only; (c) runtime only (raise instead of `continue`) | (a): a preflight must not price a run the queue refuses, and the matrix must not price 52 runs on a fixture that would fail at run 1. The three default constructs are enforced by the M-anchors freeze gate, not here, so synthetic fixtures with other construct names still work. |
| S4 ✔ (a) | Hybrid core tiering and remainder guards | (a) ★ change `hybrid_core_remainder` in place: core all Tier 1, refuse core tier overrides, `remainder_count > 0` only with hybrid; (b) new value `hybrid_core_remainder_inert`, legacy unchanged; (c) keep banding behind a flag | (a): the pre-reg maps the cell to `hybrid_core_remainder` (l. 184) and (b) would leave the broken banding runnable by mistake in a study. Cost: edit one existing test (`test_iteration24.py` l. 32). Also closes C7 (paid LLM remainder under `full_census`). |
| S5 ✔ (a) | What is hidden, and how | (a) ★ query-level filter (before `LIMIT`) for peer context (both paths), Likert history, round summaries, context union and rater packets; Tier-3 rows stay in `agent_turns` and exports; (b) pre-reg minimum: peer context + Likert history only; (c) stop writing Tier-3 rows | (a): (b) leaves the marker in round summaries and lets remainder rows displace core turns; (c) loses the audit trail that the "zero remainder API cost" check relies on. |
| S6 ✔ (a) | Make remainder truly inert for interaction planning and window size | (a) ★ plan and `last_k` over LLM speakers only; (b) don't, and reword pre-reg l. 270 plus disclose in §18 | (a): small, testable (M4-T19–T21), and it is the only way the "cannot change any scored output" sentence is true. (b) is cheaper but weakens a claim the consultant review asked us to check (`FABLE_RESPONSE_MEMO.md` row 8: "Check whether core agents can see the remainder. If not, report hybrid as cost only"). |
| S7 ✔ (a) | Preflight accuracy | (a) ★ headline **Likert** turns = active, non-Tier-3 agent-rounds (hybrid with R>0 = census price; windowed School S −US$0.253/run); (b) exclude Tier 3 only, keep ignoring windows; (c) (a) plus window-adjust the **speaking** turns too (School S −US$0.506/run; beyond M4's remit); (d) leave the formula | (a): the code genuinely skips these Likert calls, so the estimate and the reserve should match. It lowers some estimates, not the caps. `M_SAMPLING_SPEC.md` kept the formula out of scope "until M4", so this is the milestone for it. (c) is a separate, pre-existing overstatement; take it only if you want it. Spend guard untouched. |
| S8 ✔ (a) | Hybrid cell in the matrix, and the `hybrid_requires_m4` refusal | (a) ★ lift the refusal at merge; hybrid cell takes `remainder_count` (≥ 1 required when study-labelled), `agent_limit = core + R`, demo R = 5; real R chosen at freeze; execution still behind the batch gate, study label and sha confirmation; (b) keep the refusal until the M8 freeze manifest exists | (a): M-SAMPLING S10 said "until M4 + M-hybrid-visibility merge", which is this PR. The two hybrid runs cannot be rehearsed otherwise. Paid execution still needs your explicit yes and 1 Jan funds. |

**Not a decision now:** the real notional `remainder_count` (a freeze object; pre-reg l. 270). The cost table (§10) shows it does not move the price once M4 lands.

**Consequences of the picks the builder must not re-open:** S1 a (no role-group Likert summaries, no export fields, no `EXPORT_VERSION` change); S2 a (skip applies to every Tier-3 agent); S3 a (anchors validated at preflight, queue, matrix and runtime); S4 a (`hybrid_core_remainder` changed in place); S5 a (query-level filter, Tier-3 rows stay written); S6 a (plan and `last_k` over LLM speakers); S7 a (Likert-only count; speaking turns not window-adjusted); S8 a (refusal lifted; `remainder_count` required ≥ 1 for a study-labelled hybrid cell).

## 13. What I did not verify

- No test suite was run. I ran the repo's estimator and three small read-only demos (banding, remainder tiers, interaction plan) on a box clone at `74824e2` with `LLM_PROVIDER=lmstudio` and blank keys, no network calls to any model API. Scripts and output are in `/workspace/senna/m4/`.
- Whether the `active_agents_per_round` **export** includes remainder agents (M4-T22 covers it); only the count passed to the orchestrator and preflight was traced.
- The real Ahn fixture (roles, windows, network) does not exist in the repo; hybrid banding was measured on the synthetic 19-actor demo only.
- Roach's `backend/.env` was not read.
- The post-M4 matrix figures in §10.1 item 5 (US$217.7934 / US$234.0441 / reserve US$468.0882) are **predicted** from the estimator (hybrid = census when the remainder has zero speaking and zero Likert turns), not run. M4-T23 and M4-T33 are the checks. The US$16.2507 for the 6 OpenAI rows is the estimator's figure under a default Anthropic frontier profile, not a provider price.
- The 17-failure baseline of Roach `main` is from the parent's record; I did not re-run the full suite.
