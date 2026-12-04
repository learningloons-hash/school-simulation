"""M5 spec §10 A1–A8: study_label on requests, runs, experiments and exports.

Fake HTTP only (no network, no paid call). Synthetic scenario ``mb_synth`` / built-in
``psle_reform_mvp``. The ledger is a per-test temp file (root conftest).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from senna_backend.api.experiments import ExperimentCreateRequest
from senna_backend.api.simulations import SimulationRunRequest
from senna_backend.db.schema import init_db
from senna_backend.export_bundle import EXPORT_VERSION
from test_m5_support import (  # noqa: F401
    LABEL,
    SCENARIO_ID,
    add_synth_scenario,
    api_client,
    db_rows,
    experiment_body,
    install_http,
    m5_env,
    paid_env,
    reason_codes,
    run_body,
    setup_ledger,
    snapshot_of,
    wait_done,
    wait_experiment,
)

FIXTURE = Path(__file__).parent / "fixtures" / "m5" / "free_run_config_snapshot_keys_a9bb4e2.json"


# ---------------------------------------------------------------------------
# A1
# ---------------------------------------------------------------------------


def test_A1_request_models_accept_spend_fields():
    r = SimulationRunRequest.model_validate(
        {
            "scenario_id": SCENARIO_ID,
            "study_label": "rehearsal-01",
            "spend_cap_sgd": 12.5,
            "spend_override_reason": "approved by PI",
        }
    )
    assert (r.study_label, r.spend_cap_sgd, r.spend_override_reason) == ("rehearsal-01", 12.5, "approved by PI")
    e = ExperimentCreateRequest.model_validate(
        {
            "name": "x",
            "scenario_id": SCENARIO_ID,
            "random_seed": 1,
            "total_rounds": 1,
            "study_label": "rehearsal-01",
            "spend_cap_sgd": 3.0,
            "spend_override_reason": "approved",
            "runs": [{"label": "a", "sampling_strategy": "full_census"}],
        }
    )
    assert (e.study_label, e.spend_cap_sgd, e.spend_override_reason) == ("rehearsal-01", 3.0, "approved")


@pytest.mark.parametrize(
    "bad",
    ["Bad Label", "UPPER", "ab", "-leading-dash", "x" * 65, "has/slash", "émoji"],
)
def test_A1_bad_label_pattern_is_422_on_both_endpoints(m5_env, monkeypatch, bad):
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/simulations/run", json=run_body(paid=False, study_label=bad))
        assert r.status_code == 422, (bad, r.status_code, r.text[:300])
        r = c.post("/experiments", json=experiment_body(paid=False, study_label=bad))
        assert r.status_code == 422, (bad, r.status_code, r.text[:300])


@pytest.mark.parametrize("good", ["abc", "rehearsal-01", "dev.2026_12", "0ab", "a" * 64])
def test_A1_good_label_pattern_accepted_by_model(good):
    assert SimulationRunRequest.model_validate({"scenario_id": SCENARIO_ID, "study_label": good}).study_label == good


# ---------------------------------------------------------------------------
# A2 / A3
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("surface", ["run", "experiment"])
def test_A2_paid_without_label_refused_study_label_required(m5_env, monkeypatch, surface):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        if surface == "run":
            r = c.post("/simulations/run", json=run_body())
        else:
            r = c.post("/experiments", json=experiment_body())
        assert r.status_code == 409, (r.status_code, r.text[:400])
        assert r.json()["detail"]["code"] == "spend_guard_refused"
        assert "study_label_required" in reason_codes(r)
    assert fake.calls == []


@pytest.mark.parametrize("ledger", ["initialised", "absent"])
def test_A2_free_run_without_label_still_runs(m5_env, monkeypatch, ledger):
    if ledger == "initialised":
        setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/simulations/run", json=run_body(paid=False))
        assert r.status_code == 200, (r.status_code, r.text[:400])
        assert wait_done(c, r.json()["id"])["status"] == "completed"


@pytest.mark.parametrize("surface", ["run", "experiment"])
def test_A3_unregistered_label_refused(m5_env, monkeypatch, surface):
    paid_env(monkeypatch)
    setup_ledger()
    fake = install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        if surface == "run":
            r = c.post("/simulations/run", json=run_body(study_label="never-registered"))
        else:
            r = c.post("/experiments", json=experiment_body(study_label="never-registered"))
        assert r.status_code == 409, (r.status_code, r.text[:400])
        assert "study_label_unregistered" in reason_codes(r)
    assert fake.calls == []


# ---------------------------------------------------------------------------
# A4
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("arm", ["simulation", "single_author_baseline"])
@pytest.mark.parametrize("surface", ["run", "experiment"])
def test_A4_labelled_run_records_label_in_snapshot_and_column(m5_env, monkeypatch, arm, surface):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        if surface == "run":
            r = c.post("/simulations/run", json=run_body(arm=arm, study_label=LABEL))
            assert r.status_code == 200, (r.status_code, r.text[:400])
            sid = r.json()["id"]
            wait_done(c, sid)
        else:
            r = c.post("/experiments", json=experiment_body(run_arm=arm, study_label=LABEL))
            sid = wait_experiment(c, r)[0]["id"]
        assert snapshot_of(c, sid).get("study_label") == LABEL
    row = db_rows("SELECT study_label FROM simulation_runs WHERE id = ?", sid)[0]
    assert row["study_label"] == LABEL


# ---------------------------------------------------------------------------
# A5 (and R2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ledger", ["absent", "initialised"])
def test_A5_unlabelled_free_run_snapshot_keys_unchanged_vs_a9bb4e2(m5_env, monkeypatch, ledger):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if ledger == "initialised":
        setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        r = c.post("/simulations/run", json=fixture["request"])
        assert r.status_code == 200, (r.status_code, r.text[:400])
        body = wait_done(c, r.json()["id"])
    assert body["status"] == "completed"
    keys = sorted((body.get("config_snapshot") or {}).keys())
    assert "study_label" not in keys and "spend" not in keys
    assert keys == fixture["config_snapshot_keys"]


# ---------------------------------------------------------------------------
# A6
# ---------------------------------------------------------------------------


def _columns(db: str, table: str) -> list[str]:
    conn = sqlite3.connect(db)
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    finally:
        conn.close()


def test_A6_init_db_twice_adds_study_label_once(tmp_path):
    db = str(tmp_path / "twice.sqlite")
    asyncio.run(init_db(db))
    asyncio.run(init_db(db))
    assert _columns(db, "simulation_runs").count("study_label") == 1


def test_A6_init_db_migrates_db_without_column_and_loses_nothing(tmp_path):
    db = str(tmp_path / "old.sqlite")
    asyncio.run(init_db(db))
    conn = sqlite3.connect(db)
    try:
        # Recreate the pre-M5 shape: drop the M5 index and column, keep a row.
        conn.execute("DROP INDEX IF EXISTS idx_simulation_runs_study_label")
        conn.execute("ALTER TABLE simulation_runs DROP COLUMN study_label")
        cols = [c for c in _columns(db, "simulation_runs")]
        assert "study_label" not in cols
        conn.execute(
            "INSERT INTO simulation_runs (id, name, scenario_id, status, total_rounds, current_round, "
            "random_seed, prompt_version, model_used) VALUES ('old-run', 'old', 'x', 'completed', 1, 1, 1, 'v1', 'm')"
        )
        conn.commit()
    finally:
        conn.close()
    asyncio.run(init_db(db))
    asyncio.run(init_db(db))
    assert _columns(db, "simulation_runs").count("study_label") == 1
    rows = db_rows("SELECT id, name, status, study_label FROM simulation_runs", path=db)
    assert rows == [{"id": "old-run", "name": "old", "status": "completed", "study_label": None}]


# ---------------------------------------------------------------------------
# A7
# ---------------------------------------------------------------------------


def test_A7_experiment_children_inherit_label_and_detail_reports_it(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/experiments", json=experiment_body(n_runs=2, study_label=LABEL))
        children = wait_experiment(c, r)
        exp_id = r.json()["experiment_id"]
        for child in children:
            assert (child.get("config_snapshot") or {}).get("study_label") == LABEL, child["id"]
            row = db_rows("SELECT study_label FROM simulation_runs WHERE id = ?", child["id"])[0]
            assert row["study_label"] == LABEL, child["id"]
        detail = c.get(f"/experiments/{exp_id}").json()
    flat = {**detail, **(detail.get("experiment") or {})}
    assert flat.get("study_label") == LABEL, sorted(flat)
    assert "total_ledger_actual_usd" in flat, sorted(flat)
    assert flat["total_ledger_actual_usd"] > 0


# ---------------------------------------------------------------------------
# A8
# ---------------------------------------------------------------------------


def test_A8_export_version_16_and_capabilities(m5_env):
    assert EXPORT_VERSION == "16"
    with api_client() as c:
        caps = c.get("/capabilities").json()
    assert caps.get("export_version") == "16"


def test_A8_export_has_run_study_label_and_spend(m5_env, monkeypatch):
    paid_env(monkeypatch)
    setup_ledger()
    install_http(monkeypatch)
    with api_client() as c:
        add_synth_scenario(c)
        r = c.post("/experiments", json=experiment_body(study_label=LABEL))
        sid = wait_experiment(c, r)[0]["id"]
        bundle = c.get(f"/simulations/{sid}/export.json").json()
    assert bundle.get("export_version") == "16"
    run = bundle["run"]
    assert run.get("study_label") == LABEL
    spend = run.get("spend")
    assert isinstance(spend, dict)
    for k in ("preflight_estimate_usd", "reserved_usd", "hard_stop_usd", "actual_usd", "fx_sgd_per_usd"):
        assert k in spend, k
