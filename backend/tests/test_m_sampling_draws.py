"""M-SAMPLING spec §7 S2–S6, S9: inclusion draws (pure ``draw_inclusion`` + HTTP surfaces).

Written against the spec before the build exists; expected to fail until the builder PR lands.
Synthetic 19-actor pool, 4 invented roles (1 Lead, 2 Coordinator, 3 Mentor, 13 Staff Member).
``llm_complete`` is patched (``FakeLLM``); no network, no keys.
"""

from __future__ import annotations

import random
import re

import pytest

from test_m_sampling_support import (  # noqa: F401
    NET_PAIRS_19,
    NETWORK_PRIORITY_TOP10,
    agent_ids_of,
    api_client,
    add_scenario,
    db_count,
    dropped_edge_count,
    export_json,
    install_fake,
    make_mapping,
    ms_env,
    names_of,
    network_csv,
    network_edges,
    personas_of,
    run_ok,
    s2_rank,
)

POOL = "msamp_pool19"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _draw_fn():
    try:
        from senna_backend.simulation.inclusion_sampling import draw_inclusion
    except ModuleNotFoundError as e:
        pytest.fail(f"feature absent: senna_backend.simulation.inclusion_sampling ({e})")
    return draw_inclusion


def _pool(**kw):
    mapping = make_mapping(POOL, n=19, rounds=4, **kw)
    return mapping, personas_of(mapping), agent_ids_of(mapping)


def _draw(strategy: str, replicate_id: int, *, size: int = 10, with_network: bool = True, mapping_kw=None):
    mapping, personas, ids = _pool(**(mapping_kw or {}))
    return _draw_fn()(
        strategy=strategy,
        personas=personas,
        pool_agent_ids=ids,
        inclusion_size=size,
        replicate_id=replicate_id,
        network_edges=network_edges(ids, NET_PAIRS_19) if with_network else None,
    )


def _roles_by_id(mapping) -> dict[str, str]:
    return dict(zip(agent_ids_of(mapping), [p["role"] for p in mapping["personas"]]))


def _body(**kw):
    body = {
        "scenario_id": POOL,
        "total_rounds": 4,
        "agent_limit": 19,
        "random_seed": 9101,
        "llm_provider": "lmstudio",
        "llm_concurrency_cap": 1,
    }
    body.update(kw)
    return body


def _snap_draw(done) -> dict:
    snap = done["config_snapshot"] or {}
    assert "inclusion_draw" in snap, f"config_snapshot has no inclusion_draw (spec §5.4); keys={sorted(snap)}"
    return snap["inclusion_draw"]


# ---------------------------------------------------------------------------
# S3 — determinism, RNG isolation (pure)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", ["random_inclusion", "role_stratified_inclusion"])
def test_S3_same_replicate_same_draw_and_different_replicates_differ(strategy):
    a = _draw(strategy, 9101)
    b = _draw(strategy, 9101)
    assert tuple(a.included_agent_ids) == tuple(b.included_agent_ids)
    assert a.draw_sha256 == b.draw_sha256
    distinct = {tuple(_draw(strategy, rid).included_agent_ids) for rid in range(9101, 9121)}
    assert len(distinct) > 1, "20 different replicate IDs all gave the same draw"


def test_S3_draw_does_not_touch_global_random_state():
    random.seed(20261204)
    before = random.getstate()
    for strategy in ("random_inclusion", "role_stratified_inclusion", "network_priority"):
        _draw(strategy, 9101)
    assert random.getstate() == before, "draw_inclusion changed the global random state (spec §5.2 RNG rule)"


@pytest.mark.parametrize("strategy", ["random_inclusion", "role_stratified_inclusion", "network_priority"])
def test_S3_inclusion_draw_record_shape(strategy):
    mapping, _, ids = _pool()
    d = _draw(strategy, 9104)
    inc, exc = list(d.included_agent_ids), list(d.excluded_agent_ids)
    assert d.strategy == strategy
    assert d.inclusion_size == 10 and len(inc) == 10 and len(exc) == 9
    assert list(d.pool_agent_ids) == ids
    assert inc == [a for a in ids if a in set(inc)], "included_agent_ids not in roster order"
    assert exc == [a for a in ids if a not in set(inc)], "excluded_agent_ids != pool minus included, roster order"
    assert set(d.roles_in_pool) == {"Lead", "Coordinator", "Mentor", "Staff Member"}
    roles = _roles_by_id(mapping)
    assert set(d.roles_missing) == {r for r in set(roles.values()) if r not in {roles[a] for a in inc}}
    assert d.algorithm_version == "v1"
    assert HEX64.match(d.draw_sha256), d.draw_sha256
    if strategy == "network_priority":
        assert d.rng_key is None
    else:
        assert strategy in d.rng_key and "9104" in d.rng_key, d.rng_key


# ---------------------------------------------------------------------------
# S3 — two queued runs and preflight vs queued (HTTP)
# ---------------------------------------------------------------------------


def test_S3_api_same_seed_same_draw_across_runs_and_preflight(monkeypatch):
    install_fake(monkeypatch)
    mapping, personas, ids = _pool()
    body = _body(sampling_strategy="random_inclusion", inclusion_size=10, random_seed=9103)
    with api_client() as c:
        add_scenario(c, mapping)
        pf = c.post("/simulations/preflight", json=body)
        assert pf.status_code == 200, pf.text[:500]
        _, d1 = run_ok(c, body)
        _, d2 = run_ok(c, body)
    s1, s2 = _snap_draw(d1), _snap_draw(d2)
    assert s1["included_agent_ids"] == s2["included_agent_ids"]
    assert s1["draw_sha256"] == s2["draw_sha256"]
    pure = _draw("random_inclusion", 9103)
    assert list(s1["included_agent_ids"]) == list(pure.included_agent_ids)
    assert s1["draw_sha256"] == pure.draw_sha256
    pf_json = pf.json()
    from test_m_sampling_support import find_key

    pf_shas = find_key(pf_json, "draw_sha256")
    if pf_shas:  # preflight exposes the draw -> it must be the queued draw
        assert set(pf_shas) == {s1["draw_sha256"]}, (pf_shas, s1["draw_sha256"])
    queued_pf = dict((d1["config_snapshot"] or {}).get("preflight") or {})
    for k, v in pf_json["preflight"].items():
        if k in ("spend_guard",):
            continue
        assert queued_pf.get(k) == v, f"preflight[{k}] {v!r} != queued {queued_pf.get(k)!r} (shared helper, spec §5.3)"


# ---------------------------------------------------------------------------
# S2 — random_inclusion 10 of 19: excluded actors are fully absent (HTTP)
# ---------------------------------------------------------------------------


def test_S2_random_inclusion_excluded_actors_never_appear(monkeypatch):
    fake = install_fake(monkeypatch)
    windows = {0: (1, 2), 7: (2, 4), 12: (1, 3)}
    mapping, _, ids = _pool(windows=windows, roster_windows=True)
    names = dict(zip(ids, names_of(mapping)))
    with api_client() as c:
        add_scenario(c, mapping)
        _, done = run_ok(c, _body(sampling_strategy="random_inclusion", inclusion_size=10, random_seed=9105))
        exp = export_json(c, done["id"])
    d = _snap_draw(done)
    inc, exc = list(d["included_agent_ids"]), list(d["excluded_agent_ids"])
    assert len(inc) == 10 and len(exc) == 9 and set(inc) | set(exc) == set(ids) and not set(inc) & set(exc)

    audit = (done["config_snapshot"] or {}).get("sampling_audit") or {}
    rows = audit.get("per_agent") or []
    assert sorted(r["agent_id"] for r in rows) == sorted(inc), "sampling_audit must list exactly the included agents"
    assert all(r["tier"] == 1 for r in rows), [r["tier"] for r in rows]
    want = f"random_inclusion: included (draw {d['draw_sha256'][:12]})"
    assert all(r.get("rationale") == want for r in rows), {r.get("rationale") for r in rows}

    speakers = {t["agent_id"] for t in done["transcript"]}
    assert speakers == set(inc), f"speakers {sorted(speakers)} != included {sorted(inc)}"
    assert {c_["agent_id"] for c_ in fake.calls if c_["agent_id"]} <= set(inc)

    text = fake.prompts_text()
    for aid in exc:
        assert names[aid] not in text, f"excluded actor {names[aid]} appears in a prompt"
        assert aid not in text, f"excluded agent id {aid} appears in a prompt"
    for line in re.findall(r"Not present this round:[^\n]*", text):
        assert not any(names[a] in line for a in exc), line

    aapr = exp.get("active_agents_per_round")
    assert aapr, "active_agents_per_round missing for a windowed inclusion run (spec §5.4)"
    for row in aapr:
        for k in ("active_agent_ids", "inactive_agent_ids", "joined_agent_ids", "left_agent_ids"):
            assert set(row.get(k) or []) <= set(inc), (row["round_number"], k, row.get(k))
    rw = (done["config_snapshot"] or {}).get("roster_windows") or {}
    assert {w["agent_id"] for w in rw.get("windows") or []} <= set(inc)


# ---------------------------------------------------------------------------
# S4 — random_inclusion never repairs roles
# ---------------------------------------------------------------------------


def test_S4_random_inclusion_reports_missing_role_and_still_runs(monkeypatch):
    mapping, _, ids = _pool()
    roles = _roles_by_id(mapping)
    seed = None
    for s in range(1, 501):
        d = _draw("random_inclusion", s)
        if d.roles_missing:
            seed = s
            break
    if seed is None:
        pytest.fail("no replicate ID in 1..500 gave a random_inclusion draw that omits a role (report)")
    covered = {roles[a] for a in d.included_agent_ids}
    assert set(d.roles_missing) == set(roles.values()) - covered
    assert len(d.included_agent_ids) == 10, "random_inclusion must not repair (size stays 10)"

    install_fake(monkeypatch)
    with api_client() as c:
        add_scenario(c, mapping)
        _, done = run_ok(c, _body(sampling_strategy="random_inclusion", inclusion_size=10, random_seed=seed))
    sd = _snap_draw(done)
    assert set(sd["roles_missing"]) == set(d.roles_missing)
    assert list(sd["included_agent_ids"]) == list(d.included_agent_ids)


# ---------------------------------------------------------------------------
# S5 — role_stratified_inclusion
# ---------------------------------------------------------------------------


def test_S5_role_stratified_covers_every_role_pure():
    mapping, _, _ = _pool()
    roles = _roles_by_id(mapping)
    for rid in range(9101, 9113):
        d = _draw("role_stratified_inclusion", rid)
        assert len(d.included_agent_ids) == 10
        assert {roles[a] for a in d.included_agent_ids} == set(roles.values()), rid
        assert tuple(d.roles_missing) == ()


def _eleven_role_mapping():
    roles = [f"Invented Role {k}" for k in range(11)]
    return make_mapping("msamp_roles11", n=11, rounds=2, roles=roles, prefix="r11_")


def test_S5_more_roles_than_size_refused_pure():
    mapping = _eleven_role_mapping()
    with pytest.raises(ValueError):
        _draw_fn()(
            strategy="role_stratified_inclusion",
            personas=personas_of(mapping),
            pool_agent_ids=agent_ids_of(mapping),
            inclusion_size=10,
            replicate_id=9101,
        )


def test_S5_more_roles_than_size_422_before_any_llm_call(monkeypatch):
    fake = install_fake(monkeypatch)
    mapping = _eleven_role_mapping()
    body = {
        "scenario_id": "msamp_roles11",
        "total_rounds": 2,
        "agent_limit": 11,
        "random_seed": 9101,
        "llm_provider": "lmstudio",
        "sampling_strategy": "role_stratified_inclusion",
    }
    with api_client() as c:
        add_scenario(c, mapping)
        # positive control: size == pool size (11) is allowed and recorded (spec §5.2)
        _, ok = run_ok(c, {**body, "inclusion_size": 11})
        assert len(_snap_draw(ok)["included_agent_ids"]) == 11
        rows_before = db_count("simulation_runs")
        calls_before = len(fake.calls)
        r = c.post("/simulations/run", json={**body, "inclusion_size": 10})
        pf = c.post("/simulations/preflight", json={**body, "inclusion_size": 10})
    assert r.status_code == 422, r.text[:400]
    assert pf.status_code == 422, pf.text[:400]
    assert len(fake.calls) == calls_before, "LLM was called for a refused draw"
    assert db_count("simulation_runs") == rows_before


# ---------------------------------------------------------------------------
# S6 — network_priority
# ---------------------------------------------------------------------------


def test_S6_network_priority_same_ten_for_every_replicate_and_follows_rule_pure():
    _, _, ids = _pool()
    expected = [ids[i] for i in s2_rank(NET_PAIRS_19, 19, 10)]
    assert expected == [ids[i] for i in NETWORK_PRIORITY_TOP10]  # self-check of the fixture
    for rid in (9101, 9102, 9103, 9104, 9105, 9106, 1, 77777):
        d = _draw("network_priority", rid)
        assert list(d.included_agent_ids) == expected, rid


def test_S6_network_priority_without_network_refused_pure():
    with pytest.raises(ValueError):
        _draw("network_priority", 9101, with_network=False)


def test_S6_network_priority_api_rule_dropped_edges_and_no_network_422(monkeypatch):
    fake = install_fake(monkeypatch)
    mapping, _, ids = _pool()
    expected = [ids[i] for i in NETWORK_PRIORITY_TOP10]
    net = network_csv(ids, NET_PAIRS_19)
    body = _body(sampling_strategy="network_priority", inclusion_size=10, network_csv=net)
    with api_client() as c:
        add_scenario(c, mapping)
        _, d1 = run_ok(c, {**body, "random_seed": 9101})
        _, d2 = run_ok(c, {**body, "random_seed": 9102})
        rows_before, calls_before = db_count("simulation_runs"), len(fake.calls)
        no_net = {k: v for k, v in body.items() if k != "network_csv"}
        r = c.post("/simulations/run", json=no_net)
        pf = c.post("/simulations/preflight", json=no_net)
    s1, s2 = _snap_draw(d1), _snap_draw(d2)
    assert list(s1["included_agent_ids"]) == expected
    assert list(s2["included_agent_ids"]) == expected
    assert s1.get("rng_key") is None
    assert s1.get("network_edges_dropped") == dropped_edge_count(NET_PAIRS_19, NETWORK_PRIORITY_TOP10) == 9
    assert r.status_code == 422, r.text[:300]
    assert pf.status_code == 422, pf.text[:300]
    assert len(fake.calls) == calls_before and db_count("simulation_runs") == rows_before


# ---------------------------------------------------------------------------
# S9 — single-author arm refuses inclusion strategies and non-primary variants
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", ["random_inclusion", "role_stratified_inclusion", "network_priority"])
def test_S9_inclusion_strategy_with_single_author_arm_422(monkeypatch, strategy):
    fake = install_fake(monkeypatch)
    mapping, _, ids = _pool()
    body = _body(sampling_strategy=strategy, inclusion_size=10, network_csv=network_csv(ids, NET_PAIRS_19), total_rounds=2)
    with api_client() as c:
        add_scenario(c, mapping)
        run_ok(c, body)  # positive control: the same request on the simulation arm is accepted
        rows_before, calls_before = db_count("simulation_runs"), len(fake.calls)
        r = c.post("/simulations/run", json={**body, "run_arm": "single_author_baseline", "likert_self_report_enabled": False})
    assert r.status_code == 422, r.text[:300]
    assert "single_author" in r.text, f"422 is not about the arm: {r.text[:300]}"
    assert len(fake.calls) == calls_before and db_count("simulation_runs") == rows_before


def test_S9_non_primary_variant_with_single_author_arm_422(monkeypatch):
    fake = install_fake(monkeypatch)
    mapping = make_mapping("msamp_s9_var", n=4, rounds=2, prompt_variants={"p_demo": "INVENTED-FRAMING: one voice in an invented staff discussion."})
    body = {
        "scenario_id": "msamp_s9_var",
        "total_rounds": 2,
        "agent_limit": 4,
        "random_seed": 9101,
        "llm_provider": "lmstudio",
        "prompt_variant_id": "p_demo",
    }
    with api_client() as c:
        add_scenario(c, mapping)
        run_ok(c, body)  # positive control: variant accepted on the simulation arm
        rows_before, calls_before = db_count("simulation_runs"), len(fake.calls)
        r = c.post("/simulations/run", json={**body, "run_arm": "single_author_baseline"})
    assert r.status_code == 422, r.text[:300]
    assert len(fake.calls) == calls_before and db_count("simulation_runs") == rows_before
