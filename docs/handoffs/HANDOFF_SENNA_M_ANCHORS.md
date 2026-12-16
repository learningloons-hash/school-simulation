# HANDOFF: Senna M-ANCHORS — fixture-hygiene freeze gate

**Branch:** `m-anchors` (from `main` @ `00e2dff`)  
**Spec:** M-ANCHORS v3 text lives on branch `m-anchors-spec` as `docs/research/M_ANCHORS_SPEC.md` (branch not pushed to origin yet; spec file is **not** part of PR #30)  
**Tests:** independent branch `m-anchors-tests` (builder does not edit `backend/tests/`)

## Delivered

- Library `senna_backend.freeze.fixture_hygiene` — offline checks H0–H8, provenance sidecar, report hashing
- CLI `scripts/check_fixture_hygiene.py` — `--freeze`, extracts, contamination list, overlay flags
- Synthetic demo under `docs/examples/m_anchors_demo_*` (T1 demo set)
- `RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS = True` — `--freeze` fails with `synthetic_demographics_injected` until DEV-15 runtime work (unchanged engine)

## Verification (builder; not independent test gate)

```bash
export LLM_PROVIDER=lmstudio ANTHROPIC_API_KEY= OPENAI_API_KEY= OPENROUTER_API_KEY=
export PYTHONPATH=backend/src

python3 scripts/check_fixture_hygiene.py \
  --fixture docs/examples/m_anchors_demo_fixture.yaml \
  --provenance docs/examples/m_anchors_demo_fixture.provenance.yaml
# expect exit 0; warning synthetic_demographics_injected (+ contamination_scan_skipped if no list)

python3 scripts/check_fixture_hygiene.py --freeze \
  --fixture docs/examples/m_anchors_demo_fixture.yaml \
  --provenance docs/examples/m_anchors_demo_fixture.provenance.yaml \
  --source-text src_a=docs/examples/m_anchors_demo_source_src_a.txt \
  --contamination-list docs/examples/m_anchors_demo_contamination.yaml
# expect exit 1; exactly synthetic_demographics_injected at 00e2dff
```

## Follow-up

- Merge after `m-anchors-tests` overlay green on PR head
- DEV-15: flip `RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS` in same PR as orchestrator demographics fix