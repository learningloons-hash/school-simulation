"""M5 spec §9 / §10 N1–N4: PR #22 architect nits folded into M5.

Fake model / fake HTTP only; synthetic data only.
"""

from __future__ import annotations

import asyncio
import math
import re
from pathlib import Path

import pytest

from senna_backend.api.simulations import SimulationRunRequest
from senna_backend.llm import single_author_prompt
from senna_backend.llm.anthropic_request import (
    SONNET_55_MAX_TOKENS_AGENT_TURN,
    SONNET_55_MAX_TOKENS_IMPORTANCE,
    SONNET_55_MAX_TOKENS_LIKERT,
    SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND,
)
from senna_backend.llm.model_profiles import resolve_run_profiles
from senna_backend.simulation.preflight import (
    estimate_run_preflight,
    preflight_cost_for_request,
    preflight_cost_for_request_async,
)
from test_m5_support import (  # noqa: F401
    REPO_ROOT,
    FakeHTTP,
    add_synth_scenario,
    api_client,
    db_rows,
    events,
    install_http,
    m5_env,
    paid_env,
    paid_experiment_run,
    run_body,
    setup_ledger,
)
from test_m_baseline_support import Fake, install, make_scenario, run_base, run_row

CLOSEOUT = REPO_ROOT / "docs" / "iterations" / "senna-m-baseline-closeout.md"


# ---------------------------------------------------------------------------
# N1
# ---------------------------------------------------------------------------


def test_N1_forbidden_text_in_output_instruction_fails_before_round_1(monkeypatch, tmp_path):
    block = tuple(single_author_prompt.SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK) + (
        "Then restate the proposition in one line.",
    )
    monkeypatch.setattr(single_author_prompt, "SINGLE_AUTHOR_OUTPUT_INSTRUCTION_BLOCK", block)
    fake = install(monkeypatch, Fake())
    db, sid = await_run(tmp_path)
    run = asyncio.run(run_row(db, sid))
    assert fake.calls == []
    assert run["status"] == "failed", run["status"]


def await_run(tmp_path):
    try:
        return asyncio.run(run_base(tmp_path, scenario=make_scenario(rounds=2), rounds=2))
    except Exception as e:  # a raise before round 1 still leaves the row; find it
        dbs = list(Path(tmp_path).glob("base.sqlite"))
        assert dbs, e
        rows = asyncio.run(_ids(str(dbs[0])))
        return str(dbs[0]), rows[0]


async def _ids(db):
    import aiosqlite

    async with aiosqlite.connect(db) as conn:
        cur = await conn.execute("SELECT id FROM simulation_runs")
        return [r[0] for r in await cur.fetchall()]


def test_N1_unpatched_instruction_block_passes(monkeypatch, tmp_path):
    fake = install(monkeypatch, Fake())
    db, sid = asyncio.run(run_base(tmp_path, scenario=make_scenario(rounds=2), rounds=2))
    assert asyncio.run(run_row(db, sid))["status"] == "completed"
    assert len(fake.calls) == 2


# ---------------------------------------------------------------------------
# N2
# ---------------------------------------------------------------------------


def _n2_request() -> SimulationRunRequest:
    return SimulationRunRequest(
        scenario_id="sq_reading_culture",
        total_rounds=4,
        agent_limit=3,
        model_profile_id="anthropic_sonnet_5_5",
        llm_provider="anthropic",
    )


def test_N2_preflight_cost_inside_running_loop_matches_endpoint(m5_env, monkeypatch):
    paid_env(monkeypatch)
    req = _n2_request()
    with api_client() as c:
        api_value = float(
            c.post("/simulations/preflight", json=req.model_dump(exclude_none=True)).json()["preflight"][
                "estimated_cost_usd"
            ]
        )
    assert api_value > 0

    async def main():
        sync_inside = preflight_cost_for_request(req)  # sync wrapper called from a running loop
        async_value = await preflight_cost_for_request_async(req)
        return sync_inside, async_value

    sync_inside, async_value = asyncio.run(main())
    assert sync_inside == api_value
    assert async_value == api_value
    assert preflight_cost_for_request(req) == api_value  # outside any loop
    assert preflight_cost_for_request(req.model_dump()) == api_value  # mapping input


# ---------------------------------------------------------------------------
# N3
# ---------------------------------------------------------------------------


def _payload_text(p: dict) -> tuple[str, str]:
    sys_ = p.get("system", "")
    if isinstance(sys_, list):
        sys_ = "".join(b.get("text", "") for b in sys_)
    user = p["messages"][-1]["content"]
    if isinstance(user, list):
        user = "".join(b.get("text", "") for b in user)
    return str(sys_), str(user)


def test_N3_single_author_recorded_max_tokens_equals_wire_payload(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm="single_author_baseline", total_rounds=6)
    assert run["status"] == "completed", run.get("failure_reason")
    rows = db_rows(
        "SELECT max_tokens FROM single_author_round_calls WHERE simulation_id = ? ORDER BY round_number, attempt",
        run["id"],
    )
    wire = [int(x["payload"]["max_tokens"]) for x in fake.calls]
    assert len(rows) == len(wire) > 0
    assert [r["max_tokens"] for r in rows] == wire
    assert set(wire) == {SONNET_55_MAX_TOKENS_SINGLE_AUTHOR_ROUND} == {16384}


def test_N3_simulation_call_site_floors_on_the_wire(m5_env, monkeypatch):
    paid_env(monkeypatch)
    monkeypatch.setenv("IMPORTANCE_SCORING_ENABLED", "true")
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c, rounds=6, likert=True)
        run = paid_experiment_run(c, total_rounds=6, llm_concurrency_cap=1)
    assert run["status"] == "completed", run.get("failure_reason")
    by_site = {e["call_site"]: [] for e in events("actual")}
    for e, call in zip(events("actual"), fake.calls):
        by_site[e["call_site"]].append(int(call["payload"]["max_tokens"]))
    assert set(by_site.get("agent_turn", [])) == {SONNET_55_MAX_TOKENS_AGENT_TURN} == {2048}
    if "likert_round_end" in by_site:
        assert set(by_site["likert_round_end"]) == {SONNET_55_MAX_TOKENS_LIKERT}
    if "importance_per_turn" in by_site:
        assert set(by_site["importance_per_turn"]) == {SONNET_55_MAX_TOKENS_IMPORTANCE}
    assert {"likert_round_end", "importance_per_turn"} <= set(by_site), sorted(by_site)


def test_N3_meter_worst_case_uses_wire_max_tokens(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: None))  # usage missing -> worst case charged
    with api_client() as c:
        add_synth_scenario(c, rounds=1)
        paid_experiment_run(c, total_rounds=1, agent_limit=2, llm_concurrency_cap=1)
    acts = events("actual")
    assert len(acts) == len(fake.calls) > 0
    for e, call in zip(acts, fake.calls):
        s, u = _payload_text(call["payload"])
        wire = int(call["payload"]["max_tokens"])
        in_tok = max(1, math.ceil((len(s) + len(u)) / 2))
        expected = math.ceil(in_tok * 2 + wire * 10)  # micro-USD at US$2 / US$10 per million
        assert e["usd_micro"] == expected, (e["call_site"], wire, e["usd_micro"], expected)


# ---------------------------------------------------------------------------
# N4
# ---------------------------------------------------------------------------


def _num(s: str) -> float:
    return float(s.replace(",", "").strip())


def test_N4_closeout_9x15_row_matches_code_and_head_sha_current():
    text = CLOSEOUT.read_text(encoding="utf-8")
    head = re.search(r"Head SHA:\s*`([0-9a-f]{7,40})`", text)
    assert head and head.group(1) != "061be6c", head and head.group(1)
    rows = re.findall(r"^\|\s*9\s*\|\s*15\s*\|([^\n]+)$", text, re.M)
    assert rows, "no 9 x 15 row in the closeout"
    cells = [c for c in rows[0].split("|") if c.strip()]
    turns, est_in, est_out, usd = (_num(x) for x in cells[:4])

    from senna_backend.config import Settings

    s = Settings()
    res = resolve_run_profiles(model_profile_id="anthropic_sonnet_5_5", llm_provider="anthropic", settings=s)
    est = estimate_run_preflight(
        total_rounds=15,
        agent_count=9,
        simulation_mode="full_round_robin",
        speakers_per_round=2,
        fidelity_tiers=[1] * 9,
        llm_provider="anthropic",
        profile_resolution=res,
        llm_max_tokens=s.llm_max_tokens,
        round_summary_enabled=s.round_summary_enabled,
        peer_context_max_chars=s.peer_context_max_chars,
        working_memory_last_k=s.working_memory_last_k,
        run_arm="single_author_baseline",
        single_author_max_tokens=16384,
    ).to_snapshot()
    assert (turns, est_in, est_out) == (
        est["total_speaking_turns"],
        est["estimated_input_tokens"],
        est["estimated_output_tokens"],
    ), est
    assert usd == pytest.approx(est["estimated_cost_usd"], abs=5e-5)
    out_table = re.search(r"Corrected[^\n]*\|\s*\*\*([\d,]+)\*\*", text)
    assert out_table and _num(out_table.group(1)) == est["estimated_output_tokens"]
