"""M4 spec §7 V — M4-T13 … M4-T18: remainder rows hidden from every context surface.

Synthetic fixtures; fake model only (patched ``llm_complete`` or the fake Anthropic transport with
the sentinel key). Expected to fail on ``main`` @ 74824e2 except the guards: T13 self-check, T15,
T17 census half.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from test_m4_support import (
    CORE_N,
    MARKER_NEEDLES,
    ROUNDS,
    TURN_SITE,
    body_for,
    core_keys,
    diff_keyed,
    hv_mapping,
    install_keyed_fake,
    install_keyed_wire,
    is_remainder,
    leak_hits,
    load_m4_golden,
    remainder_names,
    run_capture,
    run_fake,
    run_t17_census,
    turns_of,
)
from test_m_sampling_support import (  # noqa: F401
    add_scenario,
    agent_ids_of,
    api_client,
    db_rows,
    export_json,
    ms_env,
    network_csv,
    personas_of,
    run_ok,
)

MARKER = "[Tier 3 — heuristic state update]"


def _needles(sid: str, remainder: int) -> list[str]:
    return [*MARKER_NEEDLES, *remainder_names(sid), *(f"Remainder {j}" for j in range(1, remainder + 1))]


# ---------------------------------------------------------------------------
# T13 — no marker text or remainder name in any captured wire payload
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("visibility", ["broadcast", "network_bounded"])
def test_T13_no_marker_or_remainder_name_in_any_wire_payload(monkeypatch, visibility):
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping(f"m4_t13_{visibility}")
    ids = agent_ids_of(m)
    extra = {"visibility_policy": visibility}
    if visibility == "network_bounded":
        extra["network_csv"] = network_csv(ids, [(i, (i + 1) % len(ids)) for i in range(len(ids))])
    with api_client() as c:
        add_scenario(c, m)
        done, keyed, payloads = run_capture(c, wire, body_for(m["scenario_id"], n_core=CORE_N, remainder=3, paid=True, **extra))
    snap = done["config_snapshot"] or {}
    assert (snap.get("interaction_policy") or {}).get("visibility_effective") == visibility, snap.get("interaction_policy")
    sites = {k[2] for k in keyed}
    assert {"agent_turn", "likert_round_end"} <= sites, f"capture incomplete: sites {sites}"
    needles = _needles(done["id"], 3)
    assert len(needles) > len(MARKER_NEEDLES), "no remainder names found (fixture/run problem)"
    hits = leak_hits(payloads, needles)
    by_needle = sorted({h[1] for h in hits})
    assert hits == [], f"{len(hits)} leak hits across {len(payloads)} wire payloads; needles {by_needle}; first: {hits[0][2]!r}"


def test_T13_self_check_scan_finds_planted_marker_and_census_is_clean(monkeypatch):
    """Guard (passes on main): the scan sees a planted ``Tier 3``; a census run has no hit."""
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping("m4_t13_self")
    with api_client() as c:
        add_scenario(c, m)
        _, _, payloads = run_capture(c, wire, body_for(m["scenario_id"], n_core=CORE_N, strategy="full_census", paid=True))
    assert payloads
    assert leak_hits(payloads, MARKER_NEEDLES) == [], "census payloads already contain a marker needle (bad needle)"
    planted = list(payloads)
    planted[len(planted) // 2] = planted[len(planted) // 2].replace("Actor", "Tier 3 Actor", 1)
    hits = leak_hits(planted, MARKER_NEEDLES)
    assert [h[1] for h in hits] == ["Tier 3"] and hits[0][0] == len(planted) // 2


# ---------------------------------------------------------------------------
# T14 — round summaries carry no remainder line; window audit still lists remainder speakers
# ---------------------------------------------------------------------------


def test_T14_round_summaries_have_no_remainder_line_but_window_audit_lists_them(monkeypatch):
    install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t14", windows={5: (1, 2)})  # windowing active, so the window audit runs
    with api_client() as c:
        add_scenario(c, m)
        done, _ = run_fake(c, install_keyed_fake(monkeypatch), body_for(m["scenario_id"], n_core=CORE_N, remainder=3))
    sid = done["id"]
    summaries = db_rows("SELECT round_number, summary_text FROM round_summaries WHERE simulation_id = ? ORDER BY round_number", sid)
    assert [int(s["round_number"]) for s in summaries] == [1, 2, 3], summaries
    needles = _needles(sid, 3)
    hits = leak_hits([s["summary_text"] for s in summaries], needles)
    assert hits == [], f"round_summaries contain remainder lines: {[(summaries[i]['round_number'], n, ex) for i, n, ex in hits][:4]}"
    audit = ((done["config_snapshot"] or {}).get("roster_window_audit") or {}).get("spoke_by_round") or {}
    rem_ids = sorted({t["agent_id"] for t in turns_of(sid) if is_remainder(t["agent_id"])})
    assert len(rem_ids) == 3
    for r in ("1", "2", "3"):
        assert set(rem_ids) <= set(audit.get(r) or []), f"spoke_by_round[{r}] does not list the remainder agents: {audit.get(r)}"


# ---------------------------------------------------------------------------
# T15 — audit trail intact (passes on main)
# ---------------------------------------------------------------------------


def test_T15_tier3_audit_rows_still_written_and_exported(monkeypatch):
    install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t15")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=3))
        exp = export_json(c, done["id"])
    rows = [t for t in turns_of(done["id"]) if is_remainder(t["agent_id"])]
    rem_ids = sorted({t["agent_id"] for t in rows})
    assert len(rem_ids) == 3
    per = {(int(t["round_number"]), t["agent_id"]) for t in rows}
    assert per == {(r, a) for r in range(1, ROUNDS + 1) for a in rem_ids} and len(rows) == 3 * ROUNDS, sorted(per)
    for t in rows:
        assert int(t["fidelity_tier"]) == 3
        assert t["effective_provider"] == "heuristic"
        assert int(t["input_tokens"] or 0) == 0 and int(t["output_tokens"] or 0) == 0
        assert t["raw_response"] == MARKER
    exp_rows = [t for t in exp.get("transcript") or [] if is_remainder(t.get("agent_id"))]
    assert {(int(t["round_number"]), t["agent_id"]) for t in exp_rows} == per, "export transcript lost Tier-3 rows"


# ---------------------------------------------------------------------------
# T16 — window displacement: core peer-context turn set unchanged by remainder rows
# ---------------------------------------------------------------------------


def _agent_instance(persona, agent_id: str, slot: int):
    from senna_backend.simulation.agent_context import build_agent_context_v1
    from senna_backend.simulation.orchestrator import AgentInstance

    ctx = build_agent_context_v1(slot_index=slot, demographics={}, group_ids=tuple(persona.groups))
    return AgentInstance(agent_id=agent_id, persona=persona, role=persona.role, name=persona.name, context=ctx, fidelity_tier=1)


def _peer_sets(m, sid: str, rounds=(2, 3)) -> dict[tuple[int, str], list[tuple[int, str]]]:
    """Per (round, core agent): the (round, agent_id) of every peer row in its context slice,
    through the public ``context_union.build_agent_context_slice`` (same window rule as the run)."""
    from senna_backend.simulation.context_union import build_agent_context_slice
    from senna_backend.simulation.interaction_policy import InteractionPolicy, VisibilityPolicy

    personas = personas_of(m)
    ids = agent_ids_of(m)
    core = [_agent_instance(p, ids[i], i) for i, p in enumerate(personas)]
    turns = turns_of(sid)
    out: dict[tuple[int, str], list[tuple[int, str]]] = {}
    for rnd in rounds:
        ti = {t["agent_id"]: int(t["turn_index"]) for t in turns if int(t["round_number"]) == rnd}
        spoke = frozenset(ti)
        for ag in core:
            sl = asyncio.run(
                build_agent_context_slice(
                    sqlite_path=os.environ["SQLITE_PATH"],
                    simulation_id=sid,
                    round_number=rnd,
                    agent=ag,
                    turn_index=ti[ag.agent_id],
                    sim_mode="full_round_robin",
                    working_memory_last_k=2,
                    round_agents=core,
                    full_roster_len=len(core),
                    peer_limit=1200,
                    interaction_policy=InteractionPolicy(),
                    effective_visibility=VisibilityPolicy.BROADCAST,
                    network_neighbors=None,
                    spoke_ids=spoke,
                    round_summary_enabled=False,
                    join_round=None,
                )
            )
            out[(rnd, ag.agent_id)] = sorted((int(r["round_number"]), str(r["agent_id"])) for r in sl.peer_rows)
    return out


def test_T16_remainder_rows_do_not_displace_core_turns_from_peer_window(monkeypatch):
    monkeypatch.setenv("ROUND_SUMMARY_ENABLED", "false")  # isolate the last-k window channel
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t16")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        d0, calls0 = run_fake(c, fake, body_for(m["scenario_id"], n_core=CORE_N, remainder=0))
        d5, calls5 = run_fake(c, fake, body_for(m["scenario_id"], n_core=CORE_N, remainder=5))
    p0, p5 = _peer_sets(m, d0["id"]), _peer_sets(m, d5["id"])
    with_rem = {k: v for k, v in p5.items() if any(is_remainder(a) for _, a in v)}
    assert with_rem == {}, f"remainder rows in core peer windows: {sorted(with_rem.items())[:2]}"
    changed = sorted(k for k in p0 if p0[k] != p5.get(k))
    assert changed == [], f"core peer-context turn sets differ (R=0 vs R=5) at {changed[:6]}: {p0[changed[0]]} vs {p5[changed[0]]}"

    def keyed(calls):
        return {(x["round"], x["agent_id"], x["site"]): [x["user"]] for x in calls if x["site"] == TURN_SITE}

    k0, k5 = keyed(calls0), keyed(calls5)
    keys = {k for k in core_keys(k0, core) if k[0] and k[0] >= 2}
    assert len(keys) == CORE_N * 2
    assert diff_keyed(k0, k5, keys) == [], f"core agent_turn prompts (summaries off) differ: {diff_keyed(k0, k5, keys)[:6]}"


# ---------------------------------------------------------------------------
# T17 — rater transcript: no remainder rows in a hybrid run; census unchanged
# ---------------------------------------------------------------------------


def test_T17_rater_transcript_has_no_remainder_rows_in_hybrid_run(monkeypatch):
    install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t17_h")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=3))
        r = c.get(f"/simulations/{done['id']}/rater-transcript")
    assert r.status_code == 200, r.text[:300]
    hits = leak_hits([r.text], _needles(done["id"], 3))
    assert hits == [], f"rater transcript shows remainder rows: {sorted({h[1] for h in hits})}; first {hits[0][2]!r}"
    for name in ("Actor Alder", "Actor Fennel"):
        assert name in r.text  # core rows still present


def test_T17_census_rater_transcript_unchanged_vs_main_golden(monkeypatch):
    """Guard (passes on main)."""
    golden = load_m4_golden("golden_t17_rater.json")["census_rater_transcript"]
    assert run_t17_census(monkeypatch) == golden


# ---------------------------------------------------------------------------
# T18 — baseline context union excludes Tier-3 rows
# ---------------------------------------------------------------------------


def test_T18_context_union_excludes_tier3_rows(monkeypatch):
    from senna_backend.simulation.context_union import build_round_context_union
    from senna_backend.simulation.interaction_policy import InteractionPolicy, VisibilityPolicy

    install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t18")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=3))
    sid = done["id"]
    personas = personas_of(m)
    ids = agent_ids_of(m)
    core = [_agent_instance(p, ids[i], i) for i, p in enumerate(personas)]
    needles = _needles(sid, 3)
    problems = []
    for rnd in (2, 3):
        u = asyncio.run(
            build_round_context_union(
                sqlite_path=os.environ["SQLITE_PATH"],
                simulation_id=sid,
                round_number=rnd,
                round_agents=core,
                full_roster_len=len(core),
                sim_mode="full_round_robin",
                working_memory_last_k=2,
                peer_context_max_chars=1200,
                interaction_policy=InteractionPolicy(),
                effective_visibility=VisibilityPolicy.BROADCAST,
                network_neighbors=None,
                spoke_ids=frozenset(ids),
                round_summary_enabled=True,
                activity_windows=None,
                roster_windowing=False,
            )
        )
        rows = [r for r in u.union_turn_rows if is_remainder(r.get("agent_id")) or int(r.get("fidelity_tier") or 1) == 3]
        if rows:
            problems.append(f"round {rnd}: {len(rows)} Tier-3 rows in union_turn_rows")
        peer = [r for s in u.per_agent.values() for r in s.peer_rows if is_remainder(r.get("agent_id"))]
        if peer:
            problems.append(f"round {rnd}: {len(peer)} Tier-3 peer rows in per-agent slices")
        hits = leak_hits(list(u.union_turn_lines) + list(u.summary_lines), needles)
        if hits:
            problems.append(f"round {rnd}: marker/remainder text in union lines: {hits[0][2]!r}")
    assert problems == [], problems
