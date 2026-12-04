# M-BASELINE closeout (builder — correction pass 4)

## Branch / PR

- Branch: `m-baseline-single-author`
- PR: https://github.com/learningloons-hash/school-simulation/pull/22
- Head SHA: `a9bb4e2` (M-BASELINE squash merge); preflight table below recomputed at this commit (unchanged vs pass 4 table).

## Part A

Unchanged from correction pass 1. Peer window SQL + orchestrator union; weighted path uses filtered `peer_candidate_cap` fetch for ranking.

## Part B — correction pass 2

| Item | Fix |
|------|-----|
| Stop-reason race | Removed `_last_openai_finish_reason` / `_last_anthropic_stop_reason`; router uses `chat_completion_*_with_stop_reason` return tuples (3-tuple `chat_completion_anthropic` contract unchanged). |
| Union double-clip | Peer rows clipped once in `context_union` (no second `clip_recent_interactions`). |
| Own-memory pairing | Per-row `clip_memory_lines` on `format_self_memory_line(row)`; `RuntimeError` if not exactly one line (no positional `zip(strict=False)`). |
| §8.3 inclusion | `build_single_author_union_inclusion_records` records `retrieval_signals.union_seen_by` per turn; `recency_cut` / `char_truncated` not emitted meaningfully for `__single_author__`. |
| CLI | `--scenario` honoured; default `synthetic_baseline_dry_run`; preflight/dry-run no longer hard-code `sq_reading_culture`. |
| Style | `chat_completion_openai_compatible` wrapper moved out of mid-import block in `router.py`. |

## Part B — correction pass 3 (cleanup)

| Item | Fix |
|------|-----|
| Synthetic scenario scope | Removed `synthetic_baseline_dry_run` from `registry._merged_registry`; GET `/scenarios` stays **11** builtins. CLI loads it via `synthetic_baseline_dry_run.py` (`--dry-run` default only; queue rejects CLI-only id). |
| Anthropic test patch | Removed `_CHAT_COMPLETION_ANTHROPIC_LIVE` monkeypatch probe. `llm_complete` uses 3-tuple `chat_completion_anthropic` except `llm_call_site=single_author_round`, which uses `with_stop_reason` (so Arc11 preflight patches still hit the 3-tuple path). |
| OpenAI 3-tuple mock | On `single_author_round`, 3-tuple OpenAI-compatible results set `stop_reason='unknown'` and log a warning (simulation call sites unchanged → `stop_reason` remains `None`). |
| CLI errors | Unknown `--scenario` → stderr message + exit **1** (no API traceback). |

## Suite (`backend`, `uv run --extra dev pytest -q`)

| | passed | failed | skipped |
|---|---:|---:|---:|
| `main` @ `161bc53` | 673 | 15 | 2 |
| this branch | **665** | **23** | 2 |

**Failing nodeids only on this branch (vs `161bc53`):** 8 export-version pins expecting `EXPORT_VERSION == "14"` while bundle is **15**. No other new failures vs main.

`test_arc11_ablation_reliability::test_preflight_anthropic_success_passes_silently` **passes**.

## Preflight output (9 agents × 15 rounds, baseline arm)

| | estimated_output_tokens |
|---|---:|
| Wrong formula (`speaking × single_author_max_tokens//2`) | 1,105,920 |
| Corrected (`speaking × llm_max_tokens//2` per-turn envelope) | **69,120** |

## C1 evidence (fake LLM, 9 agents, full round-robin, `peer_context_max_chars=1200`)

Builder probe at union build time *before* the round’s turns exist (incremental DB states after 1/2/3 completed rounds):

| Union @ round | Union item count | Agent-received dedupe set |
|---:|---:|---:|
| r2 | 9 | 9 (match) |
| r3 | 18 | 18 (match) |
| r4 | 18 | 18 (match) |

- Clipped union bodies match per-agent peer/own rows turn-for-turn (no second truncate marker).
- `seen_by` tags present on every union line; max observed union line length ≤ 1,200; no `<state>` in union bodies (stub responses without state block).

Reviewers re-check on fake baseline.

## Part B — correction pass 4 (builder brief 4)

| ID | Test nodeid | Change |
|----|-------------|--------|
| A1 | `RN::test_B3_window_compliance_audit_recorded_for_baseline` | End-of-run `merge_simulation_config_snapshot` writes `roster_window_audit` (same shape as simulation arm). |
| A2 | `RN::test_B3_handover_notes_recorded_in_config_snapshot` | Refreshes `config_snapshot.roster_windows` with rendered `handover_notes` after notes are built. |
| B1–B2 | `RN::test_B_slot_persona_text_and_tier2_match_simulation`, `RN::test_C1_tier2_clip_is_600_chars` | `fidelity_tiers` on baseline task; Tier-2 slots use `simplified_persona_prompt`; union clip respects tier; `agent_turns.fidelity_tier` set per roster tier. |
| C1 | `RN::test_C6_forbidden_string_never_sent_in_system_prompt` | Forbidden scan covers system + user prompts on send path. |
| C2 | untested | `validate_frozen_single_author_material` once before round 1 (schedule, windows, personas, handover, output instructions). Dialogue hits → `forbidden_dialogue_hits` in audit, not hard-fail mid-run. |
| C3 | untested | `ScenarioConfig.forbidden_prompt_substrings` from fixture YAML; recorded on `config_snapshot`. |
| D1 | `RN::test_D1_per_turn_tokens_are_null` | Baseline `agent_turns` token columns stay NULL; totals from `single_author_round_calls`. |
| D2 | `RN::test_D_run_audit_fields_complete` | `single_author_audit` adds `discarded_outside_text_chars`, `state_update_source` counts, `truncated_attempts`, `rounds_retried`. |
| D3 | untested | `agent_context_inclusion` inserted after successful round; deleted on failed round (`delete_agent_context_inclusion_for_round`). |
| D4 | untested | `single_author_round_calls.max_tokens` stores wire value (post Sonnet 5.5 floor). **Model max output unverified; verify at freeze.** |
| E1–E5 | `SF::test_E2_*` (incl. E5 untagged JSON) | Rater hard vs allowlistable substrings; `substring_allowlist` on renderer; strip unclosed `<state>` and untagged state JSON objects. |
| E3 | `SF::test_E2_D7_renderer_accepts_dialogue_word_allowlist` | `GET …/rater-transcript` passes scenario `rater_dialogue_allowlist`. |
| F1–F7 | `SF::test_F2_*`, `SF::test_F4_*` | Baseline preflight speaking turns = Σ|A_r| after windows/sample_k; peer_limit in input estimate; per-call input warning; economics from round-call sums (export + status). |
| F8 | untested | `preflight_cost_for_request(req, settings=None)` → same `estimated_cost_usd` as `POST /simulations/preflight` (requires initialized DB like the API). |
| G1 | `PW::test_W5_prompted_peers_logged_included_weighted_retrieval` | `extended_raw` union includes filtered weighted candidate pool for inclusion logging. |
| H1–H2 | `SF::test_F5_dry_run_*`, `SF::test_F5_cli_local_run_*` | Builtin dry-run `init_db` + shared preflight path; CLI `wait_for_simulation_terminal` + default local profile. |
| H3–H4 | untested | Paid refusal uses profile `pricing_key` / `api_key_env` (not profile-id substring); `--seeds` comma list; provider from `--model-profile-id`. |

### Tier-2 mixed-clip rule (B)

When one union turn is visible to both Tier-1 and Tier-2 actors, `context_union` keeps the **longest** clipped body among viewers (max peer clip any tier received).

### C2 frozen-material scope

Checked once pre-round-1: system prompt fields, policy schedule, activity-window table, every slot persona/state/task/handover block, output-instruction text, plus scenario `forbidden_prompt_substrings`. Not re-scanned on echoed union/summary dialogue.

### E2 rater substring sets (D7)

**Hard-forbidden (never allowlisted):** `config_snapshot`, `economics`, `random_seed`, `simulation_id`, `condition_label`, `phase_v_seed`, `run arm`, `run_arm`, `model_id`, `single_author`, `model:`, `claude`, `gpt`, `sonnet`, `support=`, `resistance=`, `<state>`.

**Allowlistable (fixture `rater_dialogue_allowlist`):** `baseline`, `seed`, `likert`.

### Suite (`backend`, Linux VM, `uv run --extra dev pytest -q`)

Worktree verification: `origin/m-baseline-tests` `backend/tests` @ `2b84ca4` overlaid on product branch.

| | passed | failed | skipped |
|---|---:|---:|---:|
| `test_m_baseline_*` before pass 4 | 108 | 29 | 0 |
| `test_m_baseline_*` after pass 4 (builder) | **137** | **0** | 0 |
| Full suite after pass 4 | **810** | **15** | 2 |

The **15** failing nodeids match `main` @ `161bc53` (no new failures vs main on this VM).

### Preflight examples (Sonnet 5.5 profile, fake estimate)

| agents | rounds | total_speaking_turns | est. input tok | est. output tok | est. USD |
|---:|---:|---:|---:|---:|---:|
| 9 | 15 | 135 | 192,375 | 69,120 | 1.0759 |
| 19 | 20 | 380 | 598,500 | 194,560 | 3.1426 |

### Untested items — fake-LLM smoke (no network)

```text
# C2 refuse at freeze (scenario title hits forbidden in system blob)
validate_frozen_single_author_material(...) → ValueError before llm_complete

# F8 (after init_db)
preflight_cost_for_request(SimulationRunRequest(...)) → float matching POST /simulations/preflight

# H3
run_single_author_baseline.py --model-profile-id anthropic_sonnet_5_5 → exit 2, stderr refuses paid

# H4
run_single_author_baseline.py --seeds 1,2 --dry-run → two preflight blocks sequentially
```

## Compliance

No paid API calls, secrets, deploy, or merge. No test files committed on this branch (independent tests verified via worktree overlay only).