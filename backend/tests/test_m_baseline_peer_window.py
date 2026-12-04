"""M-BASELINE Part A: peer-window order fix (spec §11 W1–W8). Fake model, synthetic data."""

from __future__ import annotations

import pytest

from senna_backend.db.repo import (
    get_recent_interactions,
    get_simulation_export_bundle,
    insert_agent_turn,
)
from senna_backend.simulation.network import parse_network_csv, undirected_neighbor_map
from test_m_baseline_support import (  # noqa: F401  (isolate is an autouse fixture)
    NAMES,
    Fake,
    _new_run,
    aid,
    install,
    isolate,
    make_scenario,
    peer_block_text,
    peer_lines,
    rows,
    run_sim,
    token_text,
)

ROUNDS = 4
AGENTS = 9
WM_K = 2


async def _sq_run(monkeypatch, tmp_path, *, cap: int, jitter_seed=None, tag="w", **extra):
    fake = install(monkeypatch, Fake(jitter_seed=jitter_seed))
    db, sid = await run_sim(
        tmp_path,
        scenario_id="sq_reading_culture",
        rounds=ROUNDS,
        agents=AGENTS,
        seed=7,
        tag=tag,
        llm_concurrency_cap=cap,
        **extra,
    )
    assert len(fake.of("agent_turn")) == ROUNDS * AGENTS
    return fake, db, sid


async def _assert_formula(fake: Fake, db: str, sid: str) -> None:
    prompts = fake.agent_prompts()
    turns = await rows(
        db, "SELECT round_number, turn_index, agent_name FROM agent_turns WHERE simulation_id=?", sid
    )
    assert len(turns) == ROUNDS * AGENTS
    bad = []
    for t in turns:
        r, ti, name = t["round_number"], t["turn_index"], t["agent_name"]
        available = sum(1 for o in turns if o["round_number"] < r and o["agent_name"] != name)
        if ti == 1 and r > 1:
            k = min(12, max(4, AGENTS * (r - 1)))
        else:
            k = 2 * WM_K
        expected = min(k, available)
        got = len(peer_lines(prompts[(r, name)]))
        if got != expected:
            bad.append((r, ti, name, "expected", expected, "got", got))
    assert not bad, bad


@pytest.mark.asyncio
async def test_W1_peer_counts_sequential(monkeypatch, tmp_path):
    fake, db, sid = await _sq_run(monkeypatch, tmp_path, cap=1)
    await _assert_formula(fake, db, sid)


@pytest.mark.asyncio
@pytest.mark.parametrize("jitter_seed", [1, 2, 3])
async def test_W2_peer_counts_concurrent_with_jitter(monkeypatch, tmp_path, jitter_seed):
    fake, db, sid = await _sq_run(monkeypatch, tmp_path, cap=4, jitter_seed=jitter_seed)
    await _assert_formula(fake, db, sid)


@pytest.mark.asyncio
@pytest.mark.parametrize("cap,jitter_seed", [(4, 11), (4, 12), (4, 13), (16, 14)])
async def test_W3_prompts_identical_across_caps(monkeypatch, tmp_path, cap, jitter_seed):
    one, _, _ = await _sq_run(monkeypatch, tmp_path, cap=1, tag="c1")
    many, _, _ = await _sq_run(monkeypatch, tmp_path, cap=cap, jitter_seed=jitter_seed, tag="cn")
    a, b = one.agent_prompts(), many.agent_prompts()
    assert a.keys() == b.keys()
    for key in sorted(a):
        assert peer_block_text(a[key]) == peer_block_text(b[key]), key
        assert a[key] == b[key], key


@pytest.mark.asyncio
async def test_W4_no_same_round_or_own_peer_lines(monkeypatch, tmp_path):
    fake, _, _ = await _sq_run(monkeypatch, tmp_path, cap=4, jitter_seed=5)
    seen_any = 0
    for (r, name), user in fake.agent_prompts().items():
        for pr, _pt, pname in peer_lines(user):
            seen_any += 1
            assert pr < r, (r, name, pr, pname)
            assert pname != name, (r, name, pr, pname)
    assert seen_any > 0


async def _assert_prompted_peers_logged(fake: Fake, db: str, sid: str) -> None:
    turns = await rows(db, "SELECT * FROM agent_turns WHERE simulation_id=?", sid)
    turn_id = {(t["round_number"], t["turn_index"]): t["id"] for t in turns}
    observer = {t["agent_name"]: t["agent_id"] for t in turns}
    log = await rows(db, "SELECT * FROM agent_context_inclusion WHERE simulation_id=?", sid)
    included = {
        (x["round_number"], x["observer_agent_id"], x["candidate_turn_id"])
        for x in log
        if x["included"]
    }
    missing = []
    for (r, name), user in fake.agent_prompts().items():
        for pr, pt, pname in peer_lines(user):
            if (r, observer[name], turn_id[(pr, pt)]) not in included:
                missing.append((r, name, "shown but not logged included", pr, pt, pname))
    assert not missing, missing[:10]


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [1, 4])
async def test_W5_prompted_peers_logged_included(monkeypatch, tmp_path, cap):
    fake, db, sid = await _sq_run(monkeypatch, tmp_path, cap=cap, jitter_seed=3)
    await _assert_prompted_peers_logged(fake, db, sid)
    bundle = await get_simulation_export_bundle(db, simulation_id=sid)
    # Key set produced by main @ 161bc53 for a run without windows.
    assert set(bundle["memory_context_summary"]["exclusion_breakdown"]) == {
        "included_clean",
        "char_budget_truncated",
        "visibility_policy",
        "network_filtered",
        "recency_cut",
        "same_round_peer",
    }


@pytest.mark.asyncio
async def test_W5_prompted_peers_logged_included_weighted_retrieval(monkeypatch, tmp_path):
    """Weighted path (§2A.3): ranked-in older turns must still be logged as included."""
    fake = install(monkeypatch, Fake(text_for=token_text))
    db, sid = await run_sim(
        tmp_path,
        scenario=make_scenario(n_agents=9, rounds=3),
        rounds=3,
        agents=9,
        weighted_retrieval_enabled=True,
        retrieval_weight_recency=0.0,
        retrieval_weight_importance=1.0,
        retrieval_weight_relevance=0.0,
        importance_scoring_enabled=True,
    )
    scores = await rows(db, "SELECT DISTINCT round_number, importance_score FROM agent_turns")
    assert {(x["round_number"], x["importance_score"]) for x in scores} == {(1, 10), (2, 1), (3, 1)}
    late = [u for (r, n), u in fake.agent_prompts().items() if r == 3 and n != "Teacher A"]
    assert any(pr == 1 for u in late for pr, _, _ in peer_lines(u)), "ranking did not reach round 1"
    await _assert_prompted_peers_logged(fake, db, sid)


@pytest.mark.asyncio
async def test_W6_get_recent_interactions_filters(tmp_path):
    db = str(tmp_path / "w6.sqlite")
    sid = await _new_run(db, "mb_synth", 4, 1)
    # Insert out of order so ordering cannot come from insertion order.
    for r, t in [(r, t) for r in (3, 1, 4, 2) for t in (2, 3, 1)]:
        agent = f"a{t}"
        await insert_agent_turn(
            db,
            simulation_id=sid,
            round_number=r,
            turn_index=t,
            agent_id=agent,
            agent_role="Teacher",
            agent_name=NAMES[t],
            interaction_type="broadcast",
            target_scope="all",
            target_agent_id=None,
            target_agent_name=None,
            intent_tag="x",
            raw_prompt="p",
            raw_response=f"text r{r} t{t}",
            latency_ms=0,
            group_ids=(),
            effective_provider="lmstudio",
            effective_model="fake",
            effective_profile_id=None,
            fidelity_tier=1,
            input_tokens=None,
            output_tokens=None,
            state_update_source="model_parsed",
        )
    everything = [(r, t) for r in range(1, 5) for t in range(1, 4)]

    async def get(k, **kw):
        out = await get_recent_interactions(db, simulation_id=sid, last_k=k, **kw)
        return [(x["round_number"], x["turn_index"]) for x in out]

    for k in (1, 4, 7, 100):
        assert await get(k) == everything[-k:]
        assert await get(k, before_round=3) == [x for x in everything if x[0] < 3][-k:]
        assert await get(k, exclude_agent_id="a3") == [x for x in everything if x[1] != 3][-k:]
        assert await get(k, before_round=4, exclude_agent_id="a2") == [
            x for x in everything if x[0] < 4 and x[1] != 2
        ][-k:]
    assert await get(4, before_round=1) == []


@pytest.mark.asyncio
async def test_W7_likert_history_still_includes_just_finished_round(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake(text_for=token_text))
    await run_sim(
        tmp_path,
        scenario=make_scenario(n_agents=4, rounds=3, likert=True),
        rounds=3,
        agents=4,
        likert_self_report_enabled=True,
    )
    likert = [c for c in fake.calls if "likert" in str(c["site"])]
    assert len(likert) == 12
    for i, call in enumerate(likert):
        r = i // 4 + 1
        # All peers of the just-finished round are visible in the history.
        for name in NAMES[:4]:
            assert f"TOKEN<r{r}|{name}>" in call["user"] or f"TOKEN<r{r}|{name}>" in call["system"], (r, name)


@pytest.mark.asyncio
async def test_W8_network_bounded_deterministic_across_caps(monkeypatch, tmp_path):
    ids = [aid(i) for i in range(9)]
    csv_text = "source_agent_id,target_agent_id,influence_weight\n" + "\n".join(
        f"{ids[a]},{ids[b]},0.8" for a, b in [(0, 1), (1, 2), (2, 3), (3, 4), (5, 6), (0, 7)]
    )
    net = parse_network_csv(csv_text, known_agent_ids=frozenset(ids))
    neighbours = undirected_neighbor_map(frozenset(ids), net.edges)
    scenario = make_scenario(n_agents=9, rounds=4)
    runs = []
    for tag, cap, seed in [("n1", 1, None), ("n4a", 4, 21), ("n4b", 4, 22), ("n4c", 4, 23)]:
        fake = install(monkeypatch, Fake(jitter_seed=seed))
        await run_sim(
            tmp_path,
            scenario=scenario,
            agents=9,
            tag=tag,
            llm_concurrency_cap=cap,
            visibility_policy="network_bounded",
            visibility_effective="network_bounded",
            network_neighbors=neighbours,
        )
        runs.append(fake.agent_prompts())
    base = runs[0]
    index = {NAMES[i]: ids[i] for i in range(9)}
    shown = 0
    for (r, name), user in base.items():
        for _pr, _pt, pname in peer_lines(user):
            shown += 1
            assert index[pname] in neighbours.get(index[name], frozenset()), (r, name, pname)
    assert shown > 0
    for other in runs[1:]:
        assert other == base
