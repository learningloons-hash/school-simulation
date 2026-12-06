"""M4 spec §7 I — M4-T19 … M4-T22: the remainder is inert (pre-reg l. 270 canary).

Same fixture, seed and replicate; only ``remainder_config.remainder_count`` varies. Wire payloads
captured through the fake Anthropic transport (sentinel key) and keyed by (round, agent, call
site); concurrency cap 1. Expected to fail on ``main`` @ 74824e2 except the T19 self-check.
"""

from __future__ import annotations

from typing import Any

import pytest

from test_m4_support import (
    CORE_N,
    ROUNDS,
    TURN_SITE,
    body_for,
    core_keys,
    core_turn_signature,
    diff_keyed,
    export_json,
    first_diff_excerpt,
    hv_mapping,
    install_keyed_fake,
    install_keyed_wire,
    is_remainder,
    run_capture,
    run_fake,
    turns_of,
)
from test_m_sampling_support import (  # noqa: F401
    add_scenario,
    agent_ids_of,
    api_client,
    find_key,
    ms_env,
    run_ok,
)


def _keyed_core(keyed, core):
    return {k: v for k, v in keyed.items() if k[1] in set(core)}


# ---------------------------------------------------------------------------
# T19 — canary: core payloads and core turn rows identical for any remainder_count
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("remainder", [1, 5, 10])
def test_T19_core_wire_payloads_and_turn_rows_identical_for_any_remainder(monkeypatch, remainder):
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping(f"m4_t19_{remainder}")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        d0, k0, _ = run_capture(c, wire, body_for(m["scenario_id"], n_core=CORE_N, remainder=0, paid=True))
        dr, kr, _ = run_capture(c, wire, body_for(m["scenario_id"], n_core=CORE_N, remainder=remainder, paid=True))
    c0, cr = _keyed_core(k0, core), _keyed_core(kr, core)
    # Census-equivalent capture: one agent_turn + one Likert payload per core agent per round.
    assert len(c0) == 2 * CORE_N * ROUNDS, (
        f"hybrid R=0 must be census-equivalent (every documented core actor an LLM speaker with Likert): "
        f"captured {len(c0)} core (round, agent, site) keys, want {2 * CORE_N * ROUNDS}"
    )
    missing = sorted(set(c0) ^ set(cr), key=str)
    assert missing == [], f"core (round, agent, site) keys differ between R=0 and R={remainder}: {missing[:6]}"
    diffs = diff_keyed(c0, cr)
    first = ""
    if diffs:
        k = next(k for k in c0 if f"{k[0]}|{k[1]}|{k[2]}" == diffs[0])
        first = first_diff_excerpt(c0[k], cr[k])
    assert diffs == [], f"{len(diffs)} core payloads differ (R=0 vs R={remainder}): {diffs[:6]}; first {diffs[0]}: {first}"
    s0, sr = core_turn_signature(d0["id"]), core_turn_signature(dr["id"])
    changed = [(a, b) for a, b in zip(s0, sr) if a != b]
    assert len(s0) == len(sr) == CORE_N * ROUNDS
    assert changed == [], f"core agent_turns rows differ (interaction type / target / response): {changed[:3]}"


def test_T19_self_check_detects_planted_payload_and_row_difference(monkeypatch):
    """Guard (passes on main): the canary's comparisons see a one-character change."""
    wire = install_keyed_wire(monkeypatch)
    m = hv_mapping("m4_t19_self")
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        d0, k0, _ = run_capture(c, wire, body_for(m["scenario_id"], n_core=CORE_N, strategy="full_census", paid=True))
    c0 = _keyed_core(k0, core)
    assert len(c0) == 2 * CORE_N * ROUNDS and diff_keyed(c0, dict(c0)) == []
    target = sorted((k for k in c0 if k[2] == TURN_SITE), key=str)[-1]
    planted = {k: list(v) for k, v in c0.items()}
    planted[target][0] = planted[target][0].replace("Actor", "Actur", 1)
    assert planted[target][0] != c0[target][0]
    assert diff_keyed(c0, planted) == [f"{target[0]}|{target[1]}|{target[2]}"]
    sig = core_turn_signature(d0["id"])
    assert len(sig) == CORE_N * ROUNDS and sig[-1][3] == "meeting_note"
    sig2 = list(sig)
    sig2[-1] = (*sig2[-1][:3], "reply", *sig2[-1][4:])
    assert [(a, b) for a, b in zip(sig, sig2) if a != b] == [(sig[-1], sig2[-1])]


# ---------------------------------------------------------------------------
# T20 — the last LLM speaker keeps meeting_note; remainder rows after every LLM row
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("remainder", [0, 1, 5])
def test_T20_last_llm_speaker_has_meeting_note_and_remainder_rows_come_last(monkeypatch, remainder):
    install_keyed_fake(monkeypatch)
    m = hv_mapping(f"m4_t20_{remainder}")
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=remainder))
    problems = []
    rows = turns_of(done["id"])
    for rnd in range(1, ROUNDS + 1):
        rr = sorted((t for t in rows if int(t["round_number"]) == rnd), key=lambda t: int(t["turn_index"]))
        llm = [t for t in rr if int(t["fidelity_tier"] or 1) != 3]
        rem = [t for t in rr if is_remainder(t["agent_id"])]
        if len(llm) != CORE_N:
            problems.append(f"round {rnd}: {len(llm)} LLM (non-Tier-3) rows, want {CORE_N} documented core speakers")
        if llm and llm[-1].get("interaction_type") != "meeting_note":
            problems.append(f"round {rnd}: last LLM speaker {llm[-1]['agent_id']} has {llm[-1].get('interaction_type')!r}, want 'meeting_note'")
        if llm and rem and min(int(t["turn_index"]) for t in rem) < max(int(t["turn_index"]) for t in llm):
            problems.append(f"round {rnd}: a remainder row precedes an LLM row")
        if len(rem) != remainder:
            problems.append(f"round {rnd}: {len(rem)} remainder rows, want {remainder}")
    assert problems == [], problems


# ---------------------------------------------------------------------------
# T21 — first-speaker window unchanged (observed through the payload)
# ---------------------------------------------------------------------------


def test_T21_first_speaker_payload_identical_rounds_2_3_for_remainder_0_vs_5(monkeypatch):
    monkeypatch.setenv("ROUND_SUMMARY_ENABLED", "false")  # isolate the peer-window channel
    fake = install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t21")
    with api_client() as c:
        add_scenario(c, m)
        d0, calls0 = run_fake(c, fake, body_for(m["scenario_id"], n_core=CORE_N, remainder=0))
        d5, calls5 = run_fake(c, fake, body_for(m["scenario_id"], n_core=CORE_N, remainder=5))
    first = {int(t["round_number"]): t["agent_id"] for t in turns_of(d0["id"]) if int(t["turn_index"]) == 1}
    first5 = {int(t["round_number"]): t["agent_id"] for t in turns_of(d5["id"]) if int(t["turn_index"]) == 1}
    assert first == first5 and not is_remainder(first[2])

    def prompt(calls, rnd, aid):
        got = [x["system"] + "\n\x1e\n" + x["user"] for x in calls if x["site"] == TURN_SITE and x["round"] == rnd and x["agent_id"] == aid]
        assert len(got) == 1, (rnd, aid, len(got))
        return got[0]

    for rnd in (2, 3):
        a, b = prompt(calls0, rnd, first[rnd]), prompt(calls5, rnd, first[rnd])
        assert a == b, f"round {rnd} first speaker {first[rnd]}: payload differs (R=0 vs R=5): {first_diff_excerpt([a], [b])}"


# ---------------------------------------------------------------------------
# T22 — export active_agents_per_round counts documented core; remainder separately
# ---------------------------------------------------------------------------


def test_T22_export_active_agents_per_round_counts_core_only(monkeypatch):
    install_keyed_fake(monkeypatch)
    m = hv_mapping("m4_t22", windows={5: (1, 2)})
    core = agent_ids_of(m)
    with api_client() as c:
        add_scenario(c, m)
        _, done = run_ok(c, body_for(m["scenario_id"], n_core=CORE_N, remainder=3))
        exp = export_json(c, done["id"])
    rows = exp.get("active_agents_per_round")
    assert isinstance(rows, list) and len(rows) == ROUNDS, f"export has no active_agents_per_round rows: {type(rows)}"
    want = {1: 6, 2: 6, 3: 5}
    got = {int(r["round_number"]): int(r["active_count"]) for r in rows}
    leaked = sorted({a for r in rows for a in r.get("active_agent_ids") or [] if is_remainder(a)})
    assert got == want and leaked == [], (
        f"active_agents_per_round mixes remainder into the documented-core count: active_count {got} (want {want}); "
        f"remainder ids listed as active: {leaked}"
    )
    for r in rows:
        assert set(r.get("active_agent_ids") or []) <= set(core)
    remainder_values: list[Any] = []
    for key in ("synthetic_remainder_count", "remainder_count", "remainder_agents_per_round", "remainder_active_count"):
        remainder_values.extend(find_key(exp, key))
    assert 3 in remainder_values or any(isinstance(v, list) and v and all(x == 3 for x in v) for v in remainder_values), (
        f"remainder count (3) not reported separately in the export: {remainder_values[:6]}"
    )
