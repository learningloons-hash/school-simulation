# M-BASELINE closeout (builder — correction pass 3)

## Branch / PR

- Branch: `m-baseline-single-author`
- PR: https://github.com/learningloons-hash/school-simulation/pull/22
- Head SHA: *(see tip commit on branch)*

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

## Compliance

No paid API calls, secrets, deploy, or merge. No existing test files edited.