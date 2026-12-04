"""M-BASELINE single-author runner: slots (B1–B4), context union (C1–C7), parsing (D1–D5)."""

from __future__ import annotations

import io
import json
import re
import zipfile

import httpx
import pytest

from senna_backend.db.repo import get_simulation_export_bundle
from senna_backend.export_bundle import build_export_zip
from senna_backend.llm.round_summary import build_round_summary
from senna_backend.llm.router import LLMCompletion
from senna_backend.llm.single_author_prompt import assert_prompt_forbidden_substrings
from senna_backend.scenarios.registry import get_scenario
from senna_backend.simulation.context_union import build_round_context_union
from senna_backend.simulation.interaction_policy import VisibilityPolicy, build_interaction_policy
from senna_backend.simulation.orchestrator import _build_agent_instances
from senna_backend.simulation.roster_windows import resolve_activity_windows
from test_m_baseline_support import (  # noqa: F401
    NAMES,
    SLOT_RE,
    TOKEN_RE,
    UNION_RE,
    Fake,
    add_scenario,
    aid,
    api_client,
    author_reply,
    block,
    full_reply,
    install,
    isolate,
    make_mapping,
    make_scenario,
    peer_lines,
    round_of,
    rows,
    run_base,
    run_row,
    run_sim,
    slots_of,
    state_block,
    stub_text,
    token_text,
    wait_done,
)

PLAN_SQL = (
    "SELECT round_number, turn_index, agent_id, interaction_type, target_scope, "
    "target_agent_name, intent_tag FROM agent_turns WHERE simulation_id=? "
    "ORDER BY round_number, turn_index"
)
WINDOWS = {1: (1, 2), 2: (3, 5)}  # Teacher B leaves after 2; Teacher C joins at 3


def _network(n: int, edges: list[tuple[int, int]]) -> dict[str, frozenset[str]]:
    out: dict[str, set[str]] = {aid(i): set() for i in range(n)}
    for a, b in edges:
        out[aid(a)].add(aid(b))
        out[aid(b)].add(aid(a))
    return {k: frozenset(v) for k, v in out.items()}


# ---------------------------------------------------------------------------
# B. Slots and plans
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_B1_exactly_R_calls_and_no_other_call_sites(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake())
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=4))
    assert (await run_row(db, sid))["status"] == "completed"
    assert [c["site"] for c in fake.calls] == ["single_author_round"] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"turn_order_policy": "hierarchical"},
        {"simulation_mode": "sample_k_per_round", "speakers_per_round": 2},
    ],
    ids=["round_robin", "hierarchical", "sample_k"],
)
async def test_B2_slots_equal_simulation_plan(monkeypatch, tmp_path, extra):
    scenario = make_scenario(n_agents=5, rounds=5, windows=WINDOWS, role_levels=[3, 1, 4, 2, 5])
    install(monkeypatch, Fake())
    sdb, ssid = await run_sim(tmp_path, scenario=scenario, agents=5, rounds=5, **extra)
    fake = install(monkeypatch, Fake())
    bdb, bsid = await run_base(tmp_path, scenario=scenario, agents=5, rounds=5, **extra)
    sim = [tuple(r.values()) for r in await rows(sdb, PLAN_SQL, ssid)]
    base = [tuple(r.values()) for r in await rows(bdb, PLAN_SQL, bsid)]
    assert sim and base == sim
    for r, user in fake.author_prompts().items():
        assert [(t, a) for t, a, _ in slots_of(user)] == [(x[1], x[2]) for x in sim if x[0] == r]


@pytest.mark.asyncio
async def test_B3_no_inactive_slot_and_active_agents_export_matches(monkeypatch, tmp_path):
    scenario = make_scenario(n_agents=4, rounds=5, windows=WINDOWS, handover=True)
    windows, _ = resolve_activity_windows([aid(i) for i in range(4)], scenario.personas, 5)
    install(monkeypatch, Fake())
    sdb, ssid = await run_sim(tmp_path, scenario=scenario, rounds=5)
    fake = install(monkeypatch, Fake())
    bdb, bsid = await run_base(tmp_path, scenario=scenario, rounds=5)
    for r, user in fake.author_prompts().items():
        for _t, a, _n in slots_of(user):
            w = windows[a]
            assert w.active_from_round <= r <= w.active_until_round, (r, a)

    async def csv_of(db, sid):
        bundle = await get_simulation_export_bundle(db, simulation_id=sid)
        with zipfile.ZipFile(io.BytesIO(build_export_zip(bundle))) as zf:
            return zf.read("active_agents_per_round.csv")

    assert await csv_of(bdb, bsid) == await csv_of(sdb, ssid)


@pytest.mark.asyncio
async def test_B3_window_compliance_audit_recorded_for_baseline(monkeypatch, tmp_path):
    """§3.6: reuse the M-ROSTER export and the window-compliance audit."""
    scenario = make_scenario(n_agents=4, rounds=5, windows=WINDOWS, handover=True)
    install(monkeypatch, Fake())
    db, sid = await run_base(tmp_path, scenario=scenario, rounds=5)
    cfg = json.loads((await run_row(db, sid))["config_snapshot"])
    assert cfg.get("roster_window_audit", {}).get("turns_outside_window") == 0, sorted(cfg)


@pytest.mark.asyncio
async def test_B3_handover_notes_recorded_in_config_snapshot(monkeypatch, tmp_path):
    """§3.6 / §8.1: same M-ROSTER config record as a simulation run."""
    scenario = make_scenario(n_agents=4, rounds=5, windows=WINDOWS, handover=True)
    install(monkeypatch, Fake())
    sdb, ssid = await run_sim(tmp_path, scenario=scenario, rounds=5)
    install(monkeypatch, Fake())
    bdb, bsid = await run_base(tmp_path, scenario=scenario, rounds=5)
    sim = json.loads((await run_row(sdb, ssid))["config_snapshot"])["roster_windows"]["handover_notes"]
    base = json.loads((await run_row(bdb, bsid))["config_snapshot"])["roster_windows"]["handover_notes"]
    assert sim and base == sim


@pytest.mark.asyncio
async def test_B4_prompt_has_full_schedule_and_window_table(monkeypatch, tmp_path):
    scenario = make_scenario(n_agents=4, rounds=5, windows=WINDOWS)
    fake = install(monkeypatch, Fake())
    await run_base(tmp_path, scenario=scenario, rounds=5)
    prompts = fake.author_prompts()
    assert sorted(prompts) == [1, 2, 3, 4, 5]
    for r, user in prompts.items():
        head = user.split("--- Actor slot", 1)[0]
        for n in range(1, 6):
            assert f"Synthetic bulletin number {n}." in head, (r, n)
        for name, span in [("Teacher A", "1–5"), ("Teacher B", "1–2"), ("Teacher C", "3–5")]:
            assert re.search(rf"{name} \([^)]*\): rounds {span}", head), (r, name)
        assert "has not heard" in user  # D4 same-round instruction


@pytest.mark.asyncio
async def test_B_slot_persona_text_and_tier2_match_simulation(monkeypatch, tmp_path):
    """§3.2: each slot carries the persona text the agent gets (simplified prompt for Tier 2)."""
    fake = install(monkeypatch, Fake())
    request = {
        "scenario_id": "mb_synth",
        "total_rounds": 1,
        "agent_limit": 3,
        "random_seed": 3,
        "roster_csv": "slot,fidelity_tier\n1,2\n2,2\n3,2",
    }
    with api_client() as client:
        add_scenario(client, make_mapping(n_agents=3, rounds=1))
        for arm in ("simulation", "single_author_baseline"):
            r = client.post("/simulations/run", json={**request, "run_arm": arm})
            assert r.status_code == 200, r.text
            assert wait_done(client, r.json()["id"])["status"] == "completed"
    author = fake.author_prompts()[1]
    sims = fake.of("agent_turn")
    assert len(sims) == 3
    for call in sims:
        assert call["system"] in author, call["system"][:80]


@pytest.mark.asyncio
async def test_C1_tier2_clip_is_600_chars(monkeypatch, tmp_path):
    """§11 C1: turn text equals what the simulation showed (600-char clip for Tier 2)."""
    fake = install(monkeypatch, Fake(text_for=token_text))
    request = {
        "scenario_id": "mb_synth",
        "total_rounds": 2,
        "agent_limit": 3,
        "random_seed": 3,
        "llm_concurrency_cap": 1,
        "roster_csv": "slot,fidelity_tier\n1,2\n2,2\n3,2",
    }
    with api_client() as client:
        add_scenario(client, make_mapping(n_agents=3, rounds=2))
        for arm in ("simulation", "single_author_baseline"):
            r = client.post("/simulations/run", json={**request, "run_arm": arm})
            assert r.status_code == 200, r.text
            assert wait_done(client, r.json()["id"])["status"] == "completed"
    def clipped_lengths(user):
        return [len(x) for x in re.findall(r"…\[truncated from \d+ chars\]\n([^\n]*)", user)]

    sim = [n for c in fake.of("agent_turn") for n in clipped_lengths(c["user"])]
    assert sim and max(sim) <= 600
    author = clipped_lengths(fake.author_prompts()[2])
    assert author and max(author) <= 600, f"author sees up to {max(author)} chars per turn"


# ---------------------------------------------------------------------------
# C. Context union
# ---------------------------------------------------------------------------


def _clip(round_number: int, name: str, limit: int = 1200) -> str:
    raw = token_text(round_number, name)
    return f"…[truncated from {len(raw)} chars]\n{raw[-limit:].lstrip()}"


def _union_entries(user: str) -> dict[tuple[int, str], tuple[set[str], str]]:
    """(round, speaker) -> (seen_by agent ids, body) from the author's 'Earlier lines' section."""
    section = user.split("Earlier lines", 1)[1].split("Important:", 1)[0]
    matches = list(UNION_RE.finditer(section))
    out = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(section)
        key = (int(m.group(1)), m.group(3))
        assert key not in out, f"turn listed twice: {key}"
        seen = {s.strip() for s in m.group(5).split(",")}
        out[key] = (seen, section[m.end() : end].strip())
    return out


async def _paired(monkeypatch, tmp_path, *, n, rounds, windows=None, handover=False, **extra):
    scenario = make_scenario(n_agents=n, rounds=rounds, windows=windows, handover=handover)
    sim = install(monkeypatch, Fake(text_for=token_text))
    await run_sim(tmp_path, scenario=scenario, agents=n, rounds=rounds, **extra)
    base = install(monkeypatch, Fake(text_for=token_text))
    db, sid = await run_base(tmp_path, scenario=scenario, agents=n, rounds=rounds, **extra)
    assert (await run_row(db, sid))["status"] == "completed"
    return sim, base, db, sid


def _sim_views(sim: Fake, round_number: int) -> dict[tuple[int, str], set[str]]:
    """(turn round, speaker) -> observers whose round prompt showed the turn body."""
    index = {NAMES[i]: aid(i) for i in range(len(NAMES))}
    views: dict[tuple[int, str], set[str]] = {}
    for (r, observer), user in sim.agent_prompts().items():
        if r != round_number:
            continue
        # Summaries carry only the first 80 chars (filler), so a token implies a turn body.
        for tr, speaker in TOKEN_RE.findall(user):
            views.setdefault((int(tr), speaker), set()).add(index[observer])
    return views


C_CASES = {
    "full": dict(n=9, rounds=4),
    "windows": dict(n=6, rounds=5, windows=WINDOWS, handover=True),
    "sample_k": dict(n=6, rounds=5, simulation_mode="sample_k_per_round", speakers_per_round=2),
    "network": dict(
        n=6,
        rounds=4,
        visibility_policy="network_bounded",
        visibility_effective="network_bounded",
        network_neighbors=_network(6, [(0, 1), (1, 2), (3, 4)]),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(C_CASES))
async def test_C1_union_equals_what_simulation_agents_saw(monkeypatch, tmp_path, case):
    sim, base, _, _ = await _paired(monkeypatch, tmp_path, **C_CASES[case])
    prompts = base.author_prompts()
    for r, user in prompts.items():
        union = _union_entries(user)
        views = _sim_views(sim, r)
        assert set(union) == set(views), (r, set(union) ^ set(views))
        for key, (seen, body) in union.items():
            assert seen == views[key], (r, key, seen, views[key])
            assert body == _clip(*key), (r, key)
        keys = [(int(m.group(1)), int(m.group(2))) for m in UNION_RE.finditer(user)]
        assert keys == sorted(keys)


@pytest.mark.asyncio
async def test_C2_no_unclipped_text_in_prompt(monkeypatch, tmp_path):
    _, base, _, _ = await _paired(monkeypatch, tmp_path, n=5, rounds=4)
    prefix = len(_clip(1, "Teacher A")) - 1200
    for r, user in base.author_prompts().items():
        assert token_text(1, "Teacher A") not in user
        if r > 1:
            for _seen, body in _union_entries(user).values():
                assert len(body) <= 1200 + prefix
        assert max(len(line) for line in user.splitlines()) <= 1200 + prefix + 200


@pytest.mark.asyncio
async def test_C3_summaries_once_byte_identical(monkeypatch, tmp_path):
    _, base, db, sid = await _paired(monkeypatch, tmp_path, n=6, rounds=5, windows=WINDOWS)
    summaries = await rows(
        db,
        "SELECT round_number, summary_text FROM round_summaries WHERE simulation_id=? ORDER BY round_number",
        sid,
    )
    assert len(summaries) == 5
    for r, user in base.author_prompts().items():
        for s in summaries:
            expected = 1 if s["round_number"] < r else 0
            assert user.count(s["summary_text"]) == expected, (r, s["round_number"])
            assert user.count(f"[Round {s['round_number']} — ") == expected


@pytest.mark.asyncio
async def test_C4_newcomer_scope_and_handover_note(monkeypatch, tmp_path):
    _, base, db, sid = await _paired(
        monkeypatch, tmp_path, n=4, rounds=5, windows=WINDOWS, handover=True
    )
    newcomer = aid(2)
    summaries = {
        s["round_number"]: s["summary_text"]
        for s in await rows(db, "SELECT * FROM round_summaries WHERE simulation_id=?", sid)
    }
    for r, user in base.author_prompts().items():
        for (tr, _name), (seen, _body) in (_union_entries(user).items() if r > 1 else []):
            if tr < 3:
                assert newcomer not in seen, (r, tr)
        for rnd, text in summaries.items():
            if rnd < r:
                tag = user.split(text, 1)[1].split("]", 1)[0]
                assert tag.strip().startswith("[seen by:")
                assert (newcomer in tag) == (r >= 3 and rnd >= 3), (r, rnd, tag)
        heads = list(SLOT_RE.finditer(user))
        preamble = user[: heads[0].start()]
        assert "HANDOVERMARK" not in preamble
        for i, m in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(user)
            has = "HANDOVERMARK" in user[m.start() : end]
            assert has == (r == 3 and m.group(2) == newcomer), (r, m.group(2))


@pytest.mark.asyncio
async def test_C5_network_bounded_invisible_turns_absent(monkeypatch, tmp_path):
    # Teacher F (index 5) has no neighbours and leaves after round 1; its turn is not a broadcast.
    sim, base, db, sid = await _paired(
        monkeypatch,
        tmp_path,
        n=6,
        rounds=4,
        windows={5: (1, 1)},
        visibility_policy="network_bounded",
        visibility_effective="network_bounded",
        network_neighbors=_network(6, [(0, 1), (1, 2), (3, 4)]),
    )
    kind = await rows(
        db,
        "SELECT interaction_type FROM agent_turns WHERE round_number=1 AND agent_id=?",
        aid(5),
    )
    assert kind[0]["interaction_type"] != "broadcast"
    restricted = 0
    for r, user in base.author_prompts().items():
        if r == 1:
            continue
        union = _union_entries(user)
        assert (1, "Teacher F") not in union
        assert "TOKEN<r1|Teacher F>" not in user
        views = _sim_views(sim, r)
        assert {k: v[0] for k, v in union.items()} == views, r
        restricted += sum(1 for seen, _ in union.values() if len(seen) < 5)
    assert restricted > 0


@pytest.mark.asyncio
async def test_C6_default_forbidden_strings_absent_and_hook_raises(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake())
    await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    for c in fake.calls:
        text = (c["system"] + c["user"]).lower()
        for bad in ("correspondence", "true item", "contrast pair", "proposition"):
            assert bad not in text
    with pytest.raises(ValueError):
        assert_prompt_forbidden_substrings("has ZEBRAFISH in it", extra=["zebrafish"])


@pytest.mark.asyncio
async def test_C6_forbidden_string_never_sent_in_system_prompt(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake())
    scenario = make_scenario(rounds=2, name="Synthetic correspondence programme")
    try:
        await run_base(tmp_path, scenario=scenario, rounds=2)
    except ValueError:
        pass  # refusing to build the prompt is acceptable
    sent = [c for c in fake.calls if "correspondence" in (c["system"] + c["user"]).lower()]
    assert not sent, f"{len(sent)} request(s) carried a forbidden string (system prompt)"


@pytest.mark.asyncio
async def test_C7_union_identical_for_caps_1_and_4(monkeypatch, tmp_path):
    scenario = make_scenario(n_agents=9, rounds=4)
    results = []
    for tag, cap, jitter in [("u1", 1, None), ("u4", 4, 9)]:
        install(monkeypatch, Fake(text_for=token_text, jitter_seed=jitter))
        db, sid = await run_sim(
            tmp_path, scenario=scenario, agents=9, tag=tag, llm_concurrency_cap=cap
        )
        agents = _build_agent_instances(scenario, list(scenario.personas))
        windows, _ = resolve_activity_windows([a.agent_id for a in agents], list(scenario.personas), 4)
        policy = build_interaction_policy(
            turn_order_policy="round_robin", visibility_policy="full", interaction_overlay="none"
        )
        per_round = []
        for r in (2, 3, 4):
            u = await build_round_context_union(
                sqlite_path=db,
                simulation_id=sid,
                round_number=r,
                round_agents=agents,
                full_roster_len=9,
                sim_mode="full_round_robin",
                working_memory_last_k=2,
                peer_context_max_chars=1200,
                interaction_policy=policy,
                effective_visibility=VisibilityPolicy(policy.visibility_policy),
                network_neighbors=None,
                spoke_ids=frozenset(a.agent_id for a in agents),
                round_summary_enabled=True,
                activity_windows=windows,
                roster_windowing=False,
            )
            per_round.append(
                ([re.sub(r"\[T-[^\]]+\]", "", x) for x in u.union_turn_lines], u.summary_lines)
            )
            assert u.union_turn_lines
        results.append(per_round)
    assert results[0] == results[1]


# ---------------------------------------------------------------------------
# D. Parsing and failures
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_D1_well_formed_rows(monkeypatch, tmp_path):
    bodies = {}

    def author(r, _attempt, user):
        parts = []
        for t, a, n in slots_of(user):
            bodies[(r, a)] = f"Line {r} from {n}.\n\n{state_block(0.7, 0.2, 'keen')}"
            parts.append(block(t, a, bodies[(r, a)]))
        return LLMCompletion(text="\n".join(parts), input_tokens=100, output_tokens=40)

    install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    turns = await rows(db, "SELECT * FROM agent_turns WHERE simulation_id=?", sid)
    assert len(turns) == 12
    for t in turns:
        assert t["raw_response"] == bodies[(t["round_number"], t["agent_id"])]
        assert t["state_update_source"] == "model_parsed"
        assert t["interaction_type"] and t["intent_tag"] and t["target_scope"]
        assert t["fidelity_tier"] == 1 and t["effective_model"] == "fake"


@pytest.mark.asyncio
async def test_D1_per_turn_tokens_are_null(monkeypatch, tmp_path):
    """§3.3: input_tokens/output_tokens are NULL per turn, with totals on the round row."""
    install(monkeypatch, Fake())
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=2), rounds=2)
    turns = await rows(
        db, "SELECT round_number, turn_index, input_tokens, output_tokens FROM agent_turns"
    )
    populated = [t for t in turns if t["input_tokens"] is not None or t["output_tokens"] is not None]
    assert not populated, populated


def _mutate(kind: str, user: str) -> str:
    r = round_of(user)
    parts = [block(t, a, full_reply(r, n, stub_text)) for t, a, n in slots_of(user)]
    slots = slots_of(user)
    if kind == "missing":
        parts = parts[:-1]
    elif kind == "extra":
        parts.append(block(len(parts) + 1, "ghost_099", "Extra."))
    elif kind == "duplicate":
        parts.insert(1, parts[0])
    elif kind == "out_of_order":
        parts[0], parts[1] = parts[1], parts[0]
    elif kind == "unknown_id":
        parts[1] = block(slots[1][0], "ghost_099", "Unknown.")
    elif kind == "unterminated":
        parts[-1] = parts[-1].rsplit("\n", 1)[0]
    elif kind == "empty":
        return ""
    return "\n".join(parts)


async def _assert_round2_failed_cleanly(db, sid, fake):
    run = await run_row(db, sid)
    assert run["status"] == "failed", run["status"]
    assert run["failure_reason"]
    assert [round_of(c["user"]) for c in fake.calls] == [1, 2, 2]
    assert fake.calls[1]["user"] == fake.calls[2]["user"]
    assert fake.calls[1]["system"] == fake.calls[2]["system"]
    for table in (
        "agent_turns",
        "round_summaries",
        "global_state_snapshots",
        "agent_state_snapshots",
        "round_outcomes",
    ):
        got = await rows(db, f"SELECT * FROM {table} WHERE simulation_id=? AND round_number>=2", sid)
        assert got == [], table
    calls = await rows(
        db,
        "SELECT round_number, attempt FROM single_author_round_calls WHERE simulation_id=? "
        "ORDER BY round_number, attempt",
        sid,
    )
    assert [(c["round_number"], c["attempt"]) for c in calls] == [(1, 1), (2, 1), (2, 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind",
    ["missing", "extra", "duplicate", "out_of_order", "unknown_id", "unterminated", "empty"],
)
async def test_D2_bad_shape_retries_once_then_fails(monkeypatch, tmp_path, kind):
    def author(r, _attempt, user):
        if r == 2:
            return LLMCompletion(text=_mutate(kind, user), input_tokens=7, output_tokens=3)
        return None

    fake = install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    await _assert_round2_failed_cleanly(db, sid, fake)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["bad_shape", "max_tokens", "provider_error"])
async def test_D2_one_failure_then_success_completes(monkeypatch, tmp_path, failure):
    def author(r, attempt, user):
        if r == 2 and attempt == 1:
            if failure == "provider_error":
                raise RuntimeError("synthetic provider error")
            if failure == "max_tokens":
                return LLMCompletion(text=author_reply(user), stop_reason="max_tokens")
            return LLMCompletion(text=_mutate("missing", user))
        return None

    install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    run = await run_row(db, sid)
    assert run["status"] == "completed"
    assert len(await rows(db, "SELECT id FROM agent_turns WHERE simulation_id=?", sid)) == 12
    assert json.loads(run["config_snapshot"])["single_author_audit"]["rounds_retried"] == 1


@pytest.mark.asyncio
async def test_D2_provider_error_twice_fails(monkeypatch, tmp_path):
    def author(r, _attempt, _user):
        if r == 2:
            raise RuntimeError("synthetic provider error")
        return None

    fake = install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    await _assert_round2_failed_cleanly(db, sid, fake)


@pytest.mark.asyncio
async def test_D3_max_tokens_twice_fails(monkeypatch, tmp_path):
    def author(r, _attempt, user):
        if r == 2:
            return LLMCompletion(text=author_reply(user), stop_reason="max_tokens")
        return None

    fake = install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    await _assert_round2_failed_cleanly(db, sid, fake)


def _http_mock(monkeypatch, flavour: str, truncate):
    """Mock the HTTP transport (not the client functions). Returns the list of sent payloads."""
    sent: list[dict] = []
    attempts: dict[int, int] = {}

    async def handle(self, request):
        payload = json.loads(request.content)
        user = payload["messages"][-1]["content"]
        sent.append({"url": str(request.url), "payload": payload})
        r = round_of(user)
        attempts[r] = attempts.get(r, 0) + 1
        cut = truncate(r, attempts[r])
        text = author_reply(user)  # well-formed even when flagged as truncated
        if flavour == "anthropic":
            body = {
                "content": [{"type": "text", "text": text}],
                "stop_reason": "max_tokens" if cut else "end_turn",
                "usage": {"input_tokens": 11, "output_tokens": 4},
            }
        else:
            body = {
                "choices": [
                    {"message": {"content": text}, "finish_reason": "length" if cut else "stop"}
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 4},
            }
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


def _provider_kwargs(flavour: str) -> dict:
    if flavour == "anthropic":
        return dict(
            llm_provider="anthropic",
            anthropic_api_key="test-not-a-real-key",
            anthropic_model="claude-sonnet-5-5",
        )
    return dict(llm_provider="lmstudio", lmstudio_base_url="http://unused.invalid/v1")


@pytest.mark.asyncio
@pytest.mark.parametrize("flavour", ["anthropic", "openai_compatible"])
async def test_D3_http_truncation_one_retry_then_failed(monkeypatch, tmp_path, flavour):
    sent = _http_mock(monkeypatch, flavour, lambda r, a: r == 2)
    db, sid = await run_base(
        tmp_path, scenario=make_scenario(rounds=3), rounds=3, **_provider_kwargs(flavour)
    )
    run = await run_row(db, sid)
    assert run["status"] == "failed" and run["failure_reason"]
    assert len(sent) == 3
    suffix = "/messages" if flavour == "anthropic" else "/chat/completions"
    assert all(s["url"].endswith(suffix) for s in sent)
    assert sent[1]["payload"] == sent[2]["payload"]
    assert await rows(db, "SELECT id FROM agent_turns WHERE round_number>=2") == []
    calls = await rows(db, "SELECT * FROM single_author_round_calls ORDER BY round_number, attempt")
    assert [c["stop_reason"] for c in calls[1:]] == ["max_tokens", "max_tokens"]


@pytest.mark.asyncio
@pytest.mark.parametrize("flavour", ["anthropic", "openai_compatible"])
async def test_D3_http_truncation_once_then_completes(monkeypatch, tmp_path, flavour):
    sent = _http_mock(monkeypatch, flavour, lambda r, a: r == 2 and a == 1)
    db, sid = await run_base(
        tmp_path, scenario=make_scenario(rounds=3), rounds=3, **_provider_kwargs(flavour)
    )
    assert (await run_row(db, sid))["status"] == "completed"
    assert len(sent) == 4
    assert len(await rows(db, "SELECT id FROM agent_turns")) == 12


@pytest.mark.asyncio
async def test_D4_malformed_state_is_not_a_failed_round(monkeypatch, tmp_path):
    def author(_r, _attempt, user):
        s = slots_of(user)
        bodies = [
            'Repairable.\n<state>{"support_level": 0.6, "resistance_level": 0.2,}</state>',
            "Broken.\n<state>not json at all</state>",
            "No state block at all.",
            f"Fine.\n{state_block()}",
        ]
        return LLMCompletion(text="\n".join(block(t, a, b) for (t, a, _), b in zip(s, bodies)))

    fake = install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=1), rounds=1)
    assert (await run_row(db, sid))["status"] == "completed"
    assert len(fake.calls) == 1
    got = await rows(db, "SELECT state_update_source FROM agent_turns ORDER BY turn_index")
    assert [g["state_update_source"] for g in got] == [
        "repaired",
        "keyword_fallback",
        "keyword_fallback",
        "model_parsed",
    ]


@pytest.mark.asyncio
async def test_D5_state_updates_and_summaries(monkeypatch, tmp_path):
    def author(r, _attempt, user):
        return LLMCompletion(
            text="\n".join(
                block(t, a, f"Round {r} view of {n}.\n{state_block(0.91, 0.07, 'posture_r' + str(r))}")
                for t, a, n in slots_of(user)
            )
        )

    fake = install(monkeypatch, Fake(author=author))
    scenario = make_scenario(rounds=3)
    db, sid = await run_base(tmp_path, scenario=scenario, rounds=3)
    prompts = fake.author_prompts()
    slot_part = lambda u: u[SLOT_RE.search(u).start() :]
    assert "posture_r1" not in slot_part(prompts[1])
    assert slot_part(prompts[2]).count("posture_r1") >= 4
    assert "0.91" in slot_part(prompts[2])
    assert "posture_r2" in slot_part(prompts[3])
    for r in (1, 2, 3):
        turns = await rows(
            db,
            "SELECT agent_name, raw_response FROM agent_turns WHERE round_number=? ORDER BY turn_index",
            r,
        )
        stored = await rows(db, "SELECT summary_text FROM round_summaries WHERE round_number=?", r)
        assert stored[0]["summary_text"] == build_round_summary(
            round_number=r, policy_event=f"Synthetic bulletin number {r}.", turns=turns
        )


@pytest.mark.asyncio
async def test_D_run_audit_fields_complete(monkeypatch, tmp_path):
    """§4.4: per-run audit has rounds_retried, truncated_attempts,
    discarded_outside_text_chars and state_update_source counts."""

    def author(_r, _attempt, user):
        return LLMCompletion(text="PREAMBLE outside blocks\n" + author_reply(user))

    install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=2), rounds=2)
    audit = json.loads((await run_row(db, sid))["config_snapshot"]).get("single_author_audit", {})
    keys = " ".join(audit)
    for needed in ("rounds_retried", "truncated_attempts", "outside_text", "state_update_source"):
        assert needed in keys, f"missing {needed!r}; audit keys: {sorted(audit)}"


@pytest.mark.asyncio
async def test_builtin_scenario_baseline_run_completes(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake())
    db, sid = await run_base(
        tmp_path, scenario_id="sq_reading_culture", rounds=4, agents=9
    )
    assert (await run_row(db, sid))["status"] == "completed"
    assert len(await rows(db, "SELECT id FROM agent_turns")) == 36
    assert len(fake.calls) == 4
    assert get_scenario("sq_reading_culture").name in fake.calls[0]["system"]
