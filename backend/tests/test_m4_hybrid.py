"""M4 spec §7 H — M4-T9 … M4-T12: hybrid core tiering and remainder guards.

Synthetic fixtures only (the repo's synthetic 19-actor demo for T9; invented actors otherwise).
Patched ``llm_complete`` only. Expected to fail on ``main`` @ 74824e2 except the guards: T10
role_stratified half, T11 accepted rows (hybrid with R>0, hybrid with R=0), T12 golden.
"""

from __future__ import annotations

import pytest

from test_m4_support import (
    CORE_N,
    HYBRID,
    body_for,
    demo_mapping,
    detail_text,
    golden_t12,
    hv_mapping,
    install_keyed_fake,
    is_remainder,
    load_m4_golden,
    nothing_ran,
    post_settled,
    run_fake,
)
from test_m_sampling_support import (  # noqa: F401
    add_scenario,
    agent_ids_of,
    api_client,
    ms_env,
    network_csv,
    run_ok,
    wait_done,
)

ROSTER_HEADER = (
    "slot,persona_id,role,name,role_level,style_cues,beliefs_json,groups,fidelity_tier,implementation_posture,"
    "identity_json,attitudes_json,personal_history_json,active_from_round,active_until_round,absence_reason,window_basis"
)


def _roster_csv(slot: int, tier: int) -> str:
    cols = ROSTER_HEADER.split(",")
    row = [""] * len(cols)
    row[cols.index("slot")] = str(slot)
    row[cols.index("fidelity_tier")] = str(tier)
    return ROSTER_HEADER + "\n" + ",".join(row) + "\n"


# ---------------------------------------------------------------------------
# T9 — 19 documented core actors (4 role levels) + 5 remainder: core all Tier 1
# ---------------------------------------------------------------------------


def test_T9_hybrid_19_core_all_tier1_plus_5_remainder_tier3(monkeypatch):
    install_keyed_fake(monkeypatch)
    demo = demo_mapping()
    levels = sorted({p["role_level"] for p in demo["personas"]})
    assert len(demo["personas"]) == 19 and len(levels) >= 3  # fixture sanity: 4 levels, 5/5/5/4
    with api_client() as c:
        add_scenario(c, demo)
        _, done = run_ok(
            c,
            # Tiering is decided before round 1; 2 rounds keep the run short (the 20-round
            # 19 + R figures are checked offline in T23).
            body_for(demo["scenario_id"], n_core=19, remainder=5, rounds=2, likert=False, seed=9201),
        )
    audit = (done["config_snapshot"] or {}).get("sampling_audit") or {}
    per_agent = audit.get("per_agent") or []
    tier_list = [int(r["tier"]) for r in per_agent]
    assert len(per_agent) == 24
    assert [is_remainder(r["agent_id"]) for r in per_agent] == [False] * 19 + [True] * 5
    core_tiers = {r["agent_id"]: int(r["tier"]) for r in per_agent if not is_remainder(r["agent_id"])}
    banded = {a: t for a, t in core_tiers.items() if t != 1}
    assert tier_list == [1] * 19 + [3] * 5, (
        f"documented core actors auto-assigned Tier 2/3 by role_level banding: "
        f"{sum(1 for t in core_tiers.values() if t == 2)} Tier 2, {sum(1 for t in core_tiers.values() if t == 3)} Tier 3 "
        f"(e.g. {sorted(banded.items())[:4]})"
    )
    for r in per_agent[:19]:
        assert "Tier 1" in str(r.get("rationale")), f"core rationale does not state Tier 1: {r.get('rationale')!r}"


# ---------------------------------------------------------------------------
# T10 — roster CSV Tier 2/3 override on a core agent under hybrid -> 422; role_stratified unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tier", [2, 3])
def test_T10_hybrid_refuses_roster_tier_override_on_core_agent(monkeypatch, tier):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t10_h{tier}")
    with api_client() as c:
        add_scenario(c, m)
        body = body_for(m["scenario_id"], n_core=CORE_N, remainder=2, roster_csv=_roster_csv(2, tier))
        r = post_settled(c, "/simulations/run", body)
    assert r.status_code == 422, f"status {r.status_code} (want 422): core Tier-{tier} override accepted under hybrid"
    assert "fidelity_tier" in detail_text(r), detail_text(r)[:300]
    assert nothing_ran() == [] and fake.calls == []


@pytest.mark.parametrize("tier", [2, 3])
def test_T10_role_stratified_roster_tier_override_unchanged(monkeypatch, tier):
    """Guard (passes on main)."""
    install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t10_rs{tier}")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, strategy="role_stratified", roster_csv=_roster_csv(2, tier)))
    per = {r["agent_id"]: r for r in (done["config_snapshot"] or {})["sampling_audit"]["per_agent"]}
    row = per[agent_ids_of(m)[1]]
    assert int(row["tier"]) == tier and "roster_csv" in row["rationale"], row


# ---------------------------------------------------------------------------
# T11 — remainder_count > 0 only with hybrid_core_remainder (run and experiments paths)
# ---------------------------------------------------------------------------

NON_HYBRID = (
    "full_census",
    "role_stratified",
    "posture_maxvar",
    "network_centrality",
    "role_stratified_inclusion",
    "network_priority",
    "random_inclusion",
)


def _strategy_extra(m, strategy: str) -> dict:
    extra: dict = {}
    ids = agent_ids_of(m)
    if strategy in ("network_centrality", "network_priority"):
        extra["network_csv"] = network_csv(ids, [(i, (i + 1) % len(ids)) for i in range(len(ids))] + [(0, 3)])
    if strategy in ("role_stratified_inclusion", "network_priority", "random_inclusion"):
        extra["inclusion_size"] = 4
    return extra


@pytest.mark.parametrize("strategy", NON_HYBRID)
def test_T11_remainder_with_non_hybrid_strategy_refused_run_path(monkeypatch, strategy):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t11r_{strategy}")
    with api_client() as c:
        add_scenario(c, m)
        body = body_for(m["scenario_id"], n_core=CORE_N, remainder=2, strategy=strategy, **_strategy_extra(m, strategy))
        rp = post_settled(c, "/simulations/run", body)
    assert rp.status_code == 422, f"{strategy} + remainder_count=2 accepted ({rp.status_code})"
    assert "remainder_count" in detail_text(rp), detail_text(rp)[:300]
    assert nothing_ran() == [] and fake.calls == []


def _experiment_body(m, steps: list[dict]) -> dict:
    return {
        "name": "m4 synthetic experiment",
        "scenario_id": m["scenario_id"],
        "random_seed": 9101,
        "total_rounds": 3,
        "agent_limit": CORE_N + 2,
        "llm_provider": "lmstudio",
        "runs": steps,
    }


@pytest.mark.parametrize("strategy", NON_HYBRID)
def test_T11_remainder_with_non_hybrid_strategy_refused_experiments_path(monkeypatch, strategy):
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t11e_{strategy}")
    step = {
        "label": strategy,
        "sampling_strategy": strategy,
        "agent_limit": CORE_N + 2,
        "remainder_config": {"remainder_count": 2},
        **_strategy_extra(m, strategy),
    }
    with api_client() as c:
        add_scenario(c, m)
        r = post_settled(c, "/experiments", _experiment_body(m, [step]))
    assert r.status_code == 422, f"experiment step {strategy} + remainder_count=2 accepted ({r.status_code})"
    assert "remainder_count" in detail_text(r), detail_text(r)[:300]
    assert nothing_ran() == [] and fake.calls == []


@pytest.mark.parametrize("remainder", [2, 0])
def test_T11_hybrid_with_remainder_accepted_both_paths(monkeypatch, remainder):
    """Guard (passes on main): hybrid + R>0 and hybrid + R=0 are legal."""
    install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t11ok_{remainder}")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=remainder, strategy=HYBRID))
        assert done["status"] == "completed"
        assert (done["config_snapshot"] or {}).get("synthetic_remainder_count") == remainder
        step = {"label": "hyb", "sampling_strategy": HYBRID, "agent_limit": CORE_N + remainder, "remainder_config": {"remainder_count": remainder}}
        body = _experiment_body(m, [step])
        body["agent_limit"] = CORE_N + remainder
        r = c.post("/experiments", json=body)
        assert r.status_code == 200, r.text[:400]
        sts = [wait_done(c, sid) for sid in r.json()["simulation_ids"]]
    assert [s["status"] for s in sts] == ["completed"]
    assert (sts[0]["config_snapshot"] or {}).get("synthetic_remainder_count") == remainder


# ---------------------------------------------------------------------------
# T12 — legacy strategy tiering unchanged (golden from main @ 74824e2; passes on main)
# ---------------------------------------------------------------------------


def test_T12_legacy_strategy_sampling_audit_matches_main_golden(monkeypatch, tmp_path):
    golden = load_m4_golden("golden_t12_sampling_audit.json")
    now = golden_t12(monkeypatch, tmp_path)
    now = __import__("json").loads(__import__("json").dumps(now))
    for strat in ("full_census", "role_stratified", "posture_maxvar", "network_centrality"):
        assert now[strat]["sampling_audit"] == golden[strat]["sampling_audit"], f"{strat}: sampling_audit changed vs main"
        assert now[strat]["has_inclusion_draw"] == golden[strat]["has_inclusion_draw"]
    # M4 spec §5.5 / DEV-11: census order unchanged vs main; role_stratified order is the intended non-Tier-3 plan.
    assert now["full_census"]["speaking_order"] == golden["full_census"]["speaking_order"], "full_census: speaking order changed vs main"
    from test_m_sampling_support import load_golden

    s1 = load_golden("golden_s1.json")
    assert now["role_stratified"]["speaking_order"] == s1["role_stratified"]["speaking_order"], "role_stratified: speaking order != DEV-11 golden"
