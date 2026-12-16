# Senna Project — Claude Instructions

## Review Protocol
- **No documents** unless Mark explicitly approves. Arc and iteration reviews go in chat only.
- **Succinct replies** — summarise key points and follow-ups inline. Conserve credits.
- After each arc: verdict, what landed well, issues found, follow-up actions. Max ~8 lines.

## Project Context
- Codebase is `school-simulation/`; the product is called **Senna** (see root `README.md` / `NOTICE` for attribution)
- Backend (FastAPI, port 8100); **Arcs 1–5** left the API surface stable for UX work — **Arc 6** (`HANDOFF_SENNA_ARC6.md`) intentionally changes the backend (round summaries, transcripts, prompt caps) — no frontend in that arc unless a later handoff says so
- Frontend (React/TypeScript/Vite, port 3100) — Arcs 1–5 UX redesign complete
- Arc workflow: Claude designs handoff → Cursor Architect seeds → Cursor Builder implements → Cursor reviews → Claude reviews arc

## Design System
- Font: `-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
- Palette: bg `#F7F6F2`, card `#FFFFFF`, text `#1A1A1A`, secondary `#595F6B` (page / `theme.ts` token; `#6B7280` still used for muted text on white cards where noted), accent `#4A6FA5`, border `#E5E3DC`, success `#4CAF82`, error `#E05252`
- 75% Apple minimal, 25% practical warmth — labels and helper text stay visible where they help

## Arc Status
| Arc | Theme | Status |
|-----|-------|--------|
| 1 | Brand & Language Foundation | ✅ CLOSED |
| 2 | Run Setup Experience | ✅ CLOSED |
| 3 | Live Experience & Results | ✅ CLOSED |
| 4 | Advanced Features Accessible | ✅ CLOSED |
| 5 | Visual Design & Polish | ✅ CLOSED |
| 6 | Context Bounding & Simulation Transcripts | ✅ CLOSED |
| 7 | Model Portability Foundation | ✅ CLOSED (GM PASS) — [`docs/handoffs/HANDOFF_SENNA_ARC7.md`](docs/handoffs/HANDOFF_SENNA_ARC7.md) (`senna-iter-30`–`34`) |
| 8 | Model Ecosystem and Guardrails | ✅ CLOSED (GM PASS) — [`docs/handoffs/HANDOFF_SENNA_ARC8.md`](docs/handoffs/HANDOFF_SENNA_ARC8.md) (`senna-iter-35`–`39`) |
| 11 | Memory Architecture | ✅ CLOSED (GM PASS WITH ISSUES, 2026-08-24) — [`docs/handoffs/HANDOFF_SENNA_ARC11.md`](docs/handoffs/HANDOFF_SENNA_ARC11.md) / [`senna-iter-53-closeout.md`](docs/iterations/senna-iter-53-closeout.md) (`senna-iter-49`–`53`) |
| 12 | Freeze and Study Readiness | ✅ CLOSED — [`HANDOFF_SENNA_ARC12.md`](docs/handoffs/HANDOFF_SENNA_ARC12.md) / [`senna-iter-58-closeout.md`](docs/iterations/senna-iter-58-closeout.md) (pre-reg signed 2026-08-25; validity trials may proceed) |

**Research milestones (not numbered Arcs):** **M-SAMPLING** — M2 inclusion cells + study matrix (`m-sampling`); see [`HANDOFF_SENNA_M_SAMPLING.md`](docs/handoffs/HANDOFF_SENNA_M_SAMPLING.md) / [`M_SAMPLING_SPEC.md`](docs/research/M_SAMPLING_SPEC.md). M-RENAME — package `senna_backend`, dist `senna-backend`; see [`HANDOFF_SENNA_M_RENAME.md`](docs/handoffs/HANDOFF_SENNA_M_RENAME.md). M-ROSTER — roster join/leave windows (builder PR `m-roster-join-leave`); see [`HANDOFF_SENNA_M_ROSTER.md`](docs/handoffs/HANDOFF_SENNA_M_ROSTER.md). **M-BASELINE** — single-author baseline + peer-window fix (builder PR `m-baseline-single-author`); see [`HANDOFF_SENNA_M_BASELINE.md`](docs/handoffs/HANDOFF_SENNA_M_BASELINE.md) / [`M_BASELINE_SPEC.md`](docs/research/M_BASELINE_SPEC.md). **M5** — spend guard (`m5-spend-guard`); see [`HANDOFF_SENNA_M5.md`](docs/handoffs/HANDOFF_SENNA_M5.md) / [`M5_SPEND_GUARD_SPEC.md`](docs/research/M5_SPEND_GUARD_SPEC.md). **M4 + hybrid visibility** — Likert Tier-3 skip, fail-closed anchors, inert remainder (`m4-hybrid-visibility`); see [`HANDOFF_SENNA_M4.md`](docs/handoffs/HANDOFF_SENNA_M4.md) / [`M4_SPEC.md`](docs/research/M4_SPEC.md). **M-ANCHORS** — scripted fixture-hygiene freeze gate (`m-anchors`); see [`HANDOFF_SENNA_M_ANCHORS.md`](docs/handoffs/HANDOFF_SENNA_M_ANCHORS.md) (spec on branch `m-anchors-spec`).
