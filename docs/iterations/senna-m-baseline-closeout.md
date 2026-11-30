# M-BASELINE closeout (builder — correction pass 1)

## Branch / PR

- Branch: `m-baseline-single-author`
- PR: https://github.com/learningloons-hash/school-simulation/pull/22
- Head SHA: _(updated on push; see PR checks)_

## Part A

- Peer window SQL cut + orchestrator union unchanged from first PR; weighted path now uses **filtered** `peer_candidate_cap` fetch for ranking while keeping **unfiltered** extended fetch for inclusion logging.
- ADR-001 `interaction_last_k` cap text corrected to **12** (matches code).

**Probe (coordinator re-check):** r2 `[8, 4×8]`, r3/r4 `[12, 4×8]`, cap1 == cap4 (per correction brief Part A pass).

## Part B corrections (this commit)

| Item | Fix |
|------|-----|
| Union clip/dedupe | Own memory clipped like simulation; dedupe by turn id (peer clip wins) |
| Preflight | Output = speaking × sim per-turn envelope; truncation warning per busiest round vs `single_author_max_tokens` |
| LLM client | 3-tuple `chat_completion_anthropic` preserved; stop_reason via delegate + `_last_*` |
| Memory context | `__single_author__` union inclusion batch per round |
| `preflight_cost_for_request` | Added §9.3 wrapper in `preflight.py` |
| `M_BASELINE_SPEC.md` | Full DRAFT v2 pasted spec (569 lines) |
| Rater | `*Active: …*` membership line per round |
| CLI `--dry-run` | Temp DB, synthetic scenario mapping, real union + prompt builder |
| `raw_prompt` | SHA-256 + `single_author_round_call` pointer |

## Suite (`backend`, `uv run --extra dev pytest -q`)

| | passed | failed | skipped |
|---|---:|---:|---:|
| `main` @ `161bc53` | 673 | 15 | 2 |
| this branch | **665** | **23** | 2 |

**Failing nodeids only on this branch (vs `161bc53`):** 8 export-version pins expecting `EXPORT_VERSION == "14"` while bundle is **15** (`test_iteration28` convergence export field pin, `test_iteration29` …, `test_senna_iter40_likert` …, `test_senna_iter45` …, `test_senna_iter47` …, `test_senna_iter49` …, `test_senna_iter50` export pin, `test_senna_iter51` …). No other new failures vs main.

`test_arc11_ablation_reliability::test_preflight_anthropic_success_passes_silently` **passes** on this branch.

## Preflight output (9 agents × 15 rounds, baseline arm)

| | estimated_output_tokens |
|---|---:|
| Old formula (`speaking × single_author_max_tokens//2`) | 1,105,920 |
| After correction (`speaking × llm_max_tokens//2` envelope) | 33,750 |
| Busiest-round truncation check | ~4,608 vs cap 16,384 (no false warn) |

## Baseline union (fake-model spot checks)

- Post-fix union uses clipped peer/own lines only; dedupe prefers peer clip; inclusion log written for `__single_author__`.
- Reviewers re-run W/C probes on fake baseline (max union line ≤ 1,200 + tag overhead, no `<state>` in union text).

## Compliance

No paid API calls, secrets, deploy, or merge. No existing test files edited.