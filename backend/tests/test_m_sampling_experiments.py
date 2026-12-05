"""M-SAMPLING spec §7 E1–E4 and §6.1 (experiment API additions, child timeout setting).

E1 runs the real ``llm_complete`` over ``FakeAnthropicTransport`` (sentinel key). E2 / timeout use a
patched ``llm_complete``. E3 compares with a golden from ``main`` @ ``afb91d7`` and is expected to
PASS before and after the build. E4 uses the per-test temp ledger with the cap consumed.
"""

from __future__ import annotations

import asyncio

from test_m_sampling_support import (  # noqa: F401
    GOLDEN_SEED,
    LABEL,
    SONNET_PROFILE,
    FakeLLM,
    add_scenario,
    api_client,
    consume_cap,
    db_count,
    db_rows,
    golden_e3,
    install_anthropic_transport,
    install_fake,
    ledger_events,
    load_golden,
    make_mapping,
    ms_env,
    paid_env,
    register_label,
    wait_done,
)

SCEN = "msamp_exp_case"


def _exp(**kw):
    body = {
        "name": "msamp experiment",
        "scenario_id": SCEN,
        "random_seed": GOLDEN_SEED,
        "total_rounds": 2,
        "agent_limit": 4,
        "runs": [{"label": "a", "sampling_strategy": "full_census"}, {"label": "b", "sampling_strategy": "full_census"}],
    }
    body.update(kw)
    return body


def _children(c, r):
    assert r.status_code == 200, f"/experiments -> {r.status_code}: {r.text[:600]}"
    return [wait_done(c, sid) for sid in r.json()["simulation_ids"]]


# ---------------------------------------------------------------------------
# E1 — experiment-level model_profile_id reaches every child
# ---------------------------------------------------------------------------


def test_E1_experiment_model_profile_reaches_every_child(monkeypatch):
    paid_env(monkeypatch)  # ANTHROPIC_MODEL unset -> server default is NOT Sonnet 5.5
    t = install_anthropic_transport(monkeypatch)
    with api_client() as c:
        add_scenario(c, make_mapping(SCEN, n=4, rounds=2))
        kids = _children(c, c.post("/experiments", json=_exp(model_profile_id=SONNET_PROFILE)))
    assert len(kids) == 2
    for k in kids:
        assert k["status"] == "completed", k.get("failure_reason")
        snap = k["config_snapshot"] or {}
        assert snap.get("model_profile_id") == SONNET_PROFILE, snap.get("model_profile_id")
        assert (snap.get("model_profile") or {}).get("profile_id") == SONNET_PROFILE
    assert t.calls, "no wire calls captured"
    assert {x.json.get("model") for x in t.calls} == {"claude-sonnet-5-5"}


# ---------------------------------------------------------------------------
# E2 — per-step random_seed (replicate ID); omitted -> experiment value
# ---------------------------------------------------------------------------


def test_E2_per_step_random_seed_overrides_and_default(monkeypatch):
    install_fake(monkeypatch)
    runs = [
        {"label": "r1", "sampling_strategy": "full_census", "random_seed": 9102},
        {"label": "r2", "sampling_strategy": "full_census"},
        {"label": "r3", "sampling_strategy": "full_census", "random_seed": 9106},
    ]
    with api_client() as c:
        add_scenario(c, make_mapping(SCEN, n=4, rounds=2))
        kids = _children(c, c.post("/experiments", json=_exp(llm_provider="lmstudio", runs=runs)))
    seeds = [(k["config_snapshot"] or {}).get("random_seed") for k in kids]
    assert seeds == [9102, GOLDEN_SEED, 9106], seeds
    db_seeds = [db_rows("SELECT random_seed FROM simulation_runs WHERE id = ?", k["id"])[0]["random_seed"] for k in kids]
    assert db_seeds == [9102, GOLDEN_SEED, 9106], db_seeds


def test_E2_step_overrides_run_arm_inclusion_size_and_cell_id_accepted(monkeypatch):
    install_fake(monkeypatch)
    runs = [
        {"label": "sa", "sampling_strategy": "full_census", "run_arm": "single_author_baseline", "matrix_cell_id": "cell_sa"},
        {"label": "inc", "sampling_strategy": "random_inclusion", "inclusion_size": 3, "random_seed": 9103, "matrix_cell_id": "cell_inc"},
        {"label": "prof", "sampling_strategy": "full_census", "model_profile_id": "local_lmstudio_default", "prompt_variant_id": "primary"},
    ]
    with api_client() as c:
        add_scenario(c, make_mapping(SCEN, n=4, rounds=2))
        kids = _children(c, c.post("/experiments", json=_exp(llm_provider="lmstudio", runs=runs)))
    s0, s1, s2 = [(k["config_snapshot"] or {}) for k in kids]
    assert s0.get("run_arm") == "single_author_baseline"
    assert s1.get("random_seed") == 9103
    assert (s1.get("inclusion_draw") or {}).get("inclusion_size") == 3
    assert len((s1.get("inclusion_draw") or {}).get("included_agent_ids") or []) == 3
    assert s2.get("model_profile_id") == "local_lmstudio_default"


# ---------------------------------------------------------------------------
# E3 — requests without the new fields behave as on afb91d7 (golden)
# ---------------------------------------------------------------------------


def test_E3_experiment_without_new_fields_matches_afb91d7_golden(monkeypatch, tmp_path):
    golden = load_golden("golden_e3.json")
    got = golden_e3(monkeypatch, tmp_path)
    assert got["detail_runs"] == golden["detail_runs"]
    assert len(got["children"]) == len(golden["children"])
    for i, (a, b) in enumerate(zip(got["children"], golden["children"])):
        assert a["status"] == b["status"] == "completed"
        assert a["experiment"] == b["experiment"], i
        assert a["speaking_order"] == b["speaking_order"], i
        for k, v in b["snapshot"].items():
            assert a["snapshot"].get(k) == v, f"child {i} config_snapshot[{k}] differs from afb91d7"


# ---------------------------------------------------------------------------
# E4 — the batch gate still refuses before any experiments / simulation_runs row
# ---------------------------------------------------------------------------


def test_E4_paid_batch_with_new_fields_refused_by_gate_with_zero_rows(monkeypatch):
    paid_env(monkeypatch)
    t = install_anthropic_transport(monkeypatch)
    register_label(LABEL)
    consume_cap(leave_usd=0.01, label=LABEL)
    reserves_before = len(ledger_events("reserve"))
    runs = [
        {"label": "a", "sampling_strategy": "full_census", "random_seed": 9102},
        {"label": "b", "sampling_strategy": "full_census", "random_seed": 9103},
    ]
    with api_client() as c:
        add_scenario(c, make_mapping(SCEN, n=4, rounds=2))
        r = c.post("/experiments", json=_exp(model_profile_id=SONNET_PROFILE, study_label=LABEL, runs=runs))
    assert r.status_code == 409, f"{r.status_code}: {r.text[:400]}"
    assert "cap_exceeded" in r.text
    assert db_count("experiments") == 0 and db_count("simulation_runs") == 0
    assert t.calls == [] and len(ledger_events("reserve")) == reserves_before


# ---------------------------------------------------------------------------
# §6.1 / decision S9 — child wait timeout is a setting (default 900 s, unchanged)
# ---------------------------------------------------------------------------


class _SlowFake(FakeLLM):
    async def __call__(self, **kw):
        await asyncio.sleep(0.6)
        return await super().__call__(**kw)


def test_S9_setting_experiment_child_timeout_seconds_is_honoured(monkeypatch):
    install_fake(monkeypatch, _SlowFake())
    monkeypatch.setenv("SENNA_EXPERIMENT_CHILD_TIMEOUT_SECONDS", "1")
    with api_client() as c:
        add_scenario(c, make_mapping(SCEN, n=4, rounds=2))
        r = c.post(
            "/experiments",
            json=_exp(llm_provider="lmstudio", llm_concurrency_cap=1, runs=[{"label": "slow", "sampling_strategy": "full_census"}]),
        )
        exps = c.get("/experiments").json()
    # 4 agents x 2 rounds x 0.6 s >> 1 s: the child wait must time out and the experiment fail.
    assert r.status_code >= 500, f"child wait did not honour SENNA_EXPERIMENT_CHILD_TIMEOUT_SECONDS=1: {r.status_code}"
    assert exps and exps[0].get("status") == "failed", exps[:1]
