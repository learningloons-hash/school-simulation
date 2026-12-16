# senna-m-anchors — Fixture-hygiene freeze gate

**Spec:** M-ANCHORS v3 (embedded in builder brief; file on `m-anchors-spec`)  
**Branch:** `m-anchors`  
**Date:** 2026-12-12  
**Status:** Builder complete — **not** certified; independent `m-anchors-tests` not run by builder

## Shipped

| Area | Paths |
|------|--------|
| Gate library | `backend/src/senna_backend/freeze/fixture_hygiene.py`, `__init__.py` |
| CLI | `scripts/check_fixture_hygiene.py` |
| Synthetic demo | `docs/examples/m_anchors_demo_*` |
| Docs | `docs/handoffs/HANDOFF_SENNA_M_ANCHORS.md`, `CLAUDE.md` milestone line |

## Public API (locked names)

`check_fixture`, `HygieneReport`, `HygieneInputError`, `GENERATOR_VISIBLE_SURFACES`, `NEUTRAL_INITIAL_STATE`, `RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS`, `H4_RUN_WORDS`, `H8_WINDOW_WORDS`, `_labels_valid` (import alias to `likert._labels_valid`)

## Builder notes

- `check_fixture(..., source_texts=None)` skips H7 in default mode unless `source_texts` is passed (empty dict still triggers `source_text_not_checked` per source).
- No runtime, schema, or `EXPORT_VERSION` changes.
- Did not write or execute M-anchors-T1–T42.