"""M5 spec §10 H1–H10 and P1–P2: per-call meter and hard stop.

The REAL ``llm_complete`` runs (and so the meter); only the httpx transport is faked
(``test_m5_support.FakeHTTP``), so every wire payload is captured. Runs are queued through
``POST /experiments`` (one labelled child) because ``POST /simulations/run`` cannot start a
run while the ledger is initialised (see X1 / A2 findings). Synthetic data only; no network.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from senna_backend.llm.router import llm_complete
from senna_backend.simulation.economics import (
    estimate_cost_usd,
    price_map_date_for_key,
    resolve_billing_provider_key,
)
from senna_backend.spend.errors import SpendGuardHalt, SpendGuardRefused
from senna_backend.spend.ledger import SpendLedger
from senna_backend.spend.meter import RunSpendMeter, reset_run_spend_meter, set_run_spend_meter
from test_m5_support import (  # noqa: F401
    LABEL,
    SENTINEL_KEY,
    FakeHTTP,
    add_synth_scenario,
    api_client,
    cli_ok,
    db_rows,
    events,
    gate,
    install_http,
    ledger_path,
    m5_env,
    paid_env,
    paid_experiment_run,
    run_body,
    scan_db_text,
    setup_ledger,
    status_json,
    worst_case_usage,
)

AGENT_SITES = {"agent_turn", "likert_round_end", "importance_per_turn", "importance_per_round_batch", "reflection", "single_author_round"}
HALT_NEEDLES = ("SpendGuardHalt", "spend_guard_halt")


def _sim_actuals(sid: str) -> list[dict]:
    return [e for e in events("actual") if e["simulation_id"] == sid]


def _export(c, sid: str) -> dict:
    return c.get(f"/simulations/{sid}/export.json").json()


# ---------------------------------------------------------------------------
# H1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("arm", ["simulation", "single_author_baseline"])
def test_H1_each_paid_call_appends_one_actual_event(m5_env, monkeypatch, arm):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: (50, 20)))
    # 6 rounds so the baseline arm's reserve admits its 16,384-token worst case (see H4_baseline test)
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm=arm, total_rounds=6)
    assert run["status"] == "completed", run.get("failure_reason")
    acts = _sim_actuals(run["id"])
    assert len(fake.calls) > 0 and len(acts) == len(fake.calls)
    for e in acts:
        assert (e["input_tokens"], e["output_tokens"]) == (50, 20)
        assert e["model_id"] == "claude-sonnet-5-5"
        assert e["pricing_key"] == "anthropic_sonnet_5_5"
        assert e["provider"] == "anthropic"
        assert e["call_site"] in AGENT_SITES
        assert e["study_label"] == LABEL
        assert e["price_map_date"] == "2026-11-12"
        assert e["usd_micro"] == 50 * 2 + 20 * 10  # US$2 / US$10 per million
        assert e["fx_used"] == 1.28
    if arm == "single_author_baseline":
        assert {e["call_site"] for e in acts} == {"single_author_round"}


# ---------------------------------------------------------------------------
# H2
# ---------------------------------------------------------------------------


def _odd_usage(p: dict) -> tuple[int, int]:
    n = len(json.dumps(p.get("messages", [])))
    return (1000 + n % 977, 100 + n % 311)


@pytest.mark.parametrize("arm", ["simulation", "single_author_baseline"])
def test_H2_ledger_actual_equals_economics_estimate(m5_env, monkeypatch, arm):
    paid_env(monkeypatch)
    setup_ledger()
    attempts: dict[str, int] = {}

    def reply(payload, user):
        # single-author: force one malformed first attempt in round 2 -> a retry that also bills
        if arm == "single_author_baseline" and "Round: 2" in user:
            attempts["r2"] = attempts.get("r2", 0) + 1
            if attempts["r2"] == 1:
                return "no slot blocks at all"
        return None

    install_http(monkeypatch, FakeHTTP(usage=_odd_usage, reply=reply))
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm=arm, total_rounds=6)
        econ = _export(c, run["id"])["run"]["economics"]
    assert run["status"] == "completed", run.get("failure_reason")
    if arm == "single_author_baseline":
        assert attempts.get("r2") == 2
    ledger_usd = sum(e["usd_micro"] for e in _sim_actuals(run["id"])) / 1e6
    assert ledger_usd > 0
    assert ledger_usd == pytest.approx(float(econ["estimated_cost_usd"]), rel=1e-9)
    spend = run["config_snapshot"]["spend"]
    assert spend["ledger_minus_economics_usd"] == pytest.approx(0.0, abs=1e-9)


# ---------------------------------------------------------------------------
# H3
# ---------------------------------------------------------------------------


def test_H3_missing_usage_charged_worst_case_and_flagged(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: None))
    with api_client() as c:
        add_synth_scenario(c)
        run = paid_experiment_run(c, agent_limit=2, total_rounds=1)
    acts = _sim_actuals(run["id"])
    assert acts and len(acts) == len(fake.calls)
    for e, call in zip(acts, fake.calls):
        assert e["flags"] == "usage_missing"
        assert e["input_tokens"] is None and e["output_tokens"] is None
        wire = int(call["payload"]["max_tokens"])
        assert e["usd_micro"] >= wire * 10  # output portion of worst case at US$10/M
    assert run["config_snapshot"]["spend"]["usage_missing_calls"] == len(acts)


# ---------------------------------------------------------------------------
# H4 / H6
# ---------------------------------------------------------------------------


def _halting_run(c, monkeypatch, **extra):
    fake = install_http(monkeypatch, FakeHTTP(usage=worst_case_usage))
    add_synth_scenario(c, rounds=6)
    run = paid_experiment_run(c, total_rounds=6, **extra)
    n_calls = len(fake.calls)
    time.sleep(0.5)
    assert len(fake.calls) == n_calls, "HTTP calls continued after the run ended"
    return run, fake


def test_H4_hard_stop_halts_run_and_no_call_after_halt(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    with api_client() as c:
        run, fake = _halting_run(c, monkeypatch, llm_concurrency_cap=1)
    spend = run["config_snapshot"]["spend"]
    acts = _sim_actuals(run["id"])
    assert len(acts) == len(fake.calls), "an HTTP call went out without an actual event"
    assert sum(e["usd_micro"] for e in acts) <= round(spend["hard_stop_usd"] * 1e6)
    assert run["status"] == "failed", run["status"]
    assert (run.get("failure_reason") or "").startswith("spend_guard_halt:"), run.get("failure_reason")


@pytest.mark.parametrize("rounds,agents", [(2, 3), (15, 9)])
def test_H4_baseline_reserve_admits_its_own_first_call(m5_env, monkeypatch, rounds, agents):
    """A gated-and-allowed labelled baseline run must be able to make at least round 1.

    §7.2 worst case uses the wire max_tokens (16,384 for single_author_round); §6 reserves
    preflight x (1 + margin). If one call's worst case exceeds the whole reserve the run halts
    before any call, so a paid baseline run can never complete.
    """
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: (50, 20)))
    with api_client() as c:
        add_synth_scenario(c, n_agents=agents, rounds=rounds)
        run = paid_experiment_run(c, run_arm="single_author_baseline", total_rounds=rounds, agent_limit=agents)
    assert len(fake.calls) >= 1, run.get("failure_reason")
    assert run["status"] == "completed", run.get("failure_reason")


def test_H6_after_halt_rows_kept_snapshot_flagged_reserve_released(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    with api_client() as c:
        run, fake = _halting_run(c, monkeypatch, llm_concurrency_cap=1)
    sid = run["id"]
    assert run["config_snapshot"]["spend"]["hard_stopped"] is True
    turns = db_rows("SELECT round_number FROM agent_turns WHERE simulation_id = ?", sid)
    assert any(t["round_number"] == 1 for t in turns), "round-1 rows were not retained"
    assert [e["kind"] for e in events() if e["simulation_id"] == sid and e["kind"] == "release"] == ["release"]
    st = status_json()
    assert st["open_usd"] == 0.0
    assert st["spent_usd_micro"] == sum(e["usd_micro"] for e in _sim_actuals(sid)) > 0


# ---------------------------------------------------------------------------
# H5
# ---------------------------------------------------------------------------


_H5_CHEAP = (10, 10)  # 10*2 + 10*10 = 120 micro-USD per call at Sonnet 5.5 prices
_H5_HEADROOM_MICRO = 1_000  # left under the hard stop; smaller than any call's worst case

# Persisted results per halt site, one per completed LLM call when nothing is swallowed.
_H5_RESULT_SQL = {
    "importance_per_turn": "SELECT COUNT(*) AS n FROM agent_turns WHERE simulation_id = ? AND importance_score IS NOT NULL",
    "reflection": "SELECT COUNT(*) AS n FROM agent_reflections WHERE simulation_id = ?",
    "likert_round_end": (
        "SELECT COUNT(*) AS n FROM (SELECT DISTINCT round_number, agent_id FROM agent_round_likert "
        "WHERE simulation_id = ?)"
    ),
}


def _h5_results_match_calls(sid: str, site: str) -> tuple[int, int]:
    """(persisted results at ``site``, completed ``site`` calls). A swallowed halt writes a
    fallback result (empty importance / reflection, ``[LLM error]`` Likert) with no call."""
    rows = db_rows(_H5_RESULT_SQL[site], sid)[0]["n"]
    calls = sum(1 for e in _sim_actuals(sid) if e["call_site"] == site)
    return rows, calls


@pytest.mark.parametrize("halt_site", ["importance_per_turn", "reflection", "likert_round_end"])
def test_H5_halt_never_swallowed_simulation_arm_with_likert_importance_reflection(m5_env, monkeypatch, halt_site):
    """A hard-stop halt raised at an importance / reflection / Likert call must end the run.

    Under D3a (hard stop = max(2 x estimate, estimate + one worst-case call)) the preflight
    estimate for this config covers even worst-case usage on every call, so a plain
    worst-case run never crosses the hard stop. The scenario therefore steers the crossing:
    pass 1 (cheap usage) records the deterministic call-site order (``llm_concurrency_cap=1``)
    and the hard stop; pass 2 replays the same config and makes the call just before the
    second ``halt_site`` call report enough input tokens to leave only 1,000 micro-USD under
    the hard stop, so the meter's pre-call check halts exactly at ``halt_site``.
    """
    paid_env(monkeypatch)
    monkeypatch.setenv("IMPORTANCE_SCORING_ENABLED", "true")
    monkeypatch.setenv("REFLECTION_ENABLED", "true")
    monkeypatch.setenv("REFLECTION_TRIGGER_THRESHOLD", "1")
    setup_ledger()

    # Pass 1: calibrate (completes; nothing near the hard stop).
    install_http(monkeypatch, FakeHTTP(usage=lambda p: _H5_CHEAP))
    with api_client() as c:
        add_synth_scenario(c, rounds=6, likert=True)
        cal = paid_experiment_run(c, total_rounds=6, llm_concurrency_cap=1)
    assert cal["status"] == "completed", cal.get("failure_reason")
    order = [e["call_site"] for e in _sim_actuals(cal["id"])]
    cal_rows, cal_calls = _h5_results_match_calls(cal["id"], halt_site)
    assert cal_rows == cal_calls > 0, ("one persisted result per call premise", halt_site, cal_rows, cal_calls)
    hard_stop_micro = round(cal["config_snapshot"]["spend"]["hard_stop_usd"] * 1e6)
    target_positions = [i for i, s in enumerate(order) if s == halt_site]
    assert len(target_positions) >= 2, (halt_site, order)
    halt_index = target_positions[1]
    trigger_index = halt_index - 1
    assert trigger_index >= 0

    # Pass 2: same config; call ``trigger_index`` lifts spend to hard_stop - headroom.
    state = {"n": 0, "spent": 0}

    def steer(_payload):
        i = state["n"]
        state["n"] += 1
        if i == trigger_index:
            inp = max(1, (hard_stop_micro - state["spent"] - _H5_HEADROOM_MICRO) // 2)
            state["spent"] += inp * 2
            return (inp, 0)
        state["spent"] += _H5_CHEAP[0] * 2 + _H5_CHEAP[1] * 10
        return _H5_CHEAP

    fake = install_http(monkeypatch, FakeHTTP(usage=steer))
    with api_client() as c:
        run = paid_experiment_run(c, total_rounds=6, llm_concurrency_cap=1)
    sid = run["id"]
    acts = _sim_actuals(sid)
    spend = run["config_snapshot"]["spend"]
    assert round(spend["hard_stop_usd"] * 1e6) == hard_stop_micro, "pass 2 config differs from calibration"
    # Same deterministic order up to the trigger, and nothing reached the wire after it.
    assert [e["call_site"] for e in acts] == order[: trigger_index + 1], "call order diverged from calibration"
    assert len(fake.calls) == trigger_index + 1, (
        f"HTTP calls after the halt at {halt_site}: {len(fake.calls)} > {trigger_index + 1}"
    )
    assert sum(e["usd_micro"] for e in acts) <= hard_stop_micro
    assert spend["hard_stopped"] is True
    rows, calls = _h5_results_match_calls(sid, halt_site)
    assert rows == calls, (
        f"halt at {halt_site} was swallowed: {rows} persisted results for {calls} completed calls"
    )
    hits = scan_db_text(HALT_NEEDLES + ("[LLM error]",), skip_tables=("simulation_runs",))
    assert hits == [], f"halt text persisted as content rows: {hits}"
    assert run["status"] == "failed" and (run.get("failure_reason") or "").startswith("spend_guard_halt:"), (
        halt_site,
        run["status"],
        run.get("failure_reason"),
    )


def test_H5_single_author_no_retry_after_halt(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=worst_case_usage))
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm="single_author_baseline", total_rounds=6)
    sid = run["id"]
    payloads = [json.dumps(x["payload"], sort_keys=True) for x in fake.calls]
    assert len(payloads) == len(set(payloads)), "a single-author attempt was retried"
    calls = db_rows("SELECT round_number, attempt FROM single_author_round_calls WHERE simulation_id = ?", sid)
    assert all(c["attempt"] == 1 for c in calls), calls
    assert scan_db_text(HALT_NEEDLES, skip_tables=("simulation_runs",)) == []
    assert run["status"] == "failed"
    assert (run.get("failure_reason") or "").startswith("spend_guard_halt:"), run.get("failure_reason")
    assert len(fake.calls) >= 1, "baseline arm could not make even its first call within its own reserve"


# ---------------------------------------------------------------------------
# H7
# ---------------------------------------------------------------------------


def test_H7_concurrency_cap_4_no_race_overshoot(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=worst_case_usage, delay=0.05))
    with api_client() as c:
        add_synth_scenario(c, n_agents=8, rounds=6)
        run = paid_experiment_run(c, agent_limit=8, total_rounds=6, llm_concurrency_cap=4)
    spend = run["config_snapshot"]["spend"]
    acts = _sim_actuals(run["id"])
    assert len(acts) == len(fake.calls)
    assert sum(e["usd_micro"] for e in acts) <= round(spend["hard_stop_usd"] * 1e6)
    starts = sorted(x["t"] for x in fake.calls)
    assert any(b - a < 0.04 for a, b in zip(starts, starts[1:])), "calls never overlapped; concurrency not exercised"


# ---------------------------------------------------------------------------
# H8
# ---------------------------------------------------------------------------

_FINAL_KEYS = ("actual_usd", "actual_sgd", "fx_sgd_per_usd", "ledger_minus_economics_usd")


def test_H8_normal_completion_releases_and_merges_spend(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        run = paid_experiment_run(c)
    assert run["status"] == "completed"
    sid = run["id"]
    spend = run["config_snapshot"]["spend"]
    for k in _FINAL_KEYS:
        assert k in spend, k
    assert spend["actual_sgd"] == pytest.approx(spend["actual_usd"] * 1.28, abs=1e-6)
    assert spend["hard_stopped"] is False
    assert [e for e in events("release") if e["simulation_id"] == sid]
    assert status_json()["open_usd"] == 0.0


def test_H8_ordinary_failure_releases_and_merges_spend(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch, FakeHTTP(reply=lambda p, u: "not a slot block" if "Actor slot" in u else None))
    with api_client() as c:
        add_synth_scenario(c, rounds=6)
        run = paid_experiment_run(c, run_arm="single_author_baseline", total_rounds=6)
    assert run["status"] == "failed"
    assert not (run.get("failure_reason") or "").startswith("spend_guard_halt")
    spend = run["config_snapshot"]["spend"]
    for k in _FINAL_KEYS:
        assert k in spend, k
    assert spend["hard_stopped"] is False
    assert [e for e in events("release") if e["simulation_id"] == run["id"]]
    assert status_json()["open_usd"] == 0.0


# ---------------------------------------------------------------------------
# H9
# ---------------------------------------------------------------------------


def test_H9_crash_left_open_reservation_counts_until_reconcile(m5_env):
    setup_ledger()
    ok, codes, _ = gate(estimate=3.1426)  # reserve written; the "run" then dies without finalising
    assert ok, codes
    sid = events("reserve")[0]["simulation_id"]
    with api_client() as c:
        st = c.get("/spend/status").json()
        assert st["open_usd"] == pytest.approx(6.2852, abs=1e-6)
        assert st["remaining_usd"] == pytest.approx(1093.75 - 6.2852, abs=1e-6)
        cli_ok("reconcile-open", "--simulation-id", sid, "--reason", "process crashed")
        st = c.get("/spend/status").json()
    assert st["open_usd"] == 0.0
    assert st["remaining_usd"] == pytest.approx(1093.75, abs=1e-6)


# ---------------------------------------------------------------------------
# H10 / P1 / P2 (router level, real llm_complete)
# ---------------------------------------------------------------------------


def _anthropic_call(**kw):
    base = dict(
        provider="anthropic",
        messages=[{"role": "system", "content": "Synthetic system."}, {"role": "user", "content": "Synthetic user."}],
        temperature=0.0,
        max_tokens=256,
        lmstudio_base_url="http://unused.invalid/v1",
        lmstudio_model="unused",
        anthropic_api_key=SENTINEL_KEY,
        anthropic_model="claude-sonnet-5-5",
        llm_call_site="analyze",
    )
    base.update(kw)
    return asyncio.run(llm_complete(**base))


def _openai_call(**kw):
    return _anthropic_call(
        provider="lmstudio",
        lmstudio_base_url="https://api.openai.invalid/v1",
        lmstudio_model="gpt-4o-mini",
        anthropic_api_key="",
        openai_compatible_api_key=SENTINEL_KEY,
        **kw,
    )


@pytest.mark.parametrize("ledger", ["initialised", "absent"])
def test_H10_adhoc_paid_call_refused_without_meter(m5_env, monkeypatch, ledger):
    if ledger == "initialised":
        setup_ledger()
    fake = install_http(monkeypatch)
    with pytest.raises(SpendGuardRefused) as ei:
        _anthropic_call()
    assert [r.code for r in ei.value.reasons] == ["adhoc_paid_call_refused"]
    assert fake.calls == []


def test_H10_adhoc_label_meters_the_call(m5_env, monkeypatch):
    setup_ledger(labels=(LABEL, "adhoc-tools"))
    monkeypatch.setenv("SENNA_SPEND_ADHOC_LABEL", "adhoc-tools")
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: (40, 10)))
    _anthropic_call()
    assert len(fake.calls) == 1
    acts = events("actual")
    assert len(acts) == 1, "ad-hoc paid call under SENNA_SPEND_ADHOC_LABEL was not metered"
    assert acts[0]["study_label"] == "adhoc-tools" and acts[0]["usd_micro"] == 40 * 2 + 10 * 10


def test_H10_adhoc_label_must_be_registered(m5_env, monkeypatch):
    setup_ledger()
    monkeypatch.setenv("SENNA_SPEND_ADHOC_LABEL", "not-registered")
    fake = install_http(monkeypatch)
    with pytest.raises(SpendGuardRefused):
        _anthropic_call()
    assert fake.calls == []


class _Meter:
    def __init__(self, hard_stop_usd: float = 100.0):
        self.meter = RunSpendMeter(
            ledger=SpendLedger(ledger_path()),
            simulation_id="sim-direct",
            study_label=LABEL,
            experiment_id=None,
            run_arm="simulation",
            hard_stop_usd_micro=int(hard_stop_usd * 1e6),
            fx_sgd_per_usd=1.28,
        )

    def __enter__(self):
        self.token = set_run_spend_meter(self.meter)
        return self.meter

    def __exit__(self, *exc):
        reset_run_spend_meter(self.token)


def test_P1_openai_compatible_call_with_key_is_paid(m5_env, monkeypatch):
    setup_ledger()
    fake = install_http(monkeypatch, FakeHTTP(usage=lambda p: (30, 10)))
    with pytest.raises(SpendGuardRefused):
        _openai_call()  # paid, no meter -> refused even though provider == "lmstudio"
    assert fake.calls == []
    with _Meter():
        _openai_call()
    acts = events("actual")
    assert len(fake.calls) == 1 and len(acts) == 1
    assert acts[0]["pricing_key"] != "lmstudio" and acts[0]["usd_micro"] > 0


def test_P1_openai_profile_run_is_gated(m5_env, monkeypatch):
    setup_ledger()
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL_KEY)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/simulations/preflight", json=run_body(paid=False, model_profile_id="openai_default"))
    sg = r.json()["preflight"]["spend_guard"]
    assert sg["verdict"] == "refused", sg
    assert "study_label_required" in [x["code"] for x in sg["reasons"]]


def test_P2_ledger_cost_uses_economics_price_row_and_date(m5_env, monkeypatch):
    setup_ledger()
    install_http(monkeypatch, FakeHTTP(usage=lambda p: (1234, 567)))
    with _Meter():
        _anthropic_call(llm_call_site="agent_turn")
    e = events("actual")[0]
    key = resolve_billing_provider_key(
        effective_profile_id="anthropic_sonnet_5_5", effective_provider="anthropic", effective_model="claude-sonnet-5-5"
    )
    assert e["pricing_key"] == key == "anthropic_sonnet_5_5"
    assert e["usd_micro"] == round(estimate_cost_usd(input_tokens=1234, output_tokens=567, provider_key=key) * 1e6)
    assert e["price_map_date"] == price_map_date_for_key(key)


def test_P2_openrouter_call_priced_with_openrouter_row(m5_env, monkeypatch):
    """Economics bills an openrouter_default turn with the 'openrouter' row; the meter must match."""
    setup_ledger()
    install_http(monkeypatch, FakeHTTP(usage=lambda p: (100, 50)))
    with _Meter():
        _anthropic_call(
            provider="lmstudio",
            lmstudio_base_url="https://openrouter.invalid/api/v1",
            lmstudio_model="openai/gpt-4o-mini",
            anthropic_api_key="",
            openai_compatible_api_key=SENTINEL_KEY,
            llm_call_site="agent_turn",
        )
    econ_key = resolve_billing_provider_key(effective_profile_id="openrouter_default", effective_provider="lmstudio")
    assert econ_key == "openrouter"
    assert events("actual")[0]["pricing_key"] == econ_key


def test_H_meter_pre_call_check_blocks_before_http(m5_env, monkeypatch):
    """Projected worst case above the hard stop -> SpendGuardHalt and no HTTP request."""
    setup_ledger()
    fake = install_http(monkeypatch)
    with _Meter(hard_stop_usd=0.0001):
        with pytest.raises(SpendGuardHalt):
            _anthropic_call(llm_call_site="agent_turn")
    assert fake.calls == []
