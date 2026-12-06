"""M-SAMPLING spec §7 S1, S7, S8, S10: queued inclusion runs vs census / legacy behaviour.

S1 compares with a golden generated from ``main`` @ ``afb91d7`` (``fixtures/m_sampling/golden_s1.json``)
and is expected to PASS before and after the build. S7, S8, S10 are expected to fail until the
builder PR lands. ``llm_complete`` is patched; synthetic data only.
"""

from __future__ import annotations

import re

import pytest

from test_m_sampling_support import (  # noqa: F401
    LEGACY_STRATEGIES,
    NET_PAIRS_19,
    NETWORK_PRIORITY_TOP10,
    SONNET_PROFILE,
    add_scenario,
    agent_ids_of,
    all_strings,
    api_client,
    export_json,
    golden_s1,
    install_fake,
    load_golden,
    make_mapping,
    ms_env,
    network_csv,
    run_ok,
)

POOL = "msamp_runs19"


# ---------------------------------------------------------------------------
# S1 — census and legacy strategies unchanged (golden from afb91d7)
# ---------------------------------------------------------------------------


def test_S1_census_and_legacy_strategies_match_afb91d7_golden(monkeypatch, tmp_path):
    golden = load_golden("golden_s1.json")
    got = golden_s1(monkeypatch, tmp_path)
    for strat in LEGACY_STRATEGIES:
        assert got[strat]["has_inclusion_draw"] is False, f"{strat}: config_snapshot has inclusion_draw"
        assert got[strat]["sampling_audit"] == golden[strat]["sampling_audit"], f"{strat}: sampling_audit differs from afb91d7"
        # M4 spec §5.5 / DEV-11: role_stratified, network_centrality and posture_maxvar speaking-order /
        # reply-target goldens updated for the intended non-Tier-3 interaction plan (role_stratified from
        # 17f201b; network_centrality and posture_maxvar from 0cf0d34). full_census unchanged.
        assert got[strat]["speaking_order"] == golden[strat]["speaking_order"], f"{strat}: speaking order differs from afb91d7"


# ---------------------------------------------------------------------------
# S7 — preflight for an inclusion run == preflight for a census of the included 10
# ---------------------------------------------------------------------------


def _preflight(c, body):
    r = c.post("/simulations/preflight", json=body)
    assert r.status_code == 200, f"preflight -> {r.status_code}: {r.text[:500]}"
    return r.json()["preflight"]


def _subset_mapping(mapping, idx, scenario_id):
    sub = make_mapping(scenario_id, n=19, rounds=4)
    sub["personas"] = [dict(mapping["personas"][i]) for i in idx]
    return sub


def _compare_preflight(incl: dict, census: dict) -> None:
    for k, v in census.items():
        if k == "spend_guard":
            continue
        assert incl.get(k) == v, f"preflight[{k}]: inclusion {incl.get(k)!r} != census-of-included {v!r}"


def test_S7_network_priority_preflight_equals_census_of_included_ten():
    mapping = make_mapping(POOL, n=19, rounds=4)
    ids = agent_ids_of(mapping)
    sub = _subset_mapping(mapping, NETWORK_PRIORITY_TOP10, "msamp_runs_sub10")
    common = {"total_rounds": 4, "random_seed": 9101, "model_profile_id": SONNET_PROFILE, "llm_provider": "anthropic"}
    with api_client() as c:
        add_scenario(c, mapping)
        add_scenario(c, sub)
        census10 = _preflight(c, {**common, "scenario_id": "msamp_runs_sub10", "agent_limit": 10})
        census19 = _preflight(c, {**common, "scenario_id": POOL, "agent_limit": 19})
        assert 0 < census10["estimated_cost_usd"] < census19["estimated_cost_usd"]  # fixture self-check
        incl = _preflight(
            c,
            {
                **common,
                "scenario_id": POOL,
                "agent_limit": 19,
                "sampling_strategy": "network_priority",
                "inclusion_size": 10,
                "network_csv": network_csv(ids, NET_PAIRS_19),
            },
        )
    _compare_preflight(incl, census10)


def test_S7_random_inclusion_preflight_equals_census_of_included_ten():
    try:
        from senna_backend.simulation.inclusion_sampling import draw_inclusion
    except ModuleNotFoundError as e:
        pytest.fail(f"feature absent: senna_backend.simulation.inclusion_sampling ({e})")
    from test_m_sampling_support import personas_of

    mapping = make_mapping(POOL, n=19, rounds=4)
    ids = agent_ids_of(mapping)
    d = draw_inclusion(
        strategy="random_inclusion",
        personas=personas_of(mapping),
        pool_agent_ids=ids,
        inclusion_size=10,
        replicate_id=9102,
    )
    idx = [ids.index(a) for a in d.included_agent_ids]
    sub = _subset_mapping(mapping, idx, "msamp_runs_rsub10")
    common = {"total_rounds": 4, "random_seed": 9102, "model_profile_id": SONNET_PROFILE, "llm_provider": "anthropic"}
    with api_client() as c:
        add_scenario(c, mapping)
        add_scenario(c, sub)
        incl = _preflight(c, {**common, "scenario_id": POOL, "agent_limit": 19, "sampling_strategy": "random_inclusion", "inclusion_size": 10})
        census10 = _preflight(c, {**common, "scenario_id": "msamp_runs_rsub10", "agent_limit": 10})
    _compare_preflight(incl, census10)


# ---------------------------------------------------------------------------
# S8 — a round with no active included agent runs empty, is recorded and warned
# ---------------------------------------------------------------------------

# Included by network_priority: {0..6, 16, 17, 18}. 0..6 active 1–2, 16–18 active only in 4.
# Excluded 7..15 are active 1–4, so the full roster is never empty (the pool is valid) but the
# included subset has nobody active in round 3.
S8_WINDOWS = {**{i: (1, 2) for i in range(0, 7)}, 16: (4, 4), 17: (4, 4), 18: (4, 4)}


def test_S8_zero_active_round_in_inclusion_subset(monkeypatch):
    fake = install_fake(monkeypatch)
    mapping = make_mapping(POOL, n=19, rounds=4, windows=S8_WINDOWS, roster_windows=True)
    ids = agent_ids_of(mapping)
    body = {
        "scenario_id": POOL,
        "total_rounds": 4,
        "agent_limit": 19,
        "random_seed": 9101,
        "llm_provider": "lmstudio",
        "llm_concurrency_cap": 1,
        "sampling_strategy": "network_priority",
        "inclusion_size": 10,
        "network_csv": network_csv(ids, NET_PAIRS_19),
    }
    with api_client() as c:
        add_scenario(c, mapping)
        census = {k: v for k, v in body.items() if k not in ("sampling_strategy", "inclusion_size")}
        run_ok(c, census)  # fixture self-check: the full windowed pool is valid on its own
        fake.calls.clear()
        queued, done = run_ok(c, body)
        exp = export_json(c, done["id"])
    snap = done["config_snapshot"] or {}
    assert sorted(snap["inclusion_draw"]["included_agent_ids"]) == sorted(ids[i] for i in NETWORK_PRIORITY_TOP10)
    assert not [t for t in done["transcript"] if t["round_number"] == 3], "turns recorded in the empty round"
    assert not [c_ for c_ in fake.calls if c_["round"] == 3], "LLM called in the empty round"
    rows = {r["round_number"]: r for r in exp.get("active_agents_per_round") or []}
    assert 3 in rows, f"active_agents_per_round missing round 3: {sorted(rows)}"
    assert rows[3]["active_count"] == 0
    assert rows[4]["active_count"] == 3 and rows[1]["active_count"] == 7
    warnings = list(queued.get("warnings") or [])
    for k, v in snap.items():
        if "warning" in k.lower():
            warnings += all_strings(v)
    hit = [w for w in warnings if re.search(r"\b3\b", w) and re.search(r"activ|empty|zero|no ", w, re.I)]
    assert hit, f"no warning about the zero-active round 3; warnings={warnings}"


# ---------------------------------------------------------------------------
# §5.4 — export version bump
# ---------------------------------------------------------------------------


def test_S_export_version_bumped_to_17():
    from senna_backend.export_bundle import EXPORT_VERSION

    assert EXPORT_VERSION == "17", f"EXPORT_VERSION is {EXPORT_VERSION!r} (spec §5.4: 16 -> 17)"


# ---------------------------------------------------------------------------
# S10 — windows of included agents unchanged; active_agents_per_round exported
# ---------------------------------------------------------------------------


def test_S10_included_windows_unchanged_and_active_agents_exported(monkeypatch):
    install_fake(monkeypatch)
    windows = {0: (1, 2), 16: (3, 4), 2: (2, 3), 9: (2, 3), 12: (1, 1)}  # 9 and 12 are excluded
    mapping = make_mapping(POOL, n=19, rounds=4, windows=windows, roster_windows=True)
    ids = agent_ids_of(mapping)
    included = [ids[i] for i in NETWORK_PRIORITY_TOP10]
    with api_client() as c:
        add_scenario(c, mapping)
        _, done = run_ok(
            c,
            {
                "scenario_id": POOL,
                "total_rounds": 4,
                "agent_limit": 19,
                "random_seed": 9101,
                "llm_provider": "lmstudio",
                "sampling_strategy": "network_priority",
                "inclusion_size": 10,
                "network_csv": network_csv(ids, NET_PAIRS_19),
            },
        )
        exp = export_json(c, done["id"])
    snap = done["config_snapshot"] or {}
    assert "inclusion_draw" in snap
    rw = snap.get("roster_windows") or {}
    got = {w["agent_id"]: (w["active_from_round"], w["active_until_round"]) for w in rw.get("windows") or []}
    assert set(got) == set(included), f"roster_windows rows {sorted(got)} != included"
    for i in NETWORK_PRIORITY_TOP10:
        assert got[ids[i]] == windows.get(i, (1, 4)), (ids[i], got[ids[i]])
    aapr = exp.get("active_agents_per_round")
    assert aapr and len(aapr) == 4, "active_agents_per_round missing for a windowed inclusion run (spec §5.4)"
    for row in aapr:
        r = row["round_number"]
        want = sorted(ids[i] for i in NETWORK_PRIORITY_TOP10 if windows.get(i, (1, 4))[0] <= r <= windows.get(i, (1, 4))[1])
        assert sorted(row["active_agent_ids"]) == want, (r, row["active_agent_ids"])
        assert row["active_count"] == len(want)
