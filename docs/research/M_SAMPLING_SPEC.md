# M-SAMPLING: true inclusion sampling cells (pre-reg M2) + study run matrix (pre-reg M5, matrix half)

**Repo:** `learningloons-hash/school-simulation` · **Base:** `main` @ `afb91d7` (M5 #24) · **Builder branch:** `m-sampling` · **Tests branch:** `m-sampling-tests`  
**Status:** DRAFT v1, 4 Dec 2026 (Asia/Singapore). Decisions S1–S10 (§12): **DECIDED by Mark 4 Dec 2026**, all as recommended.  
**Full specification:** This file is the repository copy of DRAFT v1 committed at the opening of the `m-sampling` builder run (identical to the architect builder brief appendix). Acceptance ids: §7 below.

---

## 1. Goal

1. **M2 sampling cells.** `role_stratified_inclusion`, `network_priority`, `random_inclusion` select an included subset (default 10) from the documented roster; omitted actors are excluded from the run; draws are exported and auditable.
2. **Study run matrix.** Frozen matrix file, dry-run costing through M5 preflight + ledger, execute only through batch gate; experiments gain `model_profile_id` and per-step replicate fields.

## 5–6. Implementation summary (code map)

- `simulation/inclusion_sampling.py` — `InclusionDraw`, `draw_inclusion` (local sha256 RNG; S6)
- `simulation/run_roster.py` — shared `prepare_run_roster` for preflight + queue
- Legacy strategy values unchanged; new values in `SAMPLING_STRATEGY_VALUES`
- `prompt_variant_id` / scenario `prompt_variants`; `"primary"` byte-identical framing
- `study_matrix.py`, `scripts/run_study_matrix.py`
- `EXPORT_VERSION` 17

## 7. Acceptance criteria (testable)

**S:** S1 legacy unchanged; S2–S10 inclusion, preflight parity, zero-active round, single-author拒绝, windows.  
**P:** P1 primary byte-identical; P2 synthetic variant; P3 unknown variant refused.  
**E:** E1–E4 experiments / batch gate.  
**M:** M1–M12 matrix validation, dry-run, execute, hybrid, draws.  
**X:** X1 skip_spend_gate audit; X2 no secrets in outputs.

## 12. Decisions (DECIDED 4 Dec 2026)

| ID | Choice |
|---|---|
| S1 | New values `role_stratified_inclusion` / `network_priority` / `random_inclusion`; legacy unchanged |
| S2 | Formal-role holders first, tie count desc, roster order |
| S3 | Role-stratified fill: uniform random from rest |
| S4 | Zero-active round: run empty, warn, `active_count: 0` |
| S5 | Paraphrase: system framing only |
| S6 | Inclusion RNG: sha256 replicate + strategy |
| S7 | Deny list 42–44, 101–110, 500–509 + optional file |
| S8 | Start off spec branch; merge main (no rebase) |
| S9 | Batches ≤16; child timeout configurable (default 900s) |
| S10 | Hybrid costed in dry-run; execute refused (`hybrid_requires_m4`) |