"""M5 spec §10 Q1–Q14: pre-run gates.

Gate arithmetic is driven through the public ``spend.gate_single_run_or_refuse`` (see
``test_m5_support.gate``) and through ``POST /experiments`` / ``POST /simulations/preflight``.
Worked numbers from the spec: fx 1.28, working S$1,400, release 0 -> cap_usd_effective 1093.75;
estimate 3.1426 x (1 + 1.00) = 6.2852. Fake HTTP only; synthetic data only.
"""

from __future__ import annotations

import pytest

from test_m5_support import (  # noqa: F401
    LABEL,
    add_synth_scenario,
    baseline_cli,
    api_client,
    cli_ok,
    db_count,
    events,
    experiment_body,
    gate,
    install_http,
    ledger_snapshot,
    m5_env,
    paid_env,
    reason_codes,
    run_body,
    setup_ledger,
    status_json,
    wait_done,
    wait_experiment,
)


def _spend(usd: float, *, count: bool = True) -> None:
    a = ["adjust", "--usd", repr(usd), "--label", LABEL, "--reason", "test seed spend"]
    if not count:
        a.append("--no-count")
    cli_ok(*a)


def _experiment_preflight_estimate(c, **extra) -> float:
    """Preflight USD for one experiment child (same config as experiment_body)."""
    body = {
        "scenario_id": "mb_synth",
        "random_seed": 5,
        "total_rounds": 2,
        "agent_limit": 3,
        "llm_provider": "anthropic",
    }
    body.update(extra)
    r = c.post("/simulations/preflight", json=body)
    assert r.status_code == 200, r.text
    est = float(r.json()["preflight"]["estimated_cost_usd"])
    assert est > 0
    return est


# ---------------------------------------------------------------------------
# Q1 – Q4
# ---------------------------------------------------------------------------


def test_Q1_effective_cap_worked_example(m5_env):
    setup_ledger()
    assert status_json()["cap_usd_micro"] == 1_093_750_000
    _spend(1093.00)
    ok, codes, _ = gate(estimate=0.40)  # reserve 0.80
    assert not ok and codes == ["cap_exceeded"], codes
    ok, codes, block = gate(estimate=0.35)  # reserve 0.70
    assert ok, codes
    assert events("reserve")[-1]["usd_micro"] == 700_000


def test_Q2_reserve_never_used_without_release_row(m5_env):
    setup_ledger()
    _spend(1093.75)  # at the effective cap; far below the S$2,100 ceiling
    ok, codes, _ = gate(estimate=0.5)
    assert not ok
    assert "cap_exceeded" in codes and "absolute_ceiling_exceeded" not in codes, codes


def test_Q3_released_reserve_allows_up_to_absolute_ceiling_only(m5_env):
    setup_ledger()
    _spend(1093.75)
    cli_ok("set-budget", "--release-reserve-sgd", "700", "--amendment-ref", "AMD-TEST-1")
    st = status_json()
    assert st["cap_usd_micro"] == st["abs_cap_usd_micro"] == 1_640_625_000
    ok, codes, _ = gate(estimate=0.5)  # reserve 1.00 now fits
    assert ok, codes
    _spend(545.00)  # spent 1638.75 + open 1.00 -> 0.875 left under abs cap
    ok, codes, _ = gate(estimate=0.5)  # reserve 1.00
    assert not ok and "absolute_ceiling_exceeded" in codes, codes
    ok, codes, _ = gate(estimate=0.43)  # reserve 0.86
    assert ok, codes


def test_Q4_reserve_is_ceil_estimate_times_one_plus_margin(m5_env):
    setup_ledger()
    ok, codes, block = gate(estimate=3.1426)
    assert ok, codes
    assert block["reserved_usd"] == pytest.approx(6.2852, abs=1e-9)
    assert block["hard_stop_usd"] == pytest.approx(6.2852, abs=1e-9)
    assert block["run_overrun_margin"] == 1.0
    assert events("reserve")[-1]["usd_micro"] == 6_285_200
    cli_ok("set-budget", "--margin", "0.5")
    ok, codes, block = gate(estimate=3.1426)
    assert ok, codes
    assert events("reserve")[-1]["usd_micro"] == 4_713_900
    ok, codes, block = gate(estimate=0.0000011)  # x 1.5 = 1.65 micro-USD
    assert ok, codes
    assert events("reserve")[-1]["usd_micro"] == 2  # rounds UP to the next micro-USD


# ---------------------------------------------------------------------------
# Q5
# ---------------------------------------------------------------------------


def test_Q5_batch_gated_once_and_refused_whole_with_nothing_created(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        child_reserve = 2 * _experiment_preflight_estimate(c)
        _spend(round(1093.75 - 2.5 * child_reserve, 6))  # room for 2 children, not 3
        before = ledger_snapshot()
        r = c.post("/experiments", json=experiment_body(n_runs=3, study_label=LABEL))
        assert r.status_code == 409, r.text[:300]
        assert "cap_exceeded" in reason_codes(r)
        assert db_count("experiments") == 0 and db_count("simulation_runs") == 0
        assert events("reserve") == [] and fake.calls == []
        assert ledger_snapshot()[1] == before[1] + 1  # exactly the refusal event
        r = c.post("/experiments", json=experiment_body(n_runs=2, study_label=LABEL))
        wait_experiment(c, r)
    kinds = [e["kind"] for e in events() if e["kind"] in ("reserve", "actual")]
    assert kinds[:2] == ["reserve", "reserve"] and "reserve" not in kinds[2:], kinds


def test_Q5_spend_cap_applies_to_whole_batch_reserve(m5_env, monkeypatch):
    """spend_cap_sgd on an experiment caps request_reserve_usd = sum over children."""
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        child_reserve = 2 * _experiment_preflight_estimate(c)
        cap_sgd = round(child_reserve * 1.5 * 1.28, 4)  # > one child, < two children
        r = c.post("/experiments", json=experiment_body(n_runs=2, study_label=LABEL, spend_cap_sgd=cap_sgd))
        assert r.status_code == 409, r.text[:300]
        assert "batch_cap_exceeded" in reason_codes(r)
        assert db_count("experiments") == 0 and db_count("simulation_runs") == 0
    assert fake.calls == []


# ---------------------------------------------------------------------------
# Q6 / Q7
# ---------------------------------------------------------------------------


def test_Q6_spend_cap_below_reserve_refused_single_run(m5_env):
    setup_ledger()
    ok, codes, _ = gate(estimate=3.1426, cap_sgd=5.0)  # 5 SGD = 3.906 USD < reserve 6.2852
    assert not ok and codes == ["batch_cap_exceeded"], codes
    assert events("reserve") == []
    ok, codes, _ = gate(estimate=3.1426, cap_sgd=8.05)  # 6.289 USD >= 6.2852
    assert ok, codes


def test_Q6_spend_cap_below_reserve_refused_via_api(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/experiments", json=experiment_body(study_label=LABEL, spend_cap_sgd=0.01))
        assert r.status_code == 409, r.text[:300]
        assert "batch_cap_exceeded" in reason_codes(r)
    assert fake.calls == []


def test_Q7_label_cap_refuses(m5_env):
    setup_ledger(label_caps={LABEL: 5.0})
    ok, codes, _ = gate(estimate=3.1426)  # 6.2852 USD = 8.045 SGD > 5
    assert not ok and codes == ["label_cap_exceeded"], codes
    ok, codes, _ = gate(estimate=1.0)  # 2 USD = 2.56 SGD
    assert ok, codes
    ok, codes, _ = gate(estimate=1.0)  # open 2.56 + 2.56 > 5
    assert not ok and codes == ["label_cap_exceeded"], codes


# ---------------------------------------------------------------------------
# Q8 – Q10
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("surface", ["run", "experiment"])
def test_Q8_free_run_exempt_logged_never_reserves(m5_env, monkeypatch, surface):
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        if surface == "run":
            r = c.post("/simulations/run", json=run_body(paid=False))
            assert r.status_code == 200, (r.status_code, r.text[:300])
            runs = [wait_done(c, r.json()["id"])]
        else:
            runs = wait_experiment(c, c.post("/experiments", json=experiment_body(paid=False)))
    assert all(x["status"] == "completed" for x in runs)
    ex = events("exempt_free")
    assert len(ex) == len(runs) and all(e["usd_micro"] == 0 for e in ex)
    assert events("reserve") == [] and events("actual") == []


def test_Q9_hybrid_gated_on_frontier_portion(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        hybrid_est = _experiment_preflight_estimate(c, llm_provider="hybrid")
        full_est = _experiment_preflight_estimate(c, llm_provider="anthropic")
        assert 0 < hybrid_est < full_est
        r = c.post("/experiments", json=experiment_body(llm_provider="hybrid"))
        assert r.status_code == 409 and "study_label_required" in reason_codes(r), r.text[:300]
        runs = wait_experiment(c, c.post("/experiments", json=experiment_body(llm_provider="hybrid", study_label=LABEL)))
    assert runs[0]["status"] == "completed"
    res = events("reserve")
    assert len(res) == 1
    assert res[0]["usd_micro"] == pytest.approx(2 * hybrid_est * 1e6, abs=1)


def test_Q10_paid_with_zero_estimate_refused(m5_env):
    setup_ledger()
    ok, codes, _ = gate(estimate=0.0)
    assert not ok and "estimate_missing" in codes, codes


# ---------------------------------------------------------------------------
# Q11
# ---------------------------------------------------------------------------


def test_Q11_override_with_env_bypasses_label_and_request_caps(m5_env, monkeypatch):
    setup_ledger(label_caps={LABEL: 5.0})
    monkeypatch.setenv("SENNA_SPEND_OVERRIDE_ENABLED", "1")
    ok, codes, block = gate(estimate=3.1426, cap_sgd=5.0, override="PI approved rehearsal overrun")
    assert ok, codes
    ov = events("override")
    assert len(ov) == 1
    text = " ".join(str(ov[0][k] or "") for k in ("note", "flags"))
    assert "PI approved rehearsal overrun" in text
    assert "label_cap_exceeded" in text and "batch_cap_exceeded" in text, text
    assert block["override"]["reason"] == "PI approved rehearsal overrun"
    assert set(block["override"]["bypassed"]) >= {"label_cap_exceeded", "batch_cap_exceeded"}


def test_Q11_override_without_env_is_ignored(m5_env):
    setup_ledger(label_caps={LABEL: 5.0})
    ok, codes, _ = gate(estimate=3.1426, override="please")
    assert not ok and "label_cap_exceeded" in codes, codes
    ok, codes, _ = gate(estimate=3.1426, cap_sgd=5.0, label="other-label", override="please")
    assert not ok
    assert events("override") == []


@pytest.mark.parametrize("case", ["cap", "absolute", "fx", "label", "price"])
def test_Q11_override_never_bypasses_Q0_to_Q4(m5_env, monkeypatch, case):
    monkeypatch.setenv("SENNA_SPEND_OVERRIDE_ENABLED", "1")
    setup_ledger(fx=None if case == "fx" else 1.28)
    kw: dict = {"estimate": 3.1426, "override": "trying to bypass"}
    if case == "cap":
        _spend(1093.0)
        expected = "cap_exceeded"
    elif case == "absolute":
        cli_ok("set-budget", "--release-reserve-sgd", "700", "--amendment-ref", "AMD-2")
        _spend(1640.0)
        expected = "absolute_ceiling_exceeded"
    elif case == "fx":
        expected = "fx_not_pinned"
    elif case == "label":
        kw["label"] = "not-registered"
        expected = "study_label_unregistered"
    else:
        kw["keys"] = ("anthropic_haiku_4_5",)
        expected = "price_unverified"
    ok, codes, _ = gate(**kw)
    assert not ok and expected in codes, codes
    assert events("reserve") == []


# ---------------------------------------------------------------------------
# Q12
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["unregistered", "no_label", "cap", "unregistered_and_cap", "price"])
def test_Q12_refusal_writes_nothing_but_one_refusal_event_with_all_codes(m5_env, monkeypatch, case):
    paid_env(monkeypatch)
    setup_ledger()
    if case in ("cap", "unregistered_and_cap"):
        _spend(1093.75)
    if case == "price":
        monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
    label = {"unregistered": "nope-label", "unregistered_and_cap": "nope-label", "no_label": None}.get(case, LABEL)
    expected = {
        "unregistered": {"study_label_unregistered"},
        "no_label": {"study_label_required"},
        "cap": {"cap_exceeded"},
        "unregistered_and_cap": {"study_label_unregistered", "cap_exceeded"},
        "price": {"price_unverified"},
    }[case]
    fake = install_http(monkeypatch)
    before_events = ledger_snapshot()[1]
    with api_client() as c:
        add_synth_scenario(c)
        body = experiment_body(**({"study_label": label} if label else {}))
        r = c.post("/experiments", json=body)
        assert r.status_code == 409, r.text[:300]
        assert expected <= set(reason_codes(r)), reason_codes(r)
    assert db_count("experiments") == 0 and db_count("simulation_runs") == 0
    assert events("reserve") == [] and fake.calls == []
    new = events()[before_events:]
    assert [e["kind"] for e in new] == ["refusal"], [e["kind"] for e in new]
    text = " ".join(str(new[0][k] or "") for k in ("note", "flags"))
    for code in expected:
        assert code in text, (code, text)


# ---------------------------------------------------------------------------
# Q13
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["allowed", "refused_no_label", "refused_cap"])
def test_Q13_preflight_returns_verdict_and_writes_nothing(m5_env, monkeypatch, case):
    paid_env(monkeypatch)
    setup_ledger()
    if case == "refused_cap":
        _spend(1093.75)
    body = run_body(**({} if case == "refused_no_label" else {"study_label": LABEL}))
    before = ledger_snapshot()
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/simulations/preflight", json=body)
    assert r.status_code == 200, r.text[:300]
    sg = r.json()["preflight"]["spend_guard"]
    assert ledger_snapshot() == before
    assert sg["verdict"] == ("allowed" if case == "allowed" else "refused"), sg
    for k in ("reasons", "request_reserve_usd", "remaining_usd_before", "remaining_usd_after"):
        assert k in sg, k
    assert any("sgd" in k.lower() for k in sg), sorted(sg)
    est = r.json()["preflight"]["estimated_cost_usd"]
    assert sg["request_reserve_usd"] == pytest.approx(2 * est, abs=1e-6)
    if case == "refused_no_label":
        assert "study_label_required" in [x["code"] for x in sg["reasons"]]
    if case == "refused_cap":
        assert "cap_exceeded" in [x["code"] for x in sg["reasons"]]


def test_Q13_preflight_without_ledger_reports_refusal(m5_env, monkeypatch):
    """Fail closed: no ledger -> the dry-run verdict for a paid run is 'refused' (ledger_unavailable)."""
    paid_env(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/simulations/preflight", json=run_body(study_label=LABEL))
    sg = r.json()["preflight"]["spend_guard"]
    assert sg["verdict"] == "refused", sg
    assert "ledger_unavailable" in [x["code"] for x in sg["reasons"]]


@pytest.mark.parametrize("scenario", ["synthetic_baseline_dry_run", "sq_reading_culture"])
def test_Q13_cli_dry_run_prints_spend_guard_and_writes_nothing(m5_env, monkeypatch, scenario):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    before = ledger_snapshot()
    argv = ["--dry-run", "--model-profile-id", "anthropic_sonnet_5_5", "--study-label", LABEL, "--rounds", "2", "--agents", "3"]
    if scenario != "synthetic_baseline_dry_run":
        argv += ["--scenario", scenario]
    code, out, err = baseline_cli(argv)
    assert code == 0, err[-800:]
    assert ledger_snapshot() == before
    assert '"spend_guard"' in out, out[:1500]


# ---------------------------------------------------------------------------
# Q14
# ---------------------------------------------------------------------------


def test_Q14_unverified_price_refused_sonnet_passes(m5_env, monkeypatch):
    setup_ledger()
    for key in ("anthropic_haiku_4_5", "anthropic", "anthropic_sonnet", "openai", "openrouter"):
        ok, codes, _ = gate(keys=(key,))
        assert not ok and "price_unverified" in codes, (key, codes)
    ok, codes, _ = gate(keys=("anthropic_sonnet_5_5",))
    assert ok, codes


def test_Q14_haiku_default_model_refused_via_api(m5_env, monkeypatch):
    paid_env(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/experiments", json=experiment_body(study_label=LABEL))
        assert r.status_code == 409, r.text[:300]
        assert "price_unverified" in reason_codes(r)
    assert fake.calls == []
