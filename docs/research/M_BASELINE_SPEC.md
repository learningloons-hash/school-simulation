# M-BASELINE: single-author baseline runner + simulation peer-window order fix (DRAFT v2)

**Repo:** [learningloons-hash/school-simulation](https://github.com/learningloons-hash/school-simulation) (public)
**Milestone:** M-BASELINE. The pre-reg calls this **M-baseline** (§14.2 table, l. 709). It is a research/platform milestone, not a numbered UX Arc.
**Status:** **DRAFT v2, decisions locked (Mark, 30 Nov 2026; §13).** Nothing built, pushed or opened. No PR exists. No paid API calls were made in drafting.
**Scope:** two parts in **one branch and one PR**:
- **Part A** (§2A): the simulation-arm peer-window order fix (Option B).
- **Part B** (§2–§10): the single-author baseline runner.
**Branch (proposed):** `m-baseline-single-author`, cut from `main` @ `161bc53` (merge of PR #21, M-DEPS).
**PR (proposed):** one branch, one PR against `main`, covering Parts A and B. Mark merges. The builder does not merge or deploy.
**Tests (proposed):** written by an independent tester (Claude Code, `M_BASELINE_TEST_HANDOFF.md`) in a separate PR on branch `m-baseline-tests`. The builder writes no tests and never edits that branch.
**Builder brief:** `M_BASELINE_BUILDER_BRIEF.md`.
**Drafted:** 2026-11-25; **updated 2026-11-30** (Asia/Singapore, UTC+8). Code refs were read at `161bc53`; line numbers are from that commit. Pre-reg refs are to `docs/research/PREREG_SENNA_SSTRF_V3_2_FROZEN_CANDIDATE_2026-11-13.md` on branch `prereg-v3-2-drafts` of `learningloons-hash/senna-sstrf-study` (byte-identical to the box copy `/workspace/senna/PREREG_SENNA_SSTRF_V3_2_DRAFT.md`, 165,721 bytes). Anything marked **[unverified]** was not read in code or docs.
**Data rule:** synthetic and de-identified data only. Do not put the School S or Ahn fixtures, names, or paper text into this PR. Examples use synthetic names.
**Companion file:** `M_BASELINE_DEVIATIONS.md` (every place this spec departs from, corrects, or goes beyond the v3.2 text).

> **Signature status — read first.** The v3.2 file is headed **"STATUS: DRAFT — UNSIGNED"** and **"Do not sign yet. Consultant review: GO conditional on §19 (Fable, 13 November 2026)."** (l. 3–15; §19 l. 823–835, status row "UNSIGNED. Do not sign yet."; "Signed by (Mark) | —"). It is not a signed pre-registration. So the changes in `M_BASELINE_DEVIATIONS.md` are **pre-signature text changes**. §15.1's amendment rule ("after signature, require a new signed version") is not yet triggered. They still have to be written into v3.2 (or a v3.2.1 changelog) **before** Mark signs, and before any confirmatory output, because the single-author baseline specification is a §15.1-listed element.

---

## 1. Purpose and pre-registration references

### 1.1 Purpose

Add a **single-author baseline arm** to the platform. For each round, **one model call** writes **every active actor's turn**. It uses the same scenario, personas, roster windows, schedule, interaction plan, model pin and output format as a simulation run, and it sees exactly the information the agents collectively see that round. The output is a run in the same DB tables and transcript format as a simulation, so the two arms can be put into one arm-blind rater pool.

The **only manipulated variable** is this: one author writes all turns in one completion per round, versus separate agents each writing one turn from their own window (Mark, 25 Nov 2026). **Quality is the primary research question**, and the baseline stays the v3.2 comparator.

### 1.2 Pre-reg traceability (verbatim quotes)

| Pre-reg ref (line) | Requirement (verbatim) | Spec section |
|---|---|---|
| §10.2 Purpose (l. 429) | "Provide a comparator so that a high correspondence rate on true items cannot be read, on its own, as evidence that the *simulation* (multi-agent interaction) produced the finding. The baseline uses the same model, the same fixture, and — in v3.2 — **the same policy-event schedule and activity windows** the agents see." | §1, §2, §3 |
| §10.2 Method (l. 433) | "For each repeat, one call **per round** writes **every active agent's turn** for that round, on the same schedule and activity windows as the matching simulation cell. The single author sees the **same context window as the agents**, and this is frozen: the last two rounds (`working_memory_last_k` = 2), capped peer context (`peer_context_max_chars` = 1200), and round summaries (`round_summary_enabled` = true). The author does **not** see the whole prior transcript." | §2, §3 (see **DEV-2, DEV-3**) |
| §10.2 Method (l. 433) | "The output is packaged as a transcript in the **same rater-packet format** as a simulation trial (no arm label, no replicate or model id visible to the rater, and **no Likert or float-state exhibits**). There is no multi-agent orchestration, no per-agent LLM turn, no remainder, and no Likert loop." | §3, §5, §6 |
| §10.2 Rehearsal watch (l. 435) | "The frozen default gives the single author about 1,200 characters of capped peer context (`peer_context_max_chars` = 1200) while writing up to 19 turns in a round. … The ≥70% trigger is evaluated only once at least **10 arm guesses** have been collected … If, on that set of at least 10 guesses, arm-guess accuracy is **70% or higher**, **widen the author's window before signing**." | §2.6, §6, D3 (see **DEV-3**) |
| §10.2 Cells (l. 439–441) | "School S (RQ1): six repeats, fixed 15 rounds, same windows. Ahn census (RQ2): six repeats, fixed 20 rounds, same windows and the same frozen 7 / 5 / 4 allocation. OpenAI arm: three single-author repeats on the pinned OpenAI model, Ahn 20-round census schedule, analysed separately (D32)." | §7, §8 |
| §10.2 Prompt (l. 443) | "Same thinking/effort pin on the Anthropic baseline as on the Anthropic simulation. The prompt may name the programme type and the documented actors and starting conditions, and it **must** include the policy-event schedule and activity windows. It must **not** list the true items or contrast pairs, must **not** mention "correspondence," and must **not** quote the findings sections of the papers. Exact wording is a freeze object." | §3.2, §11 |
| §10.2 Platform (l. 451) | "This arm needs a logged **single-author baseline runner** (M-baseline): one request per round, all active agents' turns in that completion, the frozen two-round capped window, frozen payload written to the export, N repeats, transcript export compatible with rater packets and stripped of Likert and float exhibits." | Whole spec |
| §10.2 Cost (l. 453) | "Tokens are **unmeasured**. … the preflight token count is the real number. … No study-labelled baseline batch is queued without a preflight that still fits remaining budget." | §9 |
| §10.1 (l. 414) | "Packets in the confirmatory pool are **blind to arm** (simulation or single-author baseline) and do not show replicate IDs, model ids, sampling strategy, Likert or float exhibits, or whether an item is the case or genre side of a pair." | §5, §6 |
| §10.1 (l. 413) | "**Likert and float-state exhibits are stripped from correspondence packets in both arms.**" | §5 |
| §10.1 (l. 416) | "After scores are locked, each rater **guesses each packet's arm** … Chance for a two-arm guess is 50%. A rehearsal decision rule for when accuracy is 70% or higher, evaluated only once at least 10 arm guesses have been collected, is in §10.2" | §6.3 (metadata only; the guess UI is M6) |
| §10.1 (l. 415) | "**If the two raters' weighted kappa is below about 0.4, correspondence is reported as unreliable**" | Out of scope (M6); listed so the export carries what M6 needs |
| §10.1 / §12 (l. 420, l. 507) | Positive control: "the control must reach **Ā ≥ 1.5** on case-side true items." Control packets "are **not** mixed into the arm-blind transcript pool." | §6.2 (packet pool rule) |
| §12 (l. 508) | "arms are called **different** only if \|Ā_A − Ā_B\| is **at least 0.25** **and** that gap **exceeds the larger of the two within-arm ranges**. Otherwise they are **indistinguishable**." | §6.3 (export carries arm + replicate for analysis, never in packets) |
| §12 (l. 510) | "If the single-author baseline is indistinguishable … this is reported as a **valid finding**: the simpler, cheaper tool suffices." | §1 (framing only) |
| §7 item 2 (l. 232) | "Platform mapping, **frozen for both the simulation and the single-author baseline**: `working_memory_last_k` = 2 (the last two rounds), `peer_context_max_chars` = 1200, and `round_summary_enabled` = true, all still subject to D17 (memory mechanisms off) and to the join/leave information rule." | §2 (see **DEV-3, DEV-5**) |
| §7.3 (l. 286) | "Every confirmatory and single-author export reports **active agents per round**." | §3.6, §8 |
| §7.3 Ahn table (l. 332) | "**One random draw under a frozen ID, held constant across all cells** (census, inclusion, hybrid checks, paraphrases, single-author baseline, and the OpenAI arm)." | §7 |
| §7.4 D17 (l. 342) | Memory mechanisms "are **off** for all confirmatory v3.2 runs, including paraphrases, the single-author baseline, and the OpenAI arm." | §2.1, §8 validation |
| §8 (l. 352–353) | "Every confirmatory **School S** simulation trial, single-author baseline, and RQ1 paraphrase cell runs a **fixed 15 rounds**." / Ahn "single-author baseline (including the OpenAI baseline repeats) … runs a **fixed 20 rounds**." `convergence_threshold` is **off**. | §8 validation |
| §9 D6/D32 (l. 389) | "A **separate pre-specified OpenAI arm** … **three RQ2 census 20-round simulation runs plus three single-author baseline repeats** at the OpenAI id pinned in the freeze" | §8 |
| §9 D20 (l. 391) | "Single-author baseline paraphrases are not required" | Out of scope |
| §11 (l. 473) | "On the current Claude client, no `seed` or `temperature` field is sent. The OpenAI-compatible client does send temperature and also sends no seed. In the engine, the replicate ID seeds speaker sampling, remainder noise, the frozen 7 / 5 / 4 draw …, and related local RNGs only." | §7 |
| §11 D34 (l. 477) | Technical failure "is recorded, reported, and **re-run once on the same replicate ID**. A second technical failure is reported as **missing and not replaced**." | §4.4 |
| §12 matrix (l. 525, 527, 534) | "RQ1 single-author baseline … fixed 15 … 6"; "RQ2 single-author baseline … fixed 20 … same 6 IDs"; "OpenAI single-author baseline … fixed 20 … 3 repeats" | §8 |
| §13 / §13.2 (l. 553–559, 605–644) | S$2,100 absolute ceiling; S$1,400 working envelope; S$700 reserve not pre-allocated; single-author illustration US$0.61 (School S) and US$1.52 (Ahn); recommended plan "about S$532"; 2× "about S$1,065". | §9 (see **DEV-4**) |
| §13.2 Ranked cuts (l. 658) | "Do not drop the single-author baseline, the second rater, the documented-report control, or the payload rehearsal to save money." | §12 |
| §14.2 M-baseline (l. 709) | "**Single-author** runner: one frozen call per round, all active agents' turns, same schedule, **same frozen two-round capped context window as the agents**, N repeats, transcript export compatible with rater packets and stripped of Likert and float exhibits. A **separate** one-prompt runner is retained for face-validity packets only … No orchestrator rounds, no Likert loop, no remainder. The author does not see the whole transcript." | Whole spec; the one-prompt runner is out of scope (§12) |
| §14.2 M5 (l. 705) | "Matrix fields must include single-author baseline … The guard uses the S$2,100 ceiling and does not silently spend the S$700 reserve." | §9.3 (hook only; M5 not built here) |
| §19 blocker 8 (l. 849) | Rehearsal "includes at least one single-author run per case under the frozen window" and applies the §10.2 ≥70% / ≥10-guess rule. | §9.4 |

### 1.3 What already exists on `main` @ `161bc53`

- **No single-author or baseline-arm code exists.** `rg -i "single.author|single_author|one.prompt|face_validity"` over `backend/` and `scripts/` returns nothing. The only `baseline` hits are the unrelated Arc 10/11 diagnostics (`diagnostics/arc10_baseline.py`, `arc11_ablation.py`).
- **No spend guard (M5) exists.** There is no budget, ceiling or remaining-budget code in `backend/src`. Preflight (`simulation/preflight.py`) only *warns* with an envelope.
- **No case-general rater-packet builder exists on the product repo.** `scripts/sstrf_scoring_evidence.py` (v2, CIEPSS-specific) has a reusable pattern: `FORBIDDEN_RATER_KEYS` (l. 39–54) and `assert_rater_payload_clean` (l. 162–183).
- M3 (Sonnet 5.5 pin) **is on `main`**: `llm/anthropic_request.py` l. 13–29 and `simulation/economics.py` l. 26–31 (US$2 / US$10). M-ROSTER (join/leave) is on `main` (`simulation/roster_windows.py`).

---

## 2. Context-matching rule (exact mechanics)

### 2.1 What one agent actually receives in code (verified)

All constants come from `config.py` and `simulation/orchestrator.py` at `161bc53`. Study settings are memory mechanisms off (D17), RAG off, Tier 1 actors.

| Item | Constant / rule in code | Ref |
|---|---|---|
| Own memory ("working memory") | The agent's own **last `working_memory_last_k` = 2 turns** (any earlier round), with state tags stripped, each clipped to `peer_limit`. These are **turns, not rounds**. | `config.py` l. 58; orchestrator l. 1266–1274, 1346–1349; `db/repo.py` l. 1037–1060 |
| Peer window size | `interaction_last_k = working_memory_last_k * 2` = **4** for every turn except the **first-assigned speaker** in rounds ≥ 2, who gets `min(12, max(4, len(agents) * (round_number − 1)))` in `full_round_robin`. `len(agents)` is the full roster, including inactive actors. | orchestrator l. 1128–1146 |
| Peer selection | `get_recent_interactions(last_k=interaction_last_k)` takes the **k most recent turns in the whole run** (`ORDER BY round_number DESC, turn_index DESC LIMIT k`). **Only after that cut** does it remove the observer's own turns, **same-round turns**, invisible turns (visibility policy) and pre-join turns. | orchestrator l. 1286–1327, `_peer_turns_for_prompt` l. 128–140; `db/repo.py` l. 1085–1110 |
| Peer clip | `peer_context_max_chars` = **1200 characters per peer snippet** (per turn, tail-kept with a "…[truncated from N chars]" prefix). Tier 2 gets 600. It is **not** a total budget. | `config.py` l. 60–61 ("Per peer snippet"); orchestrator l. 1149; `llm/context_clip.py` `prepare_peer_response_for_prompt_with_meta` |
| Round summaries | **All** prior rounds (`round_number < r`), oldest first. A newcomer gets only rounds ≥ its join round. Each summary is deterministic, not LLM-written: `[Round n — <policy event>]`, then one line per speaker: `Name: support=0.xx, resistance=0.xx, posture=<label> — "<first 80 chars>…"`. | `config.py` l. 95; orchestrator l. 1352–1365, 1876–1890; `llm/round_summary.py` l. 36–65 (`snippet_chars=80`); `db/repo.py` l. 2157–2182 |
| Per-turn task | The interaction plan (type, target scope, target, intent) from `_build_interaction_plan(round_agents, r, turn_index, policy)`, which is deterministic. | orchestrator l. 604–660 |
| Persona + state | `build_system_prompt(...)`: scenario context, persona blocks, and the agent's **current internal state** (support/resistance/stress/posture). | `llm/prompt_templates.py` l. 24–73 |
| Join/leave | Handover note in the join round only ("only you can see this"); absence notice; pre-join peer turns and summaries excluded. | orchestrator l. 1366–1390; `roster_windows.py` |
| Output format | 3–6 sentences, then a `<state>{support_level, resistance_level, workload_stress, belief_posture, perceived_conflict}</state>` block. | `prompt_templates.py` l. 197–208 |

**Probe (fake LLM, no network, box only; `/workspace/senna/probe/probe_peer_window.py`).** `sq_reading_culture`, 9 agents, 4 rounds, `working_memory_last_k=2`, `peer_context_max_chars=1200`. Here are the prior-round peer turns in each agent's prompt, in call order:

- `llm_concurrency_cap=1` (sequential): round 2 `[8, 3, 2, 1, 0, 0, 0, 0, 0]`; rounds 3–4 `[11, 3, 2, 1, 0, 0, 0, 0, 0]`. Own-memory lines: 1 in round 2, then 2. Summaries: r − 1.
- `llm_concurrency_cap=4` (the default, with random latency): round 2 `[4, 4, 4, 8, 1, 1, 2, 0, 0]`; round 3 `[11, 4, 4, 4, 1, 3, 0, 0, 0]`; round 4 `[4, 4, 11, 4, 1, 0, 0, 0, 0]`. **This varies with timing.**

So "agents see the last 4 peer turns" holds only for early speakers. Same-round turns fill the 4 most-recent slots and are then dropped, so speakers from about the 5th onward see **zero** prior-round peer turns. Their peer information comes only from the 80-character summary lines. The measured Arc 10 run shows the same effect (`same_round_peer: 15`, `recency_cut: 21`, in `backend/tests/fixtures/arc11/measured_baseline_summary.json`). **Part A (§2A) fixes this** (decision D1). The post-fix probe is in §2A.5.

### 2.2 The rule (Mark, 25 Nov 2026)

For each round r, the single author receives **exactly the union of what the active agents receive in round r**, plus the same fixed material (scenario, policy event, schedule, personas, windows, interaction plan, model pin, output format). Nothing else is added: no full transcript, no turns outside the union, and no extra instructions about the study.

### 2.3 Formal definition (what the builder implements)

Let `A_r` be the active actors in round r, in the simulation's turn order (`apply_turn_order` after windowing and sampling). Let `j(a)` be a's join round (`roster_join_round`, or none). Evaluate the following with the simulation's own window code **after Part A**. Every window then depends only on rounds < r (§2A), so this is exactly the union the agents receive in the simulation arm, whatever the turn order or concurrency:

1. **Own memory** `M_r(a)` for each a ∈ A_r: `get_last_agent_turn_rows(last_k=working_memory_last_k)` for a, each turn processed exactly as in the simulation (`format_self_memory_line` → `clip_memory_lines(max_chars=peer_limit)`).
2. **Peer window** `P_r(a)` for each a ∈ A_r: take `k_a` = the simulation's `interaction_last_k` for a's `turn_index` (12-formula for turn_index 1 when r > 1, else `2 × working_memory_last_k`). Fetch the k_a most recent turns from rounds < r by actors other than a (the Part A query). Apply the same visibility partition (`partition_turns_by_visibility` / `visible_turns_for_agent` with a's `effective_visibility`, `network_neighbors`, `spoke_ids`), the self/same-round filter, and `filter_turns_min_round(·, j(a))` if windowed. Clip each with `clip_recent_interactions(max_chars=peer_limit)`.
3. **Summaries** `S_r(a)`: summaries for rounds < r, restricted to rounds ≥ j(a) for a newcomer.
4. **Notices** `H_r(a)` (the handover note in a's join round) and `N_r` (the absence notice, which is shared).

**Union.** Deduplicate turns by `agent_turns.id`. A turn in any `M_r(a)` or `P_r(a)` appears once, with the same clipped text the simulation would have shown. `T_r = ∪_a M_r(a) ∪ P_r(a)` is ordered by (round, turn_index). `S_r = ∪_a S_r(a)` is all prior summaries. Handover notes are shown per actor.

**Per-actor scope tags (decided, D2).** Every item in `T_r` and every summary carries a visible tag listing the actors who would have seen it, for example `[seen by: A03, A07]`. Each actor's slot repeats its own block: persona + current state + interaction task + handover note (if any) + "Items you know: T-ids …, summaries from round j(a)". The author is told to write each actor's line using only that actor's items. The rule cannot be *enforced* inside one completion. Not being able to enforce it is the manipulated variable itself (one mind writes everyone), and that is disclosed (**DEV-5**).

### 2.4 What the union amounts to (derived from code, not measured)

With everyone active in rounds r−1 and r−2, the union of own-memory sets is **all turns of rounds r−1 and r−2** (each actor's last two turns). The peer windows add nothing new except turns by actors who have since left, and only when those turns fall in the 12 most recent. So in practice the author sees:

- **the last two rounds of the transcript, each turn clipped to 1,200 characters**, plus
- **every prior round summary** (with support/resistance numbers and 80-character snippets), plus
- every active actor's persona, state and task.

This matches the pre-reg's phrase "the last two rounds". It does **not** match its "about 1,200 characters of capped peer context" (**DEV-3**). Character upper bounds come from code constants, with personas excluded because the fixtures are unfrozen:

- turns ≤ 2 × |A_r| × 1,200, giving 45,600 chars for Ahn (19 actors) and 21,600 for School S (9);
- summaries: one line per speaker per prior round, with 80-character snippets.

### 2.5 Things that are NOT matched, by design (the manipulated variable)

1. **Same-round visibility.** In the simulation, no agent ever sees a same-round turn (`_peer_turns_for_prompt` l. 134–140). The author writes round r's turns in one completion, so later lines are written by a mind that has just written the earlier ones. Decided (D4): the prompt says each actor "has not heard the other lines from this round". This is instructed, not enforced, and disclosed.
2. **Per-actor information limits** (network visibility, newcomer exclusion, handover privacy). These are shown as scope tags (§2.3) but cannot be enforced (**DEV-5**).
3. **Number of calls.** There are R calls per run instead of Σ|A_r|.

### 2.6 Widening rule

The §10.2 rehearsal watch ("widen the author's window before signing" if arm-guess accuracy is ≥ 70% on ≥ 10 guesses) still applies. Under the union rule, the default window is already the collective window. Decided (D3): "widening" means raising only `peer_context_max_chars` for the baseline (for example 1,200 → 2,400 characters per turn), and only by a written change before signature. The builder exposes no baseline-only knob in this PR; all knobs are shared with the simulation config.

---

## 2A. Part A: simulation-arm peer-window order fix (D1, Option B)

### 2A.1 Problem (code at `161bc53`)

The agent-turn peer window is fetched **before** same-round and own turns are removed:

- Non-weighted path (study default): `get_recent_interactions(last_k=interaction_last_k)` at orchestrator l. 1281–1295. Then `clip_recent_interactions` (l. 1297), `visible_turns_for_agent` (l. 1301) and `_peer_turns_for_prompt` (l. 1317), which drops own and same-round turns (l. 128–140).
- Weighted-retrieval path (off in the study, D17): `get_recent_interactions(last_k=peer_candidate_cap)` and `(last_k=interaction_last_k)` at l. 1208–1217, then `_peer_turns_for_prompt` at l. 1226.
- `get_recent_interactions` (`db/repo.py` l. 1085–1130) orders the **whole run** by `round_number DESC, turn_index DESC` and applies `LIMIT` with no round or speaker filter.

So same-round turns that are already stored use up window slots and are then thrown away. Later speakers see 0 prior-round peer turns, and at `llm_concurrency_cap > 1` the count depends on timing (§2.1 probe).

### 2A.2 Intended behaviour

For agent a speaking in round r with window size `k_a`, where the formula is unchanged (orchestrator l. 1128–1146):

1. The window is the **k_a most recent turns with `round_number < r` and `agent_id ≠ a`**, ordered `round_number DESC, turn_index DESC` and then returned oldest first, as today.
2. The existing post-cut steps run unchanged, in the same order: clip (`peer_limit`), visibility (`visible_turns_for_agent` / `partition_turns_by_visibility`), `_peer_turns_for_prompt` (now a no-op for these rows, kept as a guard), and `filter_turns_min_round` for newcomers.
3. The result: before visibility and pre-join filtering, every speaker with `turn_index ≥ 2` gets exactly `min(2 × working_memory_last_k, available prior-round turns by others)` peer turns. Speaker 1 gets `min(k1, …)`. Neither depends on speaking order within the round or on concurrency. See §13.1 for the three interpretation points (self-exclusion, the first-speaker window, visibility after the cut).

### 2A.3 Exact changes

- **`db/repo.py` `get_recent_interactions` (l. 1085–1130).**
  - Add keyword-only `before_round: int | None = None` and `exclude_agent_id: str | None = None`.
  - When set, add `AND round_number < ?` / `AND agent_id != ?` to the `WHERE` clause, before `ORDER BY … LIMIT ?`.
  - With both `None` the SQL and results are unchanged. Other callers stay as they are: the Likert history at orchestrator l. 443, `tests/test_repo_smoke.py` l. 89, and the monkeypatch at `tests/test_senna_iter50_weighted_retrieval.py` l. 408–419.
- **Orchestrator, non-weighted path (l. 1276–1295).**
  - The prompt window `recent_raw` is fetched with `before_round=round_number, exclude_agent_id=agent.agent_id`.
  - The inclusion-log candidate list `extended_raw` becomes the union, by turn id and ordered by (round, turn_index), of (i) today's unfiltered fetch with the same `last_k` as on `main` and (ii) the new window rows. That way `same_round_peer` and own-turn rows are still logged, and every prompted peer turn is logged as included.
- **Orchestrator, weighted path (l. 1201–1231).** The peer candidate pool (`last_k=peer_candidate_cap`) and `recent_raw` are fetched with the same two filters. The ranking input (`peer_pool`) is built from the filtered pool. `extended_raw` for logging uses the same union rule as above.
- **Unchanged:** the Likert-history fetch (l. 443, which intentionally includes the just-finished round), the `interaction_last_k` formulas, `peer_context_max_chars`, clip logic, prompt text, summaries, own memory, config defaults, and `MEMORY_LOG_EXTENDED_K_CAP` (l. 125).

### 2A.4 Determinism requirement

For the same scenario, seed, roster/windows and fake-model output, the following must be **identical at `llm_concurrency_cap` = 1 and 4** (and any value from 1 to 16):

- the peer-window rows (ids, order and clipped text) for every (round, agent);
- the assembled `agent_turn` user prompt.

Context assembly for round r may read only rows with `round_number < r`, plus the speaker's own memory (from earlier rounds).

### 2A.5 Trial evidence (box scratch only; not delivered, not pushed)

- A reference trial patch is at `/workspace/senna/probe/window_fix_trial.patch` (2 files, +58 / −22) in the scratch worktree `/workspace/senna/scratch-window-fix`. **The builder implements Part A independently; the patch is a reference.**
- Probe `/workspace/senna/probe/probe_peer_window_v2.py` (fake model, 9 agents, 4 rounds) gave these prior-round peer counts by `turn_index`:

| | round 3, cap 1 | round 3, cap 4 | cap 1 == cap 4 |
|---|---|---|---|
| `main` @ `161bc53` | `[11, 3, 2, 1, 0, 0, 0, 0, 0]` | `[11, 4, 4, 4, 2, 1, 1, 0, 0]` | **False** |
| trial patch | `[12, 4, 4, 4, 4, 4, 4, 4, 4]` | `[12, 4, 4, 4, 4, 4, 4, 4, 4]` | **True** |

  Round 2 after the fix is `[8, 4, 4, 4, 4, 4, 4, 4, 4]`. The first speaker has k1 = 9 and 8 prior turns by others.
- Full backend suite: `main` gives **673 passed, 15 failed, 2 skipped** (`probe/pytest_main_161bc53.txt`). The trial patch gives **673 passed, 15 failed, 2 skipped with the identical 15 failure ids** (`probe/pytest_scratch_fix.txt`). No existing test encodes the old crowding.

### 2A.6 Effect on the baseline (Part B)

After Part A, the §2.3 union is exactly the union the agents actually receive. It is the same for any concurrency. For speakers 2…N the peer windows are now all drawn from the same most-recent prior-round turns (minus each agent's own), so the union peer set is essentially the first speaker's window. The §2.4 conclusion still holds: the last two rounds, each turn clipped, plus all summaries.

---

## 3. One call per round: prompt, output format, parsing

### 3.1 Call

- **Call site:** a new `call_site="single_author_round"`, routed through the same `llm_complete` router, model profile, and thinking/effort resolution as agent turns (`resolve_wire_anthropic_thinking_effort`), with the same request-payload JSONL logging. On Sonnet 5.5 it sends `thinking={"type":"between_tools"}` and effort `medium`, like the simulation.
- **Temperature:** the same `llm_temperature` value as the matching simulation. The Claude client omits it on the wire (`claude_client.py` docstring, l. 52–57). The OpenAI client sends it (`openai_compatible_client.py` l. 60). No seed is sent by either client (§11).
- **One request per round.** No orchestration, no per-agent call, no Likert call, no importance/reflection/RAG call, no remainder.

### 3.2 Prompt (structure fixed here; exact wording is a freeze object)

System message (shared): "You are writing the contributions of every participant in a school-programme setting, round by round. …" It includes the scenario organisational context and the programme type. Per §10.2 it must **not** contain true items, contrast pairs, the word "correspondence", or quotations from the papers' findings sections. A test enforces a forbidden-substring list (§11 C6).

User message, in this order:
1. `Round: r` / `Policy event: <event>` / the full **policy-event schedule** (all rounds) and the **activity-window table** (§10.2 "must include").
2. The absence notice `N_r`, verbatim as the simulation renders it.
3. "Prior rounds — compact summaries (all agents, structured):" followed by `S_r` with scope tags. This is the same text the agents get.
4. "Earlier lines (each clipped as participants saw them):" followed by `T_r`, using the agents' `_format_peer_line` format plus `[T-id]` and scope tags.
5. **One slot per active actor, in turn order** (`turn_index` 1..|A_r|). Each slot holds:
   - the actor's id and name;
   - the persona and current-state text from `build_system_prompt` (`simplified_persona_prompt` for Tier 2);
   - the interaction task (type / target scope / target / intent) from `_build_interaction_plan`;
   - the handover note (join round only);
   - "Items this person knows: …".
6. The output instruction: the same per-turn style rule as `build_user_prompt` l. 197–207 (3–6 concise sentences, no meta commentary, then the `<state>` block), applied to every slot, plus the delimiter format in §3.3.

### 3.3 Output format and parsing

The required output is one block per slot, in slot order:

```
=== TURN <turn_index> | <agent_id> ===
<3–6 sentences in character>
<state>
{"support_level": …, "resistance_level": …, "workload_stress": …, "belief_posture": "…", "perceived_conflict": …}
</state>
=== END TURN <turn_index> ===
```

Parser (new pure function `parse_single_author_round(text, expected_slots) -> RoundParse`):
- Split on the delimiter regex. Text outside blocks is discarded and its length is recorded.
- **Exactly** the expected `(turn_index, agent_id)` pairs must be present, in order. Missing, extra, duplicate, out-of-order or unknown ids make the parse incomplete.
- Each block body becomes that turn's `raw_response`, the same field agents fill. The state is parsed with the existing `llm/state_parse.py` path, so `state_update_source` is `model_parsed` / `repaired` / `keyword_fallback` exactly as for agents.
- Each parsed turn is written to `agent_turns` with the same columns as a simulation turn:
  - `interaction_type`, targets and `intent_tag` come from the plan;
  - `effective_provider`/`model` come from the call;
  - `fidelity_tier` is 1;
  - `raw_prompt` holds the round prompt's SHA-256 plus a pointer to the new round table (§8.3); the full prompt is not repeated per row;
  - `input_tokens`/`output_tokens` are NULL per turn, with totals on the round row.
- Agent state is updated from the parsed state **with the same update function as the simulation**. The next round's persona blocks then show updated states, and `build_round_summary` produces summaries in the identical format. Summaries are built from baseline turns with the same function and stored in `round_summaries`.
- **No Likert** is collected in this arm (§10.2 "no Likert loop"). State blocks are *required* only so that the summaries and persona states have the same format the agents get. They are stripped from rater packets (§5).

### 3.4 Transcript

- The internal research transcript reuses `transcript_writer.open_transcript` / `append_round_to_transcript` / `close_transcript` unchanged.
- The header gets an added line: `**Run arm:** single_author_baseline`.
- Membership lines are the same as in M-ROSTER.
- This internal transcript is **not** a rater packet (§5).

### 3.5 Metrics

- The run row, `global_state_snapshots` and `agent_state_snapshots` are written as for a simulation, so the analysis exports have the same shape.
- `convergence_delta` is computed the same way and reported descriptively. Convergence stopping is off (§8).
- Baseline state values are **not** a confirmatory indicator series (D6). They are exported (not in packets), labelled "author-assigned, not an indicator series", and excluded from the §12 item-2 indicator plots and from RQ3.

### 3.6 Active agents per round

Reuse `active_agents_per_round_rows` / the M-ROSTER export (`active_agents_per_round.csv`) and the window-compliance audit. A baseline turn for an inactive actor is impossible by construction, because the slot list comes from `A_r`.

---

## 4. Long rounds: output limits, splitting, failures

### 4.1 Expected output size (from repo measurements only)

- **Measured** Arc 12 output: 29,913 tokens per 15-round, 8-agent run and 39,871 per 20-round run (Haiku 4.5; `docs/diagnostics/ARC12_STUDY_COST_TABLE.md` §3). That is **≈ 249 output tokens per agent-turn** in both cases. The pre-reg's 1.3× tokenizer adjustment (§13.1) gives ≈ 324.
- So an Ahn round (19 slots) needs ≈ 6,150 output tokens plus delimiters, and a School S round (9 slots) needs ≈ 2,900. This is an **illustration**; the rehearsal measures the real figure.

### 4.2 `max_tokens`

- Current limits: the API caps `max_tokens` at 8,192 (`api/simulations.py` l. 349, `le=8192`). The Sonnet 5.5 agent-turn floor is 2,048 (`anthropic_request.py` l. 18).
- Add a call-site floor `SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND` and a run field `single_author_max_tokens`. Default: `max(16384, 4 × 400 × |A_max|)`, capped at the model's documented maximum output. **[unverified: Sonnet 5.5 and the pinned OpenAI id's maximum output tokens were not checked for this draft; verify from the provider docs at freeze.]**
- Record the value in `config_snapshot` and the freeze manifest.
- Thinking tokens count toward `max_tokens` (pre-reg §9). With `between_tools` and no tools there is no up-front thinking.

### 4.3 Split strategy

**Default: no split.** A split would mean the author gets its own partial round as input on a second call. That changes the frozen method ("one call per round"), so the arm itself changes. It needs an amendment (**DEV-6**). If rehearsal shows any truncation, the fix is to raise `single_author_max_tokens` before freeze, not to split.

The builder must **not** implement a split path in this PR. The documented fallback, used only if amended, would be: split the slot list into contiguous halves in turn order; the second call gets the same context plus the first call's output under "Lines already written this round"; record `split=true`.

### 4.4 Failures (D34-compatible)

- **Round-level:** if `stop_reason == "max_tokens"` (or the provider equivalent), the parse is incomplete, or the provider errors, **retry the same request once**. Log both attempts.
- **Second failure:** the round fails and the **run is a technical failure** (status `failed`, `failure_reason` recorded). Under §11 the trial is re-run once on the same replicate ID, and a second technical failure is missing and not replaced. The runner itself does not auto-re-run trials.
- **Turn-level state-parse problems** do not fail the round. They follow the simulation's `repaired` / `keyword_fallback` path and are counted, as M-state-audit requires.
- **Per-run audit fields:** `rounds_retried`, `truncated_attempts`, `discarded_outside_text_chars`, and `state_update_source` counts.

---

## 5. Exhibit stripping for rater packets (both arms)

Add one **arm-neutral** renderer, `render_rater_transcript(simulation_id) -> str`, in a new module `simulation/rater_transcript.py`. It is used for **both** arms and builds from DB rows, not from the internal transcript file. Output:

```
# Transcript

## Round 1 — <policy event>
*Active: … . Not present: … .*        (membership line, identical rule both arms)

**<Name>** *(<role>)*

> <raw_response with <state>…</state> removed>
…
```

It removes or never emits:
- `<state>` blocks;
- round summary blocks (they contain support/resistance floats);
- Likert rows, `agent_state_snapshots`, `global_state_snapshots`, convergence series, cohort summaries;
- the simulation id, scenario id, model id, "Model:", start/end timestamps, "Rounds planned", "Run arm", `random_seed`/replicate id, sampling strategy, token counts, economics, preflight, `config_snapshot`, `raw_prompt`, interaction-type/intent tags, tier labels, the handover note text (a prompt-side artefact, not dialogue), and any "[Tier 3 — heuristic state update]" marker lines.

It applies `assert_rater_payload_clean`, ported from `scripts/sstrf_scoring_evidence.py` l. 39–54 and 162–183 into the backend, with additions to the forbidden list: `single_author`, `baseline`, `run_arm`, `model_id`, `claude`, `gpt`, `sonnet`, `seed`, `support=`, `resistance=`, `<state>`, `Likert`. **(D7: words that can legitimately occur in dialogue, such as "baseline" in a lesson-study context, go on a fixture-time allowlist reviewed by a non-PI. Ids, model names and floats stay hard-forbidden.)**

Whitespace, heading levels and quote style are identical across arms. A test checks that two runs (one per arm) with identical synthetic turn text render byte-identically (§11 E1).

Packet assembly, packet IDs, mixing order, the arm-guess form, kappa, the positive-control packets and the 1.5 bar all belong to **M6** and are out of scope here. M-BASELINE only guarantees an arm-indistinguishable transcript **format**.

---

## 6. Arm labelling and blinding metadata

### 6.1 Where the arm label lives

- `simulation_runs.config_snapshot.run_arm` ∈ {`simulation`, `single_author_baseline`}, a new key. It is absent on old runs, which means `simulation`.
- The export bundle `run.run_arm`.
- The new `single_author_round_calls` table (§8.3).

The label never appears in `agent_turns.raw_response`, in `render_rater_transcript` output, or in any file name the renderer creates.

### 6.2 Packet pool rule

The renderer gives no way to include documented-report control packets or one-prompt face-validity reports. Those are separate artefacts and are not mixed into the arm-blind pool (§10.1, §10.3).

### 6.3 Analysis-side metadata

The export bundle (not the packet) carries what M6 and the analysis need: `run_arm`, the replicate id (`random_seed`), the cell id (from the M5 matrix later), and model id. M6 needs these for Ā by arm, within-arm range, the 0.25 + range "different" rule, and arm-guess scoring. Packet-to-run mapping is M6's sealed key file and is out of scope.

---

## 7. Seeds and reproducibility

- **The replicate ID is `random_seed`**, exactly as for simulation runs. The baseline uses it for the same local RNG consumers only:
  - speaker sampling (`_agents_for_round` l. 275–300; under `full_census` there is no draw);
  - the global `random.seed(random_seed)` call (l. 757) that the simulation also makes;
  - the frozen 7/5/4 tenure draw (`roster/tenure_draw.py`, a frozen `draw_id`, held constant across cells).
  There is no Tier-3/remainder noise because the baseline has no remainder.
- **The same `A_r`, turn order and interaction plans** as the matching simulation, for the same scenario, windows and seed. A test checks this (§11 B2).
- **LLM text is not seeded** (§11). Determinism claims cover slot lists, plans, prompt assembly for a given DB state, parsing and rendering. They do not cover model text.
- **Prompt reproducibility:** every round prompt is stored in full in `single_author_round_calls.prompt_text`, with a SHA-256. The run's frozen-payload record is the existing request JSONL log (§10.2 "frozen payload written to the export").
- **Context determinism (D1):** after Part A, every agent's peer window and the baseline union read only rows from rounds < r. Both are therefore the same for `llm_concurrency_cap` 1 and 4 (§2A.4).

---

## 8. Config and API surface (mirrors simulation runs)

### 8.1 Run request

- Add `run_arm: Literal["simulation", "single_author_baseline"] = "simulation"` to `SimulationRunRequest` (`api/simulations.py` l. 329).
- Add `single_author_max_tokens: int | None` (validated against the model maximum; §4.2).
- Every other field is reused unchanged: scenario, roster CSV, windows, total_rounds, seed, model profile, thinking/effort, temperature, `turn_order_policy`, `simulation_mode`, visibility, network CSV.
- **Validation for `single_author_baseline`** (HTTP 422 with a clear message):
  - `importance_scoring_enabled`, `weighted_retrieval_enabled`, `reflection_enabled` and `rag_enabled` must be false (D17);
  - `likert_enabled` must be false / is ignored;
  - remainder count must be 0 (no remainder);
  - `convergence_threshold` must be null;
  - provider must not be `hybrid` (one model for the whole call);
  - Tier-3 actors must not be present.
- **Simulation-arm invariant (after Part A):** with `run_arm` omitted or `simulation`, the run is byte-identical to `main` @ `161bc53` **except** for two things:
  - the peer lines in `agent_turn` user prompts for rounds ≥ 2;
  - what follows from them (model outputs under a real model, `memory_context_log` inclusion rows).
  Everything else must match for the same DB history: system prompts, round-1 prompts, own-memory and summary blocks, interaction plans, Likert prompts, `config_snapshot` keys, transcript format, export members and preflight output. The new key is added only when `run_arm != "simulation"`.

### 8.2 Endpoints

- `POST /simulations/run` dispatches on `run_arm` to the new `run_single_author_task(...)` in `simulation/single_author.py`, which sits beside `run_simulation_task`.
- `GET /simulations/{id}`, `export.json`, `export.zip`, `memory-context-report` and `sampling-report` work unchanged for both arms.
- New: `GET /simulations/{id}/rater-transcript` (text/markdown, arm-neutral; §5).
- `POST /simulations/preflight` accepts `run_arm` (§9).
- `POST /experiments` accepts `run_arm` per child run [assumption: the per-child request reuses `SimulationRunRequest`; experiments.py l. 21–28 imports it]. This lets a cell × replicate batch be driven before M5 exists.
- CLI: `scripts/run_single_author_baseline.py --scenario … --rounds … --seeds … --model-profile …`. It mirrors the existing run scripts, takes a `--dry-run` that prints the preflight and the round-1 prompt with a fake LLM and makes **no network call**, and refuses to start without `--yes-spend` when the provider is paid.

### 8.3 Storage and export

- New table `single_author_round_calls`:
  - `(simulation_id, round_number, attempt, prompt_sha256, prompt_text, response_text, stop_reason, input_tokens, output_tokens, effective_model, thinking, effort, max_tokens, parse_ok, missing_slots_json, outside_text_chars, created_at)`.
- New export key `single_author_round_calls` (and a ZIP CSV). The run's `economics` totals sum this table.
- Bump `EXPORT_VERSION` to **15** with a changelog line in `export_bundle.py`.
- `config_snapshot` additions (baseline runs only):
  - `run_arm`;
  - `single_author_max_tokens`;
  - `single_author_prompt_version`;
  - `context_union_rule: "collective_v1"`;
  - `scope_tags: true|false`;
  - `same_round_instruction: true|false`.
- The memory-context log for baseline runs records the **union** inclusion records per round with `observer_agent_id="__single_author__"`, plus the per-actor scope. Then `memory-context-report` shows what the author saw.

---

## 9. Preflight and spend-guard hooks

### 9.1 Preflight

`estimate_run_preflight` gains `run_arm`. For `single_author_baseline`:
- `llm_turns` = R (calls), and `total_speaking_turns` = Σ|A_r|;
- input tokens come from an upper-bound formula built from code constants in §2.4: persona/system text × |A_r| + 2 × |A_r| × peer_limit chars + summary lines (speakers × prior rounds × (80 + header) chars), converted with the existing preflight conventions;
- output = Σ|A_r| × the existing per-turn output envelope.

It also adds a warning if the per-call estimated input exceeds 75% of the profile context window, or the estimated output exceeds `single_author_max_tokens`. The preflight snapshot is written to `config_snapshot.preflight` as for simulations.

### 9.2 Cost per baseline run (repo/pre-reg numbers only; illustrations, not quotes)

The union-of-prompts rule gives **rigorous bounds** without new measurements:
- **Lower bound:** the union contains at least one full agent prompt, so per-call input ≥ the mean agent prompt. That is the pre-reg §13.2 "input / A" illustration: **US$0.61** School S 15-round and **US$1.52** Ahn 20-round (pre-reg l. 615–618).
- **Upper bound:** the union is contained in the concatenation of that round's agent prompts, so per-run input ≤ the simulation's speaking-turn input, plus a small framing overhead (the schedule and window table, scope tags and delimiters). That is §13.2's previous conservative bound: **US$1.95** and **US$6.78** (l. 618; changelog `v3_2_changelog_2026-11-13.md` l. 97).
- Output is the same in both bounds (equal to the simulation's speaking output).
- Inputs behind both: Arc 12 measured means 517,751 / 29,913 tokens (15 rounds) and 899,410 / 39,871 tokens (20 rounds), 8 agents, Haiku 4.5 (`docs/diagnostics/ARC12_STUDY_COST_TABLE.md` §3). Pricing is US$2 / US$10 (`simulation/economics.py` l. 26–31; pre-reg §9). Adjustments are the 1.3× tokenizer factor and linear agent scaling (pre-reg §13.1).

| Matrix effect | Lower (v3.2 text) | Upper (union bound) |
|---|---:|---:|
| Anthropic single-author (6 × School S + 6 × Ahn) | US$12.78 | US$52.38 |
| Recommended plan total | US$416.01 ≈ **S$532** | US$477.99 ≈ **S$612** (pre-reg §13.2 l. 642) |
| 2× sensitivity | ≈ S$1,065 | 477.99 × 2 × 1.28 = **S$1,223.65** |
| vs S$1,400 working envelope / S$2,100 ceiling | inside | inside; the S$700 reserve is untouched |

Under the union rule, the §13.2 "input / A" line is no longer a central estimate. It is a floor (**DEV-4**). The preflight token count from the rehearsal replaces both.

### 9.3 Spend guard (M5) hooks, not built here

- Every baseline run writes `config_snapshot.preflight.estimated_cost_usd`, `run_arm`, and the existing `study_label` field (if present) [unverified: no `study_label` field was found in code; M5 defines it].
- Expose a pure function `preflight_cost_for_request(req) -> float` that M5 can call before queueing.
- **Do not** implement budget accounting, ceilings or refusal here.

### 9.4 Rehearsal hook

The runner must be able to do one single-author run per case under the frozen window (§19 blocker 8) on non-study seeds, with payload logging on. Arm-guess collection is M6.

---

## 10. Files in scope

**Part A (simulation arm, §2A)**
- `backend/src/senna_backend/db/repo.py`: `get_recent_interactions` (l. 1085–1130) gains keyword-only `before_round` and `exclude_agent_id`.
- `backend/src/senna_backend/simulation/orchestrator.py`: the agent-turn peer-window fetches in the weighted path (l. 1201–1231) and the non-weighted path (l. 1276–1327), and the inclusion-log candidate set (l. 1334–1345). The Likert-history fetch (l. 443) is **not** changed.
- `docs/adr/ADR-001-iteration-10-11-contracts.md`: add a note under `interaction_last_k` (l. 87) saying that the window counts prior-round turns by others only.

**Add (Part B)**
- `backend/src/senna_backend/simulation/single_author.py`: `run_single_author_task` (round loop, windowing, plans, state updates, summaries, transcript, failures).
- `backend/src/senna_backend/simulation/context_union.py`: pure `build_round_context_union(...)` (§2.3), reusing the existing repo/visibility/clip helpers.
- `backend/src/senna_backend/llm/single_author_prompt.py`: prompt builder (§3.2) and `parse_single_author_round` (§3.3).
- `backend/src/senna_backend/simulation/rater_transcript.py`: arm-neutral renderer and the ported `assert_rater_payload_clean` (§5).
- `scripts/run_single_author_baseline.py`: CLI (§8.2).
- `docs/handoffs/HANDOFF_SENNA_M_BASELINE.md`, `docs/iterations/senna-m-baseline-closeout.md`; copy this spec to `docs/research/M_BASELINE_SPEC.md`.

**Change (Part B)**
- `api/simulations.py`: `run_arm`, `single_author_max_tokens`, validation, dispatch, `/rater-transcript`, preflight passthrough.
- `api/experiments.py`: pass `run_arm` per child (only if the child request reuses `SimulationRunRequest`).
- `simulation/preflight.py`: arm-aware estimate (§9.1).
- `llm/anthropic_request.py`: `single_author_round` call-site floor (§4.2) and manifest entry.
- `db/schema.py`, `db/repo.py`: `single_author_round_calls` table and accessors.
- `export_bundle.py`: export v15, new key and CSV, `run.run_arm`.
- `simulation/orchestrator.py`: beyond Part A, **only** to extract pure helpers that both runners need (plan building, state update, peer-window computation). No further behaviour change, and the §8.1 invariant tests must stay green.
- `docs/SESSION_STATE.md`, `CLAUDE.md` milestone line.

**Do not touch:** frontend, `transcript_writer.py` formatting for simulation runs, `round_summary.py`, `prompt_templates.py` agent prompts, scoring scripts, study repo.

---

## 11. Acceptance criteria (for the independent tester)

**Rules for the tester:**
- Mock the LLM by monkeypatching `senna_backend.simulation.orchestrator.llm_complete` (and the equivalent symbol the new runner imports), as `tests/test_interaction_sample_k.py` l. 45–60 does.
- Use synthetic scenarios only (`scenario_from_mapping`, `docs/examples/m_roster_windows_demo.yaml`).
- Make no network calls.

**A. Simulation arm unchanged apart from Part A**
- **A1.** With `run_arm` omitted and with `run_arm="simulation"`, the following are identical to `161bc53` behaviour for the same inputs and fake model: every system prompt; every user prompt **with its peer-line block removed** (the lines under "…what others have said…"); every round-1 user prompt in full; every Likert prompt; the `(round, turn_index, agent_id, interaction_type, target_agent_id)` sequence, `config_snapshot` keys, transcript text (minus timestamps), export ZIP members, and preflight output.
- **A2.** The existing suite shows **exactly the same result as `main` @ `161bc53`: 673 passed, 15 failed, 2 skipped**. The 15 failures must be the same test ids, listed in `M_BASELINE_BUILDER_BRIEF.md` §6; this was reproduced on the box on 2026-11-30. The M-ROSTER tests are part of the 673.

**W. Peer-window order fix (Part A)**

Use a fake model only. Reuse the logic of the box probe `probe_peer_window_v2.py` (restated in `M_BASELINE_TEST_HANDOFF.md` §4, since the box path is not reachable from Roach): parse the `- [Round r, turn t] Name [` lines out of each `agent_turn` user prompt and key them by (round, speaker).

- **W1.** Setup: full round robin, broadcast or `full` visibility, ≥ 9 synthetic agents, ≥ 4 rounds, `llm_concurrency_cap=1`. In every round r ≥ 2, every speaker with `turn_index ≥ 2` sees the **same** number of prior-round peer turns, equal to `min(2 × working_memory_last_k, prior turns by others)` (4 with defaults). The `turn_index 1` speaker sees `min(k1, prior turns by others)`, where `k1 = min(12, max(4, roster × (r − 1)))`.
- **W2.** W1 also holds at `llm_concurrency_cap=4` when the fake model sleeps a random 0–20 ms per call.
- **W3.** The peer lines (round, turn, name, and clipped text) for every (round, speaker), and the assembled user prompt, are identical between `llm_concurrency_cap=1` and `llm_concurrency_cap=4` for the same seed and fake output.
- **W4.** No peer line in any `agent_turn` prompt is from the current round or by the speaker itself.
- **W5.** Every turn shown in a prompt's peer block is recorded as `included` in `memory_context_log` for that (round, observer). The `exclusion_breakdown` key set is unchanged.
- **W6.** `get_recent_interactions` called without the new keywords returns the same rows, in the same order, as on `161bc53` for a prepared DB. With `before_round=r` it returns no row with round ≥ r. With `exclude_agent_id=a` it returns no row by a. Each result still holds up to `last_k` rows.
- **W7.** Likert-history prompts are unchanged (they may still include the just-finished round).
- **W8.** With `network_bounded` visibility and a sparse synthetic network, W3 holds: the windows are deterministic across caps, even though counts may differ between agents by network.

**B. Slots and plans**
- **B1.** A baseline run makes exactly R `single_author_round` LLM calls and zero calls with any other `call_site` (no Likert, importance, reflection, embedding or agent_turn calls).
- **B2.** For the same scenario, windows and seed, the per-round slot list `(turn_index, agent_id, interaction_type, target_scope, target_agent_name, intent_tag)` equals the simulation's for that round.
- **B3.** With windows, no slot is ever created for an inactive actor, and `active_agents_per_round.csv` matches the simulation's for the same windows.
- **B4.** The round-r prompt contains the policy events for all rounds and the activity-window table.

**C. Context union**
- **C1.** For a prepared DB state, `build_round_context_union` returns exactly the set union (by turn id) of each active agent's own-memory and peer-window turn ids. Each agent's sets are computed by the simulation's own code path at round start. Each turn's text equals the clipped text the simulation would have shown (1,200-char tail clip; 600 for Tier 2).
- **C2.** No turn outside that union and no unclipped turn text appears in the prompt. An assertion: the longest turn body in the prompt is ≤ `peer_context_max_chars` + the truncation prefix length.
- **C3.** All summaries for rounds < r appear exactly once and are byte-identical to `round_summaries.summary_text`. No summary for round ≥ r appears.
- **C4.** With a newcomer joining at J: summaries and turns from before J are tagged as not known by that actor; the newcomer's handover note appears only in its own slot and only in round J.
- **C5.** With `network_bounded` visibility and a sparse network: a turn visible to no active agent is absent; a turn visible to some actors carries exactly those actors in its scope tag.
- **C6.** No prompt contains (case-insensitive): "correspondence", "true item", "contrast pair", "proposition", or any string from a test-supplied forbidden list. The builder exposes the list hook; the fixture freeze supplies the case strings.
- **C7.** The union for round r is identical for `llm_concurrency_cap` 1 and 4.

**D. Parsing and failures**
- **D1.** A well-formed response gives |A_r| `agent_turns` rows with the plan fields filled, `raw_response` equal to the block body, and state parsed via the same path as agent turns (`state_update_source` recorded).
- **D2.** For each of missing / extra / duplicate / out-of-order / unknown-id blocks: exactly one retry, then the run fails with a recorded reason, and no partial round rows are committed.
- **D3.** A response with `stop_reason="max_tokens"` triggers the same retry-then-fail path.
- **D4.** A block whose state JSON is malformed gives a `repaired` or `keyword_fallback` turn, not a failed round.
- **D5.** State updates from parsed blocks change the next round's persona-state text, and the round summary lines are built by `build_round_summary` from the baseline turns.

**E. Rater transcript and blinding**
- **E1.** Two runs, one per arm, with identical synthetic turn texts, roster, windows and policy events render **byte-identical** `render_rater_transcript` output.
- **E2.** Rater output contains no `<state>`, no `support=` / `resistance=`, no round-summary block, no simulation/scenario/model id, no seed, no timestamps, no "Run arm", no token or cost figures, and no handover-note text. `assert_rater_payload_clean` passes, and it raises if any forbidden key or substring is injected.
- **E3.** `run_arm` appears in `config_snapshot` and the export bundle for baseline runs, and never in `agent_turns` or rater output.

**F. Config, preflight, export**
- **F1.** Each D17/RAG/Likert/remainder/convergence/hybrid/Tier-3 violation returns 422 for `single_author_baseline`.
- **F2.** Preflight for a baseline run reports `llm_turns == R` and `total_speaking_turns == Σ|A_r|`, and warns when the estimated output exceeds `single_author_max_tokens`.
- **F3.** On Sonnet 5.5 the logged payload for `single_author_round` shows `between_tools` + `medium` and `max_tokens ≥` the new floor. Non-Sonnet payloads carry no thinking fields.
- **F4.** `EXPORT_VERSION == "15"`. The export has `single_author_round_calls` with one row per attempt, and `run.economics` totals equal the sum of that table.
- **F5.** The CLI `--dry-run` makes no network call and prints a preflight and a round-1 prompt.

---

## 12. Explicit don'ts

- Do not run any paid API call (Anthropic, OpenAI, OpenRouter) while building or testing. Use the fake LLM or LM Studio only.
- Do not change simulation-arm behaviour beyond Part A (§2A). That means no changes to prompt text, `interaction_last_k` formulas, clip sizes, config defaults, the Likert-history window or the summary format.
- Do not give the author the whole prior transcript, unclipped turns, or anything outside the union. Add no study-aware instructions.
- Do not add a split path, a Likert loop, remainder agents, convergence stopping, memory mechanisms or RAG to the baseline.
- Do not build the face-validity one-prompt runner, M5 budget enforcement, or M6 packet assembly/arm-guess/kappa.
- Do not put School S / Ahn fixtures, names or paper text in the product repo, tests or examples. Use synthetic data only; no MOE or school-identifiable data.
- Do not change the study repo or the pre-reg. Text changes go to Mark as `M_BASELINE_DEVIATIONS.md`.
- Do not drop or weaken the baseline to save cost (§13.2 l. 658).
- Do not merge, force-push or rewrite history.

---

## 13. Decisions (locked by Mark, 30 Nov 2026)

Mark accepted Option B for the peer window and every other recommended default.

- **D1. Peer-window order (Option B).** Drop same-round turns **before** the window cut, so every speaker's prior-round peer context does not depend on speaking order or concurrency. This is Part A (§2A). It goes in this PR and needs a v3.2 changelog entry before signing (`M_BASELINE_DEVIATIONS.md` DEV-7).
- **D2. Scope tags: yes.** Every union item is tagged with the actors who could see it, and each slot lists the items that actor knows (§2.3).
- **D3. Widening** means raising `peer_context_max_chars` for the baseline only (for example 1,200 → 2,400 per turn), by a written change before signature. It is not built until needed.
- **D4. Same-round instruction: yes.** The author is told that each actor has not heard this round's other lines. This is instructed, not enforced, and disclosed.
- **D5. Output size.** `single_author_max_tokens = 16,384`, or the model maximum if lower. No split. Truncation leads to one retry, then a technical failure.
- **D6. Baseline state numbers** are exported (not in packets), labelled "author-assigned, not an indicator series", and excluded from the §12 item-2 indicator plots and from RQ3.
- **D7. Forbidden words.** Ids, model names and floats stay hard-forbidden. Words that also occur in dialogue go on a fixture-time allowlist reviewed by a non-PI.
- **D8. Signature path.** DEV-1…DEV-7 are folded into a v3.2 changelog entry before signing, with no new consultant round. A short note to Fable once the fixtures exist is optional; that is a draft for Mark, and nothing is sent.

### 13.1 Interpretation points inside D1 (this spec's choice; flagged for Mark to confirm)

1. **Self-exclusion also moves before the cut.** Without this, an agent whose own last turn is among the most recent prior-round turns sees 3 peers instead of 4, so counts would still differ. The agent's own turns are already in its working memory (orchestrator l. 1266–1274).
2. **The first-speaker wider window stays.** `turn_index 1` in rounds ≥ 2 gets `min(12, max(4, roster × (r − 1)))` (orchestrator l. 1128–1146; ADR-001 l. 87). So "identical for every speaker" holds for speakers 2…N. Speaker 1 still gets the larger, position-defined window. Removing that would be a further simulation change Mark has not asked for.
3. **Visibility and pre-join filters stay after the cut**, as on `main`. Under `network_bounded`, counts can still differ between agents, by network. They are deterministic, but not equal.
4. **Cost.** Speakers who used to get 0–3 peer turns now get 4 (each ≤ 1,200 chars), so simulation input tokens rise. The Arc 12 token means behind pre-reg §13 were measured **before** the fix (`ARC12_STUDY_COST_TABLE.md`). The size of the rise is unmeasured; the rehearsal preflight and payload log measure it.
