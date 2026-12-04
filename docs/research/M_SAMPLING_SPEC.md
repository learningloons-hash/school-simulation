# M-SAMPLING: true inclusion sampling cells (pre-reg M2) + study run matrix (pre-reg M5, matrix half)

**Repo:** `learningloons-hash/school-simulation` · **Base:** branch `m-sampling-spec` (= `main` @ `afb91d7` (M5 #24) + this spec + its `.gitignore` allowlist line) · **Builder branch:** `m-sampling` (PR against `main`) · **Tests branch:** `m-sampling-tests` (independent tester, cut from `m-sampling-spec`)
**Status:** DRAFT v1, 4 Dec 2026 (Asia/Singapore, UTC+8). Nothing built. No paid calls made in drafting. Decisions S1–S10 (§12): **DECIDED by Mark 4 Dec 2026 (16:45 SGT), all ten as recommended.** The builder builds exactly the chosen option.
**Pre-reg status:** v3.2 is **DRAFT — UNSIGNED** (l. 3–5, §19 l. 823–830). "Signed pre-reg" wording anywhere is wrong (DEV-1). Line numbers below are from the frozen candidate `PREREG_SENNA_SSTRF_V3_2_FROZEN_CANDIDATE_2026-11-13.md` (study repo branch `prereg-v3-2-drafts`, blob `0d7559d`); my local working copy differs only at l. 443 (DEV-8), so line numbers match.

---

## 1. Goal

One branch, one PR. Two halves that ship together (bundle D, `M5_EFFORT_AND_SCHEDULE.md` §3; M5 spec D9):

1. **M2 sampling cells.** Role-stratified, network-priority and random-inclusion must **select** an included subset of size 10 from the documented roster. Today they only re-tier agents already in the run. Unselected actors are omitted. Every inclusion run exports its draw, and the random draw gets an offline audit.
2. **Study run matrix.** A frozen, file-defined matrix of cells × replicate IDs that carries the pre-reg matrix fields onto every run, is costed for free (dry run, M5 preflight + ledger verdict, USD and SGD), and is executed only through the M5 batch gate. Includes `model_profile_id` and per-step replicate IDs on experiments (M5 spec D11).

## 2. Sources (where this milestone is defined)

| Source | What it says | Used in |
|---|---|---|
| Pre-reg §5 table (l. 176–186) | Census = all 19 at Tier 1 (exists). Role-stratified: "Draw a role-balanced **included subset of size 10** … at least one included agent per documented role type; random within a role" — "**Partial — upgrade required (M2)** … must *select*, not only re-tier. Unselected documented actors are omitted, not sent to remainder." Network-priority: "top 10 documented actors by formal role plus **counted documented ties** in the frozen network file … under a frozen tie-break"; "`network_centrality` (alias as `network_priority` in the upgrade)"; "Do not invent a dense 19 × 19 matrix." Random-inclusion: "uniform random 10 of the 19 … drawn under the replicate's RNG, with a freeze-time audit of the draw … no minimum-role repair". `posture_maxvar` out (l. 186). | §4, §5 |
| Pre-reg §7 items 1, 3 (l. 231, 233) | `visibility_policy=network_bounded` with a documented `network_csv`; `turn_order_policy=hierarchical`. | §6 invariants |
| Pre-reg §7.3 (l. 278–338) | Windows; frozen 7 / 5 / 4 draw ID constant across all cells; "Because a 10-of-19 inclusion subset could run thin … **active-agent counts per round are a required export** for every inclusion and census trial" (l. 334). | §5.4, §6 |
| Pre-reg §8 (l. 350–356) | Fixed 15 (School S) / 20 (Ahn); `convergence_threshold` null; no 10- or 30-round cells. | §6 validation |
| Pre-reg §9 (l. 377, 391) | Generator `claude-sonnet-5-5`; "Do **not** silently accept the repo default (`claude-haiku-5-5`)". Paraphrases: two frozen variants, census cells only, 2 of 6 IDs, at case horizon; wording is a freeze object. | §6, §5.5 |
| Pre-reg §10.4 (l. 465), §12 (l. 518) | Network-priority deterministic; role-stratified and random redraw per replicate; "Report the included-actor draw for every inclusion trial." | §5 |
| Pre-reg §11 (l. 471–475) | N = 6 per primary cell; same 6 IDs may be shared across RQ2/RQ3 strategies; IDs must not reuse 42, 43, 44, 101–110, 500–509; replicate ID seeds speaker sampling and local RNGs only. Hybrid 2, paraphrase 2 of 6, OpenAI 3 + 3. | §6 |
| Pre-reg §12 planning matrix (l. 520–537) | The cell list (§3 below). | §3 |
| Pre-reg §13.2 (l. 619–638) | Cost illustration per cell. | §10 |
| Pre-reg §14.2 M2 (l. 702), M5 (l. 705) | M2: "True inclusion sampling, frozen size of 10, plus a **random-inclusion** draw and audit; export active agents per round." M5: "Matrix fields must include single-author baseline, random-inclusion, paraphrase variant, fixed 15 or 20, replicate ID, activity windows, and the frozen 7 / 5 / 4 allocation id." | §5, §6 |
| `m5/M5_SPEND_GUARD_SPEC.md` §12 D9, D11 (l. 404, 406) | Matrix half ships with the sampling-cells PR; add `model_profile_id` to experiments here. | §6 |
| `m5/M5_EFFORT_AND_SCHEDULE.md` §3 row 4, bundle D (l. 39, 55) | Size L; files `sampling_strategy.py`, orchestrator selection, `experiments.py`, export. Planned to merge after M5 and bundle B. | §8, §12 S8 |
| Repo `docs/research/M_ROSTER_SPEC.md` l. 374 | M2 is out of M-ROSTER scope. No other repo doc defines M2. | — |

No earlier chat plan beyond the schedule doc was recoverable (transcript search returned no records in this run).

## 3. The matrix (pre-reg §12, l. 520–537)

| Cell id (proposed) | Case / strategy | Arm | Horizon | Runs | Model |
|---|---|---|---|---:|---|
| `rq1_census` | School S, full census, 9 teachers, inferred windows | simulation | fixed 15 | 6 | `claude-sonnet-5-5` |
| `rq1_single_author` | School S, same schedule and windows | single_author_baseline | fixed 15 | 6 | same |
| `rq2_census` | Ahn, 19 documented actors, windows | simulation | fixed 20 | same 6 IDs | same |
| `rq2_single_author` | Ahn census schedule and windows | single_author_baseline | fixed 20 | same 6 IDs | same |
| `rq2_hybrid_check` | 19 LLM + notional inert remainder | simulation | fixed 20 | 2 | same |
| `rq2_role_stratified` | inclusion, size 10 of 19 | simulation | fixed 20 | same 6 IDs | same |
| `rq2_network_priority` | inclusion, size 10 of 19 | simulation | fixed 20 | same 6 IDs | same |
| `rq2_random_inclusion` | inclusion, size 10 of 19 | simulation | fixed 20 | same 6 IDs | same |
| `rq1_paraphrase_p1`, `_p2` | School S census, variants 1 and 2 | simulation | fixed 15 | 2 of 6 IDs each | same |
| `rq2_paraphrase_p1`, `_p2` | Ahn census, variants 1 and 2 | simulation | fixed 20 | 2 of 6 IDs each | same |
| `rq2_openai_census`, `rq2_openai_single_author` | Ahn census, analysed separately | both | fixed 20 | 3 + 3 | OpenAI id pinned at freeze (M7; not pinned) |

Primary Anthropic total: **52 runs** (40 simulation + 12 single-author). Plus 6 OpenAI. Documented-report control, face-validity one-prompt reports and rehearsal are **not** matrix cells here (rehearsal uses non-study IDs and the same machinery).

**Not available yet, and not built here:** School S and Ahn fixtures, the Ahn frozen network file, the 7 / 5 / 4 draw ID, the 6 replicate IDs, paraphrase wording, the OpenAI id. The study repo `main` holds only `docs/research/fixtures/ciepss_school_b_network.csv` and `plausibility_case_document.json`. Everything in this PR is built and tested on **synthetic** fixtures; real fixtures plug in at freeze.

## 4. Code today (`main` @ `afb91d7`)

- `simulation/sampling_strategy.py` (337 lines): `SAMPLING_STRATEGY_VALUES` = `full_census`, `role_stratified`, `hybrid_core_remainder`, `posture_maxvar`, `network_centrality`. `compute_fidelity_tiers` assigns tiers 1/2/3 among **all** personas in the run (l. 215–279). Nothing selects a subset. `role_stratified` puts half the non-representatives at Tier 3 (l. 63–77); `network_centrality` uses degree centrality (l. 185–212).
- `api/simulations.py`: personas built twice, once in preflight (l. ~869–898) and once at queue time (l. 1166–1255), via `build_personas_*` from `agent_limit`; agent ids are `f"{persona_id}_{i:03d}"` by slot index (l. 773, 1206; orchestrator l. 276). Network CSV edges are keyed to these ids (l. 470–474, 1212–1219).
- Global `random.seed(random_seed)` in the orchestrator (l. 796); tier-3 and speaker RNGs derive from `random_seed` (l. 312–329).
- `roster/tenure_draw.py`: frozen tenure draw with a sha256-keyed local RNG (pattern to copy). `scripts/draw_tenure_windows.py` writes `basis = "frozen tenure draw {draw_id} (algorithm v1)"` but no `tenure_draw_id` field reaches `config_snapshot`.
- `roster_windows.py::active_agents_per_round_rows` and `db/repo.py` l. 1779–1818 already export `active_agents_per_round` when windowing is active.
- `api/experiments.py`: `ExperimentRunStep` has no `random_seed`, `model_profile_id`, `run_arm`, cell or variant field; all children share the experiment's `random_seed` (l. 99, 205–209, 441). `ExperimentCreateRequest` has no `model_profile_id` (M5 D11). `runs` max 16 (l. 129); `total_rounds` ≤ 25 (l. 100); each child waits with `timeout_seconds=900.0` (l. 477–482). The M5 batch gate (`gate_batch_or_refuse`) runs before `create_experiment` (l. 387).
- No paraphrase / prompt-variant support exists anywhere (`rg -i "paraphrase|prompt_variant"` finds nothing in `backend/src`).

## 5. M2: inclusion sampling

### 5.1 New strategy values (S1)

Add `role_stratified_inclusion`, `network_priority`, `random_inclusion` to `SAMPLING_STRATEGY_VALUES`. **Leave `role_stratified`, `network_centrality`, `posture_maxvar`, `hybrid_core_remainder`, `full_census` byte-for-byte unchanged** (old runs and ~90 test files depend on them). The freeze manifest records the operationalisation, so naming is not a design change.

### 5.2 Selection step

New pure module `simulation/inclusion_sampling.py`:

```python
@dataclass(frozen=True)
class InclusionDraw:
    strategy: str                    # one of the three new values
    inclusion_size: int              # default 10
    pool_agent_ids: tuple[str, ...]  # full documented roster, full-roster ids, in roster order
    included_agent_ids: tuple[str, ...]   # in roster order (not draw order)
    excluded_agent_ids: tuple[str, ...]
    roles_in_pool: tuple[str, ...]
    roles_missing: tuple[str, ...]   # roles with no included member (reported, never repaired)
    rng_key: str | None              # e.g. "m2-inclusion|v1|random_inclusion|<replicate_id>"; None for network_priority
    algorithm_version: str           # "v1"
    draw_sha256: str                 # sha256 of the canonical JSON of the fields above

def draw_inclusion(*, strategy, personas, pool_agent_ids, inclusion_size, replicate_id,
                   network_edges=None, role_key="role") -> InclusionDraw: ...
```

Rules:
- **Pool** = the documented roster after `agent_limit` / roster CSV, **before** synthetic remainder. Synthetic remainder personas are never in the pool.
- **RNG**: a local `random.Random` seeded from `sha256(f"m2-inclusion|v1|{strategy}|{replicate_id}")` (S6). It must **not** touch the global `random` state, so census and legacy runs are bit-identical to today.
- `random_inclusion`: uniform sample without replacement of `inclusion_size` from the pool. No role repair. `roles_missing` lists any role with zero included.
- `role_stratified_inclusion`: one per distinct role (random within the role), then fill to `inclusion_size` from the rest (S3, default uniform random). If distinct roles > `inclusion_size`, **refuse** (422 / `ValueError`), do not truncate.
- `network_priority`: deterministic, no RNG. Rank by the rule in S2 (default: holders of a fixture-tagged formal role first, then documented-tie count descending, then roster order). Ties counted from the supplied network file only; **no network file → refuse** (no silent fallback to census or degree-0 ranking).
- `inclusion_size` must be ≤ pool size, ≥ 1. `inclusion_size == pool size` is allowed and recorded.
- After selection, **all included agents are Tier 1** (pre-reg: inclusion cells are LLM fidelity; unselected are omitted, not remainder). No tier banding.

### 5.3 Wiring

- Apply selection in **one shared helper** used by both preflight and queue paths in `api/simulations.py`, so the preflight estimate is for the included subset (cost must reflect 10 agents, not 19).
- Included agents **keep their full-roster agent ids** (S1 note; e.g. `teacher_07_006` stays `_006`), so network edges, windows and audits stay valid. If the builder must re-index, the snapshot must carry an explicit `full_roster_id → run_agent_id` map and the network CSV must be remapped; say which in the closeout.
- Network edges with an excluded endpoint are dropped for visibility; the dropped count is recorded.
- Activity windows travel with each included persona unchanged.
- Excluded actors are not on the run roster: they do not speak, are not in peer context, are not announced in absence notices, and do not count in `active_agents_per_round`.
- A round where no included agent is active (S4): run it with zero speaking turns, record `active_count: 0` and a run warning, continue. Must not crash or divide by zero (convergence / spread).
- Single-author arm: inclusion strategies are **not** valid with `run_arm=single_author_baseline` (pre-reg has baselines only for census). Refuse with 422.

### 5.4 Exports

`config_snapshot.inclusion_draw` = the `InclusionDraw` fields (plus `network_edges_dropped`), present for every inclusion run, absent for census/legacy runs. `sampling_audit` stays as today for legacy strategies; for new strategies it lists the included agents at Tier 1 with rationale `"<strategy>: included (draw <draw_sha256[:12]>)"`. `active_agents_per_round` must be present for every census and inclusion run of a windowed fixture (already true for census; verify for inclusion). Bump `EXPORT_VERSION` 16 → 17 (S-note: list the existing tests that pin "16"; the tester updates only those literals).

### 5.5 Prompt variants (paraphrase cells)

- New run field `prompt_variant_id: str = "primary"`.
- `"primary"` → today's prompt text, **byte-identical** (assert with a captured payload).
- Any other id must be found in the scenario's frozen `prompt_variants` mapping (new optional scenario/fixture key; S5 default: replaces the **system-prompt framing text only**; the user-prompt frame, state-JSON instruction and parsers are unchanged). Unknown id → refuse before any LLM call.
- Variant text is hashed (`prompt_variant_sha256`) into `config_snapshot`. Wording itself is a freeze object; the PR ships only a synthetic demo variant.
- `prompt_variant_id != "primary"` with `run_arm=single_author_baseline` → refuse (pre-reg l. 391: baseline paraphrases not required).

## 6. Matrix half

### 6.1 Experiment API additions (`api/experiments.py`)

- `ExperimentCreateRequest.model_profile_id: str | None` (M5 D11), validated like `SimulationRunRequest.model_profile_id`.
- `ExperimentRunStep` gains optional overrides: `random_seed` (the replicate ID), `model_profile_id`, `run_arm`, `inclusion_size`, `prompt_variant_id`, `matrix_cell_id`. Each child uses its own `random_seed` when set.
- Child wait timeout becomes a setting (`SENNA_EXPERIMENT_CHILD_TIMEOUT_SECONDS`, default **900**, unchanged behaviour) (S9).
- The M5 batch gate stays exactly where it is; nothing new may call `queue_simulation_run(..., skip_spend_gate=True)` outside a path that already passed `gate_batch_or_refuse`.

### 6.2 Matrix file and runner

New `scripts/run_study_matrix.py` plus `backend/src/senna_backend/study_matrix.py` (pure: load, validate, expand, cost). Matrix file (YAML or JSON):

```yaml
matrix_id: demo-matrix-v1
model_profile_id: anthropic_sonnet_5_5
tenure_draw_id: demo-draw-001          # recorded on every run (pre-reg l. 705)
replicate_ids: [9101, 9102, 9103, 9104, 9105, 9106]
deny_replicate_ids_file: null          # optional extra list; built-in deny list always applies
invariants:                            # every expanded run must have exactly these values
  convergence_threshold: null
  likert_self_report_enabled: true     # simulation arm only
  importance_scoring_enabled: false
  weighted_retrieval_enabled: false
  reflection_enabled: false
  turn_order_policy: hierarchical
  visibility_policy: network_bounded
  simulation_mode: full_round_robin
cases:
  case_a: {scenario_id: demo_case_a, horizon: 15, network_csv_path: ...}
  case_b: {scenario_id: demo_case_b, horizon: 20, network_csv_path: ...}
cells:
  - {cell_id: rq2_random_inclusion, case: case_b, run_arm: simulation,
     sampling_strategy: random_inclusion, inclusion_size: 10, replicates: all}
  - {cell_id: rq2_paraphrase_p1, case: case_b, run_arm: simulation,
     sampling_strategy: full_census, prompt_variant_id: p1, replicates: [0, 1]}   # indexes into replicate_ids
```

Validation (refuse the whole matrix, list every error):
- `total_rounds` of every run = its case `horizon`; horizon ∈ {15, 20} for study-labelled execution (other values allowed only without a study label, for dev).
- invariants hold for every run (single-author arm ignores Likert); no cell overrides an invariant.
- replicate IDs: none in the built-in deny list **42, 43, 44, 101–110, 500–509** (pre-reg l. 471) or the optional deny file; no duplicates.
- paraphrase cells: census strategy, simulation arm only.
- inclusion strategies: simulation arm only; `inclusion_size` default 10.
- `hybrid_core_remainder` cells: costed in dry run, **refused at execute** with reason `hybrid_requires_m4` until M4 + M-hybrid-visibility merge (S10).
- every cell's model profile resolves; an unpinned OpenAI profile → that cell is reported `unpriced` in dry run and refused at execute.

Every run's `config_snapshot.matrix` = `{matrix_id, matrix_sha256, cell_id, replicate_id, run_arm, sampling_strategy, inclusion_size, prompt_variant_id, total_rounds, horizon_rule: "fixed", tenure_draw_id, activity_windows_sha256, model_profile_id}`. `activity_windows_sha256` hashes the resolved windows table for that run.

Runner modes:
- `--dry-run` (**default**). No ledger writes, no LLM, no network. For every run: preflight USD (M5 `preflight_cost_for_request`), reserve (`gate_reserve_usd_micro`), D3a hard stop (`hard_stop_usd_micro`). Prints a per-cell table and totals in **USD and SGD** at the ledger's pinned FX, the ledger `remaining_usd` before and after the matrix reserve, and the `spend_guard_dry_run_verdict` for the matrix total. Also prints every inclusion draw (`--draws` writes them to JSON) — this is the freeze-time draw audit. Exit code 0 if the matrix would be allowed, 2 if refused, 1 on validation errors.
- `--execute --study-label <label> --confirm-matrix-sha256 <sha>`: refuses unless the dry-run verdict for the **whole remaining matrix** is allowed, then submits batches of ≤ 16 runs grouped by case, each through the existing experiment path and therefore through `gate_batch_or_refuse`. A refused batch stops the runner; completed batches are not retried automatically. Resumable: `--skip-completed` skips (cell_id, replicate_id) pairs already completed under the same `matrix_sha256`.
- `--provider lmstudio`: forces the free local profile for every cell (no study label allowed with it) for end-to-end free testing on Roach.

### 6.3 Free test path

The suite must exercise the whole flow with `LLM_PROVIDER=lmstudio`, blank `*_API_KEY`, and `llm_complete` patched or the HTTP layer faked (`tests/sonnet55_test_support.py::FakeAnthropicTransport`). The ledger lives in `tmp_path` (existing `tests/conftest.py`).

## 7. Acceptance criteria (testable behaviours)

**S — sampling**
- S1 Census and every legacy strategy: identical `config_snapshot.sampling_audit` and speaking order to `afb91d7` for the same seed (golden fixture), and no `inclusion_draw` key.
- S2 `random_inclusion`, pool 19, size 10: exactly 10 included, all Tier 1, 9 excluded; excluded agents never appear in transcript rows, peer context, absence notices or `active_agents_per_round`.
- S3 Same replicate ID → identical `included_agent_ids` and `draw_sha256` across two runs and across preflight vs queued run; different replicate ID → (for some seed pair) different draw. Global `random` state before/after `draw_inclusion` unchanged.
- S4 `random_inclusion` never repairs roles: a seed whose draw omits a role reports it in `roles_missing` and still runs.
- S5 `role_stratified_inclusion`: every role in the pool has ≥ 1 included member; size 10; distinct roles > size → 422 before any LLM call.
- S6 `network_priority`: same 10 for every replicate ID; ranking follows the S2 rule on a synthetic network; no network file → 422; an edge to an excluded agent is dropped and counted.
- S7 Preflight for an inclusion run equals preflight for a census run of the 10 included agents (cost reflects the subset).
- S8 Zero-active round in an inclusion subset: run completes, that round has `active_count == 0`, a warning is recorded.
- S9 Inclusion strategy or non-primary variant with `run_arm=single_author_baseline` → 422.
- S10 Activity windows of included agents unchanged; `active_agents_per_round` present for windowed inclusion runs.

**P — prompt variants**
- P1 `prompt_variant_id="primary"`: captured wire payload byte-identical to `afb91d7`.
- P2 A synthetic variant changes only the system-prompt framing text; user prompt identical; `prompt_variant_sha256` recorded.
- P3 Unknown variant id → refused before any LLM call (fake transport receives zero calls).

**E — experiments API**
- E1 `model_profile_id` on an experiment reaches every child's `config_snapshot.model_profile`.
- E2 Per-step `random_seed` → each child's `random_seed` equals its step value; omitted → experiment value (old behaviour).
- E3 Existing experiment requests without the new fields behave as before (golden).
- E4 A paid batch still hits `gate_batch_or_refuse` before any `experiments` / `simulation_runs` row is written (refused batch → zero rows).

**M — matrix**
- M1 Validation errors: horizon ≠ case horizon; non-null convergence; invariant override; deny-listed or duplicate replicate ID; paraphrase on non-census; inclusion on single-author. Each is reported and nothing runs.
- M2 Expansion count for the pre-reg-shaped synthetic matrix = 52 Anthropic runs (+ OpenAI cells listed as `unpriced`).
- M3 Every executed run has a complete `config_snapshot.matrix` block with the fields in §6.2.
- M4 Dry run writes nothing to the ledger (event count before = after) and makes zero network calls (sockets blocked).
- M5 Dry-run totals: sum of per-run preflight = printed total; SGD = USD × pinned FX; reserve = 2 × estimate at margin 1.00; uses the ledger's FX, and refuses with a clear message if FX is not pinned.
- M6 Execute refuses when the whole-matrix reserve exceeds remaining budget (temp ledger with a small cap), before any batch runs.
- M7 Execute without `--study-label` on a paid profile, or with a wrong `--confirm-matrix-sha256`, refuses.
- M8 Batches ≤ 16 runs; each batch produces a ledger reserve event; a refused second batch leaves the first batch's runs intact and stops.
- M9 `--skip-completed` resumes without re-running completed (cell, replicate) pairs.
- M10 Hybrid cells: costed in dry run; execute → `hybrid_requires_m4`.
- M11 `--provider lmstudio` end-to-end on a synthetic 2-cell matrix completes with zero ledger events and zero paid calls.
- M12 Draw audit: `--draws out.json` lists every inclusion run's draw; re-running gives a byte-identical file.

**X — safety**
- X1 No new code path calls `queue_simulation_run(skip_spend_gate=True)` without a prior batch gate (route/CLI audit test).
- X2 Sentinel key never appears in matrix outputs, draw files, snapshots or logs.

## 8. Files in scope

Add: `backend/src/senna_backend/simulation/inclusion_sampling.py`, `backend/src/senna_backend/study_matrix.py`, `scripts/run_study_matrix.py`, `docs/examples/m_sampling_demo_scenario.yaml` (19 invented actors, ≥ 4 invented roles, invented windows and edges), `docs/examples/m_sampling_demo_network.csv`, `docs/examples/m_sampling_matrix_demo.yaml`, `docs/research/M_SAMPLING_SPEC.md` (this file; already committed on `m-sampling-spec` together with its `.gitignore` allowlist line, so do not re-add it), `docs/handoffs/HANDOFF_SENNA_M_SAMPLING.md`, `docs/iterations/senna-m-sampling-closeout.md`.

Change: `simulation/sampling_strategy.py` (values only), `api/simulations.py` (shared selection helper in preflight + queue; `prompt_variant_id`, `inclusion_size` request fields), `api/experiments.py` (§6.1), `simulation/orchestrator.py` (zero-active round; variant hook only), `llm/prompt_templates.py` (variant hook; primary byte-identical), `scenarios/registry.py` / `loader.py` / `validate.py` / `serialize.py` (optional `prompt_variants`, optional formal-role tag for S2), `db/repo.py` + `export_bundle.py` (snapshot/export fields, `EXPORT_VERSION` "17"), `config.py` (child timeout setting), `agent/orchestrator.py` + `api/capabilities.py` (list new strategy values), `CLAUDE.md` / `docs/SESSION_STATE.md` (one line each).

Out of scope: M4, M-hybrid-visibility, M6, M7 (OpenAI pin), M8 manifest, M-state-audit, M-anchors, frontend, prices, the preflight formula, Likert, memory, real fixtures.

## 9. Don'ts

- No paid calls, no network in tests, no secrets, never open `backend/.env`.
- Synthetic data only. No MOE, School S, Ahn or CIEPSS names, text, roles or network.
- Do not change census or legacy-strategy behaviour, the preflight formula, any price row, the spend guard, ledger or FX.
- Do not edit the pre-registration or anything in `senna-sstrf-study`.
- No merge, no deploy, no force-push, no rebase of pushed commits, no `git reset --hard`, no `git clean`.
- Do not write or edit tests (the tester does). Do not edit `backend/tests/`.

## 10. Cost of the full matrix (free preflight; no calls)

Computed on 4 Dec 2026 by running the repo's own estimator (`simulation/preflight.py::estimate_run_preflight`, `spend/reserve.py`) at `afb91d7`, default settings (`llm_max_tokens` 1024, `peer_context_max_chars` 1200, `working_memory_last_k` 2), Likert on for the simulation arm, memory off, School S windows 7/8/7 active, Ahn unwindowed (draw unknown). Script: `/workspace/senna/m_sampling/matrix_preflight.py`; output `matrix_preflight_output.json`. FX 1.28 (ledger, D1).

| Cell | Runs | Sonnet 5.5 per run (US$) | Cell US$ |
|---|---:|---:|---:|
| RQ1 census School S, 9 × 15 | 6 | 2.7324 | 16.39 |
| RQ1 single-author | 6 | 0.9052 | 5.43 |
| RQ2 census Ahn, 19 × 20 | 6 | 7.6912 | 46.15 |
| RQ2 single-author | 6 | 3.1426 | 18.86 |
| RQ2 hybrid checks (19 core; remainder assumed $0) | 2 | 7.6912 | 15.38 |
| RQ2 role-stratified 10 × 20 | 6 | 4.0480 | 24.29 |
| RQ2 network-priority 10 × 20 | 6 | 4.0480 | 24.29 |
| RQ2 random-inclusion 10 × 20 | 6 | 4.0480 | 24.29 |
| Paraphrase RQ1 | 4 | 2.7324 | 10.93 |
| Paraphrase RQ2 | 4 | 7.6912 | 30.76 |
| **Total, 52 Anthropic runs** | **52** | | **216.77 (≈ S$277.47)** |
| Ledger reserve at margin 1.00 (2×) | | | **433.54 (≈ S$554.93)** |

- Window-adjusted (School S only): US$211.71.
- Same 52 runs in pre-reg §13.2 (l. 622–632, measured Arc 12 tokens × 1.3, Sonnet list price): 233.20 + 12.78 = **US$245.98 (≈ S$314.85)**.
- Repo default `claude-haiku-5-5` (profile `anthropic_default`): **US$108.38 (≈ S$138.73)**, but **no Haiku 5.5 price is recorded in the repo**. `model_profiles.py::resolve_anthropic_pricing_key` maps any `haiku-5` id to the `anthropic_haiku_4_5` row (US$1 / US$5, `economics.py` l. 25). That row is not `verified`, so M5 Q2 refuses a study-labelled Haiku run. The pre-reg forbids the Haiku default for confirmatory runs (l. 377).
- Not in the 52: OpenAI arm (unpriced, id not pinned), rehearsal (8 runs, pre-reg US$36.97), US$100 hold. Pre-reg recommended plan ≈ S$532 total.
- Effective cap US$1,093.75 (S$1,400). Matrix preflight = 19.8% of it; matrix reserve = 39.6%.
- The preflight is a heuristic (2,500 input tokens per turn, output = `llm_max_tokens` ÷ 2 = 512). The Sonnet agent-turn wire floor is 2,048 (`anthropic_request.py` l. 18), so real output could be higher. Rehearsal tokens are the real number. If Roach's `backend/.env` sets `LLM_MAX_TOKENS`, Roach preflight will differ (I did not read `.env`).

## 11. Pre-reg deviations to flag

- **None in the design.** Cells, N, horizons and sizes match §12.
- **Changelog line still owed:** M5 is split into guard (merged) and matrix (this PR) — M5 spec §12 item 1 asked for a v3.2 changelog line; `PREREG_V3_2_CHANGELOG_DRAFT.md` has only DEV-9 for M5. Wording change only.
- **Naming:** new strategy values instead of upgrading `role_stratified` in place (S1). The freeze manifest must record the values. Not a design change.
- **Network-priority rule** (S2) is an interpretation of "formal role plus counted documented ties"; the chosen rule becomes a freeze object.
- Hybrid preflight double-counts remainder Likert until M4 (preflight l. ~133 counts `rounds × agents` Likert turns including remainder). Cost note only.

## 12. Decisions (DECIDED by Mark 4 Dec 2026, all as recommended)

| ID | Choice | Status and chosen option |
|---|---|---|
| S1 | (a) new values `role_stratified_inclusion` / `network_priority` / `random_inclusion`, legacy unchanged; or (b) change `role_stratified` / `network_centrality` in place | DECIDED by Mark 4 Dec 2026: **(a)** |
| S2 | Network-priority rank: (a) fixture-tagged formal-role holders first, then documented-tie count desc, then roster order; (b) tie count only, then role_level, then roster order; (c) a weighted sum | DECIDED by Mark 4 Dec 2026: **(a)**, closest to "formal role plus counted documented ties" |
| S3 | Role-stratified fill after one-per-role: (a) uniform random from the rest; (b) proportional to role size | DECIDED by Mark 4 Dec 2026: **(a)** (same result if Ahn has 4 role types: 3 single-holder roles + 7 of 16 teachers) |
| S4 | Zero-active round in an inclusion subset: (a) run it empty, record and warn; (b) refuse the draw | DECIDED by Mark 4 Dec 2026: **(a)**; (b) would be silent repair |
| S5 | Paraphrase varies (a) system-prompt framing only; (b) system and user prompt | DECIDED by Mark 4 Dec 2026: **(a)** keeps parsers and context identical |
| S6 | Inclusion RNG keyed by (a) replicate ID + strategy; (b) replicate ID only | DECIDED by Mark 4 Dec 2026: **(a)** |
| S7 | Replicate IDs: pick 6 at freeze (not now); built-in deny list 42–44, 101–110, 500–509 plus a deny file I compile from the diagnostic files | DECIDED by Mark 4 Dec 2026: **yes** |
| S8 | Start now off `main` and merge `main` in when bundle B lands; or wait for B | DECIDED by Mark 4 Dec 2026: **start now** (mid-Dec deadline) |
| S9 | Keep 16-run batches with a whole-matrix pre-check and a configurable child timeout (default 900 s); or raise the cap | DECIDED by Mark 4 Dec 2026: **keep 16 + configurable timeout**; a 19 × 20 Sonnet run (760 calls) may exceed 900 s |
| S10 | Hybrid cells refused at execute until M4 + M-hybrid-visibility merge | DECIDED by Mark 4 Dec 2026: **yes** |
