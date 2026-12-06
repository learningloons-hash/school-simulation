"""M4 spec §7 L/A — M4-T1 … M4-T8: Likert skip and fail-closed anchors.

Synthetic fixtures only; fake model only (patched ``llm_complete`` or the fake Anthropic
transport with the sentinel key). Expected to fail on ``main`` @ 74824e2 except the guards
noted per test (T2, T5 Likert-off half, T6 Tier-3 half, T3 self-check).
"""

from __future__ import annotations

import sys
from collections import Counter

import pytest

from test_m4_support import (
    CORE_N,
    LIKERT_SITE,
    ROUNDS,
    TURN_SITE,
    KeyedFakeLLM,
    body_for,
    core_keys,
    detail_text,
    diff_keyed,
    first_diff_excerpt,
    hv_mapping,
    install_keyed_fake,
    install_keyed_wire,
    is_remainder,
    likert_agent_rounds,
    likert_rows_of,
    nothing_ran,
    post_settled,
    run_capture,
    run_fake,
    store_raw_scenario,
    tiers_by_agent,
)
from test_m_sampling_support import (  # noqa: F401
    DEFAULT_INVARIANTS,
    LABEL,
    add_scenario,
    agent_ids_of,
    api_client,
    ledger_counts,
    matrix_cli,
    ms_env,
    personas_of,
    register_label,
    run_ok,
    setup_case,
    study_matrix_module,
    wait_done,
    write_matrix,
)

FIVE = ["f1", "f2", "f3", "f4", "f5"]
SIX = ["l1", "l2", "l3", "l4", "l5", "l6"]


def _expected_one_per_round(agent_ids, rounds=ROUNDS):
    return {(r, a): 1 for r in range(1, rounds + 1) for a in agent_ids}


# ---------------------------------------------------------------------------
# T1 — Tier-3 agents get no Likert call and no row; each eligible agent one per round
# ---------------------------------------------------------------------------


def test_T1_hybrid_remainder_gets_zero_likert_calls_and_rows(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t1_hybrid")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        done, calls = run_fake(c, fake, body_for("m4_t1_hybrid", n_core=CORE_N, remainder=3))
    sid = done["id"]
    tiers = tiers_by_agent(done)
    remainder = sorted(a for a in tiers if is_remainder(a))
    assert len(remainder) == 3 and all(tiers[a] == 3 for a in remainder), tiers  # fixture sanity (passes on main)

    likert_calls = [x for x in calls if x["site"] == LIKERT_SITE]
    rem_calls = sorted({(x["round"], x["agent_id"]) for x in likert_calls if is_remainder(x["agent_id"])})
    rem_rows = sorted({(int(r["round_number"]), r["agent_id"]) for r in likert_rows_of(sid) if is_remainder(r["agent_id"])})
    assert rem_calls == [], f"remainder (Tier 3) agents got {len(rem_calls)} likert_round_end calls: {rem_calls[:6]}"
    assert rem_rows == [], f"remainder (Tier 3) agents have agent_round_likert rows: {rem_rows[:6]}"
    counts = Counter((x["round"], x["agent_id"]) for x in likert_calls)
    assert dict(counts) == _expected_one_per_round(core), (
        f"each documented core agent must get exactly one Likert call per round; got {dict(counts)}"
    )
    assert likert_agent_rounds(sid) == set(_expected_one_per_round(core)), "core agent-rounds without a Likert row"


def test_T1_legacy_strategy_tier3_gets_zero_likert_calls_and_rows(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t1_legacy")
    with api_client() as c:
        add_scenario(c, m)
        done, calls = run_fake(c, fake, body_for("m4_t1_legacy", n_core=CORE_N, strategy="role_stratified"))
    sid = done["id"]
    tiers = tiers_by_agent(done)
    t3 = sorted(a for a, t in tiers.items() if t == 3)
    eligible = sorted(a for a, t in tiers.items() if t != 3)
    assert t3 and eligible, f"fixture must give role_stratified Tier-3 and non-Tier-3 agents: {tiers}"

    likert_calls = [x for x in calls if x["site"] == LIKERT_SITE]
    t3_calls = sorted({(x["round"], x["agent_id"]) for x in likert_calls if x["agent_id"] in t3})
    t3_rows = sorted({(int(r["round_number"]), r["agent_id"]) for r in likert_rows_of(sid) if r["agent_id"] in t3})
    assert t3_calls == [], f"role_stratified Tier-3 agents {t3} got likert_round_end calls: {t3_calls}"
    assert t3_rows == [], f"role_stratified Tier-3 agents have agent_round_likert rows: {t3_rows}"
    counts = Counter((x["round"], x["agent_id"]) for x in likert_calls)
    assert dict(counts) == _expected_one_per_round(eligible), dict(counts)


# ---------------------------------------------------------------------------
# T2 — inactive actors get no Likert (pins M-ROSTER; passes on main)
# ---------------------------------------------------------------------------


def test_T2_inactive_actors_get_no_likert_row_in_inactive_rounds(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    windows = {4: (4, 4), 5: (1, 2)}  # agent 4: inactive r1-3, active r4; agent 5: active r1-2 only
    m = hv_mapping("m4_t2", rounds=4, windows=windows)
    ids = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        done, calls = run_fake(c, fake, body_for("m4_t2", n_core=CORE_N, rounds=4, strategy="full_census"))
    sid = done["id"]
    expected = {
        (r, a)
        for r in range(1, 5)
        for i, a in enumerate(ids)
        if windows.get(i, (1, 4))[0] <= r <= windows.get(i, (1, 4))[1]
    }
    got_calls = Counter((x["round"], x["agent_id"]) for x in calls if x["site"] == LIKERT_SITE)
    assert set(got_calls) == expected and set(got_calls.values()) == {1}, sorted(set(got_calls) ^ expected)
    rows = likert_agent_rounds(sid)
    assert rows == expected, sorted(rows ^ expected)
    assert {r for r, a in rows if a == ids[4]} == {4}, "agent inactive in round 3, active in round 4: row in 4 only"
    assert {r for r, a in rows if a == ids[5]} == {1, 2}


# ---------------------------------------------------------------------------
# T3 — skipping Tier 3 leaves core agents' Likert payloads byte-identical (wire level)
# ---------------------------------------------------------------------------


def test_T3_core_likert_wire_payloads_identical_remainder_0_vs_5(monkeypatch):
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping("m4_t3")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        _, k0, _ = run_capture(c, wire, body_for("m4_t3", n_core=CORE_N, remainder=0, paid=True))
        _, k5, _ = run_capture(c, wire, body_for("m4_t3", n_core=CORE_N, remainder=5, paid=True))
    lk0 = {k: v for k, v in k0.items() if k[2] == LIKERT_SITE}
    lk5 = {k: v for k, v in k5.items() if k[2] == LIKERT_SITE}
    keys = core_keys(lk0, core) | core_keys(lk5, core)
    assert len(core_keys(lk0, core)) == CORE_N * ROUNDS, f"R=0 run captured {len(core_keys(lk0, core))} core Likert payloads"
    diffs = diff_keyed(lk0, lk5, keys)
    sample = diffs[0] if diffs else None
    excerpt = ""
    if sample:
        k = next(k for k in keys if f"{k[0]}|{k[1]}|{k[2]}" == sample)
        excerpt = first_diff_excerpt(lk0.get(k), lk5.get(k))
    assert diffs == [], f"core Likert payloads differ between remainder_count 0 and 5 at {diffs}; first: {excerpt}"


def test_T3_self_check_payload_comparison_detects_planted_difference(monkeypatch):
    """Guard (passes on main): the keyed comparison really sees a one-character change."""
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping("m4_t3_self")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        _, k0, allp = run_capture(c, wire, body_for("m4_t3_self", n_core=CORE_N, remainder=0, paid=True))
    lk = {k: v for k, v in k0.items() if k[2] == LIKERT_SITE}
    assert len(core_keys(lk, core)) == CORE_N * ROUNDS and allp
    assert diff_keyed(lk, dict(lk)) == []
    planted = {k: list(v) for k, v in lk.items()}
    target = sorted(planted, key=str)[3]
    planted[target][0] = planted[target][0][:-2] + "X" + planted[target][0][-1:]
    assert diff_keyed(lk, planted) == [f"{target[0]}|{target[1]}|{target[2]}"]
    missing = {k: v for k, v in lk.items() if k != target}
    assert diff_keyed(lk, missing) == [f"{target[0]}|{target[1]}|{target[2]}"]


# ---------------------------------------------------------------------------
# T4 — Likert on, no anchors: 422 on preflight and queue, nothing runs
# ---------------------------------------------------------------------------


def test_T4_likert_on_without_anchors_refused_on_preflight_and_queue(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    # POST /scenarios refuses likert_self_report_enabled=true without anchors, so the scenario is
    # Likert-off with no anchors and Likert is switched on by the request flag.
    m = hv_mapping("m4_t4", likert=False, anchors=None)
    with api_client() as c:
        add_scenario(c, m)
        body = body_for("m4_t4", n_core=CORE_N, strategy="full_census", likert=True)
        rp = post_settled(c, "/simulations/preflight", body)
        rq = post_settled(c, "/simulations/run", body)
    problems = []
    for name, r in (("preflight", rp), ("queue", rq)):
        if r.status_code != 422:
            problems.append(f"{name}: status {r.status_code} (want 422)")
        elif "likert_anchor_missing" not in detail_text(r):
            problems.append(f"{name}: 422 without likert_anchor_missing: {detail_text(r)[:300]}")
    assert problems == [], problems
    assert nothing_ran() == [], nothing_ran()
    assert fake.calls == [], f"{len(fake.calls)} LLM calls"


# ---------------------------------------------------------------------------
# T5 — malformed construct (5 labels) is an error, not silently dropped
# ---------------------------------------------------------------------------


def test_T5_five_label_construct_refused_naming_it_on_preflight_and_queue(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t5", anchors={"support": SIX, "resistance": FIVE})
    with api_client() as c:
        store_raw_scenario(m)  # the upload validator already refuses a 5-label construct (see report)
        body = body_for("m4_t5", n_core=CORE_N, strategy="full_census", likert=True)
        rp = post_settled(c, "/simulations/preflight", body)
        rq = post_settled(c, "/simulations/run", body)
    problems = []
    for name, r in (("preflight", rp), ("queue", rq)):
        txt = detail_text(r)
        if r.status_code != 422:
            problems.append(f"{name}: status {r.status_code} (want 422)")
        elif "resistance" not in txt:
            problems.append(f"{name}: 422 does not name the malformed construct 'resistance': {txt[:300]}")
    if rq.status_code == 422 and "likert_anchor_missing" not in detail_text(rq):
        problems.append(f"queue: 422 without likert_anchor_missing: {detail_text(rq)[:300]}")
    assert problems == [], problems
    assert nothing_ran() == [] and fake.calls == []


def test_T5_same_scenario_with_likert_off_loads_and_runs(monkeypatch):
    """Guard (passes on main): Likert-off behaviour is unchanged for a fixture with a bad construct."""
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t5_off", anchors={"support": SIX, "resistance": FIVE})
    with api_client() as c:
        store_raw_scenario(m)
        done, calls = run_fake(c, fake, body_for("m4_t5_off", n_core=CORE_N, strategy="full_census", likert=False))
    assert done["status"] == "completed"
    assert [x for x in calls if x["site"] == LIKERT_SITE] == []
    assert len([x for x in calls if x["site"] == TURN_SITE]) == CORE_N * ROUNDS


# ---------------------------------------------------------------------------
# T6 — persona-level malformed anchors
# ---------------------------------------------------------------------------


def test_T6_persona_malformed_anchors_on_eligible_agent_refused_naming_agent(monkeypatch):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t6", persona_anchors={1: {"support": FIVE}})
    persona = m["personas"][1]["persona_id"]
    with api_client() as c:
        add_scenario(c, m)
        body = body_for("m4_t6", n_core=CORE_N, strategy="full_census", likert=True)
        rp = post_settled(c, "/simulations/preflight", body)
        rq = post_settled(c, "/simulations/run", body)
    problems = []
    for name, r in (("preflight", rp), ("queue", rq)):
        if r.status_code != 422:
            problems.append(f"{name}: status {r.status_code} (want 422)")
        elif persona not in detail_text(r):
            problems.append(f"{name}: 422 does not name the agent ({persona}…): {detail_text(r)[:300]}")
    assert problems == [], problems
    assert nothing_ran() == [] and fake.calls == []


def test_T6_persona_malformed_anchors_on_tier3_agent_allowed(monkeypatch):
    """Guard (passes on main): a Tier-3 agent never gets Likert, so its anchors are not checked."""
    from senna_backend.simulation.sampling_strategy import compute_fidelity_tiers
    from senna_backend.scenarios.registry import scenario_from_mapping

    base = hv_mapping("m4_t6_t3")
    cfg = scenario_from_mapping(base)
    tiers, _ = compute_fidelity_tiers(
        sampling_strategy="role_stratified", scenario=cfg, personas_for_run=list(cfg.personas), roster_by_slot=None
    )
    t3_idx = tiers.index(3)
    m = hv_mapping("m4_t6_t3", persona_anchors={t3_idx: {"support": FIVE}})
    install_keyed_fake(monkeypatch)
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for("m4_t6_t3", n_core=CORE_N, strategy="role_stratified", likert=True))
    assert tiers_by_agent(done)[agent_ids_of(m)[t3_idx]] == 3, "fixture: the malformed-anchor agent must be Tier 3"
    assert done["status"] == "completed"


# ---------------------------------------------------------------------------
# T7 — runtime defence: anchors invalid mid-run -> run fails, no warn-and-continue
# ---------------------------------------------------------------------------


def test_T7_anchors_invalid_mid_run_fail_the_run(monkeypatch):
    """Single allowed private seam: ``simulation.likert.resolve_likert_anchor_labels`` (and every
    module that imported it by name). It turns malformed only after the first agent turn, i.e.
    after the queue has accepted the run."""
    import senna_backend.simulation.likert as likert_mod

    state = {"mid_run": False}

    def _flip(rec):
        if rec["site"] == TURN_SITE:
            state["mid_run"] = True

    install_keyed_fake(monkeypatch, KeyedFakeLLM(on_call=_flip))
    original = likert_mod.resolve_likert_anchor_labels

    def _patched(scenario, persona):
        if state["mid_run"]:
            return {"support": tuple(FIVE)}  # declared construct with 5 labels
        return original(scenario, persona)

    for name, mod in list(sys.modules.items()):
        if name.startswith("senna_backend") and getattr(mod, "resolve_likert_anchor_labels", None) is original:
            monkeypatch.setattr(mod, "resolve_likert_anchor_labels", _patched)

    m = hv_mapping("m4_t7")
    with api_client() as c:
        add_scenario(c, m)
        r = c.post("/simulations/run", json=body_for("m4_t7", n_core=CORE_N, strategy="full_census", likert=True))
        assert r.status_code == 200, f"queue must accept the valid fixture: {r.status_code} {r.text[:300]}"
        done = wait_done(c, r.json()["id"])
    assert state["mid_run"], "seam never armed (no agent turn ran)"
    assert done["status"] == "failed", (
        f"run status {done['status']!r}: invalid anchors at runtime must fail the run (no warn-and-continue)"
    )
    reason = str(done.get("failure_reason") or "")
    assert reason.startswith("likert_anchor_missing"), f"failure_reason {reason[:200]!r} must start with likert_anchor_missing"


# ---------------------------------------------------------------------------
# T8 — study matrix: Likert invariant on + case without valid anchors -> validation error
# ---------------------------------------------------------------------------


def test_T8_matrix_case_without_anchors_is_a_validation_error(monkeypatch, tmp_path):
    install_keyed_fake(monkeypatch)
    register_label(LABEL)
    with api_client() as c:
        good = setup_case(c, tmp_path, "m4_t8_good", n=4, horizon=15, prefix="t8g_")
        bad_map = hv_mapping("m4_t8_noanchor", n=4, rounds=15, likert=False, anchors=None, prefix="t8b_")
        add_scenario(c, bad_map)
    bad = {"scenario_id": "m4_t8_noanchor", "horizon": 15, "network_csv_path": None}
    cells = [
        {"cell_id": "c_good", "case": "case_good", "run_arm": "simulation", "sampling_strategy": "full_census", "replicates": [0]},
        {"cell_id": "c_noanchor", "case": "case_noanchor", "run_arm": "simulation", "sampling_strategy": "full_census", "replicates": [0]},
    ]
    path = write_matrix(tmp_path, cases={"case_good": good, "case_noanchor": bad}, cells=cells, replicate_ids=[9101])
    assert DEFAULT_INVARIANTS["likert_self_report_enabled"] is True

    import os

    sm = study_matrix_module()
    runs, errors = sm.expand_matrix(sm.load_matrix(path), repo_root=None, sqlite_path=os.environ["SQLITE_PATH"], study_label=LABEL)
    joined = "\n".join(map(str, errors))
    assert errors, f"no validation error for a Likert-on case without anchors ({len(runs)} runs expanded)"
    assert ("case_noanchor" in joined or "m4_t8_noanchor" in joined or "c_noanchor" in joined), joined
    assert "anchor" in joined.lower(), f"error does not say what is wrong (anchors): {joined}"

    before = ledger_counts()
    r = matrix_cli(str(path), "--dry-run", "--study-label", LABEL)
    assert r.code == 1, f"dry-run exit {r.code} (want 1 = validation error)\n{r.text[:1500]}"
    assert "case_noanchor" in r.text or "m4_t8_noanchor" in r.text or "c_noanchor" in r.text, r.text[:1500]
    assert "total_usd" not in r.text and "est=" not in r.text, "matrix was priced despite the validation error"
    assert ledger_counts() == before
    assert nothing_ran() == []
