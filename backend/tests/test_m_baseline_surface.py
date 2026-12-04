"""M-BASELINE: simulation invariance (A1), rater transcript (E1–E3), API/preflight/export/CLI (F1–F5)."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import socket
import sys
import zipfile
from pathlib import Path

import httpx
import pytest
import yaml

from senna_backend.config import get_settings
from senna_backend.db.repo import get_simulation_export_bundle, insert_agent_turn
from senna_backend.export_bundle import EXPORT_VERSION, build_export_zip
from senna_backend.llm.model_profiles import resolve_run_profiles
from senna_backend.llm.router import LLMCompletion
from senna_backend.simulation.economics import estimate_cost_usd
from senna_backend.simulation.preflight import estimate_run_preflight
from senna_backend.simulation.rater_transcript import (
    assert_rater_payload_clean,
    render_rater_transcript,
)
from test_m_baseline_support import (  # noqa: F401
    BASELINE,
    Fake,
    _new_run,
    add_scenario,
    api_client,
    author_reply,
    block,
    install,
    isolate,
    make_mapping,
    make_scenario,
    round_of,
    rows,
    run_base,
    run_row,
    run_sim,
    slots_of,
    state_block,
    wait_done,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_YAML = REPO_ROOT / "docs" / "examples" / "m_roster_windows_demo.yaml"

# GET /scenarios builtin catalogue on main @ 161bc53.
MAIN_CATALOGUE = [
    ("dsa_esports_parents", "DSA Esports Expansion — P5 Parent Focus Group", False),
    ("dsa_esports_teachers", "DSA Esports Expansion — Early-Career Secondary Teacher Focus Group", False),
    ("fsbb_comparator", "FSBB Comparator (MVP)", True),
    ("psle_reform_mvp", "PSLE Reform (MVP)", False),
    ("psle_removal_redteam_parents", "PSLE Removal Red-Team — P5 Parent Focus Group", False),
    ("sq_reading_culture", "SQ Reading Culture Programme (Workflow Test)", False),
    ("sq_reading_culture_adverse", "SQ Reading Culture Programme — Adverse Context (Workflow Test)", False),
    (
        "sq_reading_culture_adverse_rich",
        "SQ Reading Culture Programme — Adverse Context, Rich Personas (Utility Test)",
        False,
    ),
    (
        "sq_reading_culture_adverse_shock",
        "SQ Reading Culture Programme — Adverse Context + Policy Shock (Workflow Test)",
        False,
    ),
    ("sq_reading_culture_rich", "SQ Reading Culture Programme — Rich Personas (Utility Test)", False),
    ("sq_reading_culture_shock", "SQ Reading Culture Programme — Policy Shock (Workflow Test)", False),
]


def _demo_mapping() -> dict:
    return yaml.safe_load(DEMO_YAML.read_text(encoding="utf-8"))


def _run_api(client, body: dict) -> str:
    r = client.post("/simulations/run", json=body)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    done = wait_done(client, sid)
    assert done["status"] == "completed", done.get("failure_reason")
    return sid


def _baseline_request(**extra) -> dict:
    return {
        "scenario_id": "mb_synth",
        "total_rounds": 3,
        "agent_limit": 4,
        "random_seed": 11,
        "run_arm": BASELINE,
        **extra,
    }


def test_scenarios_catalogue_same_as_main():
    with api_client() as client:
        got = client.get("/scenarios").json()
    assert [(x["id"], x["name"], x["rag_enabled"]) for x in got] == MAIN_CATALOGUE
    assert {x["source"] for x in got} == {"builtin"}


# ---------------------------------------------------------------------------
# A1
# ---------------------------------------------------------------------------


def test_A1_run_arm_omitted_equals_simulation(monkeypatch):
    demo = _demo_mapping()
    base_request = {
        "scenario_id": demo["scenario_id"],
        "total_rounds": 4,
        "agent_limit": 5,
        "random_seed": 5,
        "llm_concurrency_cap": 1,
    }
    results = []
    with api_client() as client:
        add_scenario(client, demo)
        for extra in ({}, {"run_arm": "simulation"}):
            fake = install(monkeypatch, Fake())
            request = {**base_request, **extra}
            preflight = client.post("/simulations/preflight", json=request).json()
            sid = _run_api(client, request)
            status = client.get(f"/simulations/{sid}").json()
            zbytes = client.get(f"/simulations/{sid}/export.zip").content
            members = sorted(zipfile.ZipFile(io.BytesIO(zbytes)).namelist())
            path = Path(get_settings().transcript_dir) / f"{sid}.md"
            text = path.read_text(encoding="utf-8").replace(sid, "<sid>").replace(sid[:12], "<sid>")
            text = re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?(\.\d+)?( ?UTC|Z|\+00:00)?", "<ts>", text)
            results.append(
                {
                    "calls": [(c["site"], c["system"], c["user"]) for c in fake.calls],
                    "seq": [
                        (t["round_number"], t["turn_index"], t["agent_id"], t["interaction_type"], t.get("target_agent_id"))
                        for t in status["transcript"]
                    ],
                    "config_keys": sorted(status["config_snapshot"]),
                    "preflight": preflight,
                    "queued_preflight": status["config_snapshot"]["preflight"],
                    "zip": members,
                    "transcript": text,
                }
            )
    omitted, explicit = results
    for key in omitted:
        assert omitted[key] == explicit[key], key
    assert any("likert" in str(c[0]) for c in omitted["calls"])
    assert not any(c[0] == "single_author_round" for c in omitted["calls"])
    assert "run_arm" not in omitted["config_keys"]
    assert "single_author_max_tokens" not in omitted["config_keys"]
    assert "single_author_round_calls.csv" not in omitted["zip"]
    assert "Run arm" not in omitted["transcript"]


# ---------------------------------------------------------------------------
# E. Rater transcript
# ---------------------------------------------------------------------------


def _line(r: int, name: str) -> str:
    return f"In week {r} {name} proposes a short peer observation."


@pytest.mark.asyncio
@pytest.mark.parametrize("windowed", [False, True], ids=["no_windows", "windows_handover"])
async def test_E1_byte_identical_across_arms(monkeypatch, tmp_path, windowed):
    scenario = make_scenario(
        rounds=4, windows={1: (1, 2), 2: (3, 4)} if windowed else None, handover=windowed
    )
    install(monkeypatch, Fake(text_for=_line))
    sdb, ssid = await run_sim(tmp_path, scenario=scenario)
    install(monkeypatch, Fake(text_for=_line))
    bdb, bsid = await run_base(tmp_path, scenario=scenario)
    sim = await render_rater_transcript(sdb, simulation_id=ssid)
    base = await render_rater_transcript(bdb, simulation_id=bsid)
    assert sim.encode() == base.encode()
    assert "## Round 4 — Synthetic bulletin number 4." in sim
    assert "*Active:" in sim and _line(1, "Teacher A") in sim


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["simulation", "baseline"])
async def test_E2_output_has_no_forbidden_content(monkeypatch, tmp_path, arm):
    scenario = make_scenario(rounds=4, windows={2: (3, 4)}, handover=True)
    install(monkeypatch, Fake(text_for=_line))
    runner = run_sim if arm == "simulation" else run_base
    db, sid = await runner(tmp_path, scenario=scenario, seed=987654)
    out = await render_rater_transcript(db, simulation_id=sid)
    assert_rater_payload_clean(out)
    low = out.lower()
    for bad in (
        "<state>", "</state>", "support=", "resistance=", "support_level", "[round ",
        sid.lower(), sid[:12].lower(), "mb_synth", "mb_p0", "fake", "987654", "run arm",
        "single_author", "token", "cost", "handovermark", "started", "model", "tier ",
        "peer_response", "intent", "likert",
    ):
        assert bad not in low, bad
    assert not re.search(r"\d{4}-\d\d-\d\d", out)


@pytest.mark.parametrize(
    "key",
    ["config_snapshot", "economics", "agent_state_snapshots", "random_seed", "simulation_id",
     "seed", "scenario_yaml", "preflight", "run_id", "condition", "condition_label",
     "trial_number", "run_arm", "model_id"],
)
def test_E2_guard_raises_on_forbidden_key(key):
    with pytest.raises(ValueError):
        assert_rater_payload_clean({"outer": [{key: "x"}]})


@pytest.mark.parametrize(
    "token",
    ["config_snapshot", "random_seed", "simulation_id", "single_author", "baseline", "run_arm",
     "model_id", "Claude", "GPT", "Sonnet", "seed", "support=0.5", "resistance=0.2",
     "<state>", "Likert", "Run arm", "Model: x"],
)
def test_E2_guard_raises_on_forbidden_substring(token):
    with pytest.raises(ValueError):
        assert_rater_payload_clean({"body": [f"text {token} text"]})


@pytest.mark.parametrize("hard", ["claude", "sonnet", "gpt", "support=", "resistance=", "simulation_id"])
def test_E2_D7_ids_model_names_floats_cannot_be_allowlisted(hard):
    """D7: ids, model names and floats stay hard-forbidden."""
    with pytest.raises(ValueError):
        assert_rater_payload_clean(f"text {hard} text", substring_allowlist=frozenset({hard}))


@pytest.mark.asyncio
async def test_E2_D7_renderer_accepts_dialogue_word_allowlist(monkeypatch, tmp_path):
    """D7: words that legitimately occur in dialogue go on a fixture-time allowlist."""
    install(monkeypatch, Fake(text_for=lambda r, n: "We need baseline data before changing practice."))
    db, sid = await run_sim(tmp_path, scenario=make_scenario(rounds=1), rounds=1)
    try:
        out = await render_rater_transcript(
            db, simulation_id=sid, substring_allowlist=frozenset({"baseline"})
        )
    except TypeError as e:
        pytest.fail(f"render_rater_transcript exposes no allowlist: {e}")
    assert "baseline data" in out


async def _single_turn_run(tmp_path, raw_response: str) -> tuple[str, str]:
    db = str(tmp_path / "one.sqlite")
    sid = await _new_run(db, "mb_synth", 1, 1)
    await insert_agent_turn(
        db, simulation_id=sid, round_number=1, turn_index=1, agent_id="mb_p0_000",
        agent_role="Teacher", agent_name="Teacher A", interaction_type="broadcast",
        target_scope="all", target_agent_id=None, target_agent_name=None, intent_tag="x",
        raw_prompt="p", raw_response=raw_response, latency_ms=0, group_ids=(),
        effective_provider="lmstudio", effective_model="fake", effective_profile_id=None,
        fidelity_tier=1, input_tokens=None, output_tokens=None,
        state_update_source="keyword_fallback",
    )
    return db, sid


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        'I agree with the plan.\n{"support_level": 0.8, "resistance_level": 0.1}',
        'I agree with the plan.\n<state>\n{"support_level": 0.8, "resistance_level": 0.1}',
    ],
    ids=["untagged_state_json", "unclosed_state_tag"],
)
async def test_E2_malformed_state_floats_stripped_from_packet(tmp_path, raw):
    """§5 / §10.1: no float-state exhibits, also for turns the parser accepted as malformed (D4)."""
    db, sid = await _single_turn_run(tmp_path, raw)
    try:
        out = await render_rater_transcript(db, simulation_id=sid)
    except ValueError as e:
        pytest.fail(f"packet cannot be rendered for a D4-accepted turn: {e}")
    assert "I agree with the plan." in out
    assert "support_level" not in out and "0.8" not in out, out


def test_E2_rater_endpoint_both_arms(monkeypatch):
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=3))
        bodies = []
        for arm in ("simulation", BASELINE):
            install(monkeypatch, Fake(text_for=_line))
            sid = _run_api(client, _baseline_request(run_arm=arm, llm_concurrency_cap=1))
            r = client.get(f"/simulations/{sid}/rater-transcript")
            assert r.status_code == 200, r.text
            assert r.headers["content-type"].startswith("text/markdown")
            assert sid not in r.text + str(r.headers.get("content-disposition", ""))
            bodies.append(r.content)
        assert bodies[0] == bodies[1]
        assert client.get("/simulations/nope/rater-transcript").status_code == 404


def test_E3_run_arm_in_config_and_export_only(monkeypatch):
    install(monkeypatch, Fake(text_for=_line))
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=3))
        sid = _run_api(client, _baseline_request())
        status = client.get(f"/simulations/{sid}").json()
        cfg = status["config_snapshot"]
        assert cfg["run_arm"] == BASELINE
        assert cfg["single_author_max_tokens"] == 16384
        assert cfg["context_union_rule"] == "collective_v1"
        assert cfg["single_author_prompt_version"]
        assert cfg["scope_tags"] is True and cfg["same_round_instruction"] is True
        export = client.get(f"/simulations/{sid}/export.json").json()
        assert export["run"]["run_arm"] == BASELINE
        turns = json.dumps(export["transcript"])
        rater = client.get(f"/simulations/{sid}/rater-transcript").text
        for text in (turns, rater):
            assert "run_arm" not in text and BASELINE not in text
        md = (Path(get_settings().transcript_dir) / f"{sid}.md").read_text(encoding="utf-8")
        assert "**Run arm:** single_author_baseline" in md
        report = client.get(f"/simulations/{sid}/memory-context-report")
        assert report.status_code == 200 and "__single_author__" in json.dumps(export["memory_context_log"])
        assert client.get(f"/simulations/{sid}/sampling-report").status_code == 200


# ---------------------------------------------------------------------------
# F1. Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {"importance_scoring_enabled": True},
        {"weighted_retrieval_enabled": True},
        {"reflection_enabled": True},
        {"rag_enabled": True},
        {"likert_self_report_enabled": True},
        {"remainder_config": {"remainder_count": 1}},
        {"convergence_threshold": 0.01},
        {"llm_provider": "hybrid"},
        {"roster_csv": "slot,fidelity_tier\n2,3"},
    ],
    ids=["importance", "weighted", "reflection", "rag", "likert", "remainder", "convergence", "hybrid", "tier3"],
)
def test_F1_violations_return_422(monkeypatch, extra):
    fake = install(monkeypatch, Fake())
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=3, likert=bool(extra.get("likert_self_report_enabled"))))
        r = client.post("/simulations/run", json=_baseline_request(**extra))
        assert r.status_code == 422, f"{r.status_code}: {r.text[:300]}"
        assert r.json()["detail"]
        assert client.get("/simulations").json() == []
    assert fake.calls == []


def test_F1_unknown_run_arm_422():
    with api_client() as client:
        r = client.post("/simulations/run", json={**_baseline_request(), "run_arm": "other"})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# F2. Preflight
# ---------------------------------------------------------------------------


def _preflight(client, **extra) -> dict:
    r = client.post("/simulations/preflight", json=_baseline_request(**extra))
    assert r.status_code == 200, r.text
    return r.json()


def test_F2_llm_turns_and_speaking_turns_with_windows():
    windows = {1: (1, 1), 2: (3, 4)}  # active per round: 3, 2, 3, 3
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=4, windows=windows))
        pf = _preflight(client, total_rounds=4)["preflight"]
    assert pf["llm_turns"] == 4
    assert pf["total_speaking_turns"] == 11


def test_F2_speaking_turns_under_sample_k():
    with api_client() as client:
        add_scenario(client, make_mapping(n_agents=5, rounds=4, windows={4: (2, 4)}))
        pf = _preflight(
            client, total_rounds=4, agent_limit=5,
            simulation_mode="sample_k_per_round", speakers_per_round=2,
        )["preflight"]
    assert pf["llm_turns"] == 4
    assert pf["total_speaking_turns"] == 8


def test_F2_queued_config_snapshot_preflight_matches_windows(monkeypatch):
    """§9.1: config_snapshot.preflight is written for baseline runs with the same arm-aware counts."""
    install(monkeypatch, Fake())
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=4, windows={1: (1, 1), 2: (3, 4)}))
        sid = _run_api(client, _baseline_request(total_rounds=4))
        pf = client.get(f"/simulations/{sid}").json()["config_snapshot"]["preflight"]
        turns = client.get(f"/simulations/{sid}").json()["transcript"]
    assert len(turns) == 11
    assert pf["llm_turns"] == 4
    assert pf["total_speaking_turns"] == 11


def test_F2_active_window_adjusted_counts_one_call_per_round():
    with api_client() as client:
        add_scenario(client, make_mapping(rounds=4, windows={1: (1, 1), 2: (3, 4)}))
        pf = _preflight(client, total_rounds=4)["preflight"]
    adjusted = pf.get("active_window_adjusted")
    if adjusted:
        assert adjusted["llm_turns"] == 4, adjusted


def test_F2_output_truncation_warning():
    with api_client() as client:
        add_scenario(client, make_mapping(n_agents=9, rounds=2))
        low = _preflight(client, total_rounds=2, agent_limit=9, single_author_max_tokens=256)
        high = _preflight(client, total_rounds=2, agent_limit=9)
    assert any("single_author_max_tokens" in w for w in low["warnings"]), low["warnings"]
    assert not any("single_author_max_tokens" in w for w in high["warnings"])


def _estimate(**kw):
    settings = get_settings()
    base = dict(
        total_rounds=20,
        agent_count=19,
        simulation_mode="full_round_robin",
        speakers_per_round=19,
        fidelity_tiers=[1] * 19,
        llm_provider="anthropic",
        profile_resolution=resolve_run_profiles(
            model_profile_id="anthropic_sonnet_5_5", llm_provider="anthropic", settings=settings
        ),
        llm_max_tokens=1024,
        round_summary_enabled=True,
        peer_context_max_chars=1200,
        working_memory_last_k=2,
        run_arm=BASELINE,
        single_author_max_tokens=16384,
    )
    base.update(kw)
    return estimate_run_preflight(**base)


def test_F2_input_warning_is_per_call_not_per_run():
    """§9.1: warn when the PER-CALL estimated input exceeds 75% of the context window."""
    est = _estimate()
    per_call = est.estimated_input_tokens / est.llm_turns
    assert per_call < 0.75 * est.context_window
    assert not any("input may exceed" in w for w in est.warnings), (per_call, est.warnings)


def test_F2_input_estimate_uses_peer_limit():
    """§9.1: the input formula uses peer_limit chars, not a constant."""
    small = _estimate(peer_context_max_chars=1200)
    wide = _estimate(peer_context_max_chars=2400)
    assert wide.estimated_input_tokens > small.estimated_input_tokens


def test_F2_cost_consistent_with_token_estimates():
    """§9.2/§9.3: estimated_cost_usd must price the estimated input and output tokens."""
    est = _estimate()
    expected = estimate_cost_usd(
        input_tokens=est.estimated_input_tokens,
        output_tokens=est.estimated_output_tokens,
        provider_key="anthropic_sonnet_5_5",
    )
    assert est.estimated_cost_usd == pytest.approx(expected, rel=0.01), (
        est.estimated_cost_usd,
        expected,
    )


# ---------------------------------------------------------------------------
# F3. Wire payloads
# ---------------------------------------------------------------------------


def _wire(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    async def handle(self, request):
        payload = json.loads(request.content)
        sent.append(payload)
        text = author_reply(payload["messages"][-1]["content"])
        if str(request.url).endswith("/messages"):
            body = {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
        else:
            body = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,model",
    [("anthropic", "claude-sonnet-5-5"), ("anthropic", "claude-haiku-4-5"), ("lmstudio", "unused")],
    ids=["sonnet55", "haiku", "openai_compatible"],
)
async def test_F3_payload_and_request_log(monkeypatch, tmp_path, provider, model):
    sent = _wire(monkeypatch)
    log = tmp_path / "req.jsonl"
    db, sid = await run_base(
        tmp_path,
        scenario=make_scenario(rounds=1),
        rounds=1,
        llm_provider=provider,
        anthropic_api_key="test-not-a-real-key" if provider == "anthropic" else "",
        anthropic_model=model,
        lmstudio_base_url="http://unused.invalid/v1",
        llm_request_log_path=str(log),
        single_author_max_tokens=4096,
    )
    assert (await run_row(db, sid))["status"] == "completed"
    assert len(sent) == 1
    logged = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert [x["call_site"] for x in logged] == ["single_author_round"]
    if model == "claude-sonnet-5-5":
        assert sent[0]["thinking"] == {"type": "between_tools"}
        assert sent[0]["output_config"] == {"effort": "medium"}
        assert sent[0]["max_tokens"] >= 16384
        assert logged[0]["thinking"] == {"type": "between_tools"}
        assert logged[0]["effort"] == "medium" and logged[0]["max_tokens"] >= 16384
        assert "temperature" not in sent[0]
    else:
        assert "thinking" not in sent[0] and "output_config" not in sent[0]
        assert logged[0]["thinking"] is None and logged[0]["effort"] is None
        assert sent[0]["max_tokens"] == 4096
    if provider == "lmstudio":
        assert sent[0]["temperature"] == 0.0


# ---------------------------------------------------------------------------
# F4. Export
# ---------------------------------------------------------------------------


async def _retried_run(monkeypatch, tmp_path):
    def author(r, attempt, user):
        if r == 2 and attempt == 1:
            return LLMCompletion(
                text=author_reply(user), input_tokens=1000, output_tokens=500, stop_reason="max_tokens"
            )
        return None

    install(monkeypatch, Fake(author=author))
    db, sid = await run_base(tmp_path, scenario=make_scenario(rounds=3), rounds=3)
    return db, sid, await get_simulation_export_bundle(db, simulation_id=sid)


@pytest.mark.asyncio
async def test_F4_version_rows_and_csv(monkeypatch, tmp_path):
    _db, _sid, bundle = await _retried_run(monkeypatch, tmp_path)
    assert EXPORT_VERSION == "15"
    calls = bundle["single_author_round_calls"]
    assert [(c["round_number"], c["attempt"]) for c in calls] == [(1, 1), (2, 1), (2, 2), (3, 1)]
    for c in calls:
        assert c["prompt_text"] and len(c["prompt_sha256"]) == 64 and c["response_text"]
    assert [c["parse_ok"] for c in calls] == [True, True, True, True]
    with zipfile.ZipFile(io.BytesIO(build_export_zip(bundle))) as zf:
        data = zf.read("single_author_round_calls.csv").decode("utf-8")
    assert "prompt_sha256" in data.splitlines()[0]


@pytest.mark.asyncio
async def test_F4_export_economics_equals_round_call_sum(monkeypatch, tmp_path):
    _db, _sid, bundle = await _retried_run(monkeypatch, tmp_path)
    calls = bundle["single_author_round_calls"]
    table = (sum(c["input_tokens"] for c in calls), sum(c["output_tokens"] for c in calls))
    assert table == (1300, 620)
    econ = bundle["run"]["economics"]
    assert (econ["total_input_tokens"], econ["total_output_tokens"]) == table, econ


@pytest.mark.asyncio
async def test_F4_export_cost_prices_the_round_call_table_once(monkeypatch, tmp_path):
    """§8.3: run.economics comes from the round-call table; no attempt is priced twice or dropped."""
    install(monkeypatch, Fake())
    db, sid = await run_base(
        tmp_path,
        scenario=make_scenario(rounds=3),
        rounds=3,
        llm_provider="anthropic",
        anthropic_api_key="test-not-a-real-key",
        anthropic_model="claude-sonnet-5-5",
    )
    bundle = await get_simulation_export_bundle(db, simulation_id=sid)
    calls = bundle["single_author_round_calls"]
    expected = estimate_cost_usd(
        input_tokens=sum(c["input_tokens"] for c in calls),
        output_tokens=sum(c["output_tokens"] for c in calls),
        provider_key="anthropic_sonnet_5_5",
    )
    got = bundle["run"]["economics"]["estimated_cost_usd"]
    assert got == pytest.approx(expected, rel=0.01), (got, expected, bundle["run"]["economics"])


@pytest.mark.asyncio
async def test_F4_status_endpoint_economics_equals_round_call_sum(monkeypatch, tmp_path):
    """§8.3: the run's economics totals sum the round-call table (all attempts)."""
    from senna_backend.db.repo import get_simulation_economics_summary

    db, sid, _bundle = await _retried_run(monkeypatch, tmp_path)
    econ = await get_simulation_economics_summary(db, simulation_id=sid)
    assert (econ["total_input_tokens"], econ["total_output_tokens"]) == (1300, 620), econ


def test_F4_capabilities_and_experiment_run_arm(monkeypatch):
    fake = install(monkeypatch, Fake())
    with api_client() as client:
        assert client.get("/capabilities").json()["export_version"] == "15"
        add_scenario(client, make_mapping(rounds=2))
        r = client.post(
            "/experiments",
            json={
                "name": "mb batch",
                "scenario_id": "mb_synth",
                "random_seed": 3,
                "total_rounds": 2,
                "agent_limit": 4,
                "run_arm": BASELINE,
                "runs": [{"sampling_strategy": "full_census"}],
            },
        )
        assert r.status_code == 200, r.text
        sid = r.json()["simulation_ids"][0]
        assert wait_done(client, sid)["config_snapshot"]["run_arm"] == BASELINE
    assert [c["site"] for c in fake.calls] == ["single_author_round"] * 2


# ---------------------------------------------------------------------------
# F5. CLI
# ---------------------------------------------------------------------------


def _cli():
    path = REPO_ROOT / "scripts" / "run_single_author_baseline.py"
    spec = importlib.util.spec_from_file_location("mb_cli_under_test", path)
    module = importlib.util.module_from_spec(spec)
    saved = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved
    return module


def _main(monkeypatch, *argv: str) -> int:
    module = _cli()
    monkeypatch.setattr(sys, "argv", ["run_single_author_baseline.py", *argv])
    with pytest.raises(SystemExit) as exit_info:
        module.main()
    return int(exit_info.value.code or 0)


def _block_sockets(monkeypatch) -> list:
    attempts: list = []
    real = socket.socket.connect

    def connect(self, address):
        # asyncio on Windows builds its self-pipe over loopback; allow only that.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1") and address[1] != 1234:
            return real(self, address)
        attempts.append(address)
        raise AssertionError(f"network call attempted: {address}")

    monkeypatch.setattr(socket.socket, "connect", connect)
    return attempts


@pytest.mark.parametrize(
    "argv",
    [
        ("--dry-run",),
        ("--dry-run", "--scenario", "sq_reading_culture", "--agents", "9", "--rounds", "3"),
    ],
    ids=["default_scenario", "builtin_scenario"],
)
def test_F5_dry_run_no_network_prints_preflight_and_prompt(monkeypatch, capsys, argv):
    fake = install(monkeypatch, Fake())
    attempts = _block_sockets(monkeypatch)
    try:
        code = _main(monkeypatch, *argv)
    except Exception as e:  # report the crash as the finding
        pytest.fail(f"dry-run crashed: {type(e).__name__}: {e}")
    out = capsys.readouterr().out
    assert code == 0
    assert "estimated_input_tokens" in out and "llm_turns" in out
    assert "[USER]" in out and "Round: 1" in out
    assert attempts == [] and fake.calls == []


def test_F5_cli_local_run_actually_completes(monkeypatch, capsys):
    """§8.2: the CLI runs the baseline; the process must not exit with the run unfinished."""
    install(monkeypatch, Fake())
    code = _main(monkeypatch, "--scenario", "sq_reading_culture", "--agents", "3", "--rounds", "3")
    assert code == 0
    sid = re.search(r"queued simulation_id=(\S+)", capsys.readouterr().out).group(1)
    import sqlite3

    con = sqlite3.connect(get_settings().sqlite_path)
    status, current = con.execute(
        "SELECT status, current_round FROM simulation_runs WHERE id=?", (sid,)
    ).fetchone()
    con.close()
    assert (status, current) == ("completed", 3)


@pytest.mark.parametrize("profile", ["anthropic_sonnet_5_5", "openai_default"])
def test_F5_cli_refuses_paid_provider_without_yes_spend(monkeypatch, profile):
    fake = install(monkeypatch, Fake())
    try:
        code = _main(
            monkeypatch, "--scenario", "sq_reading_culture", "--model-profile-id", profile
        )
    except Exception as e:
        pytest.fail(f"CLI crashed instead of refusing: {type(e).__name__}: {e}")
    assert code != 0
    assert fake.calls == []
