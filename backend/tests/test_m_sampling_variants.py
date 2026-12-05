"""M-SAMPLING spec §7 P1–P3: prompt variants (paraphrase cells).

Real ``llm_complete`` over ``sonnet55_test_support.FakeAnthropicTransport`` (captured wire payloads),
sentinel key only. P1 compares with a golden from ``main`` @ ``afb91d7`` and is expected to PASS
before and after the build; P2 / P3 are expected to fail until the build lands.
"""

from __future__ import annotations

import hashlib
import json
import re

from test_m_sampling_support import (  # noqa: F401
    GOLDEN_SEED,
    SONNET_PROFILE,
    add_scenario,
    api_client,
    db_count,
    find_key,
    golden_p1,
    install_anthropic_transport,
    load_golden,
    make_mapping,
    ms_env,
    paid_env,
    run_ok,
    wire_payload_bytes,
)

VAR_SCENARIO = "msamp_var_case"
VARIANT_TEXT = "INVENTED-FRAMING-PDEMO: you speak as one member of an invented staff team at a fictional site."


def test_P1_primary_variant_payload_bytes_identical_to_afb91d7(monkeypatch, tmp_path):
    golden = load_golden("golden_p1.json")
    got = golden_p1(monkeypatch, tmp_path, prompt_variant_id="primary")
    assert got["status"] == "completed"
    assert len(got["payloads"]) == len(golden["payloads"])
    for i, (a, b) in enumerate(zip(got["payloads"], golden["payloads"])):
        assert a == b, f"wire payload {i} differs from afb91d7"


def test_P1_variant_field_omitted_payload_bytes_identical_to_afb91d7(monkeypatch, tmp_path):
    golden = load_golden("golden_p1.json")
    got = golden_p1(monkeypatch, tmp_path)
    assert got["payloads"] == golden["payloads"]


def _var_body(**kw):
    body = {
        "scenario_id": VAR_SCENARIO,
        "total_rounds": 2,
        "agent_limit": 4,
        "random_seed": GOLDEN_SEED,
        "model_profile_id": SONNET_PROFILE,
        "llm_provider": "anthropic",
        "llm_concurrency_cap": 1,
    }
    body.update(kw)
    return body


def test_P2_variant_changes_only_system_framing_and_records_sha(monkeypatch):
    paid_env(monkeypatch)
    t = install_anthropic_transport(monkeypatch)
    mapping = make_mapping(VAR_SCENARIO, n=4, rounds=2, likert=True, prompt_variants={"p_demo": VARIANT_TEXT})
    with api_client() as c:
        add_scenario(c, mapping)
        _, prim = run_ok(c, _var_body(prompt_variant_id="primary"))
        primary = [json.loads(p) for p in wire_payload_bytes(t)]
        t.calls.clear()
        _, var = run_ok(c, _var_body(prompt_variant_id="p_demo"))
        variant = [json.loads(p) for p in wire_payload_bytes(t)]
        t.calls.clear()
        _, var2 = run_ok(c, _var_body(prompt_variant_id="p_demo"))
    assert primary and len(primary) == len(variant)
    changed = 0
    for a, b in zip(primary, variant):
        assert a["messages"] == b["messages"], "user prompt / messages changed by the variant (S5 = system framing only)"
        for k in ("model", "max_tokens", "thinking", "output_config"):
            assert a.get(k) == b.get(k), k
        if a["system"] != b["system"]:
            changed += 1
            assert VARIANT_TEXT in b["system"], "variant system prompt does not carry the variant text"
            assert VARIANT_TEXT not in a["system"]
    assert changed > 0, "no system prompt changed under prompt_variant_id=p_demo"

    snap_v = var["config_snapshot"] or {}
    snap_p = prim["config_snapshot"] or {}
    assert snap_v.get("prompt_variant_id") == "p_demo", snap_v.get("prompt_variant_id")
    shas = find_key(snap_v, "prompt_variant_sha256")
    assert shas and re.fullmatch(r"[0-9a-f]{64}", str(shas[0])), shas
    assert shas == find_key(var2["config_snapshot"] or {}, "prompt_variant_sha256")
    assert shas[0] != (find_key(snap_p, "prompt_variant_sha256") or [None])[0]
    if shas[0] != hashlib.sha256(VARIANT_TEXT.encode("utf-8")).hexdigest():
        # Not fixed by the spec (§5.5 says "variant text is hashed"); recorded for the report.
        print(f"NOTE: prompt_variant_sha256 is not sha256(utf-8 text): {shas[0]}")


def test_P3_unknown_variant_refused_before_any_llm_call(monkeypatch):
    paid_env(monkeypatch)
    t = install_anthropic_transport(monkeypatch)
    mapping = make_mapping(VAR_SCENARIO, n=4, rounds=2, likert=True, prompt_variants={"p_demo": VARIANT_TEXT})
    with api_client() as c:
        add_scenario(c, mapping)
        run_ok(c, _var_body(prompt_variant_id="p_demo"))  # positive control: the known id is accepted
        assert any(VARIANT_TEXT in str(x.json.get("system")) for x in t.calls), "known variant not applied"
        t.calls.clear()
        rows = db_count("simulation_runs")
        r = c.post("/simulations/run", json=_var_body(prompt_variant_id="p_missing"))
        pf = c.post("/simulations/preflight", json=_var_body(prompt_variant_id="p_missing"))
    assert r.status_code == 422, r.text[:300]
    assert pf.status_code == 422, pf.text[:300]
    assert t.calls == [], "fake transport received calls for an unknown variant"
    assert db_count("simulation_runs") == rows
